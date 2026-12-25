"""DOCX extractor using python-docx with recursive nested-table and text-box support.

Preserves XML body order, headings, paragraphs, nested tables (all levels),
merged-cell deduplication, hyperlinks, headers/footers, embedded image refs,
and supported DrawingML/VML `w:txbxContent` text boxes (deduplicating AlternateContent).
Does NOT invent page numbers, bounding boxes, or exact visual text-box coordinates.
"""

from __future__ import annotations

import time
import zipfile
from pathlib import Path
from typing import Iterator

from docx import Document
from docx.document import Document as DocumentObject
from docx.oxml.ns import qn
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table, _Cell
from docx.text.paragraph import Paragraph

from src.extraction.base_extractor import BaseExtractor, TextAssembler, make_error_document, source_document_id
from src.schemas.document import CommonDocument, ExtractionPerformance

_TXBX_TAG = qn("w:txbxContent")
_ALT_CONTENT_TAG = "{http://schemas.openxmlformats.org/markup-compatibility/2006}AlternateContent"
_ALT_FALLBACK_TAG = "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback"
_W_P_TAG = qn("w:p")
_W_TBL_TAG = qn("w:tbl")
_W_T_TAG = qn("w:t")


def _iter_xml_block_items(container_elem, parent) -> Iterator[Paragraph | Table]:
    """Yield paragraphs and tables directly inside an XML container (body or cell)."""
    for child in container_elem.iterchildren():
        if isinstance(child, CT_P):
            yield Paragraph(child, parent)
        elif isinstance(child, CT_Tbl):
            yield Table(child, parent)


def _extract_hyperlinks(paragraph: Paragraph) -> list[tuple[str, str]]:
    """Return list of (display_text, url) hyperlinks inside a paragraph."""
    links: list[tuple[str, str]] = []
    rels = paragraph.part.rels
    for hl in paragraph._p.findall(qn("w:hyperlink")):
        r_id = hl.get(qn("r:id"))
        if not r_id or r_id not in rels:
            continue
        target = getattr(rels[r_id], "target_ref", None)
        label = "".join(node.text or "" for node in hl.findall(f".//{_W_T_TAG}")).strip()
        if target:
            links.append((label or target, str(target)))
    return links


def _iter_txbx_elements_no_fallback(element) -> Iterator[object]:
    """Yield unique `w:txbxContent` nodes while skipping `mc:Fallback` duplicates."""
    for child in element.iterchildren():
        if child.tag == _ALT_FALLBACK_TAG:
            # Skip VML fallback inside mc:AlternateContent to avoid duplicate text extraction.
            continue
        if child.tag == _TXBX_TAG:
            yield child
            continue
        yield from _iter_txbx_elements_no_fallback(child)


def _extract_txbx_text(txbx_elem) -> list[str]:
    """Extract paragraph/table text strings from a `w:txbxContent` XML node."""
    texts: list[str] = []
    for child in txbx_elem.iterchildren():
        if child.tag == _W_P_TAG:
            line = "".join(node.text or "" for node in child.findall(f".//{_W_T_TAG}")).strip()
            if line:
                texts.append(line)
        elif child.tag == _W_TBL_TAG:
            for row_txt in child.findall(f".//{_W_P_TAG}"):
                line = "".join(node.text or "" for node in row_txt.findall(f".//{_W_T_TAG}")).strip()
                if line:
                    texts.append(line)
    return texts


def _emit_paragraph(
    assembler: TextAssembler,
    paragraph: Paragraph,
    *,
    default_type: str = "paragraph",
    seen_txbx: set[object] | None = None,
    txbx_warning_flag: list[bool] | None = None,
) -> None:
    """Emit paragraph text, hyperlinks, and any anchored `w:txbxContent` text boxes."""
    text = paragraph.text.strip()
    if text:
        style_name = (paragraph.style.name or "").lower() if paragraph.style else ""
        btype = (
            "heading"
            if default_type == "paragraph" and ("heading" in style_name or "title" in style_name)
            else default_type
        )
        assembler.add_block(
            text,
            block_type=btype,
            page_number=None,
            bbox=None,
            extraction_method="python_docx",
        )
    for label, url in _extract_hyperlinks(paragraph):
        assembler.add_block(
            f"{label} ({url})" if label != url else url,
            block_type="hyperlink",
            page_number=None,
            bbox=None,
            extraction_method="python_docx",
            hyperlink_url=url,
        )
    # Extract supported DrawingML/VML floating text boxes anchored inside this paragraph
    if seen_txbx is not None:
        for txbx in _iter_txbx_elements_no_fallback(paragraph._p):
            if txbx in seen_txbx:
                continue
            seen_txbx.add(txbx)
            for tline in _extract_txbx_text(txbx):
                assembler.add_block(
                    tline,
                    block_type="text_box",
                    page_number=None,
                    bbox=None,
                    extraction_method="python_docx_xml_txbx",
                )
                if txbx_warning_flag is not None:
                    txbx_warning_flag[0] = True


