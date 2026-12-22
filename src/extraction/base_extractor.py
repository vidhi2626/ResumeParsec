"""Abstract base extractor and shared text-assembly utilities."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from src.schemas.document import BoundingBox, CommonDocument, TextBlock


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
                bbox=bbox,
                extraction_method=extraction_method,
                ocr_required=ocr_required,
                hyperlink_url=hyperlink_url,
            )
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
        detected_format=detected_format or source_format,
        source_filename=file_path.name,
        original_extracted_text="",
        extraction_method=extraction_method,
        ocr_required=(status == "ocr_required"),
        extraction_status=status,  # type: ignore[arg-type]
        warnings=warnings or [],
        errors=[error],
        provenance=provenance or {},
    )
