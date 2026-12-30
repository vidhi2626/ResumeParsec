"""Regression coverage for explicit versions and inherited converter handles."""

from contextlib import suppress
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

import psutil
import pytest
from pydantic import ValidationError

from scripts.generate_evaluation_fixtures import main as fixture_cli
from scripts.synthetic_pipeline_fixtures import raster
from src import converter_process
from src.evaluation.fixtures import GenerationError, generate_corpus, verify_corpus
from src.evaluation.fixtures import rendering
from src.extraction import doc_extractor
from src.extraction.file_router import FileRouter
from src.extraction.ocr import OCRService, OCRSettings
from src.extraction.txt_extractor import TxtExtractor
from src.schemas.extraction_storage import PipelineVersion, RunEntry, RunManifest
from src.storage import extraction
from src.storage.extraction import ExtractionStore, Source, StorageError


RUN = "7" * 32
DECLARED = PipelineVersion(pipeline_version="synthetic-policy-v1", configuration_sha256="f" * 64)


def _checkpoint_after_first(store, items, monkeypatch):
    publisher = extraction._atomic_write

    def interrupt_after_checkpoint(path, payload, *, replace):
        publisher(path, payload, replace=replace)
        if replace:
            raise KeyboardInterrupt

    with monkeypatch.context() as scoped:
        scoped.setattr(extraction, "_atomic_write", interrupt_after_checkpoint)
        with pytest.raises(KeyboardInterrupt):
            store.run(items, run_id=RUN)


def _json_hashes(folder):
    return {f.relative_to(folder): sha256(f.read_bytes()).hexdigest() for f in folder.rglob("*.json")}


@pytest.mark.parametrize("original_enabled", [True, False])
def test_explicit_version_cannot_resume_changed_native_ocr(tmp_path, monkeypatch, original_enabled):
    text = tmp_path / "first.txt"
    text.write_text("Synthetic first checkpoint", encoding="utf-8")
    image = tmp_path / "pending.png"
    raster().save(image)
    inputs = [Source(text, "first"), Source(image, "pending")]
    root = tmp_path / "out"
    with OCRService(settings=OCRSettings(enabled=original_enabled)) as old:
        with ExtractionStore(root, router=FileRouter(old), version=DECLARED,
                             router_policy_id="native-ocr-v1") as store:
            _checkpoint_after_first(store, inputs, monkeypatch)
        assert not old._closed
    before = _json_hashes(root)
    assert len(before) == 2
    with OCRService(settings=OCRSettings(enabled=not original_enabled)) as changed:
        with ExtractionStore(root, router=FileRouter(changed), version=DECLARED,
                             router_policy_id="native-ocr-v1") as store:
            with pytest.raises(StorageError, match="version differs"):
                store.run(inputs, run_id=RUN)
            assert store.load_document(RUN, "first").document.original_extracted_text == "Synthetic first checkpoint"
        assert not changed._closed
    assert _json_hashes(root) == before


def test_matching_explicit_default_version_resumes_implicit_checkpoint(tmp_path, monkeypatch):
    inputs = []
    for name in ("first", "second"):
        path = tmp_path / f"{name}.txt"
        path.write_text(name, encoding="utf-8")
        inputs.append(Source(path, name))
    root = tmp_path / "out"
    with ExtractionStore(root) as implicit:
        runtime = implicit.version
        _checkpoint_after_first(implicit, inputs, monkeypatch)
    with ExtractionStore(root, version=runtime) as matching:
        assert matching.version == runtime
        assert matching.run(inputs, run_id=RUN).counts["successful"] == 2
    prior = _json_hashes(root)
    with ExtractionStore(root, version=DECLARED) as conflicting:
        assert conflicting.version.configuration_sha256 != DECLARED.configuration_sha256
        with pytest.raises(StorageError, match="version differs"):
            conflicting.run(inputs, run_id=RUN)
    assert prior == _json_hashes(root)


