"""CLI entry point for Phase 2A multilingual dataset organization.

Default mode is --dry-run (strictly read-only on source files).
Actual copying requires explicit --apply flag.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.ingestion.dataset_organizer import (  # noqa: E402
    apply_organization_plan,
    build_organization_plan,
    compute_statistics,
    write_reports,
)


def _discover_source_dir(explicit: str | None) -> Path:
    if explicit:
        path = Path(explicit).resolve()
        if not path.is_dir():
            raise FileNotFoundError(f"Source directory not found: {path}")
        return path

    # Dynamic discovery inside project workspace (no hardcoded absolute path).
    for candidate in sorted(PROJECT_ROOT.iterdir()):
        if candidate.name == "Dataset":
            continue
        if candidate.is_dir() and candidate.name.lower() == "resumes":
            return candidate.resolve()
        if candidate.is_dir():
            nested = candidate / "Resumes"
            if nested.is_dir():
                return nested.resolve()
    raise FileNotFoundError("Could not locate 'Resumes' directory inside project workspace.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ResumeParsec Phase 2A Dataset Organizer")
    parser.add_argument("--source", default=None, help="Path to source Resumes directory")
    parser.add_argument("--dest", default=str(PROJECT_ROOT / "Dataset"), help="Path to destination Dataset directory")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Copy files into destination (default is read-only dry-run).",
    )
    args = parser.parse_args(argv)

    source_dir = _discover_source_dir(args.source)
    dest_dir = Path(args.dest).resolve()
    metadata_dir = dest_dir / "_Metadata"
    mode = "apply" if args.apply else "dry-run"

    entries = build_organization_plan(source_dir=source_dir, dest_dir=dest_dir)
    if args.apply:
        entries = apply_organization_plan(entries, source_dir=source_dir, dest_dir=dest_dir)

    stats = compute_statistics(entries)
    stats["source_root_name"] = source_dir.name
    stats["dest_root"] = str(dest_dir)
    stats["disk_free_gb"] = round(shutil.disk_usage(dest_dir.parent if not dest_dir.exists() else dest_dir).free / (1024**3), 2)
    stats["mode"] = mode

    write_reports(entries=entries, stats=stats, metadata_dir=metadata_dir, mode=mode)
    # Console output contains aggregated counts only — zero candidate PII.
    print(json.dumps(stats, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
