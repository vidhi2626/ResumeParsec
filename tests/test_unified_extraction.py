"""Synthetic integration coverage for the application API and its CLI."""

import json
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from scripts.benchmark_extraction_storage import CountingOCRService
from scripts.synthetic_pipeline_fixtures import FORMAT_IDS, TEXT, digital_pdf, encrypted_pdf, fixtures, mixed_pdf, raster
from src.extraction import rtf_extractor
from src.extraction.file_router import FileRouter
from src.extraction.ocr import OCRService
from src.pipeline import ExtractionPipeline, Source
from src.storage import extraction
from src.storage.extraction import StorageError, digest_file

RUN = "d" * 32
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def formats(tmp_path_factory):
    root = tmp_path_factory.mktemp("unified")
    sources = fixtures(root / "fixtures")
    with CountingOCRService() as ocr:
        with ExtractionPipeline(root / "store", router=FileRouter(ocr),
                                router_policy_id="integration-counting-ocr-v1") as pipeline:
            single = pipeline.extract_one(sources[1])
            record = pipeline.load_document(single.run_id, "scanned")
            assert record.document.extraction_status == "success"
            assert TEXT in record.document.original_extracted_text
            batch = pipeline.extract_batch(sources)
            assert batch.counts["successful"] == len(FORMAT_IDS)
            records = {entry.document_id: pipeline.load_document(batch.run_id, entry.document_id)
                       for entry in batch.entries}
            assert batch.run_id != single.run_id
            assert [entry.document_id for entry in batch.entries] == list(FORMAT_IDS)
            for entry in batch.entries:
                assert digest_file(root / "store" / entry.output_path) == entry.output_sha256
                assert not entry.training_eligible and not records[entry.document_id].training_eligible
        assert ocr.loaded and ocr.initialization_count == 1 and ocr.calls >= 6
    assert ocr._worker is None and not ocr.loaded
    return records


@pytest.mark.parametrize("document_id", FORMAT_IDS)
def test_real_formats_and_provenance(formats, document_id):
    record = formats[document_id]
    doc = record.document
    assert TEXT in doc.original_extracted_text
    assert doc.document_id == document_id
    kinds = {block.extraction_provenance for block in doc.blocks}
    if document_id in {"doc", "rtf"}:
        assert kinds == {"converted"}
    elif document_id in {"scanned", "png", "jpg", "jpeg"}:
        assert kinds == {"ocr"}
        assert all(block.polygon is not None for block in doc.blocks)
    elif document_id == "mixed":
        assert kinds == {"digital", "ocr"}
        assert len(doc.pages) == 2
    else:
        assert kinds == {"digital"}
    if document_id == "txt":
        assert "Caf\u00e9" in doc.original_extracted_text


def test_digital_lazy_owned_lifecycle_and_single_matches_batch(tmp_path, monkeypatch):
    pdf = tmp_path / "digital.pdf"
    digital_pdf(pdf)
    item = Source(pdf, "logical-1")
    closed = []
    original = OCRService.close
    fingerprint = extraction.configured_pipeline
    fingerprints = []

    def observe(service):
        assert service._worker is None and not service.loaded
        closed.append(service)
        original(service)

    def fingerprint_once(service):
        fingerprints.append(service)
        return fingerprint(service)

    monkeypatch.setattr(OCRService, "close", observe)
    monkeypatch.setattr(extraction, "configured_pipeline", fingerprint_once)
    with ExtractionPipeline(tmp_path / "store") as pipeline:
        single = pipeline.extract_one(item, run_id=RUN)
        assert single == pipeline.extract_batch([item], run_id=RUN)
        other = pipeline.extract_batch([item])
        record = pipeline.load_document(other.run_id, "logical-1")
        assert not record.document.performance.ocr_loaded
        assert record.document.original_extracted_text == TEXT
        assert len(fingerprints) == 1
    pipeline.close()
    assert closed == fingerprints
    with pytest.raises(RuntimeError, match="closed"):
        pipeline.extract_one(item)


