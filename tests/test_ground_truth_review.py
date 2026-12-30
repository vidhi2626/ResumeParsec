"""Synthetic-only review workflow. All actor identifiers are test fixtures."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import os
import shutil
import sqlite3
from threading import Barrier

import pytest

from scripts.review_ground_truth import main
from src.evaluation.ground_truth import GroundTruthDocument, validate_ground_truth
from src.evaluation.ground_truth.review import ReviewError, ReviewStore
from src.evaluation.ground_truth.review_models import review_bytes


ARCHIVE = Path("reports/evaluation_fixtures/corrective-final-a").resolve()
AUTHOR = "test-annotator"
EDITOR = "test-editor"
ADJUDICATOR = "test-adjudicator"
VERIFIER = "test-verifier"


@pytest.fixture
def store(tmp_path):
    return ReviewStore(tmp_path / "review", ARCHIVE)


def evidence(event):
    return [{"page_number": page.page_number, "locator": "Synthetic test attestation"}
            for page in event.reference.pages]


def act(store, action, event, actor=AUTHOR, **overrides):
    kwargs = {
        "expected_revision": event.revision_id, "source_sha256": event.reference.source_sha256,
        "actor_id": actor, "reason": "Synthetic test decision", "evidence": evidence(event),
    } | overrides
    return store.record(action, event.reference.evaluation_document_id, **kwargs)


def select(*events):
    return [{"document_id": event.reference.evaluation_document_id, "revision_id": event.revision_id}
            for event in events]


def revised(event, text):
    draft = event.reference.model_dump()
    draft["pages"][0]["reference_text"] = text
    return draft


def verified(store, fixture="spaces-crlf"):
    return act(store, "verify", act(store, "annotate", store.intake(fixture)), VERIFIER)


def test_lifecycle_preserves_exact_source_text_and_provenance(store):
    draft = store.intake("spaces-crlf")
    document_id = draft.reference.evaluation_document_id
    assert draft.actor_id is None
    assert store.source_for(document_id, draft.revision_id) == ARCHIVE / draft.binding.source_path
    annotated = act(store, "annotate", draft)
    final = act(store, "verify", annotated, VERIFIER)
    assert store.history(document_id) == (draft, annotated, final)
    assert final.parent_revision_id == annotated.revision_id
    assert final.reference.pages == draft.reference.pages
    assert final.reference.blocks == draft.reference.blocks
    assert "\r\n" in final.reference.pages[0].reference_text
    assert final.reference.annotation.annotator_id == AUTHOR
    assert final.reference.annotation.verifier_id == VERIFIER
    assert final.reference.annotation.verified_at == final.recorded_at
    assert not final.training_eligible and not final.reference.training_eligible
    with pytest.raises(ReviewError, match="already_enrolled"):
        store.intake("spaces-crlf")


@pytest.mark.parametrize(("action", "actor", "code"), [
    ("verify", VERIFIER, "invalid_annotation_transition"),
    ("adjudicate", ADJUDICATOR, "invalid_action_payload"),
    ("publish", AUTHOR, "invalid_action"),
])
def test_invalid_transitions_leave_history_unchanged(store, action, actor, code):
    draft = store.intake("scripts-utf8")
    with pytest.raises(ReviewError, match=code):
        act(store, action, draft, actor)
    assert store.history(draft.reference.evaluation_document_id) == (draft,)


def test_verified_content_change_requires_new_independent_verification(store):
    final = verified(store, "scripts-utf8")
    old = store.publish("first", select(final))
    draft = store.history(final.reference.evaluation_document_id)[0]
    text = "  Cafe\u0301\t東京\r\n  "
    edited = act(store, "annotate", final, EDITOR, proposal=revised(draft, text))
    assert edited.reference.pages[0].reference_text == text
    assert edited.reference.annotation.verifier_id is None
    assert edited.reference.annotation_status == "annotated"
    with pytest.raises(ReviewError, match="stale_revision"):
        store.publish("stale", select(final))
    with pytest.raises(ReviewError, match="unverified_reference"):
        store.publish("incomplete", select(edited))
    with pytest.raises(ReviewError, match="verifier_not_independent"):
        act(store, "verify", edited, EDITOR.upper())
    finalized = act(store, "verify", edited, VERIFIER)
    new = store.publish("second", select(finalized))
    assert store.read_publication("first") == old
    assert old.references[0].reference_json != new.references[0].reference_json
    assert GroundTruthDocument.model_validate_json(new.references[0].reference_json).pages[0].reference_text == text
    with pytest.raises(ReviewError, match="publication_exists"):
        store.publish("first", select(finalized))


def test_conflicting_alternatives_and_adjudication_remain_in_history(store):
    draft = store.intake("spaces-lf")
    annotated = act(store, "annotate", draft)
    alternate = revised(draft, "  Alternative transcription  ")
    first = act(store, "dispute", annotated, EDITOR, proposal=alternate)
    second = act(store, "dispute", first, EDITOR, reason="Synthetic unresolved uncertainty")
    doc_id = draft.reference.evaluation_document_id
    assert store.pending_disputes(doc_id) == {first.revision_id, second.revision_id}
    assert first.alternative.pages[0].reference_text == "  Alternative transcription  "
    assert second.reference.pages == annotated.reference.pages
    with pytest.raises(ReviewError, match="unresolved_disputes"):
        act(store, "verify", second, VERIFIER)
    with pytest.raises(ReviewError, match="unresolved_disputes"):
        store.publish("unresolved", select(second))
    half = act(store, "adjudicate", second, ADJUDICATOR, dispute_id=first.revision_id,
               proposal=alternate)
    assert half.reference.annotation_status == "draft"
    assert store.pending_disputes(doc_id) == {second.revision_id}
    with pytest.raises(ReviewError, match="missing_dispute"):
        act(store, "adjudicate", half, ADJUDICATOR, dispute_id=first.revision_id)
    settled = act(store, "adjudicate", half, ADJUDICATOR, dispute_id=second.revision_id)
    assert settled.reference.annotation_status == "annotated"
    assert not store.pending_disputes(doc_id)
    for contributor in (AUTHOR, EDITOR, ADJUDICATOR):
        with pytest.raises(ReviewError, match="verifier_not_independent"):
            act(store, "verify", settled, contributor)
    assert act(store, "verify", settled, VERIFIER).reference.annotation_status == "verified"
    assert store.history(doc_id)[2:4] == (first, second)


@pytest.mark.parametrize("identity", ["source_id", "evaluation_document_id", "source_sha256", "source_format"])
def test_proposal_cannot_be_paired_with_another_reference(store, identity):
    draft = store.intake("spaces-lf")
    proposal = draft.reference.model_dump()
    proposal[identity] = "0" * 64 if identity == "source_sha256" else "other"
    with pytest.raises(ReviewError, match="reference_identity_or_state_mismatch"):
        act(store, "annotate", draft, proposal=proposal)


def test_source_digest_and_actual_bytes_are_checked(tmp_path):
    copied = tmp_path / "fixture-copy"
    shutil.copytree(ARCHIVE, copied)
    store = ReviewStore(tmp_path / "review", copied)
    draft = store.intake("spaces-lf")
    with pytest.raises(ReviewError, match="source_digest_mismatch"):
        act(store, "annotate", draft, source_sha256="0" * 64)
    annotated = act(store, "annotate", draft)
    source = copied / draft.binding.source_path
    source.write_bytes(source.read_bytes() + b"\n")
    with pytest.raises(ReviewError, match="source_digest_mismatch"):
        act(store, "verify", annotated, VERIFIER)
    assert store.history(draft.reference.evaluation_document_id)[-1] == annotated


def test_corrupt_fixture_draft_and_manifest_are_rejected(tmp_path):
    copied = tmp_path / "fixture-copy"
    shutil.copytree(ARCHIVE, copied)
    store = ReviewStore(tmp_path / "review", copied)
    sample = copied / "references/spaces-lf.json"
    raw = sample.read_bytes()
    sample.write_bytes(raw + b" ")
    with pytest.raises(ReviewError, match="invalid_fixture_corpus"):
        store.intake("spaces-lf")
    sample.write_bytes(raw)
    draft = store.intake("spaces-lf")
    sample.write_bytes(raw + b" ")
    with pytest.raises(ReviewError, match="draft_digest_mismatch"):
        act(store, "annotate", draft)
    sample.write_bytes(raw)
    manifest = copied / "manifest.json"
    manifest.write_bytes(manifest.read_bytes() + b" ")
    with pytest.raises(ReviewError, match="fixture_manifest_changed"):
        act(store, "annotate", draft)


def test_evidence_requires_complete_page_review_and_consistent_block_scope(store):
    draft = store.intake("harbor-mixed")
    with pytest.raises(ReviewError, match="incomplete_source_review"):
        act(store, "annotate", draft, evidence=evidence(draft)[:1])
    block = draft.reference.blocks[0]
    with pytest.raises(ReviewError, match="invalid_evidence_scope"):
        act(store, "annotate", draft, evidence=[
            *evidence(draft), {"block_id": block.block_id, "page_number": 2, "locator": "Synthetic mismatch"},
        ])
    shortened = draft.reference.model_dump()
    shortened["pages"] = shortened["pages"][:1]
    shortened["blocks"] = tuple(item for item in shortened["blocks"] if item["page_number"] == 1)
    with pytest.raises(ReviewError, match="source_page_count_mismatch"):
        act(store, "annotate", draft, proposal=shortened)
    final = act(store, "verify", act(store, "annotate", draft), VERIFIER)
    assert final.reference.pages[1].intentionally_empty
    assert final.reference.pages[1].reference_text == ""


def test_concurrent_edits_can_only_advance_a_revision_once(store):
    draft = store.intake("spaces-lf")
    ready = Barrier(2)

    def attempt(actor):
        ready.wait(timeout=5)
        try:
            return act(store, "annotate", draft, actor).revision_id
        except ReviewError as error:
            return str(error)

    with ThreadPoolExecutor(2) as pool:
        results = tuple(pool.map(attempt, (AUTHOR, EDITOR)))
    assert results.count("stale_revision") == 1
    assert len(store.history(draft.reference.evaluation_document_id)) == 2


def test_interrupted_write_rolls_back_and_can_be_retried(store, monkeypatch):
    draft = store.intake("spaces-lf")
    insert = store._insert

    def interrupted(connection, event):
        insert(connection, event)
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(store, "_insert", interrupted)
        with pytest.raises(KeyboardInterrupt):
            act(store, "annotate", draft)
    assert store.history(draft.reference.evaluation_document_id) == (draft,)
    assert act(store, "annotate", draft).reference.annotation_status == "annotated"


def test_publication_is_deterministic_and_export_cannot_overwrite(store):
    one = verified(store, "spaces-lf")
    two = verified(store, "spaces-crlf")
    first = store.publish("synthetic-set", select(one, two))
    assert first == store.publish("synthetic-set", select(two, one))
    assert first.manifest.integrity.document_count == 2
    assert first.manifest.annotation_status_counts.verified == 2
    assert all(not GroundTruthDocument.model_validate_json(item.reference_json).training_eligible
               for item in first.references)
    assert validate_ground_truth(first.manifest, kind="manifest").status == "valid"
    path = store.export_publication("synthetic-set")
    assert path.read_bytes() == review_bytes(first)
    assert path == store.export_publication("synthetic-set")
    path.write_bytes(b"protected synthetic conflict")
    with pytest.raises(ReviewError, match="export_exists"):
        store.export_publication("synthetic-set")
    assert path.read_bytes() == b"protected synthetic conflict"
    assert store.read_publication("synthetic-set") == first


def test_publication_rejects_missing_draft_and_duplicate_selection(store):
    draft = store.intake("spaces-lf")
    for items, error in [
        ([], "empty_publication"), (select(draft, draft), "duplicate_reference"),
        (select(draft), "unverified_reference"),
        ([{"document_id": "missing", "revision_id": draft.revision_id}], "missing_reference"),
    ]:
        with pytest.raises(ReviewError, match=error):
            store.publish("invalid", items)
    with pytest.raises(ReviewError, match="missing_publication"):
        store.read_publication("invalid")


@pytest.mark.parametrize(("table", "column", "code"), [
    ("revisions", "payload", "corrupt_history"),
    ("publications", "payload", "corrupt_publication"),
])
def test_corrupted_storage_is_rejected(store, table, column, code):
    final = verified(store)
    store.publish("synthetic-set", select(final))
    with sqlite3.connect(store.database) as connection:
        connection.execute(f"UPDATE {table} SET {column} = ?", (b"scratch",))
    with pytest.raises(ReviewError, match=code):
        store.read_publication("synthetic-set")


def test_failed_export_has_no_partial_public_file(store, monkeypatch):
    publication = store.publish("synthetic-set", select(verified(store)))

    def fail_install(*args):
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(os, "rename" if os.name == "nt" else "link", fail_install)
        with pytest.raises(KeyboardInterrupt):
            store.export_publication("synthetic-set")
    assert not list((store.workspace / "publications").iterdir())
    assert store.export_publication("synthetic-set").read_bytes() == review_bytes(publication)


def test_cli_privacy_source_authoring_and_training_lock(store, capsys):
    args = ["--workspace", str(store.workspace), "--fixtures", str(ARCHIVE)]
    assert main([*args, "intake", "spaces-lf"]) == 0
    enrolled = json.loads(capsys.readouterr().out)
    doc_id = enrolled["document_id"]
    assert main([*args, "inspect", doc_id]) == 0
    inspection = json.loads(capsys.readouterr().out)
    assert inspection["source_path"] == "sources/spaces-lf.txt"
    assert not inspection["training_eligible"]
    draft = store.history(doc_id)[0]
    (store.workspace / "evidence.json").write_text(json.dumps(evidence(draft)), encoding="utf-8")
    record = [*args, "record", "annotate", doc_id, "--revision", draft.revision_id,
              "--source-sha256", draft.reference.source_sha256, "--actor-id", AUTHOR,
              "--reason", "Fictional text never emitted in status", "--evidence", "evidence.json"]
    proposal = revised(draft, "PRIVATE-SYNTHETIC-TEXT")
    proposal["training_eligible"] = True
    (store.workspace / "proposal.json").write_text(
        json.dumps(proposal, default=lambda value: value.isoformat()), encoding="utf-8",
    )
    assert main([*record, "--proposal", "proposal.json"]) == 1
    assert json.loads(capsys.readouterr().err) == {"error": "invalid_reference"}
    assert main([*record, "--proposal", "../PRIVATE-SYNTHETIC-PATH.json"]) == 1
    assert json.loads(capsys.readouterr().err) == {"error": "unsafe_review_input"}
    assert main(record) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "annotated"
