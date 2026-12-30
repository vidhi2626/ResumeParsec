"""Abstract base extractor and shared text-assembly utilities."""

from __future__ import annotations

from abc import ABC, abstractmethod
import os
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5
from typing import Any

from src.schemas.document import BoundingBox, CommonDocument, ExtractionProvenance, TextBlock


def source_document_id(file_path: Path, document_id: str | None = None) -> str:
    """Use the caller ID or derive one from the normalized absolute source path."""
    if document_id is not None:
        return document_id
    normalized = Path(os.path.normcase(os.path.abspath(file_path)))
    return str(uuid5(NAMESPACE_URL, normalized.as_uri()))


class BaseExtractor(ABC):
    """Interface for all ResumeParsec document extractors (digital & future OCR)."""

    @abstractmethod
    def extract(self, file_path: Path, document_id: str | None = None) -> CommonDocument:
        """Extract content from `file_path` into a CommonDocument."""


class TextAssembler:
    """Append ordered text blocks while guaranteeing exact char_start/char_end offsets."""

    def __init__(self) -> None:
        self._parts: list[str] = []
        self._cursor: int = 0
        self.blocks: list[TextBlock] = []

    def add_block(
        self,
        text: str,
        *,
        block_type: str = "paragraph",
        page_number: int | None = None,
        bbox: BoundingBox | None = None,
        extraction_method: str,
        ocr_required: bool = False,
        hyperlink_url: str | None = None,
        polygon: list[tuple[float, float]] | None = None,
        confidence: float | None = None,
        model_id: str | None = None,
        extraction_provenance: ExtractionProvenance | None = None,
        separator: str = "\n",
    ) -> None:
        if not text:
            return
        if self._parts and separator:
            self._parts.append(separator)
            self._cursor += len(separator)
        start = self._cursor
        self._parts.append(text)
        self._cursor += len(text)
        idx = len(self.blocks)
        self.blocks.append(
            TextBlock(
                block_id=f"b_{idx:05d}",
                text=text,
                block_type=block_type,  # type: ignore[arg-type]
                page_number=page_number,
                reading_order=idx,
                char_start=start,
                char_end=self._cursor,
                bbox=bbox, polygon=polygon, confidence=confidence, model_id=model_id,
                extraction_method=extraction_method,
                extraction_provenance=extraction_provenance,
                ocr_required=ocr_required,
                hyperlink_url=hyperlink_url,
            )
        )

    def append_block(self, block: TextBlock, *, separator: str = "\n") -> None:
        """Copy an extracted block and assign document-level offsets and order."""
        self.add_block(
            block.text, block_type=block.block_type, page_number=block.page_number,
            bbox=block.bbox, extraction_method=block.extraction_method,
            ocr_required=block.ocr_required, hyperlink_url=block.hyperlink_url,
            polygon=block.polygon, confidence=block.confidence, model_id=block.model_id,
            extraction_provenance=block.extraction_provenance, separator=separator,
        )

    @property
    def full_text(self) -> str:
        return "".join(self._parts)


def make_error_document(
    file_path: Path,
    *,
    document_id: str,
    source_format: str,
    extraction_method: str,
    status: str,
    error: str,
    detected_format: str | None = None,
    warnings: list[str] | None = None,
    provenance: dict[str, Any] | None = None,
) -> CommonDocument:
    """Build a structured failure/encrypted/empty CommonDocument."""
    return CommonDocument(
        document_id=document_id,
        source_format=source_format,
        detected_format=detected_format or "unknown",
        source_filename=file_path.name,
        original_extracted_text="",
        extraction_method=extraction_method,
        ocr_required=(status == "ocr_required"),
        extraction_status=status,  # type: ignore[arg-type]
        warnings=warnings or [],
        errors=[error],
        provenance=provenance or {},
    )
