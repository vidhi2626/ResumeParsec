"""Corrective integration tests for Phase 3D.3 audit findings."""

from contextlib import suppress
from pathlib import Path
from time import monotonic, sleep
import codecs
import json
import os
import subprocess
import sys

import psutil
from pydantic import ValidationError
import pytest

from src.extraction import doc_extractor, ocr as ocr_module
from src.extraction.file_router import FileRouter
from src.pipeline import ExtractionPipeline, Source
from src.schemas.extraction_storage import RunEntry
from src.storage import extraction
from src.storage.extraction import StorageError


RUN = "b" * 32


@pytest.mark.parametrize("payload", [b"["*1200 + b"0" + b"]"*1200, b"{", b"[]",
                                     b'{"counts":{},"entries":[["private-marker"]]}'])
def test_malformed_checkpoint_is_categorical_in_api_and_cli(tmp_path, payload, monkeypatch):
    filename = tmp_path / "private-audit-source.txt"
    filename.write_text("Synthetic", encoding="utf-8")
    root = tmp_path / "out"
    path = root / "manifests" / f"{RUN}.json"
    path.parent.mkdir(parents=True)
    path.write_bytes(payload)

    def unexpected(*args, **kwargs):
        pytest.fail("A rejected checkpoint must not extract a source.")

    monkeypatch.setattr(FileRouter, "extract", unexpected)
    with ExtractionPipeline(root) as pipeline, pytest.raises(StorageError, match="unreadable or invalid"):
        pipeline.extract_one(Source(filename), run_id=RUN)
    assert not (root / "documents").exists()
    command = [sys.executable, "-m", "scripts.run_extraction", "--output-dir", str(root),
               "--run-id", RUN, str(filename)]
    result = subprocess.run(command, capture_output=True, text=True, timeout=15)
    assert result.returncode == 2 and result.stdout == ""
    assert json.loads(result.stderr) == {"error": "run_rejected_or_storage_unavailable"}
    assert path.read_bytes() == payload and not (root / "documents").exists()


def test_large_checkpoint_and_byte_boundary_with_verified_artifact(tmp_path, monkeypatch):
    filename = tmp_path / "sample.txt"
    filename.write_text("Synthetic", encoding="utf-8")
    root = tmp_path / "out"
    with ExtractionPipeline(root) as pipeline:
        manifest = pipeline.extract_one(Source(filename, "verified"), run_id=RUN)
        manifest.completed_at = manifest.duration_seconds = None
        manifest.entries.extend(RunEntry(document_id=f"pending-{i}") for i in range(2717))
        assert len(manifest.entries) == 2718
        wire = extraction._manifest_bytes(manifest)
        path = root / "manifests" / f"{RUN}.json"
        path.write_bytes(wire)
        monkeypatch.setattr(extraction, "MAX_MANIFEST_BYTES", len(wire))
        assert pipeline.load_verified_artifact(RUN, "verified").record.document.original_extracted_text == "Synthetic"
        monkeypatch.setattr(extraction, "MAX_MANIFEST_BYTES", len(wire)-1)
        with pytest.raises(StorageError, match="unreadable or invalid"):
            pipeline.load_document(RUN, "verified")
        assert path.read_bytes() == wire


def test_deep_stored_document_already_fails_categorically(tmp_path):
    filename = tmp_path / "sample.txt"
    filename.write_text("Synthetic", encoding="utf-8")
    root = tmp_path / "out"
    with ExtractionPipeline(root) as pipeline:
        manifest = pipeline.extract_one(Source(filename, "verified"), run_id=RUN)
        path = root / manifest.entries[0].output_path
        path.write_bytes(b'{"document":' + b"["*1200 + b"0" + b"]"*1200 + b"}")
        with pytest.raises(StorageError, match="corrupt or mismatched"):
            pipeline.load_document(RUN, "verified")


