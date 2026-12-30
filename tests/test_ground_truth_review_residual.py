"""Synthetic regressions for contributor provenance across interleaved disputes."""

import pytest

from src.evaluation.ground_truth.review import ReviewError, open_disputes
from test_ground_truth_review import act, revised, select, store
from test_ground_truth_review_corrective import _ledger


def test_C6i_CASE7_interleaved_adoption_then_close_d2(store):
    draft = store.intake("spaces-lf")
    original = act(store, "annotate", draft, "audit-alice", proposal=revised(draft, "Orig"))
    alternative = revised(draft, "Bob interleaved text")
    d1 = act(store, "dispute", original, "audit-bob", proposal=alternative)
    d2 = act(store, "dispute", d1, "audit-eve")
    adopted = act(store, "adjudicate", d2, "audit-carol", dispute_id=d1.revision_id, proposal=alternative)
    doc_id = draft.reference.evaluation_document_id
    history = store.history(doc_id)
    assert adopted.reference.pages[0].reference_text == "Bob interleaved text"
    assert adopted.reference.annotation_status == "draft"
    assert open_disputes(history) == {d2.revision_id}
    before = _ledger(store)
    disk_before = store.database.read_bytes()
    with pytest.raises(ReviewError, match="^adjudicator_not_independent$"):
        act(store, "adjudicate", adopted, "audit-bob", dispute_id=d2.revision_id, proposal=None)
    assert _ledger(store) == before
    assert store.database.read_bytes() == disk_before
    assert store.history(doc_id) == history

    with pytest.raises(ReviewError, match="^unresolved_disputes$"):
        act(store, "verify", adopted, "audit-dave")
    with pytest.raises(ReviewError, match="^unresolved_disputes$"):
        store.publish("test-set", select(adopted))
    final = act(store, "adjudicate", adopted, "audit-frank", dispute_id=d2.revision_id)
    assert final.reference.pages == adopted.reference.pages
    with pytest.raises(ReviewError, match="^verifier_not_independent$"):
        act(store, "verify", final, "AUDIT-FRANK")
    verified = act(store, "verify", final, "audit-dave")
    published = store.publish("test-set", select(verified))
    assert store.read_publication("test-set") == published
    assert published.references[0].revision_id == verified.revision_id


@pytest.mark.parametrize(
    ("opening", "change", "proposal_kind", "actor", "conflicted"),
    [
        ("author-first", "retain", "explicit", "BOB", True),
        ("target-first", "retain", "implicit", "bob", True),
        ("target-first", "direct-edit", "explicit", "carol", True),
        ("target-first", "retain", "implicit", "carol", False),
        ("author-first", "replace", "implicit", "bob", False),
        ("author-first", "replace", "implicit", "carol", False),
        ("author-first", "replace", "reintroduce", "bob", True),
        ("author-first", "retain", "replace", "bob", False),
        ("after-adoption", "replace", "implicit", "bob", True),
        ("author-first", "language-retained", "implicit", "bob", True),
        ("target-first", "geometry-retained", "explicit", "bob", True),
        ("author-first", "repeated-other-block", "implicit", "bob", False),
        ("author-first", "dismiss", "implicit", "carol", False),
        ("author-first", "retain", "implicit", "independent", False),
    ],
    ids=[
        "explicit-equivalent-casefold", "reverse-open-close", "adjudicator-authored-new-content",
        "independent-adopter-of-another-authors-text",
        "replaced-alternative", "former-responsible-reviewer", "reintroduced-alternative",
        "removed-in-effective-proposal", "challenged-then-removed", "language-only-retained",
        "geometry-retained-after-text-edit", "repeated-text-in-other-block", "unchanged-prior-decision",
        "independent-with-adopted-content",
    ],
)
def test_adjudication_checks_effective_and_challenged_contributions(
    store, opening, change, proposal_kind, actor, conflicted,
):
    draft = store.intake("spaces-lf")
    original = revised(draft, "Original")
    alternative = revised(draft, "Alternative")
    replacement = revised(draft, "Replacement")
    if change == "language-retained":
        alternative = revised(draft, "Original")
        alternative["language"]["primary_tag"] = "en-GB"
        replacement["language"]["primary_tag"] = "en-GB"
    elif change == "geometry-retained":
        alternative = revised(draft, "Original")
        geometry = {"width": 100.0, "height": 100.0, "coordinate_frame": "image_pixels_top_left"}
        alternative["pages"][0].update(geometry)
        replacement["pages"][0].update(geometry)
    elif change == "repeated-other-block":
        original = revised(draft, "Repeated\nRepeated")
        original["blocks"] = (
            {"page_number": 1, "block_id": "one", "reading_order": 0, "reference_text": "Other"},
            {"page_number": 1, "block_id": "two", "reading_order": 1, "reference_text": "Repeated"},
        )
        alternative = {**original, "blocks": (
            {**original["blocks"][0], "reference_text": "Repeated"}, original["blocks"][1],
        )}
        replacement = original

    head = act(store, "annotate", draft, "alice", proposal=original)
    if opening == "target-first":
        head = target = act(store, "dispute", head, "eve")
    head = authored = act(store, "dispute", head, "bob", proposal=alternative)
    if opening == "author-first":
        head = target = act(store, "dispute", head, "eve")
    decision = {
        "dismiss": None, "direct-edit": revised(draft, "Adjudicator transcription"),
    }.get(change, alternative)
    head = act(store, "adjudicate", head, "carol", dispute_id=authored.revision_id, proposal=decision)
    if opening == "after-adoption":
        head = target = act(store, "dispute", head, "eve")
    if change not in {"retain", "dismiss", "direct-edit"}:
        third = act(store, "dispute", head, "grace", proposal=replacement)
        head = act(store, "adjudicate", third, "helen", dispute_id=third.revision_id, proposal=replacement)

    proposal = {
        "implicit": None, "explicit": head.reference.model_dump(),
        "replace": replacement, "reintroduce": alternative,
    }[proposal_kind]
    before = _ledger(store)
    if conflicted:
        with pytest.raises(ReviewError, match="^adjudicator_not_independent$"):
            act(store, "adjudicate", head, actor, dispute_id=target.revision_id, proposal=proposal)
        assert _ledger(store) == before
        actor = "independent"
    final = act(store, "adjudicate", head, actor, dispute_id=target.revision_id, proposal=proposal)
    assert final.reference.annotation_status == "annotated"
    assert final.parent_revision_id == head.revision_id
    assert not open_disputes(store.history(draft.reference.evaluation_document_id))
