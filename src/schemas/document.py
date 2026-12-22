"""Unified Common Document Representation (CDR) Pydantic schemas for ResumeParsec."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, model_validator

ExtractionStatus = Literal[
    "success",
    "partial_ocr_required",
    "ocr_required",
    "failed",
    "unsupported",
    "encrypted",
    "empty",
]

CoordinateSystem = Literal["pdf_points_bottom_left", "pdf_points_top_left", "none"]


class BoundingBox(BaseModel):
    """Rectangle coordinates when genuinely available from the source format."""

    x0: float
    y0: float
    x1: float
    y1: float
    coordinate_system: CoordinateSystem = "pdf_points_top_left"


class TextBlock(BaseModel):
    """Ordered text span belonging to a document page or logical section."""

    block_id: str
    text: str
    block_type: Literal[
        "paragraph",
        "heading",
        "table_cell",
        "header",
        "footer",
        "hyperlink",
        "text_box",
        "pdf_line",
        "plain_text",
    ] = "paragraph"
    page_number: int | None = None
    reading_order: int = Field(ge=0)
    char_start: int = Field(ge=0)
    char_end: int = Field(ge=0)
    bbox: BoundingBox | None = None
    extraction_method: str
    ocr_required: bool = False
    hyperlink_url: str | None = None


class PageInfo(BaseModel):
    """Page-level metadata and OCR requirement indicator."""

    page_number: int = Field(ge=1)
    width: float | None = None
    height: float | None = None
    rotation: int = 0
    char_count: int = 0
    image_count: int = 0
    is_scanned_suspect: bool = False
    is_mixed_content: bool = False
    ocr_required: bool = False
    unusable_text_layer: bool = False


class ExtractionPerformance(BaseModel):
    """Timing and memory metrics for a single extraction call."""

    elapsed_ms: float = 0.0
    file_identification_ms: float = 0.0
    extraction_ms: float = 0.0
    peak_python_rss_mb: float | None = None
    ocr_loaded: bool = False


class CommonDocument(BaseModel):
    """Language-preserving Common Document Representation emitted by all extractors."""

    document_id: str
    source_format: str
    detected_format: str = "unknown"
    source_filename: str
    original_extracted_text: str
    pages: list[PageInfo] = Field(default_factory=list)
    blocks: list[TextBlock] = Field(default_factory=list)
    embedded_image_refs: list[str] = Field(default_factory=list)
    extraction_method: str
    ocr_required: bool = False
    ocr_required_pages: list[int] = Field(default_factory=list)
    provenance: dict[str, str | int | float | bool | None] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    extraction_status: ExtractionStatus = "success"
    performance: ExtractionPerformance = Field(default_factory=ExtractionPerformance)

    @model_validator(mode="after")
    def validate_block_offsets(self) -> CommonDocument:
        """Guarantee every block's character offsets slice back to its exact text."""
        text_len = len(self.original_extracted_text)
        for blk in self.blocks:
            if not (0 <= blk.char_start <= blk.char_end <= text_len):
                raise ValueError(
                    f"Block '{blk.block_id}' offsets ({blk.char_start}, {blk.char_end}) "
                    f"out of bounds for text length {text_len}."
                )
            sliced = self.original_extracted_text[blk.char_start : blk.char_end]
            if sliced != blk.text:
                raise ValueError(
                    f"Block '{blk.block_id}' offset mismatch: expected {blk.text!r}, got {sliced!r}."
                )
        return self
