"""DOCX extractor using python-docx preserving order, headings, tables, headers/footers, hyperlinks, and image refs."""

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
from docx.table import Table
from docx.text.paragraph import Paragraph

from src.extraction.base_extractor import BaseExtractor, TextAssembler, make_error_document
from src.schemas.document import CommonDocument, ExtractionPerformance


def _iter_block_items(parent: DocumentObject) -> Iterator[Paragraph | Table]:
    """Yield paragraphs and tables in exact document body order."""
    body = parent.element.body
    for child in body.iterchildren():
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
        label = "".join(node.text or "" for node in hl.findall(f".//{qn('w:t')}")).strip()
        if target:
            links.append((label or target, str(target)))
    return links


class DocxExtractor(BaseExtractor):
    """Extract DOCX documents without inventing page numbers or bounding boxes."""

    def extract(self, file_path: Path, document_id: str | None = None) -> CommonDocument:
        t0 = time.perf_counter()
        doc_id = document_id or file_path.stem
        if not file_path.is_file():
            return make_error_document(
                file_path,
                document_id=doc_id,
                source_format="docx",
                extraction_method="python_docx",
                status="failed",
                error=f"File not found: {file_path.name}",
            )

        if file_path.stat().st_size == 0:
            return make_error_document(
                file_path,
                document_id=doc_id,
                source_format="docx",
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
                extraction_method="python_docx",
                status="failed",
                error=f"python-docx failed to open file: {exc}",
            )

        assembler = TextAssembler()
        seen_headers: set[str] = set()
        seen_footers: set[str] = set()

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

        # Body in true XML order (headings, paragraphs, tables)
        for item in _iter_block_items(doc):
            if isinstance(item, Paragraph):
                text = item.text.strip()
                if text:
                    style_name = (item.style.name or "").lower() if item.style else ""
                    btype = "heading" if "heading" in style_name or "title" in style_name else "paragraph"
                    assembler.add_block(
                        text,
                        block_type=btype,
                        page_number=None,
                        bbox=None,
                        extraction_method="python_docx",
                    )
                for label, url in _extract_hyperlinks(item):
                    assembler.add_block(
                        f"{label} ({url})" if label != url else url,
                        block_type="hyperlink",
                        page_number=None,
                        bbox=None,
                        extraction_method="python_docx",
                        hyperlink_url=url,
                    )
            elif isinstance(item, Table):
                for row in item.rows:
                    seen_cells: set[int] = set()
                    for cell in row.cells:
                        if id(cell._tc) in seen_cells:
                            continue
                        seen_cells.add(id(cell._tc))
                        ctext = "\n".join(p.text.strip() for p in cell.paragraphs if p.text.strip())
                        if ctext:
                            assembler.add_block(
                                ctext,
                                block_type="table_cell",
                                page_number=None,
                                bbox=None,
                                extraction_method="python_docx",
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
            },
            performance=ExtractionPerformance(elapsed_ms=elapsed_ms, extraction_ms=elapsed_ms),
        )
