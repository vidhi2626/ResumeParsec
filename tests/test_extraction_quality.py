"""Quality observations use synthetic documents and real verified storage reads."""

import hashlib
import json

import pytest
from pydantic import ValidationError

from src.extraction.file_router import FileRouter
from src.pipeline import ExtractionPipeline, Source
from src.quality import QualityValidator
from src.schemas.document import CommonDocument
from src.schemas.extraction_quality import QualityPolicy, QualityReport

RUN_ID = "b" * 32
FRAME = "pdf_points_top_left"


def make_document(document_id, specs, *, pages=(), status="success", warnings=(), errors=()):
    text = "\n".join(spec["text"] for spec in specs)
    cursor = 0
    blocks = []
    for order, spec in enumerate(specs):
        end = cursor + len(spec["text"])
        fields = dict(block_id=f"block-{order}", reading_order=order,
                      char_start=cursor, char_end=end, extraction_method="pypdfium2")
        blocks.append(fields | spec)
        cursor = end + 1
    return CommonDocument(
        document_id=document_id, source_filename="fictional.pdf", source_format="pdf",
        detected_format="pdf", extraction_method="synthetic", original_extracted_text=text,
        blocks=blocks, pages=pages, extraction_status=status, warnings=warnings, errors=errors,
    )


def page(number=1, **updates):
    return dict(page_number=number, width=200, height=200, coordinate_system=FRAME) | updates


def line(text="Synthetic engineer", *, number=1, x=20, y=20, frame=FRAME, height=10, **updates):
    return dict(text=text, page_number=number,
                bbox=dict(x0=x, y0=y, x1=x+80, y1=y+height, coordinate_system=frame)) | updates


def codes(report):
    return {issue.code for check in report.checks for issue in check.issues}


@pytest.fixture
def pipeline(tmp_path):
    with ExtractionPipeline(tmp_path / "out") as pipeline:
        yield pipeline


def save(pipeline, tmp_path, monkeypatch, doc, *, run_id=RUN_ID):
    source = tmp_path / (doc.document_id + ".txt")
    source.write_text("Synthetic fixture", encoding="utf8")
    monkeypatch.setattr(FileRouter, "extract", lambda self, path, document_id: doc)
    return pipeline.extract_one(Source(source, doc.document_id), run_id=run_id)


def test_valid_digital_report_round_trip_and_artifact_unchanged(pipeline, tmp_path):
    path = tmp_path / "fictional-private-name.txt"
    text = "Synthetic engineer\nfictional@example.invalid"
    path.write_text(text, encoding="utf8")
    manifest = pipeline.extract_one(Source(path, "synthetic-01"))
    entry = manifest.entries[0]
    artifact = tmp_path / "out" / entry.output_path
    checkpoint = tmp_path / "out" / "manifests" / f"{manifest.run_id}.json"
    before = artifact.read_bytes(), checkpoint.read_bytes()
    report = QualityValidator().validate(pipeline, manifest.run_id, entry.document_id)
    assert report.status == "pass" and report.original_outcome == "successful"
    assert report.source_sha256 == entry.source_sha256
    assert report.artifact_sha256 == entry.output_sha256
    assert report.metrics.ocr_confidence is None
    assert report.unavailable_metrics == {"ocr_confidence": "no_ocr_blocks"}
    assert not report.training_eligible
    serialized = report.model_dump_json()
    assert all(value not in serialized for value in ("fictional-private-name", "fictional@example.invalid",
                                                       "Synthetic engineer", str(tmp_path)))
    assert QualityReport.model_validate_json(serialized) == report
    assert (artifact.read_bytes(), checkpoint.read_bytes()) == before


@pytest.mark.parametrize("score,expected", [(None, "pass"), (.80, "pass"), (.93, "pass"), (.32, "review")])
def test_ocr_confidence_optional_and_threshold(pipeline, tmp_path, monkeypatch, score, expected):
    doc = make_document("ocr", [line(extraction_method="PaddleOCR", confidence=score)], pages=[page()])
    save(pipeline, tmp_path, monkeypatch, doc)
    report = QualityValidator().validate(pipeline, RUN_ID, "ocr")
    assert report.status == expected
    metrics = report.metrics.ocr_confidence
    assert metrics.ocr_blocks == 1 and metrics.scored_blocks == int(score is not None)
    assert metrics.missing_scores == int(score is None)
    assert metrics.median == metrics.mean == score
    assert ("low_ocr_confidence" in codes(report)) == (expected == "review")
    assert ("ocr_confidence" in report.unavailable_metrics) == (score is None)


@pytest.mark.parametrize("text", ["", " \t\n\u3000"])
def test_empty_and_whitespace_are_blocking(pipeline, tmp_path, monkeypatch, text):
    doc = make_document("empty", [], status="empty").model_copy(update={"original_extracted_text": text})
    save(pipeline, tmp_path, monkeypatch, doc)
    report = QualityValidator().validate(pipeline, RUN_ID, "empty")
    assert report.status == "fail" and "no_usable_text" in codes(report)