class CustomRouter(FileRouter):
    def __init__(self, policy):
        super().__init__()
        self.policy = policy

    def extract(self, path, document_id=None):
        document = super().extract(path, document_id)
        text = self.policy
        block = document.blocks[0].model_copy(update={"text": text, "char_end": len(text)})
        return document.model_copy(update={"original_extracted_text": text, "blocks": [block]})


def test_policy_bound_interruption_resume_and_verified_historical_read(tmp_path, monkeypatch):
    inputs = []
    for label in ("first", "second"):
        path = tmp_path / f"{label}.txt"
        path.write_text("Synthetic", encoding="utf-8")
        inputs.append(Source(path, label))
    root = tmp_path / "out"
    original_write = extraction._atomic_write
    router = CustomRouter("Original policy")
    changed = CustomRouter("Changed policy")

    def interrupt(path, payload, *, replace):
        if replace:
            raise KeyboardInterrupt
        return original_write(path, payload, replace=replace)

    try:
        with pytest.raises(StorageError, match="explicit router policy ID"):
            ExtractionPipeline(root, router=router)
        with pytest.raises(ValidationError):
            ExtractionPipeline(root, router=router, router_policy_id="../policy")
        with monkeypatch.context() as scoped:
            scoped.setattr(extraction, "_atomic_write", interrupt)
            with ExtractionPipeline(root, router=router, router_policy_id="policy-v1") as pipeline:
                with pytest.raises(KeyboardInterrupt):
                    pipeline.extract_batch(inputs, run_id=RUN)
        checkpoint = root / "manifests" / f"{RUN}.json"
        published = next((root / "documents" / RUN).glob("*.json"))
        before = checkpoint.read_bytes(), published.read_bytes()
        with ExtractionPipeline(root, router=changed, router_policy_id="policy-v2") as pipeline:
            with pytest.raises(StorageError, match="version differs"):
                pipeline.extract_batch(inputs, run_id=RUN)
        assert before == (checkpoint.read_bytes(), published.read_bytes())
        assert not router.ocr._closed and not changed.ocr._closed
        inherited = CustomRouter("Original policy")
        try:
            with ExtractionPipeline(root, router=inherited, router_policy_id="policy-v1") as pipeline:
                assert pipeline.extract_batch(inputs, run_id=RUN).counts["successful"] == 2
                assert pipeline.load_document(RUN, "second").document.original_extracted_text == "Original policy"
        finally:
            inherited.ocr.close()
        with ExtractionPipeline(root) as pipeline:
            assert pipeline.load_document(RUN, "first").document.original_extracted_text == "Original policy"
            with pytest.raises(StorageError, match="version differs"):
                pipeline.extract_batch(inputs, run_id=RUN)
    finally:
        router.ocr.close()
        changed.ocr.close()


def test_router_policy_fingerprint_is_process_stable(tmp_path):
    code = """
from pathlib import Path
import sys
from src.pipeline import ExtractionPipeline
from src.extraction.file_router import FileRouter
class AuditRouter(FileRouter):
    pass
router = AuditRouter()
with ExtractionPipeline(Path(sys.argv[1]), router=router, router_policy_id=sys.argv[2]) as pipe:
    print(pipe._store.version.configuration_sha256)
router.ocr.close()
"""
    def version(policy_id):
        return subprocess.check_output([sys.executable, "-c", code, str(tmp_path), policy_id],
                                       text=True, timeout=20).strip()
    assert version("fixed-v1") == version("fixed-v1") != version("fixed-v2")


