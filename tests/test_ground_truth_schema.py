"""Synthetic contracts for future ground-truth evaluation."""

from copy import deepcopy
from hashlib import sha256
import json

import pytest
from pydantic import ValidationError
from pydantic_core import PydanticCustomError

from src.evaluation.ground_truth import (
    AnnotationMetadata, GroundTruthDocument, GroundTruthManifest,
    GroundTruthValidationReport, validate_ground_truth,
)

CREATED = "2026-01-01T10:00:00Z"
ANNOTATED = "2026-01-01T11:00:00Z"
VERIFIED = "2026-01-01T12:00:00Z"
UNICODE_TEXT = "Fictional engineer\r\nCafe\u0301 \u6771\u4eac \u0628\u062d\u062b"


def annotation(status="draft", **changes):
    data = {"status": status, "annotator_id": "annotator-1",
            "provenance": {"method": "synthetic_fixture"}}
    if status in {"annotated", "verified"}:
        data["annotated_at"] = ANNOTATED
    if status == "verified":
        data |= {"verifier_id": "verifier-1", "verified_at": VERIFIED}
    return data | changes


def document_payload(**changes):
    return {
        "evaluation_document_id": "reference-1",
        "source_id": "fixture-1",
        "source_sha256": "a" * 64,
        "source_format": "pdf",
        "language": {"primary_tag": "en", "additional_tags": ["ja", "ar"]},
        "annotation": annotation("verified"),
        "created_at": CREATED,
        "schema_version": "1",
        "pages": [{"page_number": 1, "reference_text": UNICODE_TEXT, "width": 200, "height": 300,
                   "coordinate_frame": "pdf_points_top_left"},
                  {"page_number": 2, "reference_text": " \n", "intentionally_empty": True}],
        "blocks": [{"block_id": "b0", "page_number": 1, "reference_text": UNICODE_TEXT,
                    "reading_order": 0, "coordinate_frame": "pdf_points_top_left",
                    "bbox": {"x0": 10, "y0": 10, "x1": 180, "y1": 40}}],
    } | changes


def manifest_payload(documents=None, **changes):
    if documents is None:
        documents = [{"evaluation_document_id": "reference-1", "source_id": "fixture-1",
                      "source_sha256": "a" * 64, "reference_sha256": "b" * 64,
                      "annotation_status": "verified"}]
    return {"dataset_id": "synthetic-set", "schema_version": "1", "created_at": VERIFIED,
            "documents": documents, "integrity": {"document_count": len(documents)}} | changes


def assert_issue(payload, code, *, kind="document"):
    model = GroundTruthDocument if kind == "document" else GroundTruthManifest
    with pytest.raises(ValidationError):
        model.model_validate(payload)
    report = validate_ground_truth(payload, kind=kind)
    assert report.status == "invalid" and not report.training_eligible
    assert code in {issue.code for issue in report.issues}
    return report


def test_document_round_trip_preserves_unicode_whitespace_and_metadata():
    doc = GroundTruthDocument.model_validate(document_payload())
    assert doc.annotation_status == "verified" and doc.annotator_id == "annotator-1"
    assert doc.last_verified_at == doc.annotation.verified_at
    assert doc.pages[0].reference_text == doc.blocks[0].reference_text == UNICODE_TEXT
    assert doc.pages[1].reference_text == " \n" and doc.pages[1].intentionally_empty
    encoded = doc.model_dump_json()
    assert json.loads(encoded)["pages"][0]["reference_text"] == UNICODE_TEXT
    assert GroundTruthDocument.model_validate_json(encoded) == doc
    assert validate_ground_truth(encoded.encode("utf8"), kind="document").status == "valid"
    assert doc.training_eligible is False