@pytest.mark.parametrize("text,expected", [
    ("Fictional\ufffd role", {"replacement_character"}),
    ("Fictional\x01 role", {"unexpected_control"}),
    ("Fictional\t role", set()),
    ("Caf\u00e9 \u65e5\u672c\u8a9e \u0627\u0644\u0639\u0631\u0628\u064a\u0629", set()),
])
def test_unicode_observation_preserves_text(pipeline, tmp_path, monkeypatch, text, expected):
    doc = make_document("unicode", [line(text)], pages=[page()])
    save(pipeline, tmp_path, monkeypatch, doc)
    report = QualityValidator().validate(pipeline, RUN_ID, "unicode")
    assert codes(report) == expected
    assert pipeline.load_document(RUN_ID, "unicode").document.original_extracted_text == text


def test_partial_ocr_and_diagnostics_are_redacted(pipeline, tmp_path, monkeypatch):
    doc = make_document("partial", [line()], pages=[
        page(), page(2, ocr_required=True, extraction_status="failed", errors=["private OCR diagnostic"])
    ], status="partial_ocr_required", warnings=["private warning"])
    save(pipeline, tmp_path, monkeypatch, doc)
    report = QualityValidator().validate(pipeline, RUN_ID, "partial")
    assert report.status == "review" and report.original_outcome == "partial"
    assert codes(report) == {"unresolved_ocr", "partial_extraction", "extraction_errors", "extraction_warnings"}
    assert "private" not in report.model_dump_json()


@pytest.mark.parametrize("specs,pages,expected", [
    ([line()], [page(), page(2, extraction_status="empty", char_count=0)], set()),
    ([line()], [page(), page(3)], {"missing_page_metadata"}),
    ([line()], [page(), page(2, char_count=10)], {"unrepresented_page_text"}),
    ([line()], [page(extraction_status="empty")], {"empty_page_with_blocks"}),
    ([line(x=160)], [page()], {"box_outside_page"}),
    ([line(frame="image_pixels_top_left")], [page()], {"coordinate_system_mismatch"}),
    ([line(height=0)], [page()], {"degenerate_box"}),
    ([line(), line(y=21)], [page()], {"overlapping_duplicate"}),
    ([line(), line(y=50)], [page()], set()),
    ([line(), line(number=2)], [page(), page(2)], set()),
    ([line("Later", y=90), line("Earlier", y=20)], [page()], {"vertical_order_regression"}),
    ([line("Page two", number=2), line("Page one")], [page(), page(2)], {"page_order_regression"}),
    ([line("Bottom", y=20, frame="pdf_points_bottom_left"),
      line("Top", y=90, frame="pdf_points_bottom_left")],
     [page(coordinate_system="pdf_points_bottom_left")], {"vertical_order_regression"}),
])
def test_geometry_spans_and_duplicate_heuristics(pipeline, tmp_path, monkeypatch, specs, pages, expected):
    doc = make_document("layout", specs, pages=pages)
    save(pipeline, tmp_path, monkeypatch, doc)
    report = QualityValidator().validate(pipeline, RUN_ID, "layout")
    assert codes(report) == expected
    assert report.status == ("review" if expected else "pass")


def test_vertical_policy_and_fingerprint_are_reproducible(pipeline, tmp_path, monkeypatch):
    doc = make_document("layout", [line("First", y=90), line("Second", y=20)], pages=[page()])
    save(pipeline, tmp_path, monkeypatch, doc)
    a = QualityValidator().validate(pipeline, RUN_ID, "layout")
    b = QualityValidator().validate(pipeline, RUN_ID, "layout")
    disabled = QualityValidator(QualityPolicy(check_vertical_order=False)).validate(pipeline, RUN_ID, "layout")
    assert a.checks == b.checks and a.policy_sha256 == b.policy_sha256
    assert disabled.status == "pass" and disabled.policy_sha256 != a.policy_sha256


@pytest.mark.parametrize("mutation", ["offset", "inverted_box", "checksum"])
def test_existing_schema_boundary_and_read_failure_isolation(pipeline, tmp_path, mutation):
    paths = [tmp_path / f"{key}.txt" for key in ("bad", "good")]
    for path in paths:
        path.write_text("Synthetic engineer", encoding="utf8")
    manifest = pipeline.extract_batch([Source(path, path.stem) for path in paths], run_id=RUN_ID)
    artifact = tmp_path / "out" / manifest.entries[0].output_path
    original = artifact.read_bytes()
    if mutation == "checksum":
        artifact.write_bytes(original + b"\n")
    else:
        wire = json.loads(original)
        block = wire["document"]["blocks"][0]
        if mutation == "offset":
            block["char_end"] += 1
        else:
            block["bbox"] = dict(x0=3, x1=2, y0=0, y1=5)
        with pytest.raises(ValidationError):
            CommonDocument.model_validate(wire["document"])
        payload = json.dumps(wire).encode()
        artifact.write_bytes(payload)
        checkpoint = tmp_path / "out" / "manifests" / f"{RUN_ID}.json"
        checkpoint_wire = json.loads(checkpoint.read_bytes())
        checkpoint_wire["entries"][0]["output_sha256"] = hashlib.sha256(payload).hexdigest()
        checkpoint.write_text(json.dumps(checkpoint_wire), encoding="utf8")
    validator = QualityValidator()
    bad = validator.validate(pipeline, RUN_ID, "bad")
    assert bad.status == "fail" and codes(bad) == {"artifact_unverified"}
    assert bad.original_outcome is None and bad.artifact_sha256 is None and bad.metrics is None
    assert all(check.status == "not_run" for check in bad.checks[1:])
    assert validator.validate(pipeline, RUN_ID, "good").status == "pass"
