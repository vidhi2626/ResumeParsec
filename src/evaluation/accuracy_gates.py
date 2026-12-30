"""Fail-closed comparison of a fresh evaluation with an approved frozen baseline."""

from hashlib import sha256
from decimal import Decimal
import json
from math import isfinite
from typing import Annotated, Literal

from pydantic import Field, model_validator

from src.evaluation.accuracy_report import TEXT_METRICS, digest_json
from src.evaluation.ground_truth.schemas import Digest, GroundTruthModel, OpaqueId

Axis = Literal["all", "format", "detected_format", "layout", "condition", "category", "language", "feature"]
Metric = Literal[
    "raw_cer", "raw_wer", "normalized_cer", "normalized_wer", "block_recall", "block_precision",
    "reading_order", "physical_page_recall", "empty_page_fidelity", "critical_recall", "critical_error_rate",
    "non_success_rate",
]
NonNegative = Annotated[float, Field(ge=0, allow_inf_nan=False, strict=True)]
PositiveCount = Annotated[int, Field(ge=1, strict=True)]
MAXIMIZE = {"block_recall", "block_precision", "reading_order", "physical_page_recall",
            "empty_page_fidelity", "critical_recall"}


class Threshold(GroundTruthModel):
    axis: Axis
    value: OpaqueId
    metric: Metric
    aggregation: Literal["micro", "macro"] = "micro"
    critical_category: OpaqueId | None = None
    boundary: NonNegative
    maximum_regression: NonNegative
    minimum_documents: PositiveCount
    minimum_units: PositiveCount

    @model_validator(mode="after")
    def compatible(self):
        if (self.axis == "all") != (self.value == "all"):
            raise ValueError("invalid_segment_selector")
        if self.metric not in TEXT_METRICS and self.aggregation != "micro":
            raise ValueError("unsupported_metric_aggregation")
        if self.metric.startswith("critical_") != (self.critical_category is not None):
            raise ValueError("invalid_critical_category")
        if self.metric in MAXIMIZE and (self.boundary > 1 or self.maximum_regression > 1):
            raise ValueError("invalid_rate_boundary")
        return self


class AccuracyPolicy(GroundTruthModel):
    """No shipped thresholds. The operator supplies an approved exact policy digest."""
    version: Literal["1"] = "1"
    policy_id: OpaqueId
    baseline_report_sha256: Digest
    publication_sha256: Digest
    evaluation_policy_sha256: Digest
    human_attestation_sha256: Digest
    expected_reference_count: PositiveCount
    rules: Annotated[tuple[Threshold, ...], Field(min_length=1)]

    @model_validator(mode="after")
    def unique_rules(self):
        keys = {(r.axis, r.value, r.metric, r.aggregation, r.critical_category) for r in self.rules}
        if len(keys) != len(self.rules):
            raise ValueError("duplicate_threshold")
        return self


class HumanReviewAttestation(GroundTruthModel):
    """A trusted local operator supplies an independently issued scope attestation."""
    version: Literal["1"] = "1"
    kind: Literal["genuine_human_review"]
    attestation_id: OpaqueId
    publication_sha256: Digest
    human_reviewed_documents: PositiveCount


def _groups(report):
    return {("all", "all"): report["totals"]} | {
        (item["axis"], item["value"]): item for item in report["segments"]
    }


def _measure(group, rule):
    if rule.metric in TEXT_METRICS:
        score = group["text"][rule.metric]
        return score[rule.aggregation], score["defined_rates"], score["reference_units"]
    if rule.critical_category is not None:
        critical = group["critical"].get(rule.critical_category)
        if not critical or not critical["expected"]:
            return None, 0, 0
        numerator = critical["matched"] if rule.metric == "critical_recall" else critical["missing"] + critical["extra"]
        return numerator / critical["expected"], critical["documents"], critical["expected"]
    score = group[rule.metric]
    return score["rate"], score["applicable_documents"], score["denominator"]


def _usable(report, policy):
    documents = report["documents"]
    identities = [(row["document_id"], row["source_sha256"], row["reference_sha256"]) for row in documents]
    return (report["version"]["report_version"] == "1"
            and report["evidence_kind"] == "ledger_publication"
            and report["publication_sha256"] == policy.publication_sha256
            and report["policy_sha256"] == policy.evaluation_policy_sha256
            and digest_json(report["version"]) == report["policy_sha256"]
            and report["training_eligible"] is False
            and report["outside_cohort_references"] == 0
            and report["totals"]["eligible"] == report["totals"]["scored"] == policy.expected_reference_count
            and len({row[0] for row in identities}) == len(documents) == policy.expected_reference_count
            and all(row["artifact_status"] == "verified_artifact" and row["outcome"] is not None
                    for row in documents)
            and report["runs"] and all(run["completed"] for run in report["runs"])
            and report["negative_cases"] and all(row["artifact_status"] == "verified_artifact"
                                                  for row in report["negative_cases"])
            and not report["extra_extractions"].get("unmatched_output"))


