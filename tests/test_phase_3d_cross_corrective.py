"""Cross-phase regression tests for persisted identity and converter ownership."""

from contextlib import suppress
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import psutil
import pytest
from pydantic import ValidationError

from scripts.synthetic_pipeline_fixtures import raster
from src import converter_process
from src.evaluation.fixtures import GenerationError, generate_corpus, verify_corpus
from src.evaluation.fixtures import rendering
from src.extraction import doc_extractor
from src.extraction.file_router import FileRouter
from src.extraction.ocr import OCRService
from src.extraction.txt_extractor import TxtExtractor
from src.pipeline import ExtractionPipeline, Source
from src.storage import extraction
from src.storage.extraction import StorageError


RUN = "c" * 32


def snapshot(path):
    return {item.relative_to(path): item.read_bytes() for item in path.rglob("*") if item.is_file()}


def interrupted_batch(pipeline, sources, monkeypatch):
    write = extraction._atomic_write

    def stop_after_first(path, payload, *, replace):
        write(path, payload, replace=replace)
        if replace:
            raise KeyboardInterrupt

    with monkeypatch.context() as scoped:
        scoped.setattr(extraction, "_atomic_write", stop_after_first)
        with pytest.raises(KeyboardInterrupt):
            pipeline.extract_batch(sources, run_id=RUN)


class TextPolicy(OCRService):
    def __init__(self, text):
        super().__init__()
        self.text = text

    def read(self, image, page, assembler, warnings, transform, system, *, embedded=False):
        assembler.add_block(self.text, block_type="ocr_line", page_number=page.page_number,
                            extraction_method="PaddleOCR")
        page.ocr_status = "success"


def test_stock_injected_ocr_policy_is_required_and_bound(tmp_path, monkeypatch):
    image = tmp_path / "source.png"
    raster().save(image)
    inputs = [Source(image, "one"), Source(image, "two")]
    output = tmp_path / "results"
    with TextPolicy("Policy A") as old, TextPolicy("Policy B") as new:
        with pytest.raises(StorageError, match="explicit router policy ID"):
            ExtractionPipeline(output, router=FileRouter(old))
        with pytest.raises(ValidationError):
            ExtractionPipeline(output, router=FileRouter(old), router_policy_id="../invalid")
        assert not output.exists()
        with ExtractionPipeline(output, router=FileRouter(old), router_policy_id="a-v1") as pipeline:
            interrupted_batch(pipeline, inputs, monkeypatch)
        before = snapshot(output)
        with ExtractionPipeline(output, router=FileRouter(new), router_policy_id="b-v1") as pipeline:
            with pytest.raises(StorageError, match="version differs"):
                pipeline.extract_batch(inputs, run_id=RUN)
        assert snapshot(output) == before
        with TextPolicy("Policy A") as replacement:
            with ExtractionPipeline(output, router=FileRouter(replacement), router_policy_id="a-v1") as pipeline:
                assert pipeline.extract_batch(inputs, run_id=RUN).counts["successful"] == 2
                assert pipeline.load_document(RUN, "two").document.original_extracted_text == "Policy A"
            assert not replacement._closed
        assert not old._closed and not new._closed


def test_injected_extractor_bindings_are_copied_and_require_policy(tmp_path):
    supplied = {"txt": TxtExtractor()}
    router = FileRouter(extractors=supplied)
    supplied.clear()
    try:
        with pytest.raises(StorageError, match="explicit router policy ID"):
            ExtractionPipeline(tmp_path, router=router)
        sample = tmp_path / "test.txt"
        sample.write_text("Synthetic content", encoding="utf-8")
        with ExtractionPipeline(tmp_path / "results", router=router, router_policy_id="custom-text-v1") as pipeline:
            run = pipeline.extract_one(Source(sample, "test"))
            assert pipeline.load_document(run.run_id, "test").document.original_extracted_text == "Synthetic content"
        assert not router.ocr._closed
    finally:
        router.ocr.close()


