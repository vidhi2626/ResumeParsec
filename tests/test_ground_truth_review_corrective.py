"""Synthetic-only regressions for the independent Phase 3D.5.3 findings."""

import json
import sqlite3
import subprocess
import sys

import pytest

from scripts.review_ground_truth import main
from src.evaluation.ground_truth.review import ReviewError
from test_ground_truth_review import (
    ADJUDICATOR, ARCHIVE, AUTHOR, EDITOR, VERIFIER, act, evidence, revised, select, store, verified,
)


def _ledger(store):
    with sqlite3.connect(store.database) as db:
        return tuple(db.iterdump())


@pytest.mark.parametrize(("disputant", "actor", "adopt"), [
    pytest.param(EDITOR, EDITOR, True, id="C6a-disputant-adopts-alternative"),
    pytest.param(EDITOR, AUTHOR, False, id="C6b-annotator-dismisses"),
    pytest.param(AUTHOR, AUTHOR, False, id="C6c-annotator-raises-and-dismisses"),
    pytest.param(EDITOR, EDITOR.upper(), True, id="casefold-disputant"),
    pytest.param(EDITOR, AUTHOR.upper(), False, id="casefold-annotator"),
])
def test_adjudication_rejects_conflicted_actor_without_mutation(store, disputant, actor, adopt):
    draft = store.intake("spaces-lf")
    annotated = act(store, "annotate", draft)
    alternative = revised(draft, "Synthetic alternative")
    dispute = act(store, "dispute", annotated, disputant, proposal=alternative)
    before = _ledger(store)
    with pytest.raises(ReviewError, match="^adjudicator_not_independent$"):
        act(store, "adjudicate", dispute, actor, dispute_id=dispute.revision_id,
            proposal=alternative if adopt else None)
    assert _ledger(store) == before
    settled = act(store, "adjudicate", dispute, ADJUDICATOR, dispute_id=dispute.revision_id)
    assert settled.reference.pages == annotated.reference.pages
    with pytest.raises(ReviewError, match="verifier_not_independent"):
        act(store, "verify", settled, ADJUDICATOR)
    assert act(store, "verify", settled, VERIFIER).reference.annotation_status == "verified"


@pytest.mark.parametrize("actor", [" " + AUTHOR, AUTHOR + "\n", EDITOR + "\u00a0",
                                     "Ｔ" + AUTHOR[1:], EDITOR + "\u200b"])
def test_adjudication_rejects_noncanonical_actor_boundaries(store, actor):
    draft = store.intake("spaces-lf")
    dispute = act(store, "dispute", act(store, "annotate", draft), EDITOR)
    before = _ledger(store)
    with pytest.raises(ReviewError, match="^invalid_request_or_artifact$"):
        act(store, "adjudicate", dispute, actor, dispute_id=dispute.revision_id)
    assert _ledger(store) == before


def test_multiple_disputes_keep_target_authorship_and_prevent_alternative_laundering(store):
    draft = store.intake("spaces-lf")
    original = act(store, "annotate", draft)
    alternative = revised(draft, "Synthetic rival transcription")
    first = act(store, "dispute", original, EDITOR, proposal=alternative)
    second = act(store, "dispute", first, "test-second-disputant")
    before = _ledger(store)
    with pytest.raises(ReviewError, match="adjudicator_not_independent"):
        act(store, "adjudicate", second, EDITOR, dispute_id=second.revision_id, proposal=alternative)
    assert _ledger(store) == before
    partial = act(store, "adjudicate", second, ADJUDICATOR, dispute_id=first.revision_id)
    before = _ledger(store)
    with pytest.raises(ReviewError, match="adjudicator_not_independent"):
        act(store, "adjudicate", partial, AUTHOR, dispute_id=second.revision_id)
    assert _ledger(store) == before
    settled = act(store, "adjudicate", partial, ADJUDICATOR, dispute_id=second.revision_id)
    third = act(store, "dispute", settled, "test-third-disputant")
    for actor in (AUTHOR, ADJUDICATOR):
        with pytest.raises(ReviewError, match="adjudicator_not_independent"):
            act(store, "adjudicate", third, actor, dispute_id=third.revision_id)
    assert act(store, "adjudicate", third, "test-third-adjudicator",
               dispute_id=third.revision_id).reference.annotation_status == "annotated"