def compare_gates(current: dict, baseline_bytes: bytes | None, policy: AccuracyPolicy | None,
                  *, approved_policy_sha256: str | None = None, attestation_bytes: bytes | None = None) -> dict:
    """Return engineering evidence eligibility separately from measured gates."""
    evidence = []
    if policy is None:
        evidence.append("missing_approved_accuracy_policy")
    if not current.get("publication_sha256"):
        evidence.append("missing_verified_publication")
    if not attestation_bytes:
        evidence.append("missing_human_review_attestation")
    if not baseline_bytes:
        evidence.append("missing_pinned_baseline")
    decision = {"gate_version": "2", "status": "blocked", "engineering_evidence_issues": evidence,
                "threshold_results": [], "training_eligible": False}
    if policy is None:
        return decision
    if approved_policy_sha256 != digest_json(policy.model_dump(mode="json")):
        evidence.append("accuracy_policy_not_approved")
    if baseline_bytes and sha256(baseline_bytes).hexdigest() != policy.baseline_report_sha256:
        evidence.append("baseline_digest_mismatch")
    if attestation_bytes and sha256(attestation_bytes).hexdigest() != policy.human_attestation_sha256:
        evidence.append("attestation_digest_mismatch")
    if evidence:
        return decision
    try:
        attestation = HumanReviewAttestation.model_validate_json(attestation_bytes)
        baseline = json.loads(baseline_bytes)
        if (attestation.publication_sha256 != policy.publication_sha256
                or attestation.human_reviewed_documents != policy.expected_reference_count):
            evidence.append("attestation_scope_mismatch")
        if not _usable(current, policy) or not _usable(baseline, policy):
            evidence.append("incompatible_or_incomplete_evaluation")
        if (baseline["reference_set_sha256"] != current["reference_set_sha256"]
                or baseline["fixture_manifest_sha256"] != current["fixture_manifest_sha256"]):
            evidence.append("changed_references")
        for report in (baseline, current):
            identities = sorted((r["document_id"], r["source_sha256"], r["reference_sha256"])
                                for r in report["documents"])
            if digest_json(identities) != report["reference_set_sha256"]:
                evidence.append("invalid_reference_set_identity")
        if evidence:
            return decision
        current_groups, baseline_groups = _groups(current), _groups(baseline)
        # Require raw CER and WER coverage by the primary dimensions. A global average
        # alone cannot authorize acceptance for a poorly performing segment.
        covered = {(rule.axis, rule.value, rule.metric) for rule in policy.rules
                   if rule.aggregation == "micro"}
        required = {("all", "all", "non_success_rate")}
        for (axis, value), group in current_groups.items():
            if axis in {"all", "format", "layout", "condition", "category"}:
                for metric in ("raw_cer", "raw_wer"):
                    # An empty-only segment has no character/word denominator.
                    criterion = metric if group["text"][metric]["reference_units"] else "empty_page_fidelity"
                    required.add((axis, value, criterion))
        if required - covered:
            evidence.append("missing_segment_thresholds")
        if evidence:
            return decision
        for rule in policy.rules:
            key = (rule.axis, rule.value)
            old_group, new_group = baseline_groups.get(key), current_groups.get(key)
            if old_group is None or new_group is None:
                evidence.append("required_segment_unmeasured")
                continue
            old, old_count, old_units = _measure(old_group, rule)
            new, new_count, new_units = _measure(new_group, rule)
            if (type(old) not in (int, float) or type(new) not in (int, float)
                    or not isfinite(old) or not isfinite(new)
                    or min(old_count, new_count) < rule.minimum_documents
                    or min(old_units, new_units) < rule.minimum_units):
                evidence.append("insufficient_metric_coverage")
                continue
            # Compare the decimal representations of the serialized rates and policy
            # numbers, without a tolerance that can admit an actual regression.
            previous_value, current_value = Decimal(str(old)), Decimal(str(new))
            boundary = Decimal(str(rule.boundary))
            if rule.metric in MAXIMIZE:
                absolute_pass, regression = current_value >= boundary, previous_value - current_value
            else:
                absolute_pass, regression = current_value <= boundary, current_value - previous_value
            decision["threshold_results"].append({
                "axis": rule.axis, "value": rule.value, "metric": rule.metric, "aggregation": rule.aggregation,
                "critical_category": rule.critical_category, "baseline": old, "current": new,
                "baseline_units": old_units, "current_units": new_units,
                "baseline_documents": old_count, "current_documents": new_count,
                "boundary": rule.boundary, "maximum_regression": rule.maximum_regression,
                "threshold_pass": absolute_pass,
                "regression_pass": regression <= Decimal(str(rule.maximum_regression)),
            })
    except (KeyError, TypeError, ValueError, OverflowError, RecursionError):
        evidence.append("invalid_gate_evidence")
        return decision
    if not evidence:
        decision["status"] = ("passed" if all(r["threshold_pass"] and r["regression_pass"]
                                              for r in decision["threshold_results"]) else "failed")
    decision["engineering_evidence_issues"] = sorted(set(evidence))
    return decision