def test_partial_and_ocr_initialization_failure_isolated(tmp_path):
    digital, scanned, mixed = (tmp_path / f"{name}.pdf" for name in ("digital", "scan", "mixed"))
    digital_pdf(digital)
    raster().save(scanned, resolution=144)
    mixed_pdf(mixed, digital, scanned)
    # A separate OCR root deliberately contains no model files.
    with OCRService(root=tmp_path / "missing-model-root") as ocr:
        with ExtractionPipeline(tmp_path / "out", router=FileRouter(ocr),
                                router_policy_id="integration-missing-model-root-v1") as pipeline:
            manifest = pipeline.extract_batch([Source(mixed, "partial"), Source(scanned, "unresolved"),
                                               Source(digital, "digital")])
            assert manifest.counts == dict(successful=1, partial=1, failed=1, skipped=0, unsupported=0)
            partial = pipeline.load_document(manifest.run_id, "partial").document
            assert partial.original_extracted_text == TEXT and partial.errors
            failed = pipeline.load_document(manifest.run_id, "unresolved").document
            assert not failed.original_extracted_text and failed.ocr_required
            assert any("Missing local OCR artifact" in error for error in failed.errors)


def test_mixed_failures_preserve_diagnostics_and_continue(tmp_path, monkeypatch):
    unsupported, empty, corrupt, rtf, good = (tmp_path / name for name in (
        "unknown.xyz", "empty.txt", "corrupt.pdf", "conversion.rtf", "good.txt"))
    unsupported.write_bytes(b"\x00\xff\x00\xff")
    empty.touch()
    corrupt.write_bytes(b"%PDF-1.7\ninvalid")
    rtf.write_text(r"{\rtf1\ansi Synthetic}", encoding="ascii")
    good.write_text(TEXT, encoding="utf-8")
    monkeypatch.setattr(rtf_extractor, "convert_via_libreoffice",
                        lambda *a, **k: (None, None, "Synthetic conversion failure"))
    with ExtractionPipeline(tmp_path / "out") as pipeline:
        paths = [tmp_path / "missing.pdf", unsupported, empty, corrupt, rtf, good]
        manifest = pipeline.extract_batch([Source(path, path.stem) for path in paths])
        assert [entry.outcome for entry in manifest.entries] == [
            "skipped", "unsupported", "failed", "failed", "failed", "successful"]
        assert manifest.entries[0].failure_code == "missing_source"
        assert pipeline.load_document(manifest.run_id, "conversion").document.errors
        assert pipeline.load_document(manifest.run_id, "empty").document.extraction_status == "empty"


def test_real_password_protected_pdf(tmp_path):
    with ExtractionPipeline(tmp_path / "out") as pipeline:
        manifest = pipeline.extract_one(Source(encrypted_pdf(tmp_path), "locked"))
        assert manifest.counts["failed"] == 1
        record = pipeline.load_document(manifest.run_id, "locked")
        assert record.document.extraction_status == "encrypted"
        assert not record.document.original_extracted_text


def test_input_errors_before_checkpoint(tmp_path):
    store = tmp_path / "out"
    with ExtractionPipeline(store) as pipeline:
        with pytest.raises(ValueError, match="at least one"):
            pipeline.extract_batch([])
        with pytest.raises(ValidationError):
            pipeline.extract_one(Source(tmp_path / "file.txt", "../bad"))
        with pytest.raises(StorageError, match="Duplicate"):
            pipeline.extract_batch([Source(tmp_path / name, "same") for name in ("one.txt", "two.txt")])
        with pytest.raises(ValidationError):
            pipeline.extract_one(Source(tmp_path / "file.txt"), run_id="../bad")
    assert not store.exists()


