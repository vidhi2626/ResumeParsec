"""CLI wrapper around the modular Phase 3B digital extraction pipeline."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.extraction.file_router import FileRouter  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ResumeParsec Phase 3B Digital Extractor")
    parser.add_argument("input_path", help="Path to a resume file (use synthetic fixtures during Phase 3B)")
    parser.add_argument("--doc-id", default=None)
    parser.add_argument("--output", default=None, help="Optional JSON output path")
    args = parser.parse_args(argv)

    router = FileRouter()
    doc = router.extract(Path(args.input_path).resolve(), document_id=args.doc_id)
    payload = doc.model_dump_json(indent=2)
    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(payload, encoding="utf-8")
    else:
        print(payload)
    return 0 if doc.extraction_status in {"success", "partial_ocr_required", "ocr_required"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
