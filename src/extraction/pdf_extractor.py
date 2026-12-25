"""Digital PDF extractor using pypdfium2 (ADR-007).

Provides page-level digital text extraction, bounding boxes, column-aware
reading-order sorting, scanned/mixed page detection, and OCR-required flags.
Renders scans and mixed image regions for lazy English OCR.
"""

from __future__ import annotations

import time
from math import ceil
from threading import Lock
from src.extraction.ocr import OCRService
from src.extraction.ocr_geometry import SUSPECT
from src.extraction.reading_order import reading_order, ruled_grid
from dataclasses import dataclass
from pathlib import Path

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_raw

from src.extraction.base_extractor import BaseExtractor, TextAssembler, make_error_document, source_document_id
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
    right_col = [ln for ln in lines if ln.x0 >= mid - 18.0 and ln.x1 > mid + 18.0]
    spanning = [ln for ln in lines if ln not in left_col and ln not in right_col]

    # Treat as two-column only if both columns have meaningful content & limited spanning lines.
    if len(left_col) >= 2 and len(right_col) >= 2 and len(spanning) <= max(2, len(lines) // 4):
        top_span = sorted([ln for ln in spanning if ln.y0 < min(left_col[0].y0, right_col[0].y0)], key=lambda ln: (ln.y0, ln.x0))
        bottom_span = sorted([ln for ln in spanning if ln not in top_span], key=lambda ln: (ln.y0, ln.x0))
        left_sorted = sorted(left_col, key=lambda ln: (ln.y0, ln.x0))
        right_sorted = sorted(right_col, key=lambda ln: (ln.y0, ln.x0))
        return top_span + left_sorted + right_sorted + bottom_span

    return sorted(lines, key=lambda ln: (ln.y0, ln.x0))


# PDFium calls must not overlap across worker threads.
_PDF_LOCK = Lock()


def display_box(line, bounds, rotation):
    """Convert grouped unrotated text bounds to the rendered crop frame."""
    left, bottom, right, top = bounds
    w, h = right - left, top - bottom

    def point(x, y):
        x -= left
        return {0: (x, y), 90: (h-y, x), 180: (w-x, h-y), 270: (y, w-x)}[rotation]

    x, y = point(line.x0, line.y0)
    u, v = point(line.x1, line.y1)
    return BoundingBox(x0=round(min(x, u), 2), y0=round(min(y, v), 2),
                       x1=round(max(x, u), 2), y1=round(max(y, v), 2),
                       coordinate_system="pdf_points_top_left")


def image_bounds(obj):
    bounds = obj.get_bounds()
    parent = obj.container
    while parent is not None:
        bounds = parent.get_matrix().on_rect(*bounds)
        parent = parent.container
    return bounds


def read_raster(page, info, regions, service, assembler, warnings):
    scale = service.settings.pdf_dpi / 72
    service.validate_size(*(ceil(v * scale) for v in page.get_size()))
    bitmap = page.render(scale=scale)
    try:
        image = bitmap.to_pil().convert("RGB")
        converter = bitmap.get_posconv(page)
        crops = []
        for left, bottom, right, top in regions:
            x, y = converter.to_bitmap(left, bottom)
            u, v = converter.to_bitmap(right, top)
            rect = (max(0, min(x, u)), max(0, min(y, v)),
                    min(image.width, max(x, u)), min(image.height, max(y, v)))
            if rect[0] < rect[2] and rect[1] < rect[3]:
                crops.append(rect)
        if regions and not crops:
            raise ValueError("No visible image bounds")
        if len(crops) > 64 or sum((u-x)*(v-y) for x,y,u,v in crops) > 2 * service.settings.max_pixels:
            raise ValueError("Too many or oversized image regions")
        states = []
        for rect in sorted(set(crops), key=lambda r: (r[1], r[0])) or [(0, 0, *image.size)]:
            def project(x, y, rect=rect):
                return ((x + rect[0]) * info.width / image.width,
                        (y + rect[1]) * info.height / image.height)

            service.read(image.crop(rect), info, assembler, warnings, project, "pdf_points_top_left",
                         embedded=bool(regions))
            states.append(info.ocr_status)
        if SUSPECT in states:
            info.ocr_status = SUSPECT
        elif "success" in states:
            info.ocr_status = "success"
        return bool(regions and len(assembler.blocks) >= 4 and ruled_grid(image))
    finally:
        bitmap.close()


class PdfExtractor(BaseExtractor):
    """Modular digital PDF extractor backed by pypdfium2 (swappable per ADR-007)."""

    def __init__(
        self,
        min_chars_for_digital: int = 40,
        min_printable_ratio: float = 0.80,
        y_tolerance_pt: float = 3.5,
        ocr: OCRService | None = None,
    ) -> None:
        self.ocr = ocr or OCRService()
        self._min_chars = min_chars_for_digital
        self._min_printable = min_printable_ratio
        self._y_tol = y_tolerance_pt

    def extract(self, file_path: Path, document_id: str | None = None) -> CommonDocument:
        with _PDF_LOCK:
            return self._extract(file_path, document_id)

    def _extract(self, file_path, document_id):
        t0 = time.perf_counter()
        doc_id = source_document_id(file_path, document_id)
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

        if file_path.stat().st_size > self.ocr.limits["max_file_size_mb"] * 1024**2:
            return make_error_document(file_path, document_id=doc_id, source_format="pdf",
                                       extraction_method="pypdfium2", status="failed", error="PDF too large")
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
        errors = []
        attempted = False

        try:
            if len(doc) > self.ocr.limits["max_pages"]:
                return make_error_document(file_path, document_id=doc_id, source_format="pdf",
                                           extraction_method="pypdfium2", status="failed", error="PDF page limit")
            for p_idx in range(len(doc)):
                page_num = p_idx + 1
                page = textpage = None
                page_text = TextAssembler()
                mixed_grid = False
                warning_start = len(warnings)
                try:
                    page = doc[p_idx]
                    textpage = page.get_textpage()
                    width, height = page.get_size()
                    rotation = int(page.get_rotation() or 0)
                    raw_text = textpage.get_text_range() or ""
                    clean_len = len(raw_text.strip())
                    print_ratio = _printable_ratio(raw_text)
                    images = list(page.get_objects(filter=(pdfium_raw.FPDF_PAGEOBJ_IMAGE,)))
                    img_count = len(images)

                    unusable_layer = clean_len > 0 and print_ratio < self._min_printable
                    is_scanned = (clean_len < self._min_chars and img_count > 0) or (clean_len == 0)
                    is_mixed = clean_len > 0 and img_count > 0 and not unusable_layer
                    needs_ocr = is_scanned or unusable_layer or is_mixed

                    pages_info.append(
                        PageInfo(
                            page_number=page_num,
                            width=round(float(width), 2),
                            height=round(float(height), 2),
                            rotation=rotation,
                            coordinate_system="pdf_points_top_left",
                            char_count=clean_len,
                            image_count=img_count,
                            is_scanned_suspect=is_scanned,
                            is_mixed_content=is_mixed,
                            ocr_required=needs_ocr,
                            unusable_text_layer=unusable_layer,
                        )
                    )

                    if not unusable_layer and clean_len > 0:
                        bounds = page.get_bbox()
                        lines = _group_chars_into_lines(textpage, bounds[3], y_tol=self._y_tol)
                        ordered = _sort_reading_order(lines, bounds[2] - bounds[0])
                        for ln in ordered:
                            page_text.add_block(
                                ln.text,
                                block_type="pdf_line",
                                page_number=page_num,
                                bbox=display_box(ln, bounds, rotation),
                                extraction_method="pypdfium2",
                                ocr_required=False,
                            )
                    info = pages_info[-1]
                    if needs_ocr:
                        attempted = True
                        regions = [image_bounds(obj) for obj in images] if is_mixed else []
                        mixed_grid = read_raster(page, info, regions, self.ocr, page_text, warnings)
                        info.char_count = sum(len(block.text) for block in page_text.blocks)
                        info.ocr_required = info.ocr_status != "success"
                        if info.ocr_required:
                            ocr_pages.append(page_num)
                except Exception as exc:
                    message = f"Page {page_num}: {exc}"
                    errors.append(message)
                    if len(pages_info) < page_num:
                        pages_info.append(PageInfo(page_number=page_num))
                    pages_info[-1].errors.append(message)
                    pages_info[-1].ocr_status = "failed"
                    pages_info[-1].ocr_required = True
                    ocr_pages.append(page_num)
                finally:
                    if textpage is not None:
                        textpage.close()
                    if page is not None:
                        page.close()
                info = pages_info[-1]
                info.warnings.extend(warnings[warning_start:])
                blocks = page_text.blocks
                if info.errors:
                    info.extraction_status = "partial" if blocks else "failed"
                elif info.ocr_status == "blank" and not blocks:
                    info.extraction_status = "empty"
                elif info.ocr_required:
                    info.extraction_status = "partial" if blocks else "ocr_required"
                else:
                    info.extraction_status = "success" if blocks else "empty"
                if pages_info[-1].is_mixed_content and any(block.polygon for block in blocks):
                    blocks = reading_order(blocks, ruled=mixed_grid)
                for block in blocks:
                    assembler.append_block(block)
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
            extraction_method="pypdfium2+PaddleOCR" if attempted else "pypdfium2",
            errors=errors,
            ocr_required=bool(ocr_pages),
            ocr_required_pages=ocr_pages,
            extraction_status=status,  # type: ignore[arg-type]
            warnings=warnings,
            provenance={
                "ocr_dpi": self.ocr.settings.pdf_dpi,
                "pdf_library": "pypdfium2",
                "page_count": len(pages_info),
                "file_size_bytes": file_path.stat().st_size,
                "coordinate_system": "pdf_points_top_left",
            },
            performance=ExtractionPerformance(elapsed_ms=elapsed_ms, extraction_ms=elapsed_ms, ocr_loaded=attempted and self.ocr.loaded),
        )