@pytest.mark.parametrize("change", ["settings", "limits", "root", "loaded-model"])
def test_configuration_drift_fails_before_new_output(tmp_path, change):
    sample = tmp_path / "test.txt"
    sample.write_text("Synthetic", encoding="utf-8")
    output = tmp_path / "results"
    with OCRService() as service, ExtractionPipeline(
        output, router=FileRouter(service), router_policy_id="default-settings-control-v1",
    ) as pipeline:
        if change == "settings":
            service.settings = service.settings.model_copy(update={"cpu_threads": 1})
        elif change == "limits":
            service.limits["max_pages"] = 1
        elif change == "root":
            service.root = tmp_path
        else:
            service.loaded_model_identity = (service.root, "en", 1, "0" * 64)
        with pytest.raises(StorageError, match="configuration changed"):
            pipeline.extract_one(Source(sample))
    assert not output.exists()


def test_configuration_change_during_extraction_cannot_publish(tmp_path):
    class ChangesLimits(TxtExtractor):
        def extract(self, path, document_id=None):
            result = super().extract(path, document_id)
            service.limits["max_pages"] = 1
            return result

    path = tmp_path / "control.txt"
    path.write_text("Synthetic", encoding="utf-8")
    output = tmp_path / "results"
    with OCRService() as service, ExtractionPipeline(
        output, router=FileRouter(service, extractors={"txt": ChangesLimits()}), router_policy_id="fault-control-v1",
    ) as pipeline:
        with pytest.raises(StorageError, match="configuration changed"):
            pipeline.extract_one(Source(path, "test"), run_id=RUN)
    manifest = json.loads((output / "manifests" / f"{RUN}.json").read_bytes())
    assert manifest["entries"][0]["outcome"] is None and manifest["completed_at"] is None
    assert not list((output / "documents" / RUN).glob("*.json"))


def test_catalog_edit_rejects_resume_without_changing_checkpoint(tmp_path, monkeypatch):
    config = tmp_path / "configs"
    config.mkdir()
    catalog = config / "ocr_models.json"
    shutil.copyfile(Path("configs") / catalog.name, catalog)
    inputs = []
    for index in (1, 2):
        item = tmp_path / f"{index}.txt"
        item.write_text("Synthetic", encoding="utf-8")
        inputs.append(Source(item, str(index)))
    output = tmp_path / "results"
    with OCRService(root=tmp_path) as service, ExtractionPipeline(
        output, router=FileRouter(service), router_policy_id="catalog-control-v1",
    ) as pipeline:
        interrupted_batch(pipeline, inputs, monkeypatch)
        before = snapshot(output)
        with catalog.open("ab") as stream:
            stream.write(b"\n")
        with pytest.raises(StorageError, match="configuration changed"):
            pipeline.extract_batch(inputs, run_id=RUN)
    assert snapshot(output) == before


@pytest.fixture
def installed_fixture_doc(tmp_path):
    """Generate genuine OLE bytes without using any private corpus."""
    from docx import Document

    origin = tmp_path / "synthetic.docx"
    doc = Document()
    doc.add_paragraph("Synthetic Engineer")
    doc.save(origin)
    result = rendering._convert_local(origin, "doc:MS Word 97", tmp_path / "profile")
    payload = result.read_bytes()
    assert payload.startswith(bytes.fromhex("d0cf11e0a1b11ae1"))
    return payload


