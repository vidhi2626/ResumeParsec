"""CLI entry point for Phase 2B dataset validation and audit."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.ingestion.dataset_validator import (  # noqa: E402
    DEFAULT_MAX_FILE_SIZE_MB,
    run_phase_2b_audit,
    write_phase_2b_reports,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ResumeParsec Phase 2B Dataset Validator")
    parser.add_argument("--dataset", default=str(PROJECT_ROOT / "Dataset"), help="Organized Dataset root directory")
    parser.add_argument("--max-size-mb", type=int, default=DEFAULT_MAX_FILE_SIZE_MB)
    args = parser.parse_args(argv)

    dataset_root = Path(args.dataset).resolve()
    metadata_dir = dataset_root / "_Metadata"
    manifest_path = metadata_dir / "dataset_manifest.jsonl"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Manifest not found: {manifest_path}")

    entries = [
        json.loads(line)
        for line in manifest_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    result = run_phase_2b_audit(dataset_root=dataset_root, manifest_entries=entries, max_file_size_mb=args.max_size_mb)
    write_phase_2b_reports(result, metadata_dir)

    print(
        json.dumps(
            {
                "summary": result["summary"],
                "leakage": result["leakage"],
                "format_readiness": result["format_readiness"],
                "performance": result["performance"],
            },
            indent=2,
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
