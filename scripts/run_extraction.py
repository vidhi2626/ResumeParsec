"""Run persisted extraction for explicitly named documents."""

import argparse
import json
import os
import sys
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import asdict
from pathlib import Path
from uuid import uuid4

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pydantic import ValidationError

from src.pipeline import ExtractionPipeline, Source
from src.resource_policy import ResourceLimitError
from src.storage.extraction import StorageError


class SafeParser(argparse.ArgumentParser):
    def error(self, message: str) -> None:
        # argparse errors can echo caller-provided paths, IDs or filenames.
        self.exit(2, '{"error":"invalid_arguments"}\n')


def main(argv: list[str] | None = None) -> int:
    parser = SafeParser(description="Persist extraction from explicit files and print aggregate counts.")
    parser.add_argument("inputs", nargs="+", type=Path, help="Ordered input file paths")
    parser.add_argument("--output-dir", required=True, type=Path, help="Extraction store directory")
    parser.add_argument("--run-id", help="Existing run ID to resume")
    parser.add_argument("--doc-id", action="append", help="Repeat once per input in the same order")
    parser.add_argument("--report-resources", action="store_true", help="Include content-free process-tree metrics")
    args = parser.parse_args(argv)
    if args.doc_id is not None and len(args.doc_id) != len(args.inputs):
        parser.error("Supply one ID per input.")

    ids = args.doc_id if args.doc_id is not None else [None] * len(args.inputs)
    sources = [Source(path, doc_id) for path, doc_id in zip(args.inputs, ids, strict=True)]
    run_id = uuid4().hex if args.run_id is None else args.run_id
    pipeline = None
    try:
        # Operational output belongs to this CLI. Extractor diagnostics stay in artifacts.
        with open(os.devnull, "w", encoding="utf-8") as sink:
            with redirect_stdout(sink), redirect_stderr(sink):
                with ExtractionPipeline(args.output_dir) as pipeline:
                    result = pipeline.extract_batch(sources, run_id=run_id)
    except ValidationError:
        print('{"error":"invalid_identity_or_configuration"}', file=sys.stderr)
        return 2
    except ResourceLimitError:
        error = {"error": "deployment_resource_limit"}
        if args.run_id is None:
            error["run_id"] = run_id
        if args.report_resources and pipeline is not None and pipeline.last_resource_usage is not None:
            error["resources"] = asdict(pipeline.last_resource_usage)
        print(json.dumps(error), file=sys.stderr)
        return 2
    except (StorageError, OSError):
        # Repeating the same explicit inputs and run ID can resume a valid checkpoint.
        error = {"error": "run_rejected_or_storage_unavailable"}
        if args.run_id is None:
            error["run_id"] = run_id
        print(json.dumps(error), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        error = {"error": "interrupted"}
        if args.run_id is None:
            error["run_id"] = run_id
        print(json.dumps(error), file=sys.stderr)
        return 130

    counts = result.counts
    summary = {"run_id": result.run_id, "counts": counts}
    if args.report_resources and pipeline.last_resource_usage is not None:
        summary["resources"] = asdict(pipeline.last_resource_usage)
    print(json.dumps(summary))
    return 0 if counts["successful"] == len(sources) else 1


if __name__ == "__main__":
    raise SystemExit(main())