@pytest.mark.parametrize("request_change", ["suffix", "bytes", "logical-id", "order"])
def test_resume_rejects_route_or_identity_change(tmp_path, request_change, monkeypatch):
    first = tmp_path / "source.txt"
    first.write_text("Synthetic", encoding="utf-8")
    second = tmp_path / "pending.doc"
    # The OLE header alone is enough to select the production Word route; the checkpoint prevents conversion.
    second.write_bytes(bytes.fromhex("d0cf11e0a1b11ae1") + b"synthetic")
    inputs = [Source(first, "first"), Source(second, "pending")]
    output = tmp_path / "results"
    with ExtractionPipeline(output) as pipeline:
        interrupted_batch(pipeline, inputs, monkeypatch)
        before = snapshot(output)
        if request_change == "suffix":
            renamed = tmp_path / "pending.bin"
            shutil.copyfile(second, renamed)
            inputs[-1] = Source(renamed, "pending")
        elif request_change == "bytes":
            second.write_bytes(b"New bytes")
        elif request_change == "logical-id":
            inputs[-1] = Source(second, "replacement")
        else:
            inputs.reverse()
        with pytest.raises(StorageError, match="version differs"):
            pipeline.extract_batch(inputs, run_id=RUN)
    assert snapshot(output) == before


def test_cli_rejects_genuine_pending_doc_renamed_to_bin(tmp_path, installed_fixture_doc, monkeypatch):
    first = tmp_path / "source.txt"
    first.write_text("Synthetic", encoding="utf-8")
    old = tmp_path / "pending.doc"
    new = tmp_path / "pending.bin"
    old.write_bytes(installed_fixture_doc)
    new.write_bytes(installed_fixture_doc)
    output = tmp_path / "results"
    with ExtractionPipeline(output) as pipeline:
        interrupted_batch(pipeline, [Source(first, "first"), Source(old, "pending")], monkeypatch)
    before = snapshot(output)
    completed = subprocess.run(
        [sys.executable, "-m", "scripts.run_extraction", "--output-dir", str(output),
         "--run-id", RUN, "--doc-id", "first", "--doc-id", "pending", str(first), str(new)],
        capture_output=True, text=True, timeout=15,
    )
    assert completed.returncode == 2 and completed.stdout == ""
    assert json.loads(completed.stderr) == {"error": "run_rejected_or_storage_unavailable"}
    assert snapshot(output) == before
    with ExtractionPipeline(output) as pipeline:
        run = pipeline.extract_batch([Source(first, "first"), Source(old, "pending")], run_id=RUN)
        assert run.counts["successful"] == 2
        assert "Synthetic Engineer" in pipeline.load_document(RUN, "pending").document.original_extracted_text


@pytest.mark.parametrize(("original", "relocated"), [("original.txt", "relocated.TXT"),
                                                      ("original.JPG", "relocated.jpeg")])
def test_builtin_alias_or_extension_case_preserves_completed_run(tmp_path, original, relocated):
    path = tmp_path / original
    other = tmp_path / relocated
    if original.endswith(".txt"):
        path.write_text("Synthetic", encoding="utf-8")
    else:
        raster().save(path, format="JPEG")
    shutil.copyfile(path, other)
    output = tmp_path / "results"
    with ExtractionPipeline(output) as pipeline:
        first = pipeline.extract_one(Source(path, "sample"), run_id=RUN)
        assert first.counts["successful"] == 1
        before = snapshot(output)
        assert pipeline.extract_one(Source(other, "sample"), run_id=RUN) == first
    assert snapshot(output) == before


def test_completed_run_rejects_different_route_and_remains_readable(tmp_path):
    original = tmp_path / "source.txt"
    alias = tmp_path / "alias.bin"
    original.write_text("Synthetic", encoding="utf-8")
    shutil.copyfile(original, alias)
    with ExtractionPipeline(tmp_path / "results") as pipeline:
        pipeline.extract_one(Source(original, "sample"), run_id=RUN)
        before = snapshot(tmp_path / "results")
        with pytest.raises(StorageError, match="version differs"):
            pipeline.extract_one(Source(alias, "sample"), run_id=RUN)
        assert pipeline.load_document(RUN, "sample").document.original_extracted_text == "Synthetic"
    assert snapshot(tmp_path / "results") == before


def _alive(process):
    try:
        return process.is_running() and process.status() != psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return False