def test_adopted_alternative_contributor_is_prohibited_on_later_dispute(store):
    draft = store.intake("spaces-lf")
    annotated = act(store, "annotate", draft)
    alternate = revised(draft, "A source-backed synthetic alternate")
    dispute = act(store, "dispute", annotated, EDITOR, proposal=alternate)
    adopted = act(store, "adjudicate", dispute, ADJUDICATOR, proposal=alternate, dispute_id=dispute.revision_id)
    new_dispute = act(store, "dispute", adopted, "test-later-disputant")
    before = _ledger(store)
    with pytest.raises(ReviewError, match="adjudicator_not_independent"):
        act(store, "adjudicate", new_dispute, EDITOR, dispute_id=new_dispute.revision_id)
    assert _ledger(store) == before


def _cli(store):
    return ["--workspace", str(store.workspace), "--fixtures", str(ARCHIVE)]


def _record_args(store, event, filename):
    return [*_cli(store), "record", "annotate", event.reference.evaluation_document_id,
            "--revision", event.revision_id, "--source-sha256", event.reference.source_sha256,
            "--actor-id", AUTHOR, "--reason", "synthetic-private-canary", "--evidence", filename]


@pytest.mark.parametrize("option", ["evidence", "selection"])
@pytest.mark.parametrize("invalid", ["deep", "malformed"])
def test_cli_rejects_invalid_json_in_real_subprocess(store, option, invalid):
    event = store.intake("spaces-lf")
    raw = "[" * 3000 + '"synthetic-private-canary"' + "]" * 3000 if invalid == "deep" else '["synthetic-private-canary",'
    filename = option + ".json"
    (store.workspace / filename).write_text(raw, encoding="utf-8")
    args = (_record_args(store, event, filename) if option == "evidence" else
            [*_cli(store), "publish", "test-set", "--selection", filename])
    before = _ledger(store)
    result = subprocess.run([sys.executable, "-m", "scripts.review_ground_truth", *args],
                            text=True, capture_output=True, timeout=30)
    assert result.returncode == 1
    assert result.stdout == ""
    assert result.stderr.splitlines() == ['{"error": "invalid_review_input"}']
    assert _ledger(store) == before


def test_cli_accepts_valid_json_and_preserves_proposal_error_in_subprocess(store):
    draft = store.intake("spaces-lf")
    (store.workspace / "evidence.json").write_text(json.dumps(evidence(draft)), encoding="utf-8")
    (store.workspace / "proposal.json").write_text('["synthetic-private-canary",', encoding="utf-8")
    args = _record_args(store, draft, "evidence.json")

    def invoke(arguments):
        return subprocess.run([sys.executable, "-m", "scripts.review_ground_truth", *arguments],
                              text=True, capture_output=True, timeout=30)

    rejected = invoke([*args, "--proposal", "proposal.json"])
    assert rejected.returncode == 1 and not rejected.stdout
    assert rejected.stderr.splitlines() == ['{"error": "invalid_reference"}']
    result = invoke(args)
    assert result.returncode == 0 and not result.stderr
    assert json.loads(result.stdout)["status"] == "annotated"
    annotated = store.history(draft.reference.evaluation_document_id)[-1]
    final = act(store, "verify", annotated, VERIFIER)
    (store.workspace / "selection.json").write_text(json.dumps(select(final)), encoding="utf-8")
    result = invoke([*_cli(store), "publish", "test-set", "--selection", "selection.json"])
    assert result.returncode == 0 and not result.stderr and json.loads(result.stdout)["documents"] == 1
    assert store.read_publication("test-set").references[0].revision_id == final.revision_id


def test_null_path_is_categorical_in_api_and_cli(store, capsys):
    path = "a\x00.json"
    with pytest.raises(ReviewError, match="^unsafe_review_input$"):
        store.input_json(path)
    assert main([*_cli(store), "publish", "test-set", "--selection", path]) == 1
    captured = capsys.readouterr()
    assert not captured.out
    assert captured.err.splitlines() == ['{"error": "unsafe_review_input"}']