@pytest.mark.parametrize("kind", ["subclass", "injected-extractor", "injected-ocr"])
def test_custom_router_version_declaration_remains_additive(tmp_path, kind):
    class Router(FileRouter):
        pass

    item = tmp_path / "control.txt"
    item.write_text("Synthetic", encoding="utf-8")
    with OCRService() as service:
        router = {
            "subclass": lambda: Router(service),
            "injected-extractor": lambda: FileRouter(service, extractors={"txt": TxtExtractor()}),
            "injected-ocr": lambda: FileRouter(service),
        }[kind]()
        root = tmp_path / "out"
        with pytest.raises(StorageError, match="explicit router policy ID"):
            ExtractionStore(root, router=router, version=DECLARED)
        with pytest.raises(ValidationError):
            ExtractionStore(root, router=router, version=DECLARED, router_policy_id="../private")
        with ExtractionStore(root, router=router, version=DECLARED, router_policy_id="documented-v1") as first:
            recorded = first.run([Source(item, "control")], run_id=RUN)
        with ExtractionStore(root, router=router, version=DECLARED, router_policy_id="documented-v1") as second:
            assert recorded == second.run([Source(item, "control")], run_id=RUN)
        assert not service._closed


def test_historical_incomplete_fingerprint_cannot_authorize_execution(tmp_path):
    file = tmp_path / "input.txt"
    file.write_text("Synthetic", encoding="utf-8")
    root = tmp_path / "out"
    checkpoint = root / "manifests" / f"{RUN}.json"
    checkpoint.parent.mkdir(parents=True)
    old = RunManifest(run_id=RUN, version=DECLARED, started_at=datetime.now(timezone.utc),
                      entries=[RunEntry(document_id="input", source_sha256=extraction.digest_file(file))])
    checkpoint.write_bytes(extraction._manifest_bytes(old))
    before = checkpoint.read_bytes()
    with ExtractionStore(root, version=old.version) as store:
        with pytest.raises(StorageError, match="version differs"):
            store.run([Source(file, "input")], run_id=RUN)
    assert checkpoint.read_bytes() == before
    assert not (root / "documents").exists()


def test_explicit_version_identity_is_stable_across_processes(tmp_path):
    code = """
from pathlib import Path
import sys
from src.extraction.file_router import FileRouter
from src.extraction.ocr import OCRService, OCRSettings
from src.schemas.extraction_storage import PipelineVersion
from src.storage.extraction import ExtractionStore
with OCRService(settings=OCRSettings(enabled=sys.argv[2]=='enabled')) as service:
    version=PipelineVersion(pipeline_version='synthetic-v1', configuration_sha256='f'*64)
    with ExtractionStore(Path(sys.argv[1]), router=FileRouter(service), version=version,
                         router_policy_id='synthetic-control-v1') as store:
        print(store.version.configuration_sha256)
"""
    outputs = [subprocess.check_output([sys.executable, "-c", code, str(tmp_path), enabled],
                                       text=True, timeout=20).strip()
               for enabled in ("enabled", "enabled", "disabled")]
    assert outputs[0] == outputs[1] != outputs[2]


@pytest.mark.parametrize("when", ["after-init", "before-resume", "between-documents"])
def test_explicit_version_does_not_authorize_in_place_configuration_drift(tmp_path, monkeypatch, when):
    inputs = []
    for name in ("first", "second"):
        file = tmp_path / f"{name}.txt"
        file.write_text("Synthetic", encoding="utf-8")
        inputs.append(Source(file, name))
    root = tmp_path / "out"
    with OCRService() as service, ExtractionStore(
        root, router=FileRouter(service), version=DECLARED, router_policy_id="config-control-v1",
    ) as store:
        if when == "before-resume":
            _checkpoint_after_first(store, inputs, monkeypatch)
        before = _json_hashes(root)
        if when == "between-documents":
            commit = extraction._atomic_write

            def mutate_after_checkpoint(path, payload, *, replace):
                commit(path, payload, replace=replace)
                if replace:
                    service.limits["max_pages"] = 1

            monkeypatch.setattr(extraction, "_atomic_write", mutate_after_checkpoint)
        else:
            service.settings = service.settings.model_copy(update={"cpu_threads": 1})
        with pytest.raises(StorageError, match="configuration changed"):
            store.run(inputs, run_id=RUN)
        assert not service._closed
    if when == "between-documents":
        checkpoint = json.loads((root / "manifests" / f"{RUN}.json").read_bytes())
        assert [entry["outcome"] for entry in checkpoint["entries"]] == ["successful", None]
        assert len(list((root / "documents" / RUN).glob("*.json"))) == 1
    else:
        assert _json_hashes(root) == before


