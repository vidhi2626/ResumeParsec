"""Evaluate visible quality signals without re-extraction or text mutation."""

from collections import Counter
from hashlib import sha256
import json
from statistics import fmean, median
from time import perf_counter

from src.pipeline import ExtractionPipeline
from src.schemas.document import BoundingBox, CommonDocument, TextBlock
from src.schemas.extraction_quality import (
    CheckName, CheckResult, IssueCode, OCRConfidenceMetrics, QualityIssue, QualityMetrics,
    QualityPolicy, QualityReport, QualityStatus,
)
from src.schemas.extraction_storage import Outcome
from src.storage.extraction import StorageError

CHECKS: tuple[CheckName, ...] = (
    "artifact_integrity", "structure", "text", "pages", "geometry",
    "reading_order", "duplicates", "ocr", "diagnostics",
)
# Bound the number of comparisons per equal-text group.
DUPLICATE_WINDOW = 8


def _warn(code: IssueCode, block: TextBlock | None = None, *, page: int | None = None,
          related: TextBlock | None = None, heuristic=False, count=1) -> QualityIssue:
    return QualityIssue(
        code=code, severity="warning", kind="heuristic" if heuristic else "deterministic",
        page_number=block.page_number if block is not None else page,
        block_order=block.reading_order if block is not None else None,
        related_block_order=related.reading_order if related is not None else None,
        occurrences=count,
    )


def _error(code: IssueCode) -> QualityIssue:
    return QualityIssue(code=code, severity="error", kind="deterministic")


def _result(name: CheckName, issues: list[QualityIssue], *, applicable=True) -> CheckResult:
    if issues:
        status = "fail" if any(issue.severity == "error" for issue in issues) else "review"
    else:
        status = "pass" if applicable else "not_applicable"
    return CheckResult(check=name, status=status, issues=issues)


def _text(doc: CommonDocument, policy: QualityPolicy) -> CheckResult:
    text = doc.original_extracted_text
    issues = []
    if not any(not char.isspace() for char in text):
        issues.append(_error("no_usable_text"))
    replacements = text.count("\ufffd") if policy.check_replacement_character else 0
    allowed = set(policy.allowed_controls)
    controls = sum(code not in allowed for code in map(ord, text)
                   if code < 32 or 127 <= code <= 159)
    if replacements:
        issues.append(_warn("replacement_character", heuristic=True, count=replacements))
    if controls:
        issues.append(_warn("unexpected_control", count=controls))
    return _result("text", issues)


def _pages(doc: CommonDocument) -> CheckResult:
    issues = []
    blocks_per_page = Counter(block.page_number for block in doc.blocks if block.page_number is not None)
    previous = 0
    for page in sorted(doc.pages, key=lambda page: page.page_number):
        number = page.page_number
        if number > previous + 1:
            issues.append(_warn("missing_page_metadata", page=previous+1, count=number-previous-1))
        size = blocks_per_page[number]
        if page.extraction_status == "empty" and size:
            issues.append(_warn("empty_page_with_blocks", page=number))
        elif not size and page.char_count and page.extraction_status != "empty":
            issues.append(_warn("unrepresented_page_text", page=number))
        previous = number
    return _result("pages", issues, applicable=bool(doc.pages))


def _intersection(a: BoundingBox, b: BoundingBox) -> tuple[float, float]:
    return (max(0., min(a.x1, b.x1) - max(a.x0, b.x0)),
            max(0., min(a.y1, b.y1) - max(a.y0, b.y0)))


def _area(box: BoundingBox) -> float:
    return (box.x1-box.x0) * (box.y1-box.y0)


def _iou(a: BoundingBox, b: BoundingBox) -> float:
    width, height = _intersection(a, b)
    intersection = width * height
    union = _area(a) + _area(b) - intersection
    return intersection / union if union > 0 else 0.


def _known_frame(box: BoundingBox | None) -> bool:
    return box is not None and box.coordinate_system not in {None, "none"}