def _emit_table_recursive(
    assembler: TextAssembler,
    table: Table,
    parent: DocumentObject | _Cell,
    *,
    seen_cells: set[object],
    seen_txbx: set[object],
    txbx_warning_flag: list[bool],
) -> None:
    """Recursively emit table cell paragraphs, hyperlinks, and nested tables in XML order."""
    for row in table.rows:
        for cell in row.cells:
            tc = cell._tc
            if tc in seen_cells:
                continue
            seen_cells.add(tc)
            for item in _iter_xml_block_items(tc, cell):
                if isinstance(item, Paragraph):
                    _emit_paragraph(
                        assembler,
                        item,
                        default_type="table_cell",
                        seen_txbx=seen_txbx,
                        txbx_warning_flag=txbx_warning_flag,
                    )
                elif isinstance(item, Table):
                    _emit_table_recursive(
                        assembler,
                        item,
                        cell,
                        seen_cells=seen_cells,
                        seen_txbx=seen_txbx,
                        txbx_warning_flag=txbx_warning_flag,
                    )


class DocxExtractor(BaseExtractor):
    """Extract DOCX documents without inventing page numbers or bounding boxes."""

    def extract(self, file_path: Path, document_id: str | None = None) -> CommonDocument:
        t0 = time.perf_counter()
        doc_id = source_document_id(file_path, document_id)
        if not file_path.is_file():
            return make_error_document(
                file_path,
                document_id=doc_id,
                source_format="docx",
                detected_format="missing",
                extraction_method="python_docx",
                status="failed",
                error=f"File not found: {file_path.name}",
            )

        if file_path.stat().st_size == 0:
            return make_error_document(
                file_path,
                document_id=doc_id,
                source_format="docx",
                detected_format="empty",
                extraction_method="python_docx",
                status="empty",
                error="Empty DOCX file.",
            )

        embedded_images: list[str] = []
        warnings: list[str] = []
        try:
            with zipfile.ZipFile(file_path, "r") as zf:
                names = zf.namelist()
                embedded_images = sorted(n for n in names if n.startswith("word/media/"))
                if any(n.lower().endswith("vbaproject.bin") for n in names):
                    warnings.append("Embedded macro payload detected; macros are never executed.")
        except zipfile.BadZipFile:
            return make_error_document(
                file_path,
                document_id=doc_id,
                source_format="docx",
                detected_format="corrupt_zip_container",
                extraction_method="python_docx",
                status="failed",
                error="Invalid or corrupted DOCX ZIP container.",
            )

        try:
            doc = Document(str(file_path))
        except Exception as exc:  # noqa: BLE001
            return make_error_document(
                file_path,
                document_id=doc_id,
                source_format="docx",
                detected_format="docx",
                extraction_method="python_docx",
                status="failed",
                error=f"python-docx failed to open file: {exc}",
            )

        assembler = TextAssembler()
        seen_headers: set[str] = set()
        seen_footers: set[str] = set()
        seen_cells: set[object] = set()
        seen_txbx: set[object] = set()
        txbx_warning_flag = [False]

        # Headers first (deduplicated across sections)
        for section in doc.sections:
            for p in section.header.paragraphs:
                text = p.text.strip()
                if text and text not in seen_headers:
                    seen_headers.add(text)
                    assembler.add_block(
                        text,
                        block_type="header",
                        page_number=None,
                        bbox=None,
                        extraction_method="python_docx",
                    )

        # Body in true XML order (headings, paragraphs, recursive tables, text boxes)
        for item in _iter_xml_block_items(doc.element.body, doc):
            if isinstance(item, Paragraph):
                _emit_paragraph(
                    assembler,
                    item,
                    default_type="paragraph",
                    seen_txbx=seen_txbx,
                    txbx_warning_flag=txbx_warning_flag,
                )
            elif isinstance(item, Table):
                _emit_table_recursive(
                    assembler,
                    item,
                    doc,
                    seen_cells=seen_cells,
                    seen_txbx=seen_txbx,
                    txbx_warning_flag=txbx_warning_flag,
                )

        # Footers last
        for section in doc.sections:
            for p in section.footer.paragraphs:
                text = p.text.strip()
                if text and text not in seen_footers:
                    seen_footers.add(text)
                    assembler.add_block(
                        text,
                        block_type="footer",
                        page_number=None,
                        bbox=None,
                        extraction_method="python_docx",
                    )

        if txbx_warning_flag[0]:
            warnings.append(
                "Extracted floating text box content (w:txbxContent); exact visual reading order and coordinates are not available in DOCX XML."
            )

        if embedded_images:
            warnings.append(
                f"Detected {len(embedded_images)} embedded image(s); image OCR is deferred to Phase 3C."
            )

        elapsed_ms = round((time.perf_counter() - t0) * 1000, 3)
        status = "success" if assembler.full_text.strip() else ("ocr_required" if embedded_images else "empty")
        if status == "empty":
            warnings.append("DOCX contained no extractable text or images.")

        return CommonDocument(
            document_id=doc_id,
            source_format="docx",
            detected_format="docx",
            source_filename=file_path.name,
            original_extracted_text=assembler.full_text,
            pages=[],
            blocks=assembler.blocks,
            embedded_image_refs=embedded_images,
            extraction_method="python_docx",
            ocr_required=bool(embedded_images and not assembler.full_text.strip()),
            extraction_status=status,  # type: ignore[arg-type]
            warnings=warnings,
            provenance={
                "file_size_bytes": file_path.stat().st_size,
                "embedded_image_count": len(embedded_images),
                "page_numbers_note": "DOCX does not store fixed pagination; page_number left null.",
                "text_box_count": len(seen_txbx),
            },
            performance=ExtractionPerformance(elapsed_ms=elapsed_ms, extraction_ms=elapsed_ms),
        )