@pytest.mark.parametrize(("decoded", "encoding", "bom", "expected_offsets"), [
    ("One\r\nTwo\r\n", "utf-8", b"", [0, 5]),
    ("One\n\nTwo", "utf-8", b"", [0, 5]),
    (" One \r\n\r  Two\t \n\nThree\r", "utf-8", b"", [0, 8, 17]),
    (" \t\r\n\n\r ", "utf-8", b"", []),
    ("", "utf-8", b"", []),
    ("Cafe\u0301\t\u6771\u4eac\r\n", "utf-8", codecs.BOM_UTF8, [0]),
    ("\u6771\u4eac\r\n\rCaf\u00e9", "utf-16-le", codecs.BOM_UTF16_LE, [0, 5]),
    ("  Caf\u00e9\n", "utf-16-be", codecs.BOM_UTF16_BE, [0]),
    ("\u00c9tude\r\n", "cp1252", b"", [0]),
])
def test_txt_round_trips_exact_decoded_text_and_offsets(tmp_path, decoded, encoding, bom, expected_offsets):
    path = tmp_path / "fixture.txt"
    path.write_bytes(bom + decoded.encode(encoding))
    with ExtractionPipeline(tmp_path / "out") as pipeline:
        manifest = pipeline.extract_one(Source(path, "sample"))
        document = pipeline.load_document(manifest.run_id, "sample").document
        assert document.original_extracted_text == decoded
        assert [block.char_start for block in document.blocks] == expected_offsets
        assert all(decoded[b.char_start:b.char_end] == b.text for b in document.blocks)
        assert document.extraction_status == ("success" if expected_offsets else "empty")
        assert manifest.entries[0].outcome == ("successful" if expected_offsets else "failed")


@pytest.mark.parametrize("interruption", [KeyboardInterrupt, RuntimeError])
def test_converter_wait_cleans_owned_tree_preserves_exception_and_resumes(tmp_path, monkeypatch, interruption):
    filepath = tmp_path / "sample.rtf"
    original = b"{\\rtf1\\ansi Synthetic Engineer}"
    filepath.write_bytes(original)
    storage = tmp_path / "out"
    working = tmp_path / "owned"
    working.mkdir()
    pidfile = tmp_path / "descendants"
    started = []
    descendants = []
    real_popen = subprocess.Popen
    unrelated = real_popen([sys.executable, "-c", "import time;time.sleep(30)"])
    second = (
        "import os,pathlib,subprocess,sys; "
        "child=subprocess.Popen([sys.executable,'-c','import time;time.sleep(30)']); "
        "pathlib.Path(sys.argv[1]).write_text(f'{os.getpid()} {child.pid}'); child.wait()"
    )
    first = "import subprocess,sys; subprocess.Popen([sys.executable,'-c',sys.argv[1],sys.argv[2]]).wait()"
    cancellation = interruption("synthetic converter wait failure")

    class InterruptedProcess:
        def __init__(self, args, **kwargs):
            destination = Path(args[args.index("--outdir")+1])
            (destination / "sample.docx").write_bytes(b"partial output")
            assert (destination.parent / "lo_profile/user/registrymodifications.xcu").is_file()
            self.handle = real_popen([sys.executable, "-c", first, second, str(pidfile)], **kwargs)
            started.append(self.handle)
            self.injected = False

        def __getattr__(self, field):
            return getattr(self.handle, field)

        def wait(self, timeout):
            if self.injected:
                return self.handle.wait(timeout=timeout)
            self.injected = True
            deadline = monotonic()+8
            pids = []
            while len(pids) != 2:
                assert monotonic() < deadline
                if pidfile.exists():
                    pids = pidfile.read_text().split()
                sleep(.02)
            descendants.extend(psutil.Process(int(pid)) for pid in pids)
            raise cancellation

    try:
        with monkeypatch.context() as scoped:
            scoped.setattr(doc_extractor.tempfile, "tempdir", str(working))
            scoped.setattr(doc_extractor.subprocess, "Popen", InterruptedProcess)
            if interruption is KeyboardInterrupt:
                with ExtractionPipeline(storage) as pipeline, pytest.raises(KeyboardInterrupt) as caught:
                    pipeline.extract_one(Source(filepath, "sample"), run_id=RUN)
            else:
                with pytest.raises(RuntimeError) as caught:
                    doc_extractor.convert_via_libreoffice(filepath)
            assert caught.value is cancellation
        assert started[0].poll() is not None and len(descendants) == 2
        for item in descendants:
            try:
                assert not item.is_running() or item.status() == psutil.STATUS_ZOMBIE
            except psutil.NoSuchProcess:
                # Exit between the existence and status queries also confirms termination.
                continue
        assert unrelated.poll() is None
        assert not list(working.iterdir())
        if interruption is KeyboardInterrupt:
            checkpoint = json.loads((storage / "manifests" / f"{RUN}.json").read_bytes())
            assert checkpoint["completed_at"] is None and checkpoint["entries"][0]["outcome"] is None
            assert not list((storage / "documents" / RUN).glob("*.json"))
            with ExtractionPipeline(storage) as pipeline:
                assert pipeline.extract_one(Source(filepath, "sample"), run_id=RUN).counts["successful"] == 1
                assert "Synthetic Engineer" in pipeline.load_document(RUN, "sample").document.original_extracted_text
        assert filepath.read_bytes() == original
    finally:
        for item in reversed(descendants):
            with suppress(psutil.NoSuchProcess):
                if item.is_running():
                    item.kill()
        for proc in [*started, unrelated]:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=5)


