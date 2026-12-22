"""CLI entry point for Phase 2C deterministic pilot dataset selection."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.ingestion.pilot_selector import select_pilot_dataset, write_pilot_reports  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ResumeParsec Phase 2C Pilot Selector")
    parser.add_argument("--dataset", default=str(PROJECT_ROOT / "Dataset"))
    parser.add_argument("--config", default=str(PROJECT_ROOT / "configs" / "pilot.yaml"))
    args = parser.parse_args(argv)

    dataset_root = Path(args.dataset).resolve()
    metadata_dir = dataset_root / "_Metadata"
    manifest_path = metadata_dir / "dataset_manifest.jsonl"
    elig_path = metadata_dir / "extraction_eligibility.jsonl"
    cfg_path = Path(args.config).resolve()

    manifest = [json.loads(line) for line in manifest_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    eligibility = [json.loads(line) for line in elig_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    config = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))

    result = select_pilot_dataset(manifest, eligibility, config)
    write_pilot_reports(result, metadata_dir)
    print(json.dumps({"summary": result["summary"], "benchmark_plan": result["benchmark_plan"]}, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
