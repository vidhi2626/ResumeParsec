"""Signature-based file router for digital and image extraction (no PaddleOCR/PaddlePaddle imports)."""

from __future__ import annotations

import time
from pathlib import Path

from src.extraction.base_extractor import BaseExtractor, make_error_document, source_document_id
from src.extraction.doc_extractor import DocExtractor
from src.extraction.docx_extractor import DocxExtractor
from src.extraction.ocr import ImageExtractor, OCRService
from src.extraction.pdf_extractor import PdfExtractor
from src.extraction.rtf_extractor import RtfExtractor
from src.extraction.txt_extractor import TxtExtractor
from src.ingestion.document_classifier import detect_file_format
from src.schemas.document import CommonDocument, ExtractionPerformance


class FileRouter:
    """Route files to the appropriate extractor based on actual detected format."""

    def __init__(self, ocr: OCRService | None = None) -> None:
        self.ocr = ocr or OCRService()
        self._extractors: dict[str, BaseExtractor] = {}

    def _get_extractor(self, fmt: str) -> BaseExtractor | None:
        if fmt not in self._extractors:
            if fmt == "pdf":
                self._extractors[fmt] = PdfExtractor(ocr=self.ocr)
            elif fmt in {"png", "jpeg"}:
                self._extractors[fmt] = ImageExtractor(self.ocr)
            elif fmt == "docx":
                self._extractors[fmt] = DocxExtractor()
            elif fmt == "doc":
                self._extractors[fmt] = DocExtractor()
            elif fmt == "rtf":
                self._extractors[fmt] = RtfExtractor()
            elif fmt == "txt":
                self._extractors[fmt] = TxtExtractor()
            else:
                return None
        return self._extractors[fmt]

    def extract(self, file_path: Path, document_id: str | None = None) -> CommonDocument:
        t_start = time.perf_counter()
        doc_id = source_document_id(file_path, document_id)

        if not file_path.is_file():
            return make_error_document(
                file_path,
                document_id=doc_id,
                source_format="unknown",
                extraction_method="file_router",
                status="failed",
                error=f"File not found: {file_path.name}",
            )

        t_id0 = time.perf_counter()
        info = detect_file_format(file_path)
        id_ms = round((time.perf_counter() - t_id0) * 1000, 3)

        if info.validation_status == "empty_file":
            return make_error_document(
                file_path,
                document_id=doc_id,
                source_format=info.original_extension or "unknown",
                detected_format=info.detected_format,
                extraction_method="file_router",
                status="empty",
                error="Zero-byte file.",
            )

        if info.validation_status == "suspicious_file":
            return make_error_document(
                file_path,
                document_id=doc_id,
                source_format=info.original_extension or "unknown",
                detected_format=info.detected_format,
                extraction_method="file_router",
                status="unsupported",
                error=info.review_reason or "Suspicious/macro-enabled file rejected.",
            )

        route_key = info.detected_format
        if route_key == "ole_compound" and info.original_extension == "doc":
            route_key = "doc"

        extractor = self._get_extractor(route_key)
        if extractor is None:
            return make_error_document(
                file_path,
                document_id=doc_id,
                source_format=info.original_extension or info.detected_format,
                detected_format=info.detected_format,
                extraction_method="file_router",
                status="unsupported",
                error=f"Unsupported or deferred format: {info.detected_format}",
            )

        doc = extractor.extract(file_path, document_id=doc_id)
        total_ms = round((time.perf_counter() - t_start) * 1000, 3)
        ext_format = info.original_extension or info.detected_format
        return CommonDocument.model_validate(
            {
                **doc.model_dump(),
                "source_format": ext_format,
                "detected_format": info.detected_format,
                "performance": ExtractionPerformance(
                    elapsed_ms=total_ms,
                    file_identification_ms=id_ms,
                    extraction_ms=doc.performance.extraction_ms,
                    peak_python_rss_mb=doc.performance.peak_python_rss_mb,
                    ocr_loaded=doc.performance.ocr_loaded,
                ),
            }
        )
