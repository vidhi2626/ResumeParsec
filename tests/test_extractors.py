"""Synthetic unit & integration tests for Phase 3B digital extraction modules."""

from __future__ import annotations

import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from docx import Document
from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.extraction.file_router import FileRouter  # noqa: E402
from src.extraction.ocr import OCRService, OCRSettings  # noqa: E402
from src.schemas.document import CommonDocument, TextBlock  # noqa: E402


def _build_minimal_text_pdf(pages: list[list[tuple[float, float, str]]]) -> bytes:
    """Create a valid PDF with positioned Helvetica text lines (no external libraries)."""
    objects: list[bytes] = []

    def add_obj(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    font_id = add_obj(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    page_ids: list[int] = []
    content_ids: list[int] = []

    for lines in pages:
        cmds = ["BT", "/F1 11 Tf"]
        for x, y, text in lines:
            esc = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            cmds.append(f"1 0 0 1 {x:.1f} {y:.1f} Tm ({esc}) Tj")
        cmds.append("ET")
        stream = "\n".join(cmds).encode("latin-1")
        cid = add_obj(f"<< /Length {len(stream)} >>\nstream\n".encode("ascii") + stream + b"\nendstream")
        content_ids.append(cid)
        page_ids.append(0)  # placeholder

    pages_tree_id = add_obj(b"")  # placeholder
    for idx, cid in enumerate(content_ids):
        pid = add_obj(
            f"<< /Type /Page /Parent {pages_tree_id} 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 {font_id} 0 R >> >> /Contents {cid} 0 R >>".encode("ascii")
        )
        page_ids[idx] = pid

    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects[pages_tree_id - 1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("ascii")
    catalog_id = add_obj(f"<< /Type /Catalog /Pages {pages_tree_id} 0 R >>".encode("ascii"))

    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for i, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out.extend(f"{i} 0 obj\n".encode("ascii"))
        out.extend(obj)
        out.extend(b"\nendobj\n")
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root {catalog_id} 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return bytes(out)


def _add_hyperlink(paragraph, text: str, url: str) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    part = paragraph.part
    r_id = part.relate_to(
        url,
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink",
        is_external=True,
    )
    hl = OxmlElement("w:hyperlink")
    hl.set(qn("r:id"), r_id)
    run = OxmlElement("w:r")
    t = OxmlElement("w:t")
    t.text = text
    run.append(t)
    hl.append(run)
    paragraph._p.append(hl)


def test_digital_extraction_does_not_import_paddle() -> None:
    code = (
        "import sys; "
        "from src.extraction.file_router import FileRouter; "
        "r = FileRouter(); "
        "assert 'paddle' not in sys.modules, 'paddle imported!'; "
        "assert 'paddleocr' not in sys.modules, 'paddleocr imported!'; "
        "print('CLEAN')"
    )
    proc = subprocess.run([sys.executable, "-c", code], cwd=PROJECT_ROOT, capture_output=True, text=True, check=True)
    assert proc.stdout.strip() == "CLEAN"


def test_cdr_offset_validation_rejects_mismatch() -> None:
    with pytest.raises(ValueError, match="offset mismatch"):
        CommonDocument(
            document_id="bad_offsets",
            source_format="txt",
            source_filename="a.txt",
            original_extracted_text="Hello World",
            extraction_method="test",
            blocks=[
                TextBlock(
                    block_id="b0",
                    text="Wrong",
                    reading_order=0,
                    char_start=0,
                    char_end=5,
                    extraction_method="test",
                )
            ],
        )


def test_txt_unicode_and_error_cases(tmp_path: Path) -> None:
    router = FileRouter()
    u = tmp_path / "unicode_resume.txt"
    u.write_text("Marie Curie\nIngénieur logiciel\n日本語テスト\n", encoding="utf-8")
    doc = router.extract(u, document_id="txt_u")
    assert doc.extraction_status == "success"
    assert "Ingénieur logiciel" in doc.original_extracted_text
    assert "日本語テスト" in doc.original_extracted_text
    assert doc.provenance["encoding"] in {"utf-8-sig", "utf-8"}

    empty = tmp_path / "empty.txt"
    empty.write_bytes(b"")
    assert router.extract(empty).extraction_status == "empty"

    binary = tmp_path / "fake.txt"
    binary.write_bytes(b"\x00\x01\x02binary")
    assert router.extract(binary).extraction_status in {"failed", "unsupported"}


def test_docx_headings_tables_headers_footers_links_images(tmp_path: Path) -> None:
    docx_path = tmp_path / "synthetic_cv.docx"
    d = Document()
    d.sections[0].header.paragraphs[0].text = "CONFIDENTIAL HEADER"
    d.sections[0].footer.paragraphs[0].text = "FOOTER TEXT"
    d.add_heading("Alex Fictional", level=1)
    p = d.add_paragraph("Senior Engineer | ")
    _add_hyperlink(p, "Portfolio", "https://example.invalid/alex")
    tbl = d.add_table(rows=2, cols=2)
    tbl.cell(0, 0).text = "Company"
    tbl.cell(0, 1).text = "Role"
    tbl.cell(1, 0).text = "Acme Lab"
    tbl.cell(1, 1).text = "ML Engineer"
    img_path = tmp_path / "tiny.png"
    Image.new("RGB", (20, 20), "white").save(img_path)
    d.add_picture(str(img_path))
    d.save(docx_path)

    doc = FileRouter().extract(docx_path, document_id="docx_1")
    assert doc.extraction_status == "success"
    assert "CONFIDENTIAL HEADER" in doc.original_extracted_text
    assert "Alex Fictional" in doc.original_extracted_text
    assert "Acme Lab" in doc.original_extracted_text
    assert "ML Engineer" in doc.original_extracted_text
    assert "FOOTER TEXT" in doc.original_extracted_text
    assert any(b.hyperlink_url == "https://example.invalid/alex" for b in doc.blocks)
    assert len(doc.embedded_image_refs) == 1
    assert all(b.page_number is None and b.bbox is None for b in doc.blocks)


def test_pdf_single_column_two_column_scanned_and_mixed(tmp_path: Path) -> None:
    router = FileRouter()

    # 1. Digital single-column PDF
    p1 = tmp_path / "single.pdf"
    p1.write_bytes(
        _build_minimal_text_pdf(
            [
                [
                    (50, 740, "Alex Fictional"),
                    (50, 720, "Senior Software Engineer at Example Corp"),
                    (50, 700, "Skills: Python, SQL, Machine Learning"),
                ]
            ]
        )
    )
    d1 = router.extract(p1, document_id="pdf_single")
    assert d1.extraction_status == "success"
    assert d1.ocr_required is False
    assert d1.blocks[0].bbox is not None
    assert "Alex Fictional" in d1.original_extracted_text
    assert d1.original_extracted_text.index("Alex Fictional") < d1.original_extracted_text.index("Skills:")

    # 2. Two-column PDF (left column should precede right column)
    p2 = tmp_path / "two_col.pdf"
    p2.write_bytes(
        _build_minimal_text_pdf(
            [
                [
                    (40, 720, "LEFT_HEAD"),
                    (40, 700, "LEFT_ITEM_1"),
                    (40, 680, "LEFT_ITEM_2"),
                    (340, 720, "RIGHT_HEAD"),
                    (340, 700, "RIGHT_ITEM_1"),
                    (340, 680, "RIGHT_ITEM_2"),
                ]
            ]
        )
    )
    d2 = router.extract(p2, document_id="pdf_two_col")
    assert d2.extraction_status == "success"
    assert d2.original_extracted_text.index("LEFT_ITEM_2") < d2.original_extracted_text.index("RIGHT_HEAD")

    # 3. Scanned (image-only) PDF flagged ocr_required without running OCR
    p_scan = tmp_path / "scanned.pdf"
    Image.new("RGB", (400, 100), "white").save(p_scan, "PDF")
    with OCRService(OCRSettings(enabled=False)) as disabled:
        d_scan = FileRouter(disabled).extract(p_scan, document_id="pdf_scan")
    assert d_scan.extraction_status == "ocr_required"
    assert d_scan.ocr_required is True
    assert d_scan.ocr_required_pages == [1]
    assert d_scan.performance.ocr_loaded is False

    # 4. Corrupt PDF handled gracefully
    p_bad = tmp_path / "corrupt.pdf"
    p_bad.write_bytes(b"%PDF-1.4\ngarbage")
    d_bad = router.extract(p_bad)
    assert d_bad.extraction_status == "failed"


def test_router_images_suspicious_doc_rtf_and_corrupt_docx(tmp_path: Path) -> None:
    img = tmp_path / "scan.png"
    Image.new("RGB", (50, 50), "white").save(img)
    with OCRService(OCRSettings(enabled=False)) as disabled:
        router = FileRouter(disabled)
        assert router.extract(img).extraction_status == "ocr_required"

    router = FileRouter()
    macro = tmp_path / "bad.docm"
    macro.write_bytes(b"PK\x03\x04dummy")
    assert router.extract(macro).extraction_status == "unsupported"

    bad_docx = tmp_path / "corrupt.docx"
    with zipfile.ZipFile(bad_docx, "w") as zf:
        zf.writestr("word/not_real.txt", "broken")
    assert router.extract(bad_docx).extraction_status == "failed"

    fake_doc = tmp_path / "legacy.doc"
    fake_doc.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1dummy")
    assert router.extract(fake_doc).extraction_status in {"unsupported", "failed"}

    valid_rtf = tmp_path / "legacy.rtf"
    valid_rtf.write_bytes(b"{\\rtf1\\ansi Hello}")
    rtf_doc = router.extract(valid_rtf)
    assert rtf_doc.extraction_status == "success"
    assert "Hello" in rtf_doc.original_extracted_text


# --- Phase 3B Regression Tests (BUG-3B-01, BUG-3B-02, BUG-3B-03, Text Boxes, detected_format, LO Security) ---

def test_bug_3b_01_utf16_bom_and_binary_rejection(tmp_path: Path) -> None:
    router = FileRouter()
    sample = "Alex Morgan\nSenior Engineer\n日本語"

    # UTF-8 BOM
    p_u8 = tmp_path / "u8bom.txt"
    p_u8.write_bytes(b"\xef\xbb\xbf" + sample.encode("utf-8"))
    d_u8 = router.extract(p_u8)
    assert d_u8.extraction_status == "success"
    assert d_u8.provenance["encoding"] == "utf-8-sig"
    assert d_u8.original_extracted_text == sample

    # UTF-16 LE BOM
    p_le = tmp_path / "u16le.txt"
    p_le.write_bytes(b"\xff\xfe" + sample.encode("utf-16-le"))
    d_le = router.extract(p_le)
    assert d_le.extraction_status == "success"
    assert d_le.provenance["encoding"] == "utf-16-le"
    assert d_le.original_extracted_text == sample

    # UTF-16 BE BOM
    p_be = tmp_path / "u16be.txt"
    p_be.write_bytes(b"\xfe\xff" + sample.encode("utf-16-be"))
    d_be = router.extract(p_be)
    assert d_be.extraction_status == "success"
    assert d_be.provenance["encoding"] == "utf-16-be"
    assert d_be.original_extracted_text == sample

    # Genuine binary prefixed with UTF-16 BOM must still fail
    p_fake_bom = tmp_path / "fake_bom.txt"
    p_fake_bom.write_bytes(b"\xff\xfe\x00\x00\x01\x00\x02\x00\x03\x00")
    d_fake = router.extract(p_fake_bom)
    assert d_fake.extraction_status == "failed"


def test_bug_3b_02_cp1252_not_decoded_as_utf16(tmp_path: Path) -> None:
    router = FileRouter()
    sample = "Alex Café — Résumé"
    p_cp = tmp_path / "legacy_cp1252.txt"
    p_cp.write_bytes(sample.encode("cp1252"))
    d_cp = router.extract(p_cp)
    assert d_cp.extraction_status == "success"
    assert d_cp.provenance["encoding"] == "cp1252"
    assert d_cp.original_extracted_text == sample
    assert any("legacy fallback" in w for w in d_cp.warnings)

    # Truncated UTF-16 sequence must fail cleanly
    p_trunc = tmp_path / "trunc.txt"
    p_trunc.write_bytes(b"\xff\xfeA\x00B")
    assert router.extract(p_trunc).extraction_status == "failed"


def test_bug_3b_03_docx_nested_tables_and_merged_cells(tmp_path: Path) -> None:
    path = tmp_path / "nested_tables.docx"
    d = Document()
    d.add_paragraph("BEFORE_TABLE")
    outer = d.add_table(rows=2, cols=2)
    outer.cell(0, 0).merge(outer.cell(0, 1))
    outer.cell(0, 0).text = "MERGED_HEADER"
    c = outer.cell(1, 0)
    c.text = "OUTER_LEFT"
    mid = c.add_table(rows=1, cols=1)
    mid_cell = mid.cell(0, 0)
    mid_cell.text = "LEVEL2_CELL"
    deep = mid_cell.add_table(rows=1, cols=1)
    deep.cell(0, 0).text = "LEVEL3_CELL"
    outer.cell(1, 1).text = "OUTER_RIGHT"
    d.add_paragraph("AFTER_TABLE")
    d.save(path)

    doc = FileRouter().extract(path)
    txt = doc.original_extracted_text
    assert doc.extraction_status == "success"
    assert txt.count("MERGED_HEADER") == 1
    assert txt.index("BEFORE_TABLE") < txt.index("MERGED_HEADER")
    assert txt.index("OUTER_LEFT") < txt.index("LEVEL2_CELL") < txt.index("LEVEL3_CELL") < txt.index("OUTER_RIGHT")
    assert txt.index("OUTER_RIGHT") < txt.index("AFTER_TABLE")
    assert all(txt[b.char_start : b.char_end] == b.text for b in doc.blocks)


def test_docx_floating_textbox_and_alternate_content_dedup(tmp_path: Path) -> None:
    from docx.oxml import parse_xml

    path = tmp_path / "textbox.docx"
    d = Document()
    p = d.add_paragraph("MAIN_BODY")
    alt_xml = (
        '<mc:AlternateContent xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
        'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<mc:Choice Requires=\"wps\">"
        "<w:txbxContent><w:p><w:r><w:t>SIDEBAR_SKILL_PYTHON</w:t></w:r></w:p></w:txbxContent>"
        "</mc:Choice>"
        "<mc:Fallback>"
        "<w:txbxContent><w:p><w:r><w:t>SIDEBAR_SKILL_PYTHON</w:t></w:r></w:p></w:txbxContent>"
        "</mc:Fallback>"
        "</mc:AlternateContent>"
    )
    p._p.append(parse_xml(alt_xml))
    d.save(path)

    doc = FileRouter().extract(path)
    assert doc.extraction_status == "success"
    assert doc.original_extracted_text.count("SIDEBAR_SKILL_PYTHON") == 1
    assert any(b.block_type == "text_box" for b in doc.blocks)
    assert any("floating text box" in w.lower() for w in doc.warnings)


def test_detected_format_mismatch_and_lo_security_profile(tmp_path: Path) -> None:
    from src.extraction.doc_extractor import _write_hardened_lo_profile

    # Extension mismatch: real DOCX bytes saved as .bin
    fake = tmp_path / "disguised.bin"
    d = Document()
    d.add_paragraph("Disguised DOCX content")
    d.save(fake)
    doc = FileRouter().extract(fake)
    assert doc.extraction_status == "success"
    assert doc.source_format == "bin"
    assert doc.detected_format == "docx"

    # Hardened LibreOffice profile XML verification
    prof = tmp_path / "lo_profile"
    xcu = _write_hardened_lo_profile(prof)
    xml_txt = xcu.read_text(encoding="utf-8")
    assert 'oor:name="MacroSecurityLevel"' in xml_txt and "<value>3</value>" in xml_txt
    assert 'oor:name="DisableMacrosExecution"' in xml_txt and "<value>true</value>" in xml_txt
    assert 'oor:name="Link"' in xml_txt and "<value>0</value>" in xml_txt


def test_libreoffice_genuine_doc_and_rtf_roundtrip_and_cleanup(tmp_path: Path) -> None:
    import shutil
    import tempfile
    from src.extraction.doc_extractor import convert_via_libreoffice, find_soffice

    soffice = find_soffice()
    assert soffice is not None, "LibreOffice must be installed for Phase 3B final verification."

    master = tmp_path / "master.docx"
    d = Document()
    d.sections[0].header.paragraphs[0].text = "LO_HEADER"
    d.sections[0].footer.paragraphs[0].text = "LO_FOOTER"
    d.add_heading("Alex Fictional", level=1)
    d.add_paragraph("Python | SQL | Ingénieur | 日本語 | अमित")
    t = d.add_table(rows=1, cols=2)
    t.cell(0, 0).text = "Acme Lab"
    t.cell(0, 1).text = "Engineer"
    d.save(master)

    before_tmps = set(Path(tempfile.gettempdir()).glob("resumeparsec_lo_*"))
    router = FileRouter()
    for target_ext in ("doc", "rtf"):
        conv, td, err = convert_via_libreoffice(master, target_format=target_ext, timeout_seconds=30)
        assert conv is not None and err is None, f"Failed synthetic {target_ext} creation: {err}"
        src_file = tmp_path / f"sample.{target_ext}"
        shutil.copy2(conv, src_file)
        if td:
            shutil.rmtree(td, ignore_errors=True)
        orig_bytes = src_file.read_bytes()

        res = router.extract(src_file, document_id=f"lo_{target_ext}")
        assert res.extraction_status == "success"
        assert res.source_format == target_ext
        txt = res.original_extracted_text
        for token in ("Alex Fictional", "Python", "Ingénieur", "日本語", "अमित", "Acme Lab", "Engineer"):
            assert token in txt, f"Missing '{token}' in {target_ext} extraction: {txt!r}"
        assert all(txt[b.char_start : b.char_end] == b.text for b in res.blocks)
        assert src_file.read_bytes() == orig_bytes  # Source preserved untouched

    after_tmps = set(Path(tempfile.gettempdir()).glob("resumeparsec_lo_*"))
    assert len(after_tmps - before_tmps) == 0, "Temporary LibreOffice directories were not cleaned up!"
