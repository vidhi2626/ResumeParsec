"""Storage tests use only generated text and isolated temporary folders."""
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
from threading import Event

import pytest
from pydantic import ValidationError

from src.extraction.file_router import FileRouter
from src.schemas.extraction_storage import PersistedDocument, PipelineVersion, RunEntry, RunManifest
from src.schemas.document import PageInfo
from src.storage import extraction
from src.storage.extraction import ExtractionStore, Source, StorageError, digest_file

RUN = "a" * 32


@pytest.fixture
def store(tmp_path):
    with ExtractionStore(tmp_path / "store") as store:
        yield store


def source(tmp_path, name="synthetic.txt", text="Résumé\nPython", doc_id="synthetic-01"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return Source(path, doc_id)


def manifest_path(store, run_id=RUN):
    return store.root / "manifests" / (run_id + ".json")


def test_round_trip_privacy_and_unicode(store, tmp_path):
    item = source(tmp_path, text="Caf\u00e9\nsynthetic@example.invalid")
    manifest = store.run([item], run_id=RUN)
    entry = manifest.entries[0]
    record = store.load_document(RUN, item.document_id)
    output = store.root / entry.output_path
    assert record.document == FileRouter().extract(item.path, item.document_id).model_copy(
        update={"performance": record.document.performance}
    )
    assert "Caf\u00e9" in output.read_text(encoding="utf-8")
    assert digest_file(output) == entry.output_sha256
    wire = manifest_path(store).read_text(encoding="utf-8")
    assert "synthetic@example.invalid" not in wire and str(tmp_path) not in wire
    assert manifest.counts["successful"] == 1
    assert not record.training_eligible and not entry.training_eligible


def test_relocation_and_distinct_logical_ids(store, tmp_path):
    original = source(tmp_path)
    relocated = source(tmp_path, "other.txt", doc_id="synthetic-02")
    manifest = store.run([original, relocated], run_id=RUN)
    first, second = manifest.entries
    assert first.source_sha256 == second.source_sha256 == digest_file(original.path)
    assert first.output_path != second.output_path
    original.path.unlink()
    resumed = store.run([Source(relocated.path, original.document_id), relocated], run_id=RUN)
    assert resumed == manifest


def test_changed_source_requires_new_run(store, tmp_path):
    item = source(tmp_path)
    first = store.run([item], run_id=RUN)
    item.path.write_text("Changed synthetic text", encoding="utf8")
    with pytest.raises(StorageError, match="differs"):
        store.run([item], run_id=RUN)
    second = store.run([item])
    assert first.entries[0].source_sha256 != second.entries[0].source_sha256
    assert first.entries[0].output_path != second.entries[0].output_path
    assert (store.root / first.entries[0].output_path).exists()


def test_mutation_during_extraction(store, tmp_path, monkeypatch):
    item = source(tmp_path)
    extract = store.router.extract

    def modify(path, document_id):
        doc = extract(path, document_id)
        path.write_text("changed", encoding="utf8")
        return doc

    monkeypatch.setattr(store.router, "extract", modify)
    entry = store.run([item]).entries[0]
    assert entry.failure_code == "source_changed" and entry.output_path is None


def test_validation_rejects_model_copy_changes(store, tmp_path, monkeypatch):
    item = source(tmp_path)
    doc = store.router.extract(item.path, item.document_id)
    invalid = doc.model_copy(update={"original_extracted_text": "bad"})
    monkeypatch.setattr(store.router, "extract", lambda *args, **kw: invalid)
    entry = store.run([item]).entries[0]
    assert entry.failure_code == "invalid_document" and entry.output_path is None


def test_atomic_write_and_no_overwrite(tmp_path):
    path = tmp_path / "result.json"
    extraction._atomic_write(path, b'{"original":true}', replace=False)
    with pytest.raises(FileExistsError):
        extraction._atomic_write(path, b'{"new":true}', replace=False)
    assert json.loads(path.read_bytes()) == {"original": True}
    assert list(tmp_path.iterdir()) == [path]


def test_disk_publish_failure(store, tmp_path, monkeypatch):
    item = source(tmp_path)
    method = "rename" if extraction.os.name == "nt" else "link"
    publish = getattr(extraction.os, method)

    def fail_document(temporary, output):
        if output.parent.parent.name == "documents":
            raise OSError("disk full")
        publish(temporary, output)

    monkeypatch.setattr(extraction.os, method, fail_document)
    entry = store.run([item], run_id=RUN).entries[0]
    assert entry.failure_code == "write_error" and entry.persistence_status == "failed"
    assert not list((store.root / "documents" / RUN).iterdir())


def test_restart_recovers_committed_output_and_cleans_temp(store, tmp_path, monkeypatch):
    item = source(tmp_path)
    atomic = extraction._atomic_write

    def interrupt(path, payload, *, replace):
        if replace:
            raise OSError("interrupted after publish")
        atomic(path, payload, replace=replace)

    with monkeypatch.context() as patch:
        patch.setattr(extraction, "_atomic_write", interrupt)
        with pytest.raises(OSError, match="interrupted"):
            store.run([item], run_id=RUN)
    output_dir = store.root / "documents" / RUN
    interrupted = output_dir / ".pending.json.crash.tmp"
    interrupted.write_text("incomplete", encoding="utf8")
    monkeypatch.setattr(store.router, "extract", lambda *a, **k: pytest.fail("Unexpected re-extraction"))
    resumed = store.run([item], run_id=RUN)
    assert resumed.counts["successful"] == 1
    assert not interrupted.exists()
    assert store.run([item], run_id=RUN) == resumed


def test_completed_run_detects_corrupt_output_and_manifest(store, tmp_path):
    item = source(tmp_path)
    manifest = store.run([item], run_id=RUN)
    output = store.root / manifest.entries[0].output_path
    output.write_text("{broken", encoding="utf8")
    with pytest.raises(StorageError, match="corrupt"):
        store.run([item], run_id=RUN)
    assert output.read_text(encoding="utf8") == "{broken"
    manifest_path(store).write_text("[", encoding="utf8")
    with pytest.raises(StorageError, match="manifest"):
        store.run([item], run_id=RUN)


def test_manifest_detects_tampered_counts_and_paths(store, tmp_path):
    item = source(tmp_path)
    store.run([item], run_id=RUN)
    path = manifest_path(store)
    wire = json.loads(path.read_bytes())
    changed = dict(wire, counts={})
    path.write_text(json.dumps(changed), encoding="utf8")
    with pytest.raises(StorageError, match="manifest"):
        store.load_document(RUN, item.document_id)
    wire["entries"][0]["output_path"] = "../outside.json"
    path.write_text(json.dumps(wire), encoding="utf8")
    with pytest.raises(StorageError, match="manifest"):
        store.load_document(RUN, item.document_id)


@pytest.mark.parametrize("bad", ["../outside", r"a\b", "user@example.invalid"])
def test_path_traversal_invalid_ids(store, tmp_path, bad):
    with pytest.raises(ValidationError):
        store.run([source(tmp_path, doc_id=bad)])
    with pytest.raises(ValidationError):
        store.run([], run_id=bad)
    assert not store.root.exists()


def test_duplicate_input_and_unowned_existing_output(store, tmp_path):
    item = source(tmp_path)
    with pytest.raises(StorageError, match="Duplicate"):
        store.run([item, item])
    orphan = store.root / "documents" / RUN
    orphan.mkdir(parents=True)
    (orphan / "existing.json").write_text("owned by someone else", encoding="utf8")
    with pytest.raises(StorageError, match="without a run manifest"):
        store.run([item], run_id=RUN)


def test_concurrent_writers_conflict(store, tmp_path, monkeypatch):
    item = source(tmp_path)
    entered, release = Event(), Event()
    extract = store.router.extract

    def pause(*args, **kwargs):
        entered.set()
        assert release.wait(10)
        return extract(*args, **kwargs)

    monkeypatch.setattr(store.router, "extract", pause)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(store.run, [item], run_id=RUN)
        try:
            assert entered.wait(10)
            with pytest.raises(StorageError, match="locked"):
                store.run([item], run_id=RUN)
        finally:
            release.set()
        assert pending.result().counts["successful"] == 1


def test_partial_failed_skipped_and_unsupported(store, tmp_path, monkeypatch):
    items = [source(tmp_path, f"{label}.txt", doc_id=label)
             for label in ("partial", "failed", "unsupported", "raised")]
    items.append(Source(tmp_path / "missing.txt", "missing"))
    original = store.router.extract

    def extract(path, document_id):
        if document_id == "raised":
            raise RuntimeError("private fixture context")
        return original(path, document_id).model_copy(update={"extraction_status": document_id})

    monkeypatch.setattr(store.router, "extract", extract)
    manifest = store.run(items, run_id=RUN)
    assert manifest.counts == dict(successful=0, partial=1, failed=2, skipped=1, unsupported=1)
    assert all(not e.training_eligible for e in manifest.entries)
    assert store.load_document(RUN, "partial").document.extraction_status == "partial"
    assert store.load_document(RUN, "failed").document.extraction_status == "failed"
    assert "private fixture context" not in manifest_path(store).read_text(encoding="utf8")


def test_pipeline_version_change_cannot_resume(store, tmp_path):
    item = source(tmp_path)
    store.run([item], run_id=RUN)
    version = PipelineVersion(pipeline_version="test-next", configuration_sha256="f" * 64)
    with ExtractionStore(store.root, version=version) as other:
        with pytest.raises(StorageError, match="version differs"):
            other.run([item], run_id=RUN)


def test_ten_document_batch(store, tmp_path):
    items = [source(tmp_path, f"fixture-{n}.txt", doc_id=f"synth-{n}") for n in range(10)]
    manifest = store.run(items, run_id=RUN)
    assert manifest.counts["successful"] == 10
    assert [e.document_id for e in manifest.entries] == [s.document_id for s in items]
    assert len({e.output_path for e in manifest.entries}) == 10
    assert all(store.load_document(RUN, s.document_id) for s in items)


def test_git_ignores_storage_artifacts():
    root = Path(__file__).resolve().parents[1]
    paths = ["data/extracted/documents/run/item.json", "data/extracted/manifests/run.json",
             "data/extracted/manifests/run.lock", "data/extracted/documents/run/.item.json.crash.tmp",
             "reports/verification/phase_3d2.json"]
    result = subprocess.run(["git", "check-ignore", "--", *paths], cwd=root,
                            capture_output=True, text=True, check=True)
    assert result.stdout.splitlines() == paths

@pytest.mark.parametrize("status,details,has_text,expected", [
    ("empty", {}, False, "failed"),
    ("success", {}, False, "failed"),
    ("success", {"pages": [PageInfo(page_number=1, extraction_status="ocr_required")]}, True, "partial"),
    ("success", {"pages": [PageInfo(page_number=1, ocr_required=True)]}, True, "partial"),
    ("success", {"pages": [PageInfo(page_number=1, extraction_status="failed")]}, True, "partial"),
    ("success", {"pages": [PageInfo(page_number=1, ocr_status="failed")]}, True, "partial"),
    ("success", {"pages": [PageInfo(page_number=1, errors=["Failed region"])]}, True, "partial"),
    ("success", {"ocr_required": True}, True, "partial"),
    ("success", {"pages": [PageInfo(page_number=1)], "ocr_required_pages": [1]}, True, "partial"),
    ("partial", {}, True, "partial"),
    ("ocr_required", {}, False, "failed"),
    ("success", {"ocr_required": True}, False, "failed"),
    ("success", {"pages": [PageInfo(page_number=1, extraction_status="empty")]}, True, "successful"),
])
def test_classification_preserves_text_and_counts(store, tmp_path, monkeypatch, status, details, has_text, expected):
    item = source(tmp_path)
    doc = store.router.extract(item.path, item.document_id)
    if not has_text:
        doc = doc.model_copy(update={"blocks": [], "original_extracted_text": " "})
    doc = doc.model_copy(update={"extraction_status": status, **details})
    monkeypatch.setattr(store.router, "extract", lambda *a, **k: doc)
    manifest = store.run([item], run_id=RUN)
    entry = manifest.entries[0]
    assert entry.outcome == expected
    assert entry.extraction_status == status
    assert entry.persistence_status == "persisted"
    assert not entry.training_eligible
    assert sum(manifest.counts.values()) == manifest.counts[expected] == 1
    restored = store.load_document(RUN, item.document_id)
    assert restored.document.original_extracted_text == doc.original_extracted_text
    assert not restored.training_eligible


def test_failed_write_preserves_extraction_status(store, tmp_path, monkeypatch):
    item = source(tmp_path)
    original = extraction._atomic_write

    def fail_document(path, payload, *, replace):
        if path.parent.parent.name == "documents":
            raise OSError("Synthetic disk failure")
        original(path, payload, replace=replace)

    monkeypatch.setattr(extraction, "_atomic_write", fail_document)
    manifest = store.run([item], run_id=RUN)
    entry = manifest.entries[0]
    assert (entry.outcome, entry.extraction_status, entry.persistence_status) == (
        "failed", "success", "failed")
    assert manifest.counts["failed"] == 1 and manifest.counts["successful"] == 0


def test_manifest_entry_rejects_contradictory_success():
    with pytest.raises(ValidationError, match="Successful outcomes require"):
        RunEntry(document_id="example", source_sha256="a"*64, outcome="successful",
                 extraction_status="ocr_required", persistence_status="persisted",
                 output_path="documents/example.json", output_sha256="b"*64)


@pytest.mark.parametrize("run_id,document_id", [
    ("../run", "synthetic"), (RUN, "../document"), (RUN, ""), (RUN, "a/b"),
])
def test_read_validates_ids_before_io(store, run_id, document_id):
    with pytest.raises(ValidationError):
        store.load_document(run_id, document_id)
    assert not store.root.exists()


def _write_archival_checkpoint(store, item, *, pending=None):
    doc = store.router.extract(item.path, item.document_id).model_copy(
        update={"pages": [PageInfo(page_number=1, ocr_required=True)]}
    )
    version = PipelineVersion(pipeline_version="3D.2", configuration_sha256="f"*64)
    entry = RunEntry(document_id=item.document_id, source_sha256=digest_file(item.path))
    artifact = PersistedDocument(run_id=RUN, logical_document_id=item.document_id,
                                 source_sha256=entry.source_sha256, version=version, document=doc)
    key = sha256(item.document_id.encode("utf-8")).hexdigest()
    relative = f"documents/{RUN}/{key}.json"
    output = store.root / relative
    output.parent.mkdir(parents=True)
    output.write_text(artifact.model_dump_json(), encoding="utf-8")
    assert extraction._outcome(artifact) == "partial"
    entry = RunEntry.model_validate({
        **entry.model_dump(), "output_path": relative, "output_sha256": digest_file(output),
        "outcome": "successful", "extraction_status": "success", "persistence_status": "persisted",
    })
    at = extraction._now()
    entries = [entry]
    if pending is not None:
        entries.append(RunEntry(document_id=pending.document_id, source_sha256=digest_file(pending.path)))
    manifest = RunManifest(run_id=RUN, version=version, started_at=at,
                           completed_at=at if pending is None else None,
                           duration_seconds=0 if pending is None else None, entries=entries)
    path = manifest_path(store)
    path.parent.mkdir()
    path.write_bytes(extraction._manifest_bytes(manifest))
    return doc


def test_old_checkpoint_remains_readable(store, tmp_path):
    item = source(tmp_path, doc_id="Authorized_56.v1")
    doc = _write_archival_checkpoint(store, item)
    original = manifest_path(store).read_bytes()
    assert store.load_document(RUN, item.document_id).document == doc
    with pytest.raises(StorageError, match="Use a new run ID"):
        store.run([item], run_id=RUN)
    assert manifest_path(store).read_bytes() == original


def test_archival_incomplete_checkpoint_is_readable_but_never_resumed(store, tmp_path):
    first = source(tmp_path)
    pending = source(tmp_path, "pending.txt", doc_id="pending")
    doc = _write_archival_checkpoint(store, first, pending=pending)
    before = {f: f.read_bytes() for f in store.root.rglob("*.json")}
    with ExtractionStore(store.root, version=PipelineVersion(
        pipeline_version="3D.2", configuration_sha256="f"*64,
    )) as archival:
        assert archival.load_verified_artifact(RUN, first.document_id).record.document == doc
        assert archival.load_verified_artifact(RUN, first.document_id).outcome == "successful"
        with pytest.raises(StorageError, match="no persisted checkpoint"):
            archival.load_document(RUN, pending.document_id)
        with pytest.raises(StorageError, match="read-only"):
            archival.run([first, pending], run_id=RUN)
    with pytest.raises(StorageError, match="Use a new run ID"):
        store.run([first, pending], run_id=RUN)
    assert {f: f.read_bytes() for f in store.root.rglob("*.json")} == before


def test_fingerprint_reproducibility_and_runtime_inputs(store, tmp_path, monkeypatch):
    service = store.router.ocr
    converter = tmp_path / "soffice.exe"
    converter.write_bytes(b"synthetic converter v1")
    monkeypatch.setattr(extraction, "find_soffice", lambda: str(converter))
    monkeypatch.setattr(extraction, "_installed_version", lambda name: "10" if name == "paddleocr" else None)
    initial = extraction.configured_pipeline(service)
    assert initial == extraction.configured_pipeline(service)
    assert initial.pipeline_version == "3D.2.1" and initial.schema_version == "1"
    converter.write_bytes(b"synthetic converter v2")
    changed_converter = extraction.configured_pipeline(service)
    assert changed_converter != initial
    monkeypatch.setattr(extraction, "_installed_version", lambda name: "11" if name == "paddleocr" else None)
    changed_runtime = extraction.configured_pipeline(service)
    assert changed_runtime != changed_converter
    monkeypatch.setattr(service, "settings", service.settings.model_copy(update={"cpu_threads": 1}))
    assert extraction.configured_pipeline(service) != changed_runtime
