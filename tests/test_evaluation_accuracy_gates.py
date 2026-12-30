from copy import deepcopy
from hashlib import sha256

import pytest
from pydantic import ValidationError

from src.evaluation.accuracy_gates import AccuracyPolicy, compare_gates
from src.evaluation.accuracy_report import canonical_json, digest_json


def _report():
    version = {"report_version": "1", "test_only": True}
    text = {metric: {"micro": 0.125, "macro": 0.125, "defined_rates": 1, "reference_units": 8}
            for metric in ("raw_cer", "raw_wer")}
    totals = {"eligible": 1, "scored": 1, "text": text,
              "non_success_rate": {"rate": 0.0, "applicable_documents": 1, "denominator": 8}}
    identity = ("ref-synthetic", "c"*64, "f"*64)
    return {
        "evidence_kind": "ledger_publication", "publication_sha256": "a"*64, "version": version,
        "policy_sha256": digest_json(version), "fixture_manifest_sha256": "b"*64,
        "reference_set_sha256": digest_json([identity]), "training_eligible": False,
        "documents": [{"artifact_status": "verified_artifact", "outcome": "successful",
                       "document_id": identity[0], "source_sha256": identity[1], "reference_sha256": identity[2]}],
        "runs": [{"completed": True}], "totals": totals, "extra_extractions": {},
        "outside_cohort_references": 0, "negative_cases": [{"artifact_status": "verified_artifact"}],
        "segments": [{"axis": axis, "value": value, **deepcopy(totals)} for axis, value in
                     (("format", "pdf"), ("layout", "columns"), ("condition", "scan"), ("category", "resume"))],
    }


def _configuration(baseline, *, min_units=5, only_all=False):
    # Test-only bytes exercise the gate contract. They are never published as review evidence.
    attestation = canonical_json({"kind": "genuine_human_review", "attestation_id": "test-only-attestation",
                                  "publication_sha256": "a"*64, "human_reviewed_documents": 1})
    raw = canonical_json(baseline)
    groups = [("all", "all")]
    if not only_all:
        groups.extend((s["axis"], s["value"]) for s in baseline["segments"])
    policy = AccuracyPolicy(
        policy_id="test-only-policy", baseline_report_sha256=sha256(raw).hexdigest(),
        publication_sha256="a"*64, human_attestation_sha256=sha256(attestation).hexdigest(),
        evaluation_policy_sha256=baseline["policy_sha256"], expected_reference_count=1,
        rules=tuple({"axis": axis, "value": value, "metric": metric, "boundary": 0.25,
                     "maximum_regression": 0.0625, "minimum_documents": 1, "minimum_units": min_units}
                    for axis, value in groups
                    for metric in (("raw_cer", "raw_wer", "non_success_rate") if axis == "all" else ("raw_cer", "raw_wer"))),
    )
    return raw, policy, digest_json(policy.model_dump(mode="json")), attestation


def _run(current, baseline, **options):
    raw, policy, approval, attestation = _configuration(baseline, **options)
    return compare_gates(current, raw, policy, approved_policy_sha256=approval, attestation_bytes=attestation)


def test_regression_separates_boundary_pass_from_baseline_failure():
    baseline = _report()
    assert _run(deepcopy(baseline), baseline)["status"] == "passed"
    drift = deepcopy(baseline)
    drift["segments"][1]["text"]["raw_wer"]["micro"] = 0.21875
    verdict = _run(drift, baseline)
    assert verdict["status"] == "failed"
    weak = next(rule for rule in verdict["threshold_results"] if rule["axis"] == "layout" and rule["metric"] == "raw_wer")
    assert weak["threshold_pass"] is True and weak["regression_pass"] is False
    drift["segments"][1]["text"]["raw_wer"]["micro"] = 0.375
    weak = next(rule for rule in _run(drift, baseline)["threshold_results"]
                if rule["axis"] == "layout" and rule["metric"] == "raw_wer")
    assert weak["threshold_pass"] is False


@pytest.mark.parametrize(("change", "code"), [
    ({"reference_set_sha256": "d"*64}, "changed_references"),
    ({"publication_sha256": "d"*64}, "incompatible_or_incomplete_evaluation"),
    ({"policy_sha256": "d"*64}, "incompatible_or_incomplete_evaluation"),
    ({"evidence_kind": "provisional_authored_drafts"}, "incompatible_or_incomplete_evaluation"),
    ({"runs": [{"completed": False}]}, "incompatible_or_incomplete_evaluation"),
    ({"extra_extractions": {"unmatched_output": 1}}, "incompatible_or_incomplete_evaluation"),
])
def test_gate_blocks_incomparable_evidence(change, code):
    baseline = _report()
    verdict = _run(deepcopy(baseline) | change, baseline)
    assert verdict["status"] == "blocked" and code in verdict["engineering_evidence_issues"]


def test_gate_blocks_insufficient_coverage_and_aggregate_only_rules():
    baseline = _report()
    assert _run(deepcopy(baseline), baseline, min_units=9)["engineering_evidence_issues"] == [
        "insufficient_metric_coverage"]
    assert _run(deepcopy(baseline), baseline, only_all=True)["engineering_evidence_issues"] == [
        "missing_segment_thresholds"]


def test_gate_requires_pinned_baseline_and_separate_attestation_and_policy():
    current = _report()
    raw, policy, approval, attestation = _configuration(current)
    assert compare_gates(current, None, None)["status"] == "blocked"
    decision = compare_gates(current, raw + b" ", policy, approved_policy_sha256=approval,
                             attestation_bytes=attestation + b" ")
    assert set(decision["engineering_evidence_issues"]) == {"baseline_digest_mismatch", "attestation_digest_mismatch"}
    assert compare_gates(current, raw, policy, attestation_bytes=attestation)["engineering_evidence_issues"] == [
        "accuracy_policy_not_approved"]
    with pytest.raises(ValidationError):
        AccuracyPolicy.model_validate(policy.model_dump() | {"version": "2"})
