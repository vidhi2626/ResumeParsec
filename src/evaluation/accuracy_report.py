"""Evaluate persisted extraction against a bound synthetic reference cohort."""

from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
import unicodedata

from pydantic import TypeAdapter

from src.evaluation.fixtures.corpus import FixtureInventory, _approved_root, _member, _no_links, verify_corpus
from src.evaluation.ground_truth.review import ReviewStore
from src.evaluation.ground_truth.review_models import review_bytes
from src.evaluation.ground_truth.schemas import GroundTruthDocument
from src.evaluation.structure_accuracy import compare_structure
from src.evaluation.text_accuracy import TextPolicy, compare_text, critical_token_counts, normalize, tokenize
from src.pipeline import ExtractionPipeline
from src.schemas.extraction_storage import RunId
from src.storage.extraction import StorageError, _read_manifest

_RUN_ID = TypeAdapter(RunId)
TEXT_METRICS = ("raw_cer", "raw_wer", "normalized_cer", "normalized_wer")
_KNOWN_FORMATS = {"pdf", "docx", "doc", "rtf", "txt", "png", "jpg", "jpeg"}
_STANDARD_BLOCKS = {"heading", "paragraph", "header", "footer", "table_cell", "hyperlink", "text_box"}


class EvaluationError(ValueError):
    """Categorical evaluation failure without document text, paths or reviewer IDs."""


def canonical_json(value: object) -> bytes:
    return (json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False,
                       indent=2) + "\n").encode("utf-8")


def digest_json(value: object) -> str:
    return sha256(canonical_json(value)).hexdigest()


def _ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def _artifact(pipeline, run_id, version, entry):
    if entry.output_path is None:
        return None, "no_persisted_artifact"
    try:
        verified = pipeline.load_verified_artifact(run_id, entry.document_id)
    except StorageError:
        return None, "artifact_integrity_failure"
    record = verified.record
    if (record.logical_document_id != entry.document_id or record.source_sha256 != entry.source_sha256
            or verified.output_sha256 != entry.output_sha256 or record.version != version
            or verified.outcome != entry.outcome):
        return None, "artifact_identity_mismatch"
    return verified, None


def _load_runs(root, run_ids):
    if not run_ids or len(set(run_ids)) != len(run_ids):
        raise EvaluationError("invalid_run_selection")
    entries, versions, runs = {}, {}, []
    for run_id in sorted(run_ids):
        run_id = _RUN_ID.validate_python(run_id)
        path = root / "manifests" / f"{run_id}.json"
        if not _no_links(path):
            raise EvaluationError("unsafe_manifest_path")
        data = path.read_bytes()
        manifest = _read_manifest(path)
        if data != path.read_bytes() or manifest.run_id != run_id:
            raise EvaluationError("inconsistent_run_manifest")
        runs.append({"run_id": run_id, "manifest_sha256": sha256(data).hexdigest(),
                     "completed": manifest.completed_at is not None})
        versions[run_id] = manifest.version
        for entry in manifest.entries:
            if entry.document_id in entries:
                raise EvaluationError("duplicate_extraction_identity")
            entries[entry.document_id] = (run_id, entry)
    return entries, versions, runs


def _references(root, manifest_hash, inventory, review_workspace, publication_id):
    fixtures = {entry.fixture_id: entry for entry in inventory.fixtures}
    if (review_workspace is None) != (publication_id is None):
        raise EvaluationError("invalid_publication_selection")
    if review_workspace is None:
        records = []
        for item in fixtures.values():
            raw = _member(root, item.reference_path).read_bytes()
            ref = GroundTruthDocument.model_validate_json(raw)
            if sha256(raw).hexdigest() != item.reference_sha256 or ref.annotation_status != "draft":
                raise EvaluationError("draft_reference_mismatch")
            records.append((item, ref, item.reference_sha256))
        return records, None

    store = ReviewStore(review_workspace, root)
    publication = store.read_publication(publication_id)
    records = []
    for link, item in zip(publication.manifest.documents, publication.references, strict=True):
        binding = item.source_binding
        fixture = fixtures.get(binding.fixture_id)
        raw = item.reference_json.encode("utf-8")
        ref = GroundTruthDocument.model_validate_json(raw)
        if (fixture is None or binding.manifest_sha256 != manifest_hash
                or binding.draft_sha256 != fixture.reference_sha256
                or binding.source_path != fixture.source_path or binding.draft_path != fixture.reference_path
                or binding.page_count != fixture.page_count or len(ref.pages) != fixture.page_count
                or binding.page_convention != fixture.page_convention or ref.annotation_status != "verified"
                or link.annotation_status != "verified" or ref.source_id != link.source_id
                or ref.source_sha256 != link.source_sha256 or ref.evaluation_document_id != link.evaluation_document_id
                or sha256(raw).hexdigest() != link.reference_sha256):
            raise EvaluationError("publication_reference_mismatch")
        records.append((fixture, ref, link.reference_sha256))
    return records, sha256(review_bytes(publication)).hexdigest()