@pytest.mark.parametrize("wrapper", ["production", "fixtures"])
def test_failed_launcher_cleans_child_even_after_exit(tmp_path, monkeypatch, wrapper):
    source = tmp_path / "source.rtf"
    source.write_bytes(b"{\\rtf1\\ansi Synthetic}")
    original = source.read_bytes()
    pidfile = tmp_path / "owned.pid"
    command = (
        "import subprocess,sys; from pathlib import Path; "
        "child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(25)'],"
        "stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL); "
        "Path(sys.argv[1]).write_text(str(child.pid)); sys.exit(7)"
    )
    real_popen = subprocess.Popen
    unrelated = real_popen([sys.executable, "-c", "import time; time.sleep(25)"])

    def substitute(args, **kwargs):
        assert "--headless" in args
        return real_popen([sys.executable, "-c", command, str(pidfile)], **kwargs)

    monkeypatch.setattr(converter_process.subprocess, "Popen", substitute)
    try:
        if wrapper == "fixtures":
            output = tmp_path / "fixture-output"
            with pytest.raises(GenerationError, match="^legacy_doc_conversion_failed$"):
                generate_corpus(output)
            assert verify_corpus(output).issues[0].code == "missing_manifest"
            assert not list(tmp_path.glob(".fixture-build-*"))
        else:
            owned = tmp_path / "owned"
            owned.mkdir()
            monkeypatch.setattr(doc_extractor.tempfile, "tempdir", str(owned))
            target, work, error = doc_extractor.convert_via_libreoffice(source)
            assert target is work is None and "exit 7" in error
            assert not list(owned.iterdir())
        pid = int(pidfile.read_text())
        assert not psutil.pid_exists(pid) or not _alive(psutil.Process(pid))
        assert unrelated.poll() is None and source.read_bytes() == original
    finally:
        if pidfile.exists():
            with suppress(psutil.NoSuchProcess):
                child = psutil.Process(int(pidfile.read_text()))
                if _alive(child):
                    child.kill()
        unrelated.kill()
        unrelated.wait(timeout=5)


@pytest.mark.skipif(os.name != "nt", reason="Windows job registration failure")
def test_registration_failure_terminates_suspended_launcher(tmp_path, monkeypatch):
    launched = []
    marker = tmp_path / "ran"
    real_popen = subprocess.Popen

    def remember(*args, **kwargs):
        process = real_popen(*args, **kwargs)
        launched.append(process)
        return process

    def refuse(self, process):
        assert process.poll() is None
        raise OSError("controlled registration refusal")

    monkeypatch.setattr(converter_process.subprocess, "Popen", remember)
    monkeypatch.setattr(converter_process._WindowsJob, "assign", refuse)
    command = [sys.executable, "-c", "from pathlib import Path; import sys; Path(sys.argv[1]).touch()",
               str(marker)]
    with pytest.raises(OSError, match="controlled registration refusal"):
        converter_process.wait_for_owned_converter(command, 5, stderr=subprocess.DEVNULL)
    assert launched[0].poll() is not None and not marker.exists()


def test_nonexistent_launcher_fails_without_leaving_profile(tmp_path, monkeypatch):
    source = tmp_path / "source.rtf"
    source.write_bytes(b"{\\rtf1 Synthetic}")
    owned = tmp_path / "owned"
    owned.mkdir()
    executable = owned / "missing-soffice"
    monkeypatch.setattr(doc_extractor.tempfile, "tempdir", str(owned))
    monkeypatch.setattr(doc_extractor, "find_soffice", lambda: str(executable))
    converted, directory, error = doc_extractor.convert_via_libreoffice(source)
    assert converted is directory is None and "execution error" in error
    assert not list(owned.iterdir())
    with pytest.raises(GenerationError, match="^legacy_doc_conversion_failed$"):
        rendering._run_conversion([str(executable)], timeout=5)
