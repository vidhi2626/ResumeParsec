"""Version 1 ground-truth contracts independent of extraction and training."""

from datetime import datetime
from typing import Annotated, Literal, NoReturn

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator
from pydantic_core import PydanticCustomError

OpaqueId = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")]
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
PageNumber = Annotated[int, Field(strict=True, ge=1)]
OrderIndex = Annotated[int, Field(strict=True, ge=0)]
PositiveDimension = Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False)]
Coordinate = Annotated[float, Field(strict=True, ge=0, allow_inf_nan=False)]
FormatName = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_+.-]{0,31}$")]
LanguageTag = Annotated[str, Field(
    pattern=r"^[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*$", max_length=63
)]
AnnotationStatus = Literal["draft", "annotated", "verified"]
CoordinateFrame = Literal["pdf_points_bottom_left", "pdf_points_top_left", "image_pixels_top_left"]


def reject(code: str, message: str) -> NoReturn:
    # Messages are deliberately fixed. Do not interpolate source data into them.
    raise PydanticCustomError(code, message)


class GroundTruthModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid", frozen=True, hide_input_in_errors=True, revalidate_instances="always",
    )


class LanguageMetadata(GroundTruthModel):
    """Caller-supplied tag metadata. No language detection or normalization."""

    primary_tag: LanguageTag
    additional_tags: tuple[LanguageTag, ...] = ()

    @model_validator(mode="after")
    def validate_tags(self):
        tags = (self.primary_tag, *self.additional_tags)
        if len({tag.casefold() for tag in tags}) != len(tags):
            reject("duplicate_language_tag", "Language tags must be distinct.")
        return self


class AnnotationProvenance(GroundTruthModel):
    method: Literal["manual_transcription", "manual_review", "synthetic_fixture", "imported_reference"]
    reference_id: OpaqueId | None = None


class AnnotationMetadata(GroundTruthModel):
    status: AnnotationStatus
    annotator_id: OpaqueId
    provenance: AnnotationProvenance
    annotated_at: AwareDatetime | None = None
    verifier_id: OpaqueId | None = None
    verified_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def validate_lifecycle(self):
        if self.status != "draft" and self.annotated_at is None:
            reject("missing_annotation_metadata", "Annotated and verified records require an annotation time.")
        if self.status == "draft" and self.annotated_at is not None:
            reject("invalid_annotation_state", "Draft records cannot carry a completion time.")
        if self.status == "verified":
            if self.verifier_id is None or self.verified_at is None:
                reject("missing_verification_metadata", "Verified records require a verifier and verification time.")
            if self.verified_at < self.annotated_at:
                reject("invalid_timestamp_order", "Verification cannot precede annotation.")
        elif self.verifier_id is not None or self.verified_at is not None:
            reject("invalid_annotation_state", "Only verified records can contain verification metadata.")
        return self


class GroundTruthPage(GroundTruthModel):
    page_number: PageNumber
    reference_text: str
    width: PositiveDimension | None = None
    height: PositiveDimension | None = None
    coordinate_frame: CoordinateFrame | None = None
    intentionally_empty: Annotated[bool, Field(strict=True)] = False

    @model_validator(mode="after")
    def validate_page(self):
        if (self.width is None) != (self.height is None):
            reject("incomplete_dimensions", "Page dimensions must be supplied together.")
        if self.width is not None and self.coordinate_frame is None:
            reject("missing_coordinate_frame", "Page dimensions require a coordinate frame.")
        if self.intentionally_empty and self.reference_text.strip():
            reject("nonempty_intentionally_empty_page", "An intentionally empty page cannot contain nonblank text.")
        return self


class GroundTruthBoundingBox(GroundTruthModel):
    x0: Coordinate
    y0: Coordinate
    x1: Coordinate
    y1: Coordinate

    @model_validator(mode="after")
    def validate_extents(self):
        if self.x1 <= self.x0 or self.y1 <= self.y0:
            reject("invalid_bounding_box", "A ground-truth box must have positive area.")
        return self


class GroundTruthBlock(GroundTruthModel):
    block_id: OpaqueId
    page_number: PageNumber
    reference_text: Annotated[str, Field(pattern=r"\S")]
    reading_order: OrderIndex
    bbox: GroundTruthBoundingBox | None = None
    coordinate_frame: CoordinateFrame | None = None
    block_type: OpaqueId | None = None

    @model_validator(mode="after")
    def validate_frame(self):
        if self.bbox is not None and self.coordinate_frame is None:
            reject("missing_coordinate_frame", "A block box requires a coordinate frame.")
        return self