def test_interrupted_checkpoint_resumes_and_tampering_stops(tmp_path, monkeypatch):
    source = tmp_path / "source.txt"
    source.write_text(TEXT, encoding="utf8")
    item = Source(source, "source")
    output = tmp_path / "out"
    atomic = extraction._atomic_write

    def interrupt(path, payload, *, replace):
        if replace:
            raise KeyboardInterrupt
        atomic(path, payload, replace=replace)

    with monkeypatch.context() as patch, ExtractionPipeline(output) as pipeline:
        patch.setattr(extraction, "_atomic_write", interrupt)
        with pytest.raises(KeyboardInterrupt):
            pipeline.extract_one(item, run_id=RUN)
    with ExtractionPipeline(output) as pipeline:
        monkeypatch.setattr(FileRouter, "extract", lambda *a, **k: pytest.fail("Artifact should be recovered"))
        recovered = pipeline.extract_one(item, run_id=RUN)
        assert recovered.counts["successful"] == 1
        artifact = output / recovered.entries[0].output_path
        assert pipeline.load_document(RUN, "source").document.original_extracted_text == TEXT
        artifact.write_bytes(artifact.read_bytes() + b"\n")
        with pytest.raises(StorageError, match="checkpoint"):
            pipeline.load_document(RUN, "source")
        with pytest.raises(StorageError, match="checkpoint"):
            pipeline.extract_one(item, run_id=RUN)


def test_document_write_failure_does_not_stop_batch(tmp_path, monkeypatch):
    sources = []
    for name in ("first", "second"):
        path = tmp_path / (name+".txt")
        path.write_text(TEXT, encoding="utf8")
        sources.append(Source(path, name))
    atomic = extraction._atomic_write
    failed = False

    def fail_first_document(path, payload, *, replace):
        nonlocal failed
        if path.parent.parent.name == "documents" and not failed:
            failed = True
            raise OSError("Synthetic disk issue")
        atomic(path, payload, replace=replace)

    monkeypatch.setattr(extraction, "_atomic_write", fail_first_document)
    with ExtractionPipeline(tmp_path / "out") as pipeline:
        manifest = pipeline.extract_batch(sources)
        assert [entry.outcome for entry in manifest.entries] == ["failed", "successful"]
        assert manifest.entries[0].failure_code == "write_error"


def cli(*args):
    return subprocess.run([sys.executable, "-m", "scripts.run_extraction", *map(str, args)],
                          cwd=ROOT, capture_output=True, text=True, timeout=45)


def test_cli_counts_privacy_and_resume(tmp_path):
    path = tmp_path / "fictional-private-name.txt"
    path.write_text("fictional@example.invalid\n555-0100", encoding="utf8")
    first = cli("--output-dir", tmp_path / "out", "--doc-id", "first", path)
    assert first.returncode == 0 and not first.stderr
    run = json.loads(first.stdout)
    assert run["counts"]["successful"] == 1
    args = ("--output-dir", tmp_path / "out", "--doc-id", "first", "--doc-id", "missing",
            path, tmp_path / "missing.txt")
    second = cli(*args)
    assert second.returncode == 1 and not second.stderr
    summary = json.loads(second.stdout)
    assert summary["counts"] == dict(successful=1, partial=0, failed=0, skipped=1, unsupported=0)
    third = cli("--run-id", summary["run_id"], *args)
    assert third.returncode == 1 and json.loads(third.stdout) == summary
    for result in (first, second, third):
        assert not any(value in result.stdout + result.stderr for value in (
            "fictional-private-name", "fictional@example.invalid", "555-0100", str(tmp_path)))


@pytest.mark.parametrize("extra", [("--doc-id", "../private-id"), ("--run-id", "../private-id"), ("--private-id",)])
def test_cli_redacts_invalid_arguments(tmp_path, extra):
    result = cli("--output-dir", tmp_path / "out", tmp_path / "sample.txt", *extra)
    assert result.returncode == 2 and not result.stdout
    assert "private-id" not in result.stderr and str(tmp_path) not in result.stderr
    assert json.loads(result.stderr)["error"] in {"invalid_arguments", "invalid_identity_or_configuration"}


def test_cli_rejects_nonobject_manifest_without_traceback(tmp_path):
    source = tmp_path / "fictional-private-source.txt"
    source.write_text("Synthetic", encoding="utf8")
    directory = tmp_path / "out" / "manifests"
    directory.mkdir(parents=True)
    manifest = directory / (RUN + ".json")
    manifest.write_text("[]", encoding="utf8")
    result = cli("--output-dir", tmp_path / "out", "--run-id", RUN, source)
    assert result.returncode == 2 and not result.stdout
    assert json.loads(result.stderr) == {"error": "run_rejected_or_storage_unavailable"}
    assert manifest.read_text(encoding="utf8") == "[]"
