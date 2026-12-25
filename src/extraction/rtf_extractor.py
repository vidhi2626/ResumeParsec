"""RTF extractor via sandboxed LibreOffice Headless conversion -> DocxExtractor."""

from __future__ import annotations

import shutil
import time
from pathlib import Path

from src.extraction.base_extractor import BaseExtractor, make_error_document, source_document_id
from src.extraction.doc_extractor import convert_via_libreoffice
from src.extraction.docx_extractor import DocxExtractor
from src.schemas.document import CommonDocument, ExtractionPerformance


class RtfExtractor(BaseExtractor):
    """Extract .rtf files via LibreOffice Headless -> python-docx."""

    def __init__(self, timeout_seconds: int = 30) -> None:
        self._timeout = timeout_seconds
        self._docx = DocxExtractor()

    def extract(self, file_path: Path, document_id: str | None = None) -> CommonDocument:
        t0 = time.perf_counter()
        doc_id = source_document_id(file_path, document_id)
        converted, tmp_dir, err = convert_via_libreoffice(
            file_path, target_format="docx", timeout_seconds=self._timeout
        )
        if err or converted is None:
            return make_error_document(
                file_path,
                document_id=doc_id,
                source_format="rtf",
                extraction_method="libreoffice_headless",
                status="unsupported" if "not installed" in (err or "") else "failed",
                error=err or "Conversion failed.",
                provenance={"conversion_attempts": 1, "max_conversions": 1},
            )
        try:
            doc = self._docx.extract(converted, document_id=doc_id)
        finally:
            if tmp_dir:
                shutil.rmtree(tmp_dir, ignore_errors=True)

        elapsed_ms = round((time.perf_counter() - t0) * 1000, 3)
        return CommonDocument.model_validate(
            {
                **doc.model_dump(),
                "source_format": "rtf",
                "source_filename": file_path.name,
                "detected_format": "rtf",
                "blocks": [
                    {**block.model_dump(), "extraction_provenance": "converted"}
                    for block in doc.blocks
                ],
                "extraction_method": "libreoffice_headless+python_docx",
                "provenance": {
                    **doc.provenance,
                    "converted_from": "rtf",
                    "converted_to": "docx",
                    "conversion_attempts": 1,
                },
                "performance": ExtractionPerformance(elapsed_ms=elapsed_ms, extraction_ms=elapsed_ms),
            }
        )