def test_converter_timeout_removes_temporary_profile(tmp_path, monkeypatch):
    path = tmp_path / "file.rtf"
    path.write_bytes(b"{\\rtf1 test}")
    work = tmp_path / "owned"
    work.mkdir()
    monkeypatch.setattr(doc_extractor.tempfile, "tempdir", str(work))
    real_popen = subprocess.Popen
    children = []

    def controlled(cmd, **kwargs):
        process = real_popen([sys.executable, "-c", "import time;time.sleep(15)"], **kwargs)
        children.append(process)
        return process

    monkeypatch.setattr(doc_extractor.subprocess, "Popen", controlled)
    converted, directory, error = doc_extractor.convert_via_libreoffice(path, timeout_seconds=1)
    assert converted is None and directory is None and "timed out" in error
    assert children[0].poll() is not None and not list(work.iterdir())


def test_ocr_keeps_host_environment_with_real_local_model(tmp_path):
    parent = {name: os.environ.get(name) for name in ("HF_HUB_OFFLINE", "PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK")}
    source = """
import os,sys
from pathlib import Path
from scripts.synthetic_pipeline_fixtures import raster
from src.extraction.ocr import OCRService
keys = "HF_HUB_OFFLINE", "PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"
for key in keys:
    os.environ.pop(key, None)
def guard(name,args):
    if name in {"socket.connect","socket.getaddrinfo","socket.sendto","socket.gethostbyname"}:
        raise RuntimeError("Unexpected network access")
sys.addaudithook(guard)
a,b=OCRService(),OCRService()
try:
    assert any(text == "Synthetic Engineer" for text,*_ in a.predict(raster()))
    assert all(key not in os.environ for key in keys)
    os.environ[keys[0]]="0"
    os.environ[keys[1]]="False"
    assert any(text == "Synthetic Engineer" for text,*_ in b.predict(raster()))
    a.close()
    assert any(text == "Synthetic Engineer" for text,*_ in b.predict(raster()))
finally:
    a.close()
    b.close()
assert [os.environ.get(key) for key in keys]==["0","False"]
assert not a.loaded and not b.loaded
"""
    child = subprocess.run([sys.executable, "-c", source], capture_output=True, text=True, timeout=60)
    assert child.returncode == 0, child.stderr
    assert parent == {key: os.environ.get(key) for key in parent}


def test_ocr_initialization_failure_and_repeated_close_leave_environment(monkeypatch, tmp_path):
    monkeypatch.delenv("HF_HUB_OFFLINE", raising=False)
    monkeypatch.setenv("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "False")
    from PIL import Image
    service = ocr_module.OCRService(root=tmp_path)
    try:
        for _ in range(2):
            with pytest.raises(FileNotFoundError, match="Missing local OCR artifact"):
                service.predict(Image.new("RGB", (100, 100)))
            assert not service.loaded
    finally:
        service.close()
        service.close()
    assert service._worker is None
    assert "HF_HUB_OFFLINE" not in os.environ
    assert os.environ["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] == "False"
