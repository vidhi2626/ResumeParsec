"""Unified Common Document Representation (CDR) Pydantic schemas for ResumeParsec."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, Field, model_validator

ExtractionStatus = Literal[
    "success",
    "partial",
    "partial_ocr_required",
    "ocr_required",
    "failed",
    "unsupported",
    "encrypted",
    "empty",
]

CoordinateSystem = Literal["pdf_points_bottom_left", "pdf_points_top_left", "image_pixels_top_left", "none"]


NonBlank = Annotated[str, Field(min_length=1, pattern=r"\S")]
Finite = Annotated[float, Field(allow_inf_nan=False)]
ExtractionProvenance = Literal["digital", "ocr", "converted"]
PageStatus = Literal["success", "partial", "failed", "empty", "ocr_required"]

_METHOD_PROVENANCE: dict[str, ExtractionProvenance] = {
    "pypdfium2": "digital",
    "python_docx": "digital",
    "python_docx_xml_txbx": "digital",
    "stdlib_txt": "digital",
    "PaddleOCR": "ocr",
}


class BoundingBox(BaseModel):
    """Rectangle coordinates when genuinely available from the source format."""

    x0: Finite
    y0: Finite
    x1: Finite
    y1: Finite
    coordinate_system: CoordinateSystem | None = None

    @model_validator(mode="after")
    def validate_extents(self) -> BoundingBox:
        if self.x1 < self.x0 or self.y1 < self.y0:
            raise ValueError("Bounding box extents are inverted.")
        return self


class TextBlock(BaseModel):
    """Ordered text span belonging to a document page or logical section."""

    block_id: NonBlank
    text: NonBlank
    block_type: Literal[
        "paragraph",
        "heading",
        "table_cell",
        "header",
        "footer",
        "hyperlink",
        "text_box",
        "pdf_line",
        "ocr_line",
        "plain_text",
    ] = "paragraph"
    page_number: int | None = Field(default=None, ge=1)
    reading_order: int = Field(ge=0)
    char_start: int = Field(ge=0)
    char_end: int = Field(ge=0)
    bbox: BoundingBox | None = None
    extraction_method: NonBlank
    ocr_required: bool = False
    polygon: list[tuple[Finite, Finite]] | None = Field(default=None, min_length=3)
    extraction_provenance: ExtractionProvenance | None = None
    confidence: float | None = Field(default=None, ge=0, le=1)
    model_id: str | None = None
    hyperlink_url: str | None = None


    @model_validator(mode="after")
    def validate_metadata(self) -> TextBlock:
        known = _METHOD_PROVENANCE.get(self.extraction_method)
        if self.extraction_provenance is None:
            self.extraction_provenance = known
        elif known and self.extraction_provenance != known:
            if not (self.extraction_provenance == "converted"
                    and self.extraction_method in {"python_docx", "python_docx_xml_txbx"}):
                raise ValueError("Extraction provenance conflicts with the extraction method.")
        if self.confidence is not None and self.extraction_provenance != "ocr":
            raise ValueError("Only OCR blocks may carry recognition confidence.")
        if self.char_end <= self.char_start:
            raise ValueError("A text block must reference a nonempty slice.")
        if self.polygon is not None:
            if self.bbox is None:
                raise ValueError("A polygon requires a bounding box and its coordinate metadata.")
            b = self.bbox
            if not all(b.x0 <= x <= b.x1 and b.y0 <= y <= b.y1 for x, y in self.polygon):
                raise ValueError("Polygon vertices must lie inside the bounding box.")
        return self


class PageInfo(BaseModel):
    """Page-level metadata and OCR requirement indicator."""

    page_number: int = Field(ge=1)
    width: Finite | None = Field(default=None, gt=0)
    height: Finite | None = Field(default=None, gt=0)
    coordinate_system: CoordinateSystem | None = None
    rotation: Literal[0, 90, 180, 270] | None = None
    char_count: int | None = Field(default=None, ge=0)
    image_count: int | None = Field(default=None, ge=0)
    extraction_status: PageStatus | None = None
    warnings: list[str] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    is_scanned_suspect: bool = False
    is_mixed_content: bool = False
    ocr_required: bool = False
    ocr_status: Literal["unused", "blank", "no_text_graphic", "empty", "failed", "success", "disabled",
                        "low_confidence_orientation_suspect"] = "unused"
    exif_orientation: int | None = Field(default=None, ge=1, le=8)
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

    document_id: NonBlank
    source_format: NonBlank
    detected_format: NonBlank = "unknown"
    source_filename: NonBlank
    original_extracted_text: str
    pages: list[PageInfo] = Field(default_factory=list)
    blocks: list[TextBlock] = Field(default_factory=list)
    embedded_image_refs: list[str] = Field(default_factory=list)
    extraction_method: NonBlank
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
        pages = {page.page_number for page in self.pages}
        if len(pages) != len(self.pages):
            raise ValueError("Duplicate page number.")
        if any(page not in pages for page in self.ocr_required_pages):
            raise ValueError("OCR-required page references missing page metadata.")
        ids: set[str] = set()
        previous_order = -1
        previous_end = 0
        for blk in self.blocks:
            if blk.block_id in ids:
                raise ValueError("Duplicate block ID.")
            ids.add(blk.block_id)
            if blk.page_number is not None and blk.page_number not in pages:
                raise ValueError("Block references missing page metadata.")
            if blk.reading_order <= previous_order or blk.char_start < previous_end:
                raise ValueError("Blocks must be ordered and their text slices must not overlap.")
            previous_order, previous_end = blk.reading_order, blk.char_end
            if not (0 <= blk.char_start <= blk.char_end <= text_len):
                raise ValueError(
                    f"Block '{blk.block_id}' offsets ({blk.char_start}, {blk.char_end}) "
                    f"out of bounds for text length {text_len}."
                )
            sliced = self.original_extracted_text[blk.char_start : blk.char_end]
            if sliced != blk.text:
                raise ValueError(
                    f"Block '{blk.block_id}' offset mismatch."
                )
        return self