def _score_row(fixture, reference, reference_hash, pipeline, versions, entry_pair, policy):
    if (reference.evaluation_document_id != f"ref-{fixture.fixture_id}"
            or reference.source_id != fixture.fixture_id or reference.source_format != fixture.source_format
            or reference.source_sha256 != fixture.source_sha256):
        raise EvaluationError("reference_fixture_mismatch")
    expected = policy.page_separator.join(page.reference_text for page in reference.pages)
    normalized = normalize(expected, policy)
    row = {
        "document_id": reference.evaluation_document_id, "source_sha256": reference.source_sha256,
        "reference_sha256": reference_hash, "format": fixture.source_format, "layout": fixture.layout,
        "condition": fixture.difficulty, "category": fixture.category, "features": sorted(fixture.features),
        "language": fixture.language_tag, "detected_format": "unavailable", "artifact_sha256": None,
        "artifact_status": "unmatched_reference", "outcome": None, "extraction_status": None,
        "persistence_status": None, "run_id": None, "text": None, "structure": None, "critical": {},
        "block_categories": {}, "reference_pages": len(reference.pages), "reference_blocks": len(reference.blocks),
        "reference_units": {"raw_cer": len(expected), "raw_wer": len(tokenize(expected, policy)),
                            "normalized_cer": len(normalized), "normalized_wer": len(tokenize(normalized, policy))},
    }
    if entry_pair is None:
        return row
    run_id, entry = entry_pair
    row.update(run_id=run_id, outcome=entry.outcome, extraction_status=entry.extraction_status,
               persistence_status=entry.persistence_status)
    if entry.source_sha256 != reference.source_sha256:
        row["artifact_status"] = "source_digest_mismatch"
        return row
    artifact, issue = _artifact(pipeline, run_id, versions[run_id], entry)
    row["artifact_status"] = issue or "verified_artifact"
    if artifact is None:
        return row
    document = artifact.record.document
    row["artifact_sha256"] = artifact.output_sha256
    row["detected_format"] = document.detected_format if document.detected_format in _KNOWN_FORMATS else "unknown"
    actual = document.original_extracted_text
    row["text"] = {key: score.model_dump() | {"errors": score.errors, "rate": score.rate}
                   for key, score in compare_text(expected, actual, policy).items()}
    row["structure"] = compare_structure(reference, document, fixture.page_convention)
    missing = set(row["structure"]["missing_blocks"])
    for index, block in enumerate(reference.blocks):
        label = block.block_type if block.block_type in _STANDARD_BLOCKS else "other"
        category = row["block_categories"].setdefault(label, {"expected": 0, "matched": 0})
        category["expected"] += 1
        category["matched"] += index not in missing
    row["critical"] = critical_token_counts(reference, actual, policy)
    return row