def _layout(doc: CommonDocument, policy: QualityPolicy) -> list[CheckResult]:
    pages = {page.page_number: page for page in doc.pages}
    geometry = []
    reading_order = []
    duplicates = []
    groups = {}
    frames = set()
    last_page = None
    previous = None
    comparable_order = False
    has_geometry = False
    comparable_duplicates = False
    tolerance = policy.bounds_tolerance

    for block in doc.blocks:
        number, box = block.page_number, block.bbox
        if number is not None:
            if last_page is not None:
                comparable_order = True
                if number < last_page:
                    reading_order.append(_warn("page_order_regression", block))
            last_page = number

        if box is not None:
            has_geometry = True
            if _area(box) == 0:
                geometry.append(_warn("degenerate_box", block))
            page = pages.get(number)
            if page and _known_frame(box) and page.coordinate_system not in {None, "none"}:
                if box.coordinate_system != page.coordinate_system:
                    geometry.append(_warn("coordinate_system_mismatch", block))
                elif (min(box.x0, box.y0) < -tolerance
                      or (page.width is not None and box.x1 > page.width+tolerance)
                      or (page.height is not None and box.y1 > page.height+tolerance)):
                    geometry.append(_warn("box_outside_page", block))

        if number is not None and _known_frame(box) and _area(box) > 0:
            frame = (number, box.coordinate_system)
            comparable_duplicates |= frame in frames
            frames.add(frame)
            key = (*frame, block.text)
            candidates = groups.get(key)
            if candidates is not None:
                for earlier in reversed(candidates):
                    if _iou(earlier.bbox, box) >= policy.duplicate_iou:
                        duplicates.append(_warn("overlapping_duplicate", block, related=earlier,
                                                heuristic=True))
                        break
            else:
                candidates = groups[key] = []
            candidates.append(block)
            if len(candidates) > DUPLICATE_WINDOW:
                candidates.pop(0)

            if policy.check_vertical_order and previous is not None:
                earlier = previous.bbox
                if (previous.page_number == number and _known_frame(earlier)
                        and earlier.coordinate_system == box.coordinate_system and _area(earlier) > 0):
                    horizontal, _ = _intersection(earlier, box)
                    if horizontal >= policy.same_column_overlap * min(
                        earlier.x1-earlier.x0, box.x1-box.x0
                    ):
                        bottom_left = box.coordinate_system == "pdf_points_bottom_left"
                        above = (box.y0 >= earlier.y1+tolerance if bottom_left
                                 else box.y1+tolerance <= earlier.y0)
                        if above:
                            reading_order.append(_warn("vertical_order_regression", block,
                                                       related=previous, heuristic=True))
        previous = block

    return [
        _result("geometry", geometry, applicable=has_geometry),
        _result("reading_order", reading_order, applicable=comparable_order),
        _result("duplicates", duplicates, applicable=comparable_duplicates),
    ]


def _ocr(doc: CommonDocument, policy: QualityPolicy) -> tuple[CheckResult, OCRConfidenceMetrics | None]:
    issues = []
    scores = []
    count = low = 0
    pending = set(doc.ocr_required_pages)
    pending.update(page.page_number for page in doc.pages
                   if page.ocr_required or page.extraction_status == "ocr_required" or page.ocr_status in {
                       "failed", "disabled", "low_confidence_orientation_suspect"
                   })
    for block in doc.blocks:
        if block.ocr_required:
            pending.add(block.page_number)
        if block.extraction_provenance != "ocr":
            continue
        count += 1
        if block.confidence is not None:
            scores.append(block.confidence)
            if block.confidence < policy.low_ocr_confidence:
                low += 1
                issues.append(_warn("low_ocr_confidence", block, heuristic=True))
    if pending:
        issues.extend(_warn("unresolved_ocr", page=page) for page in sorted(
            pending, key=lambda number: number or 0
        ))
    elif doc.ocr_required or doc.extraction_status in {"ocr_required", "partial_ocr_required"}:
        issues.append(_warn("unresolved_ocr"))
    confidence = OCRConfidenceMetrics(
        ocr_blocks=count, scored_blocks=len(scores), missing_scores=count-len(scores),
        low_confidence_blocks=low, minimum=min(scores) if scores else None,
        median=median(scores) if scores else None, mean=fmean(scores) if scores else None,
        maximum=max(scores) if scores else None,
    ) if count else None
    return _result("ocr", issues, applicable=bool(count) or bool(issues)), confidence


