"""Regression tests for converter diagnostics and current run identity."""

import json
from pathlib import Path
import subprocess
import sys

import pytest

from src import converter_process
from src.evaluation.fixtures import GenerationError, rendering
from src.extraction import doc_extractor
from src.schemas.extraction_storage import PipelineVersion
from src.storage.extraction import ExtractionStore, Source, StorageError


RUN = "4" * 32
TERMINATION = "Owned converter termination could not be confirmed."


def _raise(error):
    raise error


@pytest.mark.parametrize("wrapper", ["production", "fixture"])
def test_converter_oserror_preserves_primary_and_only_known_termination_diagnostic(
    tmp_path, monkeypatch, wrapper,
):
    private = str(tmp_path / "private-source-file")
    primary = PermissionError(13, "private diagnostics", private)
    primary.add_note(private)
    with monkeypatch.context() as patch:
        patch.setattr(doc_extractor, "find_soffice", lambda: "soffice")
        patch.setattr(converter_process.subprocess, "Popen", lambda *a, **k: _raise(primary))
        patch.setattr(converter_process, "_stop", lambda *a: _raise(OSError(private)))
        if wrapper == "production":
            result, directory, error = doc_extractor.convert_via_libreoffice(tmp_path / "stub.doc")
            assert result is directory is None
            assert "LibreOffice execution error" in error and "PermissionError" in error
            assert TERMINATION in error and private not in error
        else:
            with pytest.raises(GenerationError) as caught:
                rendering._run_conversion(["soffice"], 1)
            assert str(caught.value) == "legacy_doc_conversion_failed"
            assert caught.value.__cause__ is primary
            assert caught.value.__notes__ == [TERMINATION]
            assert private not in str(caught.value)
        assert primary.__notes__ == [private, TERMINATION]


def test_timeout_retains_termination_and_bounded_directory_failure(tmp_path, monkeypatch):
    primary = subprocess.TimeoutExpired(["soffice", str(tmp_path / "private")], 1)
    primary.add_note(TERMINATION)
    primary.add_note(str(tmp_path))
    clock, attempts = [], []
    original = converter_process.shutil.rmtree

    def locked(path):
        attempts.append(path)
        error = PermissionError("still locked")
        error.winerror = 33
        raise error

    with monkeypatch.context() as patch:
        patch.setattr(doc_extractor, "find_soffice", lambda: "soffice")
        patch.setattr(doc_extractor.tempfile, "tempdir", str(tmp_path))
        patch.setattr(doc_extractor, "_wait_for_converter", lambda *a: _raise(primary))
        patch.setattr(converter_process.shutil, "rmtree", locked)
        patch.setattr(converter_process, "sleep", clock.append)
        result, directory, error = doc_extractor.convert_via_libreoffice(tmp_path / "stub.doc", timeout_seconds=1)
    assert result is directory is None
    assert error == f"LibreOffice conversion timed out after 1s. {TERMINATION} {converter_process.DIRECTORY_CLEANUP_NOTE}"
    assert len(attempts) == 7 and len(set(attempts)) == 1
    assert clock == [.005, .010, .020, .040, .080]
    original(attempts[0])


def test_unrelated_timeout_note_does_not_claim_termination_failure(tmp_path, monkeypatch):
    primary = subprocess.TimeoutExpired(["soffice"], 1)
    primary.add_note(str(tmp_path))
    monkeypatch.setattr(doc_extractor, "find_soffice", lambda: "soffice")
    monkeypatch.setattr(doc_extractor, "_wait_for_converter", lambda *a: _raise(primary))
    assert doc_extractor.convert_via_libreoffice(tmp_path / "stub.doc", timeout_seconds=1)[2] == (
        "LibreOffice conversion timed out after 1s."
    )


def test_fresh_execution_rejects_archival_label(tmp_path):
    source = tmp_path / "synthetic.txt"
    source.write_text("Synthetic")
    root = tmp_path / "store"
    version = PipelineVersion(pipeline_version="3D.2", configuration_sha256="f" * 64)
    with ExtractionStore(root, version=version) as store:
        with pytest.raises(StorageError, match="read-only"):
            store.run([Source(source, "sample")], run_id=RUN)
    assert not root.exists()


def test_cli_explicit_version_resume_rejected_without_modifying_checkpoint(tmp_path):
    source = tmp_path / "synthetic.txt"
    source.write_text("Synthetic")
    root = tmp_path / "store"
    version = PipelineVersion(pipeline_version="declared-test-policy", configuration_sha256="f" * 64)
    with ExtractionStore(root, version=version) as store:
        assert store.run([Source(source, "sample")], run_id=RUN).version.pipeline_version == version.pipeline_version
    before = {p: p.read_bytes() for p in root.rglob("*.json")}
    result = subprocess.run(
        [sys.executable, "-m", "scripts.run_extraction", "--output-dir", str(root),
         "--run-id", RUN, "--doc-id", "sample", str(source)],
        capture_output=True, text=True, timeout=25, cwd=Path(__file__).resolve().parents[1],
    )
    assert result.returncode == 2 and not result.stdout
    assert json.loads(result.stderr) == {"error": "run_rejected_or_storage_unavailable"}
    assert {p: p.read_bytes() for p in root.rglob("*.json")} == before