def _locks_file(exception_type, code):
    failure = exception_type("controlled Windows file access error")
    failure.winerror = code
    return failure


@pytest.mark.parametrize("winerror", [32, 33])
def test_retryable_sharing_failures_are_bounded(tmp_path, monkeypatch, winerror):
    owned = tmp_path / "owned"
    owned.mkdir()
    original = doc_extractor.shutil.rmtree
    attempts = []
    delays = []

    def share_conflict(path):
        attempts.append(path)
        if len(attempts) <= 3:
            raise _locks_file(PermissionError, winerror)
        original(path)

    with monkeypatch.context() as scoped:
        scoped.setattr(doc_extractor.shutil, "rmtree", share_conflict)
        scoped.setattr(converter_process, "sleep", delays.append)
        converter_process.remove_owned_converter_directory(owned)
    assert attempts == [owned] * 4 and delays == [0.005, 0.010]
    assert not owned.exists()


@pytest.mark.parametrize(("winerror", "expected_attempts"), [(32, 7), (5, 1)])
@pytest.mark.parametrize("outcome", ["nonzero", "interrupt", "handoff"])
def test_exhaustion_reports_cleanup_without_replacing_primary(
    tmp_path, monkeypatch, winerror, expected_attempts, outcome,
):
    source = tmp_path / "source.rtf"
    source.write_bytes(b"{\\rtf1 Synthetic}")
    staged = tmp_path / "staging"
    staged.mkdir()
    cancellation = KeyboardInterrupt("audit cancellation")
    attempts = []

    def call_converter(*args):
        if outcome == "interrupt":
            raise cancellation
        return 7

    def locked(directory):
        attempts.append(directory)
        raise _locks_file(PermissionError, winerror)

    with monkeypatch.context() as scoped:
        scoped.setattr(doc_extractor, "_wait_for_converter", call_converter)
        scoped.setattr(doc_extractor.tempfile, "tempdir", str(staged))
        scoped.setattr(doc_extractor.shutil, "rmtree", locked)
        scoped.setattr(converter_process, "sleep", lambda _seconds: None)
        if outcome == "nonzero":
            converted, directory, error = doc_extractor.convert_via_libreoffice(source)
            assert converted is directory is None
            assert "exit 7" in error and "temporary directory cleanup failed" in error
        elif outcome == "interrupt":
            with pytest.raises(KeyboardInterrupt) as caught:
                doc_extractor.convert_via_libreoffice(source)
            assert caught.value is cancellation
            assert cancellation.__notes__ == [converter_process.DIRECTORY_CLEANUP_NOTE]
        else:
            with pytest.raises(PermissionError):
                with converter_process.owned_converter_directory(staged):
                    pass
    assert len(attempts) == expected_attempts
    assert len(set(attempts)) == 1 and attempts[0].is_dir()


def _still_running(pid, created):
    try:
        process = psutil.Process(pid)
        return (process.create_time() == created and process.is_running()
                and process.status() != psutil.STATUS_ZOMBIE)
    except psutil.NoSuchProcess:
        return False


def test_fixture_cleanup_exhaustion_reports_primary_category_without_publishing(tmp_path, monkeypatch, capsys):
    destination = tmp_path / "corpus"

    def failed_converter(*args):
        raise GenerationError("legacy_doc_conversion_failed")

    def permanently_locked(path):
        assert path.is_relative_to(tmp_path)
        raise _locks_file(PermissionError, 32)

    with monkeypatch.context() as scoped:
        scoped.setattr(rendering, "_run_conversion", failed_converter)
        scoped.setattr(converter_process.shutil, "rmtree", permanently_locked)
        scoped.setattr(converter_process, "sleep", lambda _seconds: None)
        assert fixture_cli(["generate", "--output-dir", str(destination)]) == 1
    assert json.loads(capsys.readouterr().out) == {
        "error": "legacy_doc_conversion_failed", "cleanup_failed": True,
    }
    assert verify_corpus(destination).issues[0].code == "missing_manifest"


