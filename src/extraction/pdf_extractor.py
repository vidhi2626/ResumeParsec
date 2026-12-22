"""Digital PDF extractor using pypdfium2 (ADR-007).

Provides page-level digital text extraction, bounding boxes, column-aware
reading-order sorting, scanned/mixed page detection, and OCR-required flags.
Does NOT run OCR or import PaddleOCR/PaddlePaddle.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_raw

from src.extraction.base_extractor import BaseExtractor, TextAssembler, make_error_document
from src.schemas.document import BoundingBox, CommonDocument, ExtractionPerformance, PageInfo


@dataclass
class _RawLine:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float


def _printable_ratio(text: str) -> float:
    if not text:
        return 0.0
    printable = sum(1 for ch in text if ch.isprintable() or ch in "\n\r\t ")
    return printable / len(text)


def _group_chars_into_lines(textpage, page_height: float, y_tol: float = 3.5) -> list[_RawLine]:
    """Extract PDFium characters with bounding boxes and group them into reading lines."""
    n_chars = textpage.count_chars()
    if n_chars <= 0:
        return []

    raw_items: list[tuple[str, float, float, float, float]] = []
    use_loose = hasattr(pdfium_raw, "FPDFText_GetLooseCharBox") and hasattr(pdfium_raw, "FS_RECTF")
    for i in range(n_chars):
        ch = textpage.get_text_range(i, 1)
        if not ch or ch in "\r\n":
            continue
        if use_loose:
            rect = pdfium_raw.FS_RECTF()
            ok = pdfium_raw.FPDFText_GetLooseCharBox(textpage.raw, i, rect)
            if ok:
                left, bottom, right, top = rect.left, rect.bottom, rect.right, rect.top
            else:
                left, bottom, right, top = textpage.get_charbox(i)
        else:
            left, bottom, right, top = textpage.get_charbox(i)
        # Convert PDFium bottom-left coordinates to normalized top-left coordinates.
        y0 = max(0.0, page_height - top)
        y1 = max(y0, page_height - bottom)
        raw_items.append((ch, float(left), y0, float(right), y1))

    if not raw_items:
        return []

    # Group characters into baseline rows using vertical midpoint (keeps ascenders,
    # descenders, and underscores together on the same line), then sort left-to-right.
    raw_items.sort(key=lambda t: ((t[2] + t[4]) * 0.5, t[1]))
    row_tol = max(y_tol, 5.5)
    rows: list[list[tuple[str, float, float, float, float]]] = []
    for item in raw_items:
        mid_y = (item[2] + item[4]) * 0.5
        if not rows:
            rows.append([item])
        else:
            anchor_mid = (rows[-1][0][2] + rows[-1][0][4]) * 0.5
            if abs(mid_y - anchor_mid) > row_tol:
                rows.append([item])
            else:
                rows[-1].append(item)

    lines: list[_RawLine] = []
    gap_split_pt = 36.0  # ~0.5 inch column gutter

    for row in rows:
        row.sort(key=lambda t: t[1])
        cur_chars: list[str] = []
        cur_x0 = cur_y0 = cur_x1 = cur_y1 = 0.0

        def flush() -> None:
            text = "".join(cur_chars).strip()
            if text:
                lines.append(_RawLine(text=text, x0=cur_x0, y0=cur_y0, x1=cur_x1, y1=cur_y1))

        for ch, x0, y0, x1, y1 in row:
            if not cur_chars:
                cur_chars = [ch]
                cur_x0, cur_y0, cur_x1, cur_y1 = x0, y0, x1, y1
                continue

            horiz_gap = x0 - cur_x1
            if horiz_gap <= gap_split_pt:
                if horiz_gap > 1.5 and cur_chars[-1] != " " and ch != " ":
                    cur_chars.append(" ")
                cur_chars.append(ch)
                cur_x1 = max(cur_x1, x1)
                cur_y0 = min(cur_y0, y0)
                cur_y1 = max(cur_y1, y1)
            else:
                flush()
                cur_chars = [ch]
                cur_x0, cur_y0, cur_x1, cur_y1 = x0, y0, x1, y1
        flush()

    return lines


def _sort_reading_order(lines: list[_RawLine], page_width: float) -> list[_RawLine]:
    """Column-aware reading-order sort (2-column detection via vertical gutter heuristic)."""
    if len(lines) < 4 or page_width <= 0:
        return sorted(lines, key=lambda ln: (ln.y0, ln.x0))

    mid = page_width * 0.5
    left_col = [ln for ln in lines if ln.x1 <= mid + 18.0]
    right_col = [ln for ln in lines if ln.x0 >= mid - 18.0]
    spanning = [ln for ln in lines if ln not in left_col and ln not in right_col]

    # Treat as two-column only if both columns have meaningful content & limited spanning lines.
    if len(left_col) >= 2 and len(right_col) >= 2 and len(spanning) <= max(2, len(lines) // 4):
        top_span = sorted([ln for ln in spanning if ln.y0 < min(left_col[0].y0, right_col[0].y0)], key=lambda ln: (ln.y0, ln.x0))
        bottom_span = sorted([ln for ln in spanning if ln not in top_span], key=lambda ln: (ln.y0, ln.x0))
        left_sorted = sorted(left_col, key=lambda ln: (ln.y0, ln.x0))
        right_sorted = sorted(right_col, key=lambda ln: (ln.y0, ln.x0))
        return top_span + left_sorted + right_sorted + bottom_span

    return sorted(lines, key=lambda ln: (ln.y0, ln.x0))


def _count_page_images(page) -> int:
    """Count image page objects without rendering bitmaps."""
    count = 0
    try:
        for obj in page.get_objects(filter=(pdfium_raw.FPDF_PAGEOBJ_IMAGE,)):
            _ = obj
            count += 1
    except Exception:  # noqa: BLE001
        return 0
    return count


class PdfExtractor(BaseExtractor):
    """Modular digital PDF extractor backed by pypdfium2 (swappable per ADR-007)."""

    def __init__(
        self,
        min_chars_for_digital: int = 40,
        min_printable_ratio: float = 0.80,
        y_tolerance_pt: float = 3.5,
    ) -> None:
        self._min_chars = min_chars_for_digital
        self._min_printable = min_printable_ratio
        self._y_tol = y_tolerance_pt

    def extract(self, file_path: Path, document_id: str | None = None) -> CommonDocument:
        t0 = time.perf_counter()
        doc_id = document_id or file_path.stem
        if not file_path.is_file():
            return make_error_document(
                file_path,
                document_id=doc_id,
                source_format="pdf",
                extraction_method="pypdfium2",
                status="failed",
                error=f"File not found: {file_path.name}",
            )

        if file_path.stat().st_size == 0:
            return make_error_document(
                file_path,
                document_id=doc_id,
                source_format="pdf",
                extraction_method="pypdfium2",
                status="empty",
                error="Empty PDF file.",
            )

        doc = None
        try:
            doc = pdfium.PdfDocument(str(file_path))
        except pdfium.PdfiumError as exc:
            msg = str(exc)
            is_pwd = "password" in msg.lower() or "encrypted" in msg.lower()
            return make_error_document(
                file_path,
                document_id=doc_id,
                source_format="pdf",
                extraction_method="pypdfium2",
                status="encrypted" if is_pwd else "failed",
                error=f"PDF open failed: {msg}",
            )
        except Exception as exc:  # noqa: BLE001
            return make_error_document(
                file_path,
                document_id=doc_id,
                source_format="pdf",
                extraction_method="pypdfium2",
                status="failed",
                error=f"Unexpected PDF open error: {exc}",
            )

        assembler = TextAssembler()
        pages_info: list[PageInfo] = []
        ocr_pages: list[int] = []
        warnings: list[str] = []

        try:
            for p_idx in range(len(doc)):
                page_num = p_idx + 1
                page = doc[p_idx]
                textpage = page.get_textpage()
                try:
                    width, height = page.get_size()
                    rotation = int(page.get_rotation() or 0)
                    raw_text = textpage.get_text_range() or ""
                    clean_len = len(raw_text.strip())
                    print_ratio = _printable_ratio(raw_text)
                    img_count = _count_page_images(page)

                    unusable_layer = clean_len > 0 and print_ratio < self._min_printable
                    is_scanned = (clean_len < self._min_chars and img_count > 0) or (clean_len == 0)
                    is_mixed = clean_len >= self._min_chars and img_count > 0
                    needs_ocr = is_scanned or unusable_layer

                    if needs_ocr:
                        ocr_pages.append(page_num)
                        warnings.append(f"Page {page_num} flagged for OCR (Phase 3C).")
                    elif is_mixed:
                        warnings.append(f"Page {page_num} contains both digital text and {img_count} image(s).")

                    pages_info.append(
                        PageInfo(
                            page_number=page_num,
                            width=round(float(width), 2),
                            height=round(float(height), 2),
                            rotation=rotation,
                            char_count=clean_len,
                            image_count=img_count,
                            is_scanned_suspect=is_scanned,
                            is_mixed_content=is_mixed,
                            ocr_required=needs_ocr,
                            unusable_text_layer=unusable_layer,
                        )
                    )

                    if not unusable_layer and clean_len > 0:
                        lines = _group_chars_into_lines(textpage, float(height), y_tol=self._y_tol)
                        ordered = _sort_reading_order(lines, float(width))
                        for ln in ordered:
                            assembler.add_block(
                                ln.text,
                                block_type="pdf_line",
                                page_number=page_num,
                                bbox=BoundingBox(
                                    x0=round(ln.x0, 2),
                                    y0=round(ln.y0, 2),
                                    x1=round(ln.x1, 2),
                                    y1=round(ln.y1, 2),
                                    coordinate_system="pdf_points_top_left",
                                ),
                                extraction_method="pypdfium2",
                                ocr_required=False,
                            )
                finally:
                    textpage.close()
                    page.close()
        finally:
            doc.close()

        elapsed_ms = round((time.perf_counter() - t0) * 1000, 3)
        if not pages_info:
            status = "empty"
        elif len(ocr_pages) == len(pages_info):
            status = "ocr_required"
        elif ocr_pages:
            status = "partial_ocr_required"
        else:
            status = "success"

        return CommonDocument(
            document_id=doc_id,
            source_format="pdf",
            detected_format="pdf",
            source_filename=file_path.name,
            original_extracted_text=assembler.full_text,
            pages=pages_info,
            blocks=assembler.blocks,
            extraction_method="pypdfium2",
            ocr_required=bool(ocr_pages),
            ocr_required_pages=ocr_pages,
            extraction_status=status,  # type: ignore[arg-type]
            warnings=warnings,
            provenance={
                "pdf_library": "pypdfium2",
                "page_count": len(pages_info),
                "file_size_bytes": file_path.stat().st_size,
                "coordinate_system": "pdf_points_top_left",
            },
            performance=ExtractionPerformance(elapsed_ms=elapsed_ms, extraction_ms=elapsed_ms),
        )