def _totals(rows):
    outcomes = Counter(row["outcome"] or "unavailable" for row in rows)
    availability = Counter(row["artifact_status"] for row in rows)
    scored = [row for row in rows if row["text"] is not None]
    result = {"eligible": len(rows), "scored": len(scored), "unmeasured": len(rows)-len(scored),
              "outcomes": dict(outcomes), "artifact_status": dict(availability), "text": {},
              "non_success_rate": {"rate": _ratio(len(rows)-outcomes["successful"], len(rows)),
                                   "applicable_documents": len(rows), "denominator": len(rows)},
              "unscored_reference_pages": sum(row["reference_pages"] for row in rows if row["text"] is None),
              "unscored_reference_blocks": sum(row["reference_blocks"] for row in rows if row["text"] is None)}
    for key in TEXT_METRICS:
        metrics = [row["text"][key] for row in scored]
        sums = {name: sum(metric[name] for metric in metrics) for name in
                ("reference_units", "hypothesis_units", "insertions", "deletions", "substitutions", "errors")}
        defined = [metric["rate"] for metric in metrics if metric["rate"] is not None]
        empty = [metric for metric in metrics if metric["reference_units"] == 0]
        result["text"][key] = sums | {
            "micro": _ratio(sums["errors"], sums["reference_units"]),
            "macro": _ratio(sum(defined), len(defined)), "defined_rates": len(defined),
            "empty_references": len(empty), "empty_reference_insertions": sum(metric["insertions"] for metric in empty),
            "unscored_reference_units": sum(row["reference_units"][key] for row in rows if row["text"] is None),
        }
    structures = [row["structure"] for row in scored]
    for name, values in (
        ("block_recall", [(s["matched_reference_blocks"], s["reference_blocks"]) for s in structures]),
        ("block_precision", [(s["matched_output_blocks"], s["output_blocks"]) for s in structures]),
        ("reading_order", [(s["concordant_pairs"], s["reference_pairs"]) for s in structures]),
        ("physical_page_recall", [(len(s["paired_pages"]), len(s["paired_pages"])+len(s["missing_pages"]))
                                  for s in structures if s["page_applicability"] == "physical"]),
        ("empty_page_fidelity", [(len(s["confirmed_empty_pages"]), len(s["empty_reference_pages"]))
                                 for s in structures if s["page_applicability"] != "logical_multi_page_unmeasured"]),
    ):
        numerator, denominator = sum(v[0] for v in values), sum(v[1] for v in values)
        result[name] = {"numerator": numerator, "denominator": denominator, "rate": _ratio(numerator, denominator),
                        "applicable_documents": sum(v[1] > 0 for v in values)}
    for name in ("critical", "block_categories"):
        grouped = defaultdict(Counter)
        for row in rows:
            for label, counts in row[name].items():
                grouped[label].update(counts)
                grouped[label]["documents"] += 1
        result[name] = {key: dict(values) for key, values in sorted(grouped.items())}
    result["structure_counts"] = {name: sum(len(s[name]) for s in structures) for name in (
        "missing_pages", "extra_pages", "missing_blocks", "extra_blocks", "duplicate_candidates",
        "text_on_empty_pages", "uncertain_empty_pages", "unplaced_blocks",
    )}
    result["structure_counts"].update(
        split=sum(m["kind"] == "split" for s in structures for m in s["matches"]),
        merged=sum(m["kind"] == "merged" for s in structures for m in s["matches"]),
        unspanned_non_whitespace_chars=sum(s["unspanned_non_whitespace_chars"] for s in structures),
        comparable_pairs=sum(s["comparable_pairs"] for s in structures),
    )
    return result


def _segments(rows):
    groups = defaultdict(list)
    for row in rows:
        for axis in ("format", "detected_format", "layout", "condition", "category", "language"):
            groups[axis, row[axis]].append(row)
        for feature in set(row["features"]):
            groups["feature", feature].append(row)
    segments = [{"axis": axis, "value": value, **_totals(members)}
                for (axis, value), members in sorted(groups.items())]
    worst = {}
    for axis in ("format", "layout", "condition", "category"):
        candidates = [s for s in segments if s["axis"] == axis and s["text"]["raw_cer"]["micro"] is not None]
        worst[axis] = [
            {"value": segment["value"], "raw_cer_micro": segment["text"]["raw_cer"]["micro"],
             "scored": segment["scored"], "eligible": segment["eligible"]}
            for segment in sorted(candidates, key=lambda s: (-s["text"]["raw_cer"]["micro"], s["value"]))[:3]
        ]
    return segments, worst


