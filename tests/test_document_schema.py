"""Synthetic tests for the common document contract."""
from pathlib import Path

import pypdfium2 as pdfium
import pytest
from PIL import Image
from docx import Document
from pydantic import ValidationError

from src.extraction import doc_extractor, rtf_extractor
from src.extraction.file_router import FileRouter
from src.extraction.ocr import OCRService
from src.schemas.document import BoundingBox, CommonDocument, PageInfo, TextBlock
from test_extractors import _build_minimal_text_pdf


def block(**changes):
    return dict(block_id="b0", text="Caf\u00e9", reading_order=0, char_start=0,
                char_end=4, extraction_method="pypdfium2") | changes


def document(**changes):
    fields = dict(document_id="example", source_format="pdf", detected_format="pdf",
                  source_filename="synthetic.pdf", original_extracted_text="Caf\u00e9",
                  extraction_method="pypdfium2")
    return CommonDocument.model_validate(fields | changes)


def test_single_page_and_unknown_metadata():
    result = document(pages=[{"page_number": 1}], blocks=[block(page_number=1)])
    assert result.blocks[0].extraction_provenance == "digital"
    assert result.blocks[0].bbox is None and result.blocks[0].confidence is None
    page = result.pages[0]
    assert all(value is None for value in (page.width, page.rotation, page.char_count,
                                           page.coordinate_system, page.exif_orientation))
    assert BoundingBox(x0=2, y0=3, x1=4, y1=5).coordinate_system is None


def test_mixed_pages_round_trip():
    marker = BoundingBox(x0=0, y0=0, x1=10, y1=10, coordinate_system="pdf_points_top_left")
    result = document(
        original_extracted_text="Caf\u00e9\nEngineer\n2026",
        extraction_status="partial", errors=["Page 4 failed"], warnings=["Review page 4"],
        pages=[PageInfo(page_number=n, extraction_status=status, errors=errors)
               for n, status, errors in [(1, "success", []), (2, "success", []),
                                          (3, "empty", []), (4, "failed", ["Raster failed"])]],
        blocks=[
            block(page_number=1, bbox=marker),
            block(block_id="b1", page_number=2, reading_order=1, text="Engineer",
                  char_start=5, char_end=13, extraction_method="PaddleOCR", confidence=.91,
                  bbox=marker, polygon=[(0, 0), (10, 0), (10, 10), (0, 10)]),
            block(block_id="b2", page_number=2, reading_order=2, text="2026",
                  char_start=14, char_end=18, extraction_method="PaddleOCR"),
        ],
    )
    restored = CommonDocument.model_validate_json(result.model_dump_json())
    assert restored == result
    assert [b.extraction_provenance for b in restored.blocks] == ["digital", "ocr", "ocr"]
    assert restored.blocks[2].confidence is None
    assert restored.pages[2].extraction_status == "empty"
    assert restored.pages[3].errors == ["Raster failed"]


@pytest.mark.parametrize("fields,match", [
    ({"extraction_provenance": "invalid"}, "literal"),
    ({"extraction_provenance": "ocr"}, "conflicts"),
    ({"confidence": .8}, "Only OCR"),
    ({"extraction_method": "PaddleOCR", "confidence": 1.1}, "less than"),
    ({"text": "  "}, "pattern"),
    ({"char_end": 0}, "nonempty"),
    ({"page_number": 0}, "greater than"),
    ({"bbox": {"x0": 2, "x1": 1, "y0": 0, "y1": 2}}, "inverted"),
    ({"bbox": {"x0": float("inf"), "x1": 1, "y0": 0, "y1": 2}}, "finite"),
    ({"polygon": [(0, 0), (1, 0)]}, "at least 3"),
])
def test_malformed_block(fields, match):
    with pytest.raises(ValidationError, match=match):
        TextBlock.model_validate(block(**fields))


@pytest.mark.parametrize("changes,match", [
    ({"blocks": [block(char_end=6)]}, "out of bounds"),
    ({"blocks": [block(text="Wrong")]}, "offset mismatch"),
    ({"blocks": [block(page_number=2)]}, "missing page"),
    ({"blocks": [block(), block()]}, "Duplicate block"),
    ({"blocks": [block(), block(block_id="b1", reading_order=1)]}, "must not overlap"),
    ({"pages": [{"page_number": 1}, {"page_number": 1}]}, "Duplicate page"),
    ({"document_id": " "}, "pattern"),
])
def test_malformed_document(changes, match):
    with pytest.raises(ValidationError, match=match):
        document(**changes)


def test_unknown_or_converted_provenance():
    legacy = TextBlock.model_validate(block(extraction_method="old_reader"))
    assert legacy.extraction_provenance is None
    converted = TextBlock.model_validate(
        block(extraction_method="python_docx", extraction_provenance="converted")
    )
    assert converted.extraction_provenance == "converted"


def test_stable_source_identity(tmp_path, monkeypatch):
    first, second = (tmp_path / folder / "resume.txt" for folder in ("a", "b"))
    for path in (first, second):
        path.parent.mkdir()
        path.write_text("Synthetic", encoding="utf8")
    monkeypatch.chdir(tmp_path)
    router = FileRouter()
    extracted = router.extract(first)
    assert extracted.document_id == router.extract(Path("a/resume.txt")).document_id
    assert extracted.document_id != router.extract(second).document_id
    assert router.extract(first, document_id="external-42").document_id == "external-42"
    assert extracted.detected_format == "txt" and not extracted.pages


def test_actual_partial_pdf(tmp_path):
    scan = tmp_path / "scan.pdf"
    image = Image.new("RGB", (100, 100), "white")
    image.putpixel((20, 20), (0, 0, 0))
    image.save(scan)
    path = tmp_path / "partial.pdf"
    with pdfium.PdfDocument(_build_minimal_text_pdf([[(50, 700, "Synthetic")]])) as pdf:
        with pdfium.PdfDocument(scan) as raster:
            pdf.import_pages(raster)
        pdf.save(path)
    with OCRService(root=tmp_path / "missing") as service:
        result = FileRouter(service).extract(path)
    assert result.original_extracted_text == "Synthetic"
    assert [p.extraction_status for p in result.pages] == ["success", "failed"]
    assert result.pages[1].errors == result.errors
    assert result.ocr_required_pages == [2]

@pytest.mark.parametrize("module,extractor,extension,detected", [
    (doc_extractor, doc_extractor.DocExtractor, "doc", "ole_compound"),
    (rtf_extractor, rtf_extractor.RtfExtractor, "rtf", "rtf"),
])
def test_conversion_preserves_original_metadata(tmp_path, monkeypatch, module, extractor, extension, detected):
    original = tmp_path / f"synthetic.{extension}"
    converted = tmp_path / "temporary.docx"
    word = Document()
    word.add_paragraph("Synthetic")
    word.save(converted)
    monkeypatch.setattr(module, "convert_via_libreoffice", lambda *args, **kw: (converted, None, None))
    result = extractor().extract(original)
    assert result.source_filename == original.name and result.detected_format == detected
    assert result.blocks[0].extraction_provenance == "converted"
    assert result.blocks[0].extraction_method == "python_docx"
    assert CommonDocument.model_validate_json(result.model_dump_json()) == result
