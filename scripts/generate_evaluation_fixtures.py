"""Generate or verify the synthetic corpus with content-free output."""

import argparse
import json

from src.converter_process import DIRECTORY_CLEANUP_NOTE, TERMINATION_NOTE
from src.evaluation.fixtures import GenerationError, generate_corpus, verify_corpus
from src.evaluation.fixtures.specifications import DEFAULT_SEED


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    generate = modes.add_parser("generate")
    generate.add_argument("--seed", default=DEFAULT_SEED, type=int)
    verify = modes.add_parser("verify")
    for mode in (generate, verify):
        mode.add_argument("--output-dir", required=True)
    args = parser.parse_args(argv)
    if args.mode == "verify":
        result = verify_corpus(args.output_dir)
        print(json.dumps({"ok": result.ok, **result.model_dump(mode="json")}))
        return 0 if result.ok else 1
    if not 0 <= args.seed < 2**32:
        parser.error("seed must be in the unsigned 32-bit range")
    try:
        inventory = generate_corpus(args.output_dir, seed=args.seed)
    except GenerationError as error:
        diagnostic = {"error": str(error)}
        notes = getattr(error, "__notes__", ())
        if DIRECTORY_CLEANUP_NOTE in notes:
            diagnostic["cleanup_failed"] = True
        if TERMINATION_NOTE in notes:
            diagnostic["termination_unconfirmed"] = True
        print(json.dumps(diagnostic))
        return 1
    except (OSError, ValueError):
        print(json.dumps({"error": "generation_failed"}))
        return 1
    print(json.dumps({
        "valid_fixtures": len(inventory.fixtures), "negatives": len(inventory.negative),
        "coverage": inventory.coverage(),
    }, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