class GroundTruthDocument(GroundTruthModel):
    evaluation_document_id: OpaqueId
    source_id: OpaqueId
    source_sha256: Digest
    source_format: FormatName
    language: LanguageMetadata
    annotation: AnnotationMetadata
    created_at: AwareDatetime
    schema_version: Literal["1"]
    pages: Annotated[tuple[GroundTruthPage, ...], Field(min_length=1)]
    blocks: tuple[GroundTruthBlock, ...] = ()
    training_eligible: Literal[False] = False

    @property
    def annotation_status(self) -> AnnotationStatus:
        return self.annotation.status

    @property
    def annotator_id(self) -> str:
        return self.annotation.annotator_id

    @property
    def last_verified_at(self) -> datetime | None:
        return self.annotation.verified_at

    @model_validator(mode="after")
    def validate_document(self):
        if self.annotation.annotated_at is not None and self.annotation.annotated_at < self.created_at:
            reject("invalid_timestamp_order", "Annotation cannot precede creation.")
        by_page = {page.page_number: page for page in self.pages}
        if len(by_page) != len(self.pages):
            reject("duplicate_page_number", "Page numbers must be unique.")
        if any(page.page_number != expected for expected, page in enumerate(self.pages, 1)):
            reject("invalid_page_numbering", "Pages must be ordered and consecutive from one.")
        if self.annotation.status != "draft" and any(
            not page.intentionally_empty and not page.reference_text.strip() for page in self.pages
        ):
            reject("unmarked_empty_page", "Completed annotations must identify intentionally empty pages.")
        block_ids = set()
        previous_page = 0
        for expected, block in enumerate(self.blocks):
            if block.block_id in block_ids:
                reject("duplicate_block_id", "Block IDs must be unique within a document.")
            block_ids.add(block.block_id)
            page = by_page.get(block.page_number)
            if page is None:
                reject("invalid_page_reference", "A block refers to a page outside the document.")
            if page.intentionally_empty:
                reject("block_on_empty_page", "An intentionally empty page cannot have text blocks.")
            if block.reading_order != expected or block.page_number < previous_page:
                reject("invalid_reading_order", "Block order must be consecutive from zero and follow page order.")
            previous_page = block.page_number
            if page.coordinate_frame and block.coordinate_frame and page.coordinate_frame != block.coordinate_frame:
                reject("coordinate_frame_mismatch", "Page and block coordinate frames must agree.")
            if (block.bbox is not None and page.width is not None
                    and (block.bbox.x1 > page.width or block.bbox.y1 > page.height)):
                reject("box_outside_page", "The block box exceeds the recorded page dimensions.")
        return self

    def transition_annotation(self, annotation: AnnotationMetadata) -> "GroundTruthDocument":
        """Return a validated successor while retaining the entire reference payload."""
        current = type(self).model_validate(self)
        successor = AnnotationMetadata.model_validate(annotation)
        allowed = {"draft": "annotated", "annotated": "verified"}
        if allowed.get(current.annotation.status) != successor.status:
            reject("invalid_annotation_transition", "Only draft to annotated to verified transitions are supported.")
        if current.annotation.status == "annotated" and (
            current.annotation.annotated_at != successor.annotated_at
            or current.annotation.annotator_id != successor.annotator_id
            or current.annotation.provenance != successor.provenance
        ):
            reject("annotation_history_changed", "Verification must preserve the prior annotation metadata.")
        # Revalidate the successor rather than using unchecked model_copy updates.
        return type(self).model_validate(current.model_dump(warnings=False) | {"annotation": successor})


class GroundTruthDocumentReference(GroundTruthModel):
    evaluation_document_id: OpaqueId
    source_id: OpaqueId
    source_sha256: Digest
    reference_sha256: Digest
    annotation_status: AnnotationStatus


class AnnotationStatusCounts(GroundTruthModel):
    draft: OrderIndex = 0
    annotated: OrderIndex = 0
    verified: OrderIndex = 0


def _status_counts(documents: tuple[GroundTruthDocumentReference, ...]) -> AnnotationStatusCounts:
    counts = dict.fromkeys(("draft", "annotated", "verified"), 0)
    for document in documents:
        counts[document.annotation_status] += 1
    return AnnotationStatusCounts(**counts)


class ManifestIntegrity(GroundTruthModel):
    algorithm: Literal["sha256"] = "sha256"
    reference_digest_scope: Literal["exact_json_bytes"] = "exact_json_bytes"
    document_count: OrderIndex


class GroundTruthManifest(GroundTruthModel):
    dataset_id: OpaqueId
    schema_version: Literal["1"]
    created_at: AwareDatetime
    documents: tuple[GroundTruthDocumentReference, ...]
    annotation_status_counts: AnnotationStatusCounts = Field(
        default_factory=lambda data: _status_counts(data["documents"])
    )
    integrity: ManifestIntegrity
    training_eligible: Literal[False] = False

    @model_validator(mode="after")
    def validate_integrity_metadata(self):
        if len({document.evaluation_document_id for document in self.documents}) != len(self.documents):
            reject("duplicate_document_id", "Evaluation document IDs must be unique within a manifest.")
        if self.integrity.document_count != len(self.documents):
            reject("manifest_document_count_mismatch", "Manifest document count differs from its references.")
        if self.annotation_status_counts != _status_counts(self.documents):
            reject("manifest_annotation_counts_mismatch", "Annotation counts differ from the reference statuses.")
        return self