def evaluate_corpus(fixture_root: Path, extraction_root: Path, run_ids, policy: TextPolicy,
                    *, review_workspace: Path | None = None, publication_id: str | None = None) -> dict:
    root = _approved_root(fixture_root)
    manifest_path = root / "manifest.json"
    if not _no_links(manifest_path):
        raise EvaluationError("unsafe_fixture_manifest")
    raw = manifest_path.read_bytes()
    if not verify_corpus(root).ok or raw != manifest_path.read_bytes():
        raise EvaluationError("fixture_corpus_integrity_failure")
    manifest_hash = sha256(raw).hexdigest()
    inventory = FixtureInventory.model_validate_json(raw)
    references, publication_hash = _references(root, manifest_hash, inventory, review_workspace, publication_id)
    entries, versions, runs = _load_runs(extraction_root.absolute(), run_ids)
    rows, negatives = [], []
    with ExtractionPipeline(extraction_root) as pipeline:
        for fixture, reference, reference_hash in sorted(references, key=lambda item: item[1].evaluation_document_id):
            pair = entries.pop(reference.evaluation_document_id, None)
            rows.append(_score_row(fixture, reference, reference_hash, pipeline, versions, pair, policy))
        for index, negative in enumerate(inventory.negative):
            pair = entries.pop(f"negative-{index}", None)
            status, outcome, extraction_status = "unmatched_negative", None, None
            if pair:
                run_id, entry = pair
                outcome, extraction_status = entry.outcome, entry.extraction_status
                if entry.source_sha256 != negative.sha256:
                    status = "source_digest_mismatch"
                else:
                    _, issue = _artifact(pipeline, run_id, versions[run_id], entry)
                    status = issue or "verified_artifact"
            negatives.append({"category": negative.category, "outcome": outcome,
                              "artifact_status": status, "extraction_status": extraction_status,
                              "accuracy_applicability": "no_reference"})
    all_fixture_ids = {f"ref-{item.fixture_id}" for item in inventory.fixtures}
    extras = Counter("outside_publication" if identity in all_fixture_ids else "unmatched_output"
                     for identity in entries)
    extra_outcomes = Counter(entry.outcome or "unavailable" for _, entry in entries.values())
    segments, worst = _segments(rows)
    version = {"report_version": "1", "structure_version": "1", "unicode_version": unicodedata.unidata_version,
               "text_policy": policy.model_dump()}
    totals = _totals(rows)
    return {
        "version": version, "policy_sha256": digest_json(version), "training_eligible": False,
        "evidence_kind": "ledger_publication" if publication_hash else "provisional_authored_drafts",
        "fixture_manifest_sha256": manifest_hash, "publication_sha256": publication_hash,
        "reference_set_sha256": digest_json([(r["document_id"], r["source_sha256"], r["reference_sha256"]) for r in rows]),
        "outside_cohort_references": len(inventory.fixtures)-len(rows),
        "runs": runs, "pipeline_versions": [v for _, v in sorted({
            digest_json(v.model_dump()): v.model_dump() for v in versions.values()}.items())],
        "documents": rows, "totals": totals, "segments": segments, "worst_raw_cer_groups": worst,
        "negative_cases": negatives, "extra_extractions": dict(extras), "extra_outcomes": dict(extra_outcomes),
        "unmeasured_categories": (["critical_token_fidelity"] if not totals["critical"] else []) +
        ["semantic_entity_accuracy", "human_review_provenance"],
    }


def markdown_report(report: dict) -> str:
    def row(label, counts):
        scores = [counts["text"][name][agg] for name in TEXT_METRICS for agg in ("micro", "macro")]
        values = " | ".join("unmeasured" if value is None else f"{value:.4f}" for value in scores)
        return f"| {label} | {counts['scored']}/{counts['eligible']} | {values} |"

    lines = ["# Synthetic extraction evaluation", "", f"Evidence mode **{report['evidence_kind']}**.",
             "Human review requires independent attestation for the exact publication.", "",
             "| Segment | Scored/eligible | Raw CER micro | Raw CER macro | Raw WER micro | Raw WER macro | Normalized CER micro | Normalized CER macro | Normalized WER micro | Normalized WER macro |",
             "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
             row("All", report["totals"])]
    lines.extend(row(f"{group['axis']} / {group['value']}", group) for group in report["segments"])
    lines.extend(["", "## Reference units and edit operations", "",
                  "| Metric | Reference units scored | Reference units unscored | Insertions | Deletions | Substitutions | Empty references |",
                  "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"])
    for name in TEXT_METRICS:
        counts = report["totals"]["text"][name]
        values = (counts[key] for key in ("reference_units", "unscored_reference_units", "insertions",
                                         "deletions", "substitutions", "empty_references"))
        lines.append(f"| {name} | " + " | ".join(map(str, values)) + " |")
    if report["totals"]["critical"]:
        lines.extend(["", "## Critical token counts", "",
                      "| Category | Documents | Expected | Matched | Missing | Extra |",
                      "| --- | ---: | ---: | ---: | ---: | ---: |"])
        for key, counts in report["totals"]["critical"].items():
            values = (counts[field] for field in ("documents", "expected", "matched", "missing", "extra"))
            lines.append(f"| {key} | " + " | ".join(map(str, values)) + " |")
    lines.extend(["", "## Coverage", "",
                  f"- Outcomes {report['totals']['outcomes']}",
                  f"- Unscored eligible documents {report['totals']['unmeasured']}",
                  f"- References outside the cohort {report['outside_cohort_references']}",
                  f"- Extra extraction entries {report['extra_extractions']}",
                  f"- Negative cases with no text reference {len(report['negative_cases'])}",
                  f"- Unmeasured categories {', '.join(report['unmeasured_categories']) or 'none'}",
                  "", "The JSON report records per-document counts, every denominator and artifact status.", ""])
    return "\n".join(lines)