def test_explicit_lifecycle_transitions_preserve_text_and_history():
    draft = GroundTruthDocument.model_validate(document_payload(annotation=annotation()))
    marked = draft.transition_annotation(AnnotationMetadata(**annotation("annotated")))
    final = marked.transition_annotation(AnnotationMetadata(**annotation("verified")))
    assert [draft.annotation_status, marked.annotation_status, final.annotation_status] == [
        "draft", "annotated", "verified"]
    assert final.pages == draft.pages and final.blocks == draft.blocks
    assert final.annotation.annotated_at == marked.annotation.annotated_at
    for start, update in [(draft, annotation("verified")), (final, annotation()),
                          (marked, annotation("annotated"))]:
        with pytest.raises(PydanticCustomError, match="Only draft"):
            start.transition_annotation(AnnotationMetadata(**update))
    with pytest.raises(PydanticCustomError, match="preserve"):
        marked.transition_annotation(AnnotationMetadata(**annotation("verified", annotator_id="different")))


def test_draft_blank_page_requires_explicit_decision_to_finalize():
    doc = GroundTruthDocument.model_validate(document_payload(
        annotation=annotation(), pages=[{"page_number": 1, "reference_text": ""}], blocks=[]
    ))
    assert not doc.pages[0].intentionally_empty
    with pytest.raises(ValidationError, match="intentionally empty"):
        doc.transition_annotation(AnnotationMetadata(**annotation("annotated")))


@pytest.mark.parametrize("patch,code", [
    ({"source_sha256": "a"*63}, "invalid_sha256"),
    ({"source_sha256": "G"*64}, "invalid_sha256"),
    ({"schema_version": "2"}, "unsupported_schema_version"),
    ({"schema_version": 1}, "unsupported_schema_version"),
    ({"annotation": annotation("verified", verifier_id=None)}, "missing_verification_metadata"),
    ({"annotation": annotation("verified", verified_at=None)}, "missing_verification_metadata"),
    ({"annotation": annotation("verified", annotated_at=None)}, "missing_annotation_metadata"),
    ({"annotation": annotation(verifier_id="actor")}, "invalid_annotation_state"),
    ({"annotation": annotation(annotated_at=ANNOTATED)}, "invalid_annotation_state"),
    ({"annotation": annotation("verified", verified_at=CREATED)}, "invalid_timestamp_order"),
    ({"created_at": VERIFIED}, "invalid_timestamp_order"),
    ({"created_at": "2026-01-01T10:00:00"}, "invalid_field"),
    ({"training_eligible": True}, "invalid_field"),
    ({"language": {"primary_tag": "en", "additional_tags": ["EN"]}}, "duplicate_language_tag"),
])
def test_metadata_validation(patch, code):
    assert_issue(document_payload(**patch), code)


@pytest.mark.parametrize("target,index,patch,code", [
    ("pages", 1, {"page_number": 1}, "duplicate_page_number"),
    ("pages", 1, {"page_number": 3}, "invalid_page_numbering"),
    ("pages", 0, {"page_number": 0}, "invalid_field"),
    ("pages", 0, {"page_number": True}, "invalid_field"),
    ("pages", 1, {"intentionally_empty": False}, "unmarked_empty_page"),
    ("pages", 1, {"reference_text": "Unexpected text"}, "nonempty_intentionally_empty_page"),
    ("pages", 0, {"height": None}, "incomplete_dimensions"),
    ("pages", 0, {"coordinate_frame": None}, "missing_coordinate_frame"),
    ("blocks", 0, {"page_number": 3}, "invalid_page_reference"),
    ("blocks", 0, {"page_number": 2}, "block_on_empty_page"),
    ("blocks", 0, {"reading_order": -1}, "invalid_field"),
    ("blocks", 0, {"reading_order": 2}, "invalid_reading_order"),
    ("blocks", 0, {"coordinate_frame": None}, "missing_coordinate_frame"),
    ("blocks", 0, {"coordinate_frame": "image_pixels_top_left"}, "coordinate_frame_mismatch"),
    ("blocks", 0, {"bbox": {"x0": 2, "y0": 0, "x1": 2, "y1": 20}}, "invalid_bounding_box"),
    ("blocks", 0, {"bbox": {"x0": 3, "y0": 0, "x1": 2, "y1": 20}}, "invalid_bounding_box"),
    ("blocks", 0, {"bbox": {"x0": 0, "y0": 0, "x1": 201, "y1": 20}}, "box_outside_page"),
    ("blocks", 0, {"bbox": {"x0": 0, "y0": 0, "x1": float("inf"), "y1": 20}}, "invalid_field"),
])
def test_page_block_and_geometry_validation(target, index, patch, code):
    payload = document_payload()
    payload[target][index].update(patch)
    assert_issue(payload, code)