def _diagnostics(doc: CommonDocument, outcome: Outcome) -> tuple[CheckResult, int, int]:
    # Extractors can mirror page diagnostics onto the document. Count both emitted scopes.
    warnings = len(doc.warnings) + sum(len(page.warnings) for page in doc.pages)
    errors = len(doc.errors) + sum(len(page.errors) for page in doc.pages)
    issues = []
    if warnings:
        issues.append(_warn("extraction_warnings", count=warnings))
    if errors:
        issues.append(_warn("extraction_errors", count=errors))
    if outcome in {"failed", "unsupported", "skipped"}:
        issues.append(_error("blocking_extraction_outcome"))
    elif (outcome == "partial" or doc.extraction_status in {"partial", "partial_ocr_required"}
          or any(page.extraction_status in {"partial", "failed"} for page in doc.pages)):
        issues.append(_warn("partial_extraction"))
    return _result("diagnostics", issues), warnings, errors


class QualityValidator:
    """Compute a separate report from exactly one verified artifact read."""

    def __init__(self, policy: QualityPolicy | None = None):
        self._policy = QualityPolicy.model_validate(policy) if policy is not None else QualityPolicy()
        settings = self._policy.model_dump(mode="json")
        settings["allowed_controls"] = sorted(set(settings["allowed_controls"]))
        self._policy_sha256 = sha256(json.dumps(
            settings, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")).hexdigest()

    @property
    def policy(self) -> QualityPolicy:
        return self._policy

    def validate(self, pipeline: ExtractionPipeline, run_id: str, document_id: str) -> QualityReport:
        started = perf_counter()
        try:
            artifact = pipeline.load_verified_artifact(run_id, document_id)
        except (StorageError, OSError):
            retrieved = perf_counter()
            checks = [_result("artifact_integrity", [_error("artifact_unverified")])]
            checks.extend(CheckResult(check=name, status="not_run") for name in CHECKS[1:])
            return QualityReport(
                logical_document_id=document_id, run_id=run_id, policy_sha256=self._policy_sha256,
                status="fail", checks=checks, unavailable_metrics={"document": "artifact_unverified"},
                retrieval_seconds=retrieved-started, validation_seconds=perf_counter()-retrieved,
            )

        retrieved = perf_counter()
        doc = artifact.record.document
        ocr, confidence = _ocr(doc, self.policy)
        diagnostics, warnings, errors = _diagnostics(doc, artifact.outcome)
        checks = [
            _result("artifact_integrity", []), _result("structure", []),
            _text(doc, self.policy), _pages(doc), *_layout(doc, self.policy), ocr, diagnostics,
        ]
        states = {check.status for check in checks}
        status: QualityStatus = "fail" if "fail" in states else "review" if "review" in states else "pass"
        unavailable = {}
        if confidence is None:
            unavailable["ocr_confidence"] = "no_ocr_blocks"
        elif confidence.scored_blocks == 0:
            unavailable["ocr_confidence"] = "no_reported_scores"
        metrics = QualityMetrics(
            text_characters=len(doc.original_extracted_text), recorded_pages=len(doc.pages),
            text_blocks=len(doc.blocks), blocks_with_boxes=sum(block.bbox is not None for block in doc.blocks),
            warnings=warnings, errors=errors, ocr_confidence=confidence,
        )
        return QualityReport(
            logical_document_id=artifact.record.logical_document_id, run_id=artifact.record.run_id,
            source_sha256=artifact.record.source_sha256, artifact_sha256=artifact.output_sha256,
            policy_sha256=self._policy_sha256, original_outcome=artifact.outcome, status=status,
            checks=checks, metrics=metrics, unavailable_metrics=unavailable,
            retrieval_seconds=retrieved-started, validation_seconds=perf_counter()-retrieved,
        )
