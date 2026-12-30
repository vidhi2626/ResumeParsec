"""Privacy-safe validation for document and manifest payloads."""

from enum import Enum
from typing import Annotated, Literal

from pydantic import Field, ValidationError, field_validator, model_validator

from src.evaluation.ground_truth import schemas

PayloadKind = Literal["document", "manifest"]


class GroundTruthIssueCode(str, Enum):
    INVALID_JSON = "invalid_json"
    MISSING_REQUIRED_METADATA = "missing_required_metadata"
    UNSUPPORTED_SCHEMA_VERSION = "unsupported_schema_version"
    INVALID_SHA256 = "invalid_sha256"
    UNKNOWN_FIELD = "unknown_field"
    INVALID_FIELD = "invalid_field"
    DUPLICATE_LANGUAGE_TAG = "duplicate_language_tag"
    MISSING_ANNOTATION_METADATA = "missing_annotation_metadata"
    MISSING_VERIFICATION_METADATA = "missing_verification_metadata"
    INVALID_ANNOTATION_STATE = "invalid_annotation_state"
    INVALID_TIMESTAMP_ORDER = "invalid_timestamp_order"
    INCOMPLETE_DIMENSIONS = "incomplete_dimensions"
    MISSING_COORDINATE_FRAME = "missing_coordinate_frame"
    NONEMPTY_INTENTIONALLY_EMPTY_PAGE = "nonempty_intentionally_empty_page"
    INVALID_BOUNDING_BOX = "invalid_bounding_box"
    DUPLICATE_PAGE_NUMBER = "duplicate_page_number"
    INVALID_PAGE_NUMBERING = "invalid_page_numbering"
    UNMARKED_EMPTY_PAGE = "unmarked_empty_page"
    DUPLICATE_BLOCK_ID = "duplicate_block_id"
    INVALID_PAGE_REFERENCE = "invalid_page_reference"
    BLOCK_ON_EMPTY_PAGE = "block_on_empty_page"
    INVALID_READING_ORDER = "invalid_reading_order"
    COORDINATE_FRAME_MISMATCH = "coordinate_frame_mismatch"
    BOX_OUTSIDE_PAGE = "box_outside_page"
    DUPLICATE_DOCUMENT_ID = "duplicate_document_id"
    MANIFEST_DOCUMENT_COUNT_MISMATCH = "manifest_document_count_mismatch"
    MANIFEST_ANNOTATION_COUNTS_MISMATCH = "manifest_annotation_counts_mismatch"


_PUBLIC_FIELDS = frozenset(
    field
    for model in (schemas.GroundTruthDocument, schemas.GroundTruthManifest, schemas.GroundTruthPage,
                  schemas.GroundTruthBlock, schemas.GroundTruthBoundingBox, schemas.LanguageMetadata,
                  schemas.AnnotationMetadata, schemas.AnnotationProvenance, schemas.AnnotationStatusCounts,
                  schemas.ManifestIntegrity, schemas.GroundTruthDocumentReference)
    for field in model.model_fields
)
Index = Annotated[int, Field(strict=True, ge=0)]


class GroundTruthValidationIssue(schemas.GroundTruthModel):
    code: GroundTruthIssueCode
    location: tuple[str | Index, ...] = ()

    @field_validator("location")
    @classmethod
    def check_public_location(cls, location):
        if any(isinstance(part, str) and part not in _PUBLIC_FIELDS for part in location):
            raise ValueError("Diagnostic locations may only contain schema fields and indices.")
        return location


class GroundTruthValidationReport(schemas.GroundTruthModel):
    schema_version: Literal["1"] = "1"
    payload_kind: PayloadKind
    status: Literal["valid", "invalid"]
    issues: tuple[GroundTruthValidationIssue, ...] = ()
    training_eligible: Literal[False] = False

    @model_validator(mode="after")
    def validate_status(self):
        if (self.status == "invalid") != bool(self.issues):
            raise ValueError("Invalid reports must have issues and valid reports must have none.")
        return self


def _issue_code(error_type: str, location: tuple) -> GroundTruthIssueCode:
    code = GroundTruthIssueCode
    if error_type == "json_invalid":
        return code.INVALID_JSON
    if error_type == "missing":
        return code.MISSING_REQUIRED_METADATA
    if error_type == "extra_forbidden":
        return code.UNKNOWN_FIELD
    if location and location[-1] == "schema_version":
        return code.UNSUPPORTED_SCHEMA_VERSION
    if location and location[-1] in {"source_sha256", "reference_sha256"}:
        return code.INVALID_SHA256
    try:
        return code(error_type)
    except ValueError:
        return code.INVALID_FIELD


def validate_ground_truth(payload: object, *, kind: PayloadKind) -> GroundTruthValidationReport:
    """Validate a mapping, model, or UTF-8 JSON payload and return only safe diagnostics.

    This checks the data contract without accessing files or verifying digest contents.
    """
    if kind == "document":
        model = schemas.GroundTruthDocument
    elif kind == "manifest":
        model = schemas.GroundTruthManifest
    else:
        raise ValueError("Expected document or manifest payload kind.")
    try:
        if isinstance(payload, (str, bytes, bytearray)):
            model.model_validate_json(payload)
        else:
            model.model_validate(payload)
    except ValidationError as exc:
        issues = []
        for error in exc.errors(include_input=False, include_context=False, include_url=False):
            if error["type"] == "default_factory_not_called":
                continue  # The upstream field error already explains this.
            location = error["loc"]
            public = []
            # Drop the unknown key even if its spelling happens to match a field elsewhere.
            parts = location[:-1] if error["type"] == "extra_forbidden" else location
            for part in parts:
                if ((type(part) is int and part >= 0)
                        or (type(part) is str and part in _PUBLIC_FIELDS)):
                    public.append(part)
                else:
                    break
            issues.append(GroundTruthValidationIssue(
                code=_issue_code(error["type"], location), location=tuple(public)
            ))
        return GroundTruthValidationReport(payload_kind=kind, status="invalid", issues=issues)
    return GroundTruthValidationReport(payload_kind=kind, status="valid")