def test_duplicate_block_and_page_order_checks():
    payload = document_payload()
    payload["blocks"].append(payload["blocks"][0] | {"reading_order": 1})
    assert_issue(payload, "duplicate_block_id")
    payload["blocks"][1] |= {"block_id": "b1", "reading_order": 0}
    assert_issue(payload, "invalid_reading_order")
    payload["pages"][1] |= {"reference_text": "Second page", "intentionally_empty": False}
    payload["blocks"][0] |= {"page_number": 2}
    payload["blocks"][1] |= {"reading_order": 1}
    assert_issue(payload, "invalid_reading_order")


def test_manifest_round_trip_and_digest_declaration():
    doc = GroundTruthDocument.model_validate(document_payload())
    payload = doc.model_dump_json().encode("utf8")
    ref = manifest_payload()["documents"][0]
    ref["reference_sha256"] = sha256(payload).hexdigest()
    manifest = GroundTruthManifest.model_validate(manifest_payload([ref]))
    assert manifest.annotation_status_counts.verified == 1
    assert manifest.annotation_status_counts.draft == 0
    assert manifest.integrity.document_count == 1 and not manifest.training_eligible
    assert GroundTruthManifest.model_validate_json(manifest.model_dump_json()) == manifest
    assert validate_ground_truth(manifest.model_dump_json(), kind="manifest").status == "valid"


def test_manifest_duplicate_ids_counts_and_unsupported_version():
    empty_report = assert_issue({}, "missing_required_metadata", kind="manifest")
    assert {issue.code for issue in empty_report.issues} == {"missing_required_metadata"}
    ref = manifest_payload()["documents"][0]
    assert_issue(manifest_payload([ref, deepcopy(ref)]), "duplicate_document_id", kind="manifest")
    assert_issue(manifest_payload(integrity={"document_count": 0}),
                 "manifest_document_count_mismatch", kind="manifest")
    assert_issue(manifest_payload(annotation_status_counts={"draft": 1}),
                 "manifest_annotation_counts_mismatch", kind="manifest")
    assert_issue(manifest_payload(schema_version="2"), "unsupported_schema_version", kind="manifest")
    ref["reference_sha256"] = "invalid"
    assert_issue(manifest_payload([ref]), "invalid_sha256", kind="manifest")


def test_missing_metadata_and_untrusted_diagnostics_do_not_leak_input():
    payload = document_payload()
    del payload["annotation"]["annotator_id"]
    payload["private@example.invalid"] = "secret resume text"
    payload["pages"][0]["reference_text"] = "private reference text"
    report = assert_issue(payload, "missing_required_metadata")
    assert "unknown_field" in {issue.code for issue in report.issues}
    wire = report.model_dump_json()
    assert all(value not in wire for value in ("private@", "secret resume", "private reference", "reference-1"))
    assert ("annotation", "annotator_id") in {issue.location for issue in report.issues}
    assert GroundTruthValidationReport.model_validate_json(wire) == report


def test_invalid_json_safe_report_and_model_copy_revalidation():
    report = validate_ground_truth('{"secret candidate transcript":', kind="document")
    assert report.issues[0].code == "invalid_json"
    assert "secret" not in report.model_dump_json()
    doc = GroundTruthDocument.model_validate(document_payload())
    bypassed = doc.model_copy(update={"source_sha256": "bad"})
    assert validate_ground_truth(bypassed, kind="document").issues[0].code == "invalid_sha256"
