import pytest

from src.evaluation.accuracy_report import EvaluationError, canonical_json, evaluate_corpus, markdown_report
from src.evaluation.text_accuracy import TextPolicy
from src.evaluation.text_accuracy import critical_token_counts
from src.pipeline import ExtractionPipeline, Source
from test_ground_truth_review import ARCHIVE, EDITOR, VERIFIER, act, select, store


def _extract(root, *, doc_id="ref-spaces-lf", fixture="spaces-lf.txt", extra=False):
    sources = [Source(ARCHIVE / "sources" / fixture, doc_id)]
    if extra:
        sources.append(Source(ARCHIVE / "sources" / fixture, "synthetic-private-identifier"))
    with ExtractionPipeline(root) as pipeline:
        return pipeline.extract_batch(sources)


def test_report_denominators_and_privacy_over_missing_and_unmatched_artifacts(tmp_path):
    root = tmp_path / "extract"
    manifest = _extract(root, extra=True)
    report = evaluate_corpus(ARCHIVE, root, [manifest.run_id], TextPolicy())
    assert report["evidence_kind"] == "provisional_authored_drafts"
    assert report["totals"]["eligible"] == 61 and report["totals"]["scored"] == 1
    assert report["totals"]["artifact_status"]["unmatched_reference"] == 60
    assert len(report["negative_cases"]) == 5 and report["extra_extractions"] == {"unmatched_output": 1}
    assert sum(group["eligible"] for group in report["segments"] if group["axis"] == "format") == 61
    assert report["totals"]["text"]["raw_wer"]["reference_units"] > 0
    assert report["totals"]["text"]["raw_wer"]["unscored_reference_units"] > 0
    assert report["totals"]["text"]["raw_wer"]["micro"] is not None
    assert "synthetic-private-identifier" not in canonical_json(report).decode()
    assert str(root) not in markdown_report(report)
    assert report == evaluate_corpus(ARCHIVE, root, [manifest.run_id], TextPolicy())


def test_report_rejects_digest_mismatch_and_tampered_checkpoint(tmp_path):
    root = tmp_path / "extract"
    wrong = _extract(root, fixture="spaces-crlf.txt")
    report = evaluate_corpus(ARCHIVE, root, [wrong.run_id], TextPolicy())
    assert report["totals"]["artifact_status"]["source_digest_mismatch"] == 1
    assert report["totals"]["scored"] == 0
    good = _extract(root)
    artifact = root / good.entries[0].output_path
    artifact.write_bytes(artifact.read_bytes() + b" ")
    report = evaluate_corpus(ARCHIVE, root, [good.run_id], TextPolicy())
    assert report["totals"]["artifact_status"]["artifact_integrity_failure"] == 1
    with pytest.raises(EvaluationError, match="^duplicate_extraction_identity$"):
        evaluate_corpus(ARCHIVE, root, [good.run_id, wrong.run_id], TextPolicy())


def test_report_uses_actual_workflow_publication_and_explicit_critical_evidence(store, tmp_path):
    draft = store.intake("spaces-lf")
    root = tmp_path / "extract"
    result = _extract(root)
    proposal = draft.reference.model_dump()
    phrase = proposal["blocks"][0]["reference_text"]
    proposal["blocks"][0]["block_type"] = "critical-skill"
    annotated = act(store, "annotate", draft, EDITOR, proposal=proposal)
    verified = act(store, "verify", annotated, VERIFIER)
    store.publish("test-set", select(verified))
    report = evaluate_corpus(ARCHIVE, root, [result.run_id], TextPolicy(),
                             review_workspace=store.workspace, publication_id="test-set")
    assert report["evidence_kind"] == "ledger_publication" and report["publication_sha256"]
    assert report["totals"]["eligible"] == report["totals"]["scored"] == 1
    assert report["outside_cohort_references"] == 60
    critical = report["totals"]["critical"]["skill"]
    assert critical["expected"] == 1 and critical["matched"] + critical["missing"] == 1
    assert phrase not in canonical_json(report).decode()
    assert "human_review_provenance" in report["unmeasured_categories"]


def test_critical_counts_keep_case_boundaries_and_multiplicity(store):
    draft = store.intake("spaces-lf")
    proposal = draft.reference.model_dump()
    proposal["pages"][0]["reference_text"] = "ABC-42\nABC-42"
    proposal["blocks"] = [
        {"page_number": 1, "reading_order": i, "block_id": f"test-{i}",
         "reference_text": "ABC-42", "block_type": "critical-identifier"}
        for i in range(2)
    ]
    annotated = act(store, "annotate", draft, EDITOR, proposal=proposal)
    verified = act(store, "verify", annotated, VERIFIER)
    assert critical_token_counts(draft.reference, "ABC-42", TextPolicy()) == {}
    assert critical_token_counts(verified.reference, "ABC-42 abc-42 XABC-42", TextPolicy()) == {
        "identifier": {"expected": 2, "matched": 1, "missing": 1, "extra": 0},
    }
    assert critical_token_counts(verified.reference, "ABC-42 ABC-42 ABC-42", TextPolicy())["identifier"]["extra"] == 1
