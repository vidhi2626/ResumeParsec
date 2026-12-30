"""Evaluate persisted synthetic artifacts and optionally run accuracy regression gates."""

import argparse
from contextlib import redirect_stderr, redirect_stdout
import json
import os
from pathlib import Path
import sys
from tempfile import gettempdir

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pydantic import ValidationError

from src.evaluation.accuracy_gates import AccuracyPolicy, compare_gates
from src.evaluation.accuracy_report import EvaluationError, canonical_json, evaluate_corpus, markdown_report
from src.evaluation.fixtures.corpus import PROJECT_ROOT, GenerationError, _no_links
from src.evaluation.ground_truth.review import ReviewError
from src.evaluation.text_accuracy import TextPolicy
from src.storage.extraction import StorageError


class SafeParser(argparse.ArgumentParser):
    def error(self, _message):
        self.exit(2, '{"error":"invalid_arguments"}\n')


def _output_root(path):
    if "\x00" in os.fspath(path):
        raise EvaluationError("unsafe_report_output")
    path = path.absolute()
    roots = (PROJECT_ROOT / "reports" / "verification", Path(gettempdir()).resolve())
    if (not any(path != root and path.is_relative_to(root) for root in roots)
            or not _no_links(path) or path.resolve() != path):
        raise EvaluationError("unsafe_report_output")
    return path


def main(argv=None):
    parser = SafeParser(description=__doc__)
    parser.add_argument("--fixtures", type=Path, required=True)
    parser.add_argument("--extraction", type=Path, required=True)
    parser.add_argument("--run-id", action="append", required=True)
    parser.add_argument("--output", type=Path, required=True, help="New directory for evaluation output")
    parser.add_argument("--text-policy", type=Path)
    parser.add_argument("--review-workspace", type=Path)
    parser.add_argument("--publication-id")
    parser.add_argument("--gate", action="store_true")
    parser.add_argument("--accuracy-policy", type=Path)
    parser.add_argument("--approved-policy-sha256")
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--human-attestation", type=Path)
    args = parser.parse_args(argv)
    try:
        output = _output_root(args.output)
        if output.exists():
            raise EvaluationError("report_output_exists")
        policy = TextPolicy.model_validate_json(args.text_policy.read_bytes()) if args.text_policy else TextPolicy(version="2")
        with open(os.devnull, "w", encoding="utf-8") as sink, redirect_stdout(sink), redirect_stderr(sink):
            report = evaluate_corpus(args.fixtures, args.extraction, args.run_id, policy,
                                     review_workspace=args.review_workspace, publication_id=args.publication_id)
        decision = None
        if args.gate:
            acceptance = AccuracyPolicy.model_validate_json(args.accuracy_policy.read_bytes()) if args.accuracy_policy else None
            decision = compare_gates(
                report, args.baseline.read_bytes() if args.baseline else None, acceptance,
                approved_policy_sha256=args.approved_policy_sha256,
                attestation_bytes=args.human_attestation.read_bytes() if args.human_attestation else None,
            )
        output.mkdir(parents=True, exist_ok=False)
        (output / "report.json").write_bytes(canonical_json(report))
        (output / "report.md").write_text(markdown_report(report), encoding="utf-8")
        if decision is not None:
            (output / "gates.json").write_bytes(canonical_json(decision))
    except (EvaluationError, ReviewError, GenerationError, StorageError, ValidationError, OSError, RecursionError):
        print('{"error":"evaluation_input_or_output_rejected"}', file=sys.stderr)
        return 2
    print(json.dumps({"evidence_kind": report["evidence_kind"], "scored": report["totals"]["scored"],
                      "gate_status": decision["status"] if decision is not None else "not_requested"}))
    return 0 if decision is None or decision["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