@pytest.mark.parametrize("wrapper", ["production", "fixtures"])
def test_early_exit_drains_inherited_streams_and_staged_file(tmp_path, monkeypatch, wrapper):
    source = tmp_path / "synthetic.rtf"
    original = b"{\\rtf1 Synthetic}"
    source.write_bytes(original)
    marker = tmp_path / "children.json"
    stage = tmp_path / "converter-work"
    stage.mkdir()
    launched = []
    real_popen = subprocess.Popen
    unrelated = real_popen([sys.executable, "-c", "import time; time.sleep(30)"])
    leaf = """import time,sys,os,psutil
from pathlib import Path
with open(sys.argv[2], 'wb') as held:
    held.write(b'incomplete synthetic output')
    held.flush()
    marker = Path(sys.argv[1])
    pending = marker.with_suffix('.pending')
    pending.write_text(f'{os.getpid()} {psutil.Process().create_time()}')
    pending.replace(marker)
    time.sleep(25)
"""
    branch = """import json,os,psutil,subprocess,sys,time
from pathlib import Path
marker = Path(sys.argv[1])
ready = marker.with_suffix('.ready')
process = subprocess.Popen([sys.executable,'-c',sys.argv[3],str(ready),sys.argv[2]])
deadline = time.monotonic()+8
while not ready.exists() and time.monotonic()<deadline: time.sleep(.01)
pid, created = ready.read_text().split()
temporary = marker.with_suffix('.tmp')
temporary.write_text(json.dumps([(os.getpid(),psutil.Process().create_time()),(int(pid),float(created))]))
temporary.replace(marker)
process.wait()
"""
    launcher = """import subprocess,sys,time
from pathlib import Path
subprocess.Popen([sys.executable,'-c',sys.argv[3],sys.argv[1],sys.argv[2],sys.argv[4]])
deadline = time.monotonic()+10
while not Path(sys.argv[1]).exists() and time.monotonic()<deadline: time.sleep(.01)
print('controlled stdout')
print('controlled stderr', file=sys.stderr)
sys.exit(7)
"""

    def controlled(args, **kwargs):
        out = args[args.index("--outdir") + 1]
        handle = real_popen([sys.executable, "-c", launcher, str(marker), str(Path(out) / "owned.part"),
                             branch, leaf], **kwargs)
        launched.append(handle)
        return handle

    try:
        with monkeypatch.context() as scoped:
            scoped.setattr(converter_process.subprocess, "Popen", controlled)
            if wrapper == "production":
                scoped.setattr(doc_extractor.tempfile, "tempdir", str(stage))
                output, work, error = doc_extractor.convert_via_libreoffice(source)
                assert output is work is None and "exit 7" in error and "controlled stderr" in error
                assert "cleanup failed" not in error
                assert not list(stage.iterdir())
            else:
                destination = tmp_path / "corpus"
                with pytest.raises(GenerationError, match="^legacy_doc_conversion_failed$"):
                    generate_corpus(destination)
                assert verify_corpus(destination).issues[0].code == "missing_manifest"
                assert not list(tmp_path.glob(".fixture-build-*"))
        assert len(launched) == 1 and launched[0].returncode == 7
        identities = json.loads(marker.read_bytes())
        assert len(identities) == 2 and not any(_still_running(*identity) for identity in identities)
        assert unrelated.poll() is None and source.read_bytes() == original
    finally:
        if marker.exists():
            for pid, created in reversed(json.loads(marker.read_bytes())):
                with suppress(psutil.NoSuchProcess):
                    if _still_running(pid, created):
                        psutil.Process(pid).kill()
        unrelated.kill()
        unrelated.wait(timeout=5)
