"""Operate the local synthetic ground-truth review ledger and export verified sets."""

import argparse
import json
import sys

from src.evaluation.ground_truth.review import ReviewError, ReviewStore, open_disputes


class SafeParser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, '{"error":"invalid_arguments"}\n')


def _revision(event):
    return {
        "document_id": event.reference.evaluation_document_id,
        "revision_id": event.revision_id,
        "parent_revision_id": event.parent_revision_id,
        "action": event.action,
        "status": event.reference.annotation_status,
        "source_sha256": event.reference.source_sha256,
        "recorded_at": event.recorded_at.isoformat(),
        "training_eligible": False,
    }


def _read_json(store, path):
    raw = store.input_json(path)
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, RecursionError):
        raise ReviewError("invalid_review_input") from None


def _run(args):
    store = ReviewStore(args.workspace, args.fixtures)
    if args.command == "intake":
        return _revision(store.intake(args.fixture_id))
    if args.command == "history":
        revisions = store.history(args.document_id)
        return {"revisions": [_revision(item) for item in revisions],
                "open_disputes": sorted(open_disputes(revisions))}
    if args.command == "inspect":
        event = store.history(args.document_id)[-1]
        source = store.source_for(args.document_id, event.revision_id)
        return _revision(event) | {"source_path": source.relative_to(store.fixture_root).as_posix()}
    if args.command == "record":
        evidence = _read_json(store, args.evidence)
        proposal = store.input_json(args.proposal) if args.proposal else None
        return _revision(store.record(
            args.action, args.document_id, expected_revision=args.revision, source_sha256=args.source_sha256,
            actor_id=args.actor_id, reason=args.reason, evidence=evidence, proposal=proposal, dispute_id=args.dispute,
        ))
    if args.command == "publish":
        bundle = store.publish(args.publication_id, _read_json(store, args.selection))
        return {"publication_id": bundle.manifest.dataset_id, "documents": len(bundle.references),
                "training_eligible": False}
    path = store.export_publication(args.publication_id)
    return {"export": path.relative_to(store.workspace).as_posix(), "training_eligible": False}


def main(argv=None):
    parser = SafeParser(description=__doc__)
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--fixtures", required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("intake").add_argument("fixture_id")
    commands.add_parser("history").add_argument("document_id")
    commands.add_parser("inspect").add_argument("document_id")
    record = commands.add_parser("record")
    record.add_argument("action", choices=("annotate", "dispute", "adjudicate", "verify"))
    record.add_argument("document_id")
    for option in ("revision", "source-sha256", "actor-id", "reason", "evidence"):
        record.add_argument(f"--{option}", required=True)
    record.add_argument("--proposal")
    record.add_argument("--dispute")
    publish = commands.add_parser("publish")
    publish.add_argument("publication_id")
    publish.add_argument("--selection", required=True)
    commands.add_parser("export").add_argument("publication_id")
    args = parser.parse_args(argv)
    try:
        result = _run(args)
    except ReviewError as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 1
    except (OSError, ValueError):
        print(json.dumps({"error": "invalid_review_input"}), file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
