"""Versioned quality observations without raw resume content."""

from typing import Annotated, Literal

from pydantic import Field, model_validator

from src.schemas.extraction_storage import Digest, DocumentId, Duration, Outcome, RunId, StorageModel

QualityStatus = Literal["pass", "review", "fail"]
CheckName = Literal["artifact_integrity", "structure", "text", "pages", "geometry",
                    "reading_order", "duplicates", "ocr", "diagnostics"]
IssueCode = Literal[
    "artifact_unverified", "no_usable_text", "replacement_character", "unexpected_control",
    "missing_page_metadata", "unrepresented_page_text", "empty_page_with_blocks", "page_order_regression",
    "coordinate_system_mismatch", "degenerate_box", "box_outside_page", "vertical_order_regression",
    "overlapping_duplicate", "low_ocr_confidence", "unresolved_ocr", "partial_extraction",
    "extraction_warnings", "extraction_errors", "blocking_extraction_outcome",
]
Count = Annotated[int, Field(ge=0)]
Score = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]


class QualityPolicy(StorageModel, frozen=True):
    low_ocr_confidence: Score = .80
    duplicate_iou: Annotated[float, Field(gt=0, le=1)] = .70
    same_column_overlap: Annotated[float, Field(gt=0, le=1)] = .80
    bounds_tolerance: Annotated[float, Field(ge=0, allow_inf_nan=False)] = 1.0
    allowed_controls: tuple[Annotated[int, Field(ge=0, le=159)], ...] = (9, 10, 12, 13)
    check_vertical_order: bool = True
    check_replacement_character: bool = True


class QualityIssue(StorageModel):
    code: IssueCode
    severity: Literal["warning", "error"]
    kind: Literal["deterministic", "heuristic"]
    page_number: Annotated[int, Field(ge=1)] | None = None
    block_order: Count | None = None
    related_block_order: Count | None = None
    occurrences: Annotated[int, Field(ge=1)] = 1


class CheckResult(StorageModel):
    check: CheckName
    status: Literal["pass", "review", "fail", "not_applicable", "not_run"]
    issues: list[QualityIssue] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_issues(self):
        expected = "fail" if any(issue.severity == "error" for issue in self.issues) else "review"
        if self.issues and self.status != expected:
            raise ValueError("Check status must follow issue severity.")
        if not self.issues and self.status in {"fail", "review"}:
            raise ValueError("An actionable check requires a categorical issue.")
        return self


class OCRConfidenceMetrics(StorageModel):
    ocr_blocks: Count
    scored_blocks: Count
    missing_scores: Count
    low_confidence_blocks: Count
    minimum: Score | None
    median: Score | None
    mean: Score | None
    maximum: Score | None


class QualityMetrics(StorageModel):
    text_characters: Count
    recorded_pages: Count
    text_blocks: Count
    blocks_with_boxes: Count
    warnings: Count
    errors: Count
    ocr_confidence: OCRConfidenceMetrics | None


class QualityReport(StorageModel):
    report_schema_version: Literal["1"] = "1"
    validator_version: Literal["3D.4"] = "3D.4"
    logical_document_id: DocumentId
    run_id: RunId
    source_sha256: Digest | None = None
    artifact_sha256: Digest | None = None
    policy_sha256: Digest
    original_outcome: Outcome | None = None
    status: QualityStatus
    checks: list[CheckResult]
    metrics: QualityMetrics | None = None
    unavailable_metrics: dict[Literal["document", "ocr_confidence"], Literal[
        "artifact_unverified", "no_ocr_blocks", "no_reported_scores"
    ]] = Field(default_factory=dict)
    retrieval_seconds: Duration
    validation_seconds: Duration
    training_eligible: Literal[False] = False

    @model_validator(mode="after")
    def check_summary(self):
        names = {result.check for result in self.checks}
        if len(names) != 9 or len(self.checks) != len(names):
            raise ValueError("Report must contain one result for each check.")
        states = {result.status for result in self.checks}
        expected = "fail" if "fail" in states else "review" if "review" in states else "pass"
        if self.status != expected:
            raise ValueError("Report status must follow the check results.")
        if self.artifact_sha256 is None:
            if self.status != "fail" or any(
                value is not None for value in (self.source_sha256, self.original_outcome, self.metrics)
            ):
                raise ValueError("An unverified artifact cannot supply trusted observations.")
        elif any(value is None for value in (self.source_sha256, self.original_outcome, self.metrics)):
            raise ValueError("A verified artifact requires complete identity and metrics.")
        return self
