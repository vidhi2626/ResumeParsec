"""Local extraction runs with immutable artifacts and a resumable manifest."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from concurrent.futures import ThreadPoolExecutor
from importlib import metadata
from platform import python_version
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from threading import Event
from time import perf_counter
from uuid import uuid4

from pydantic import TypeAdapter

from src.converter_process import DIRECTORY_CLEANUP_NOTE, TERMINATION_NOTE, converter_cancellation
from src.extraction.base_extractor import source_document_id
from src.extraction.doc_extractor import find_soffice
from src.extraction.file_router import FileRouter
from src.extraction.ocr import OCRService
from src.resource_policy import ProcessTreeMonitor, ResourceUsage, deployment_batch, load_resource_policy, use_resource_policy
from src.schemas.extraction_storage import (
    DocumentId, Outcome, PersistedDocument, PipelineVersion, RunEntry, RunId, RunManifest,
)


class StorageError(RuntimeError):
    """A run cannot safely continue."""


@dataclass(frozen=True)
class Source:
    path: Path
    document_id: str | None = None


@dataclass(frozen=True)
class VerifiedArtifact:
    """A validated envelope and the metadata verified against its checkpoint."""

    record: PersistedDocument
    output_sha256: str
    outcome: Outcome


def digest_file(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


# Keep the established wire revision. Fingerprint revisions separate extraction
# semantics, including exact TXT text, from older checkpoints during resume.
PIPELINE_REVISION = "3D.2.1"
# Keep one checkpoint bounded while allowing batches much larger than the local corpus.
# The manifest's fixed-width IDs, digests and canonical paths fit within this budget.
MAX_RUN_DOCUMENTS = 50_000
MAX_MANIFEST_BYTES = 64 * 1024 * 1024
FINGERPRINT_REVISION = 8
_ARCHIVAL_PIPELINE_VERSION = "3D.2"
RUNTIME_PACKAGES = (
    "charset-normalizer", "lxml", "numpy", "opencv-python", "opencv-contrib-python",
    "opencv-python-headless", "opencv-contrib-python-headless", "paddleocr",
    "paddlepaddle", "paddlex", "Pillow", "pydantic", "pydantic-core", "pypdfium2",
    "python-docx", "PyYAML", "psutil",
)


def _installed_version(package: str) -> str | None:
    try:
        return metadata.version(package)
    except metadata.PackageNotFoundError:
        return None


def _converter_identity() -> dict[str, str | None] | None:
    converter = find_soffice()
    if converter is None:
        return None
    launcher = Path(converter).resolve()
    identities = {}
    for path in (launcher, launcher.with_name("soffice.bin")):
        try:
            identities[path.name] = digest_file(path)
        except OSError:
            identities[path.name] = None
    return identities


def _ocr_configuration(service: OCRService) -> dict:
    return {
        "extraction_config_sha256": digest_file(service._config("extraction.yaml")),
        # The model catalog includes model names, revisions and all pinned artifact hashes.
        "ocr_model_catalog_sha256": digest_file(service._config("ocr_models.json")),
        "ocr_settings": service.settings.model_dump(),
        "deployment_resource_policy": load_resource_policy(service.root).model_dump(),
        "limits": dict(service.limits),
    }


def _fingerprint(components: dict) -> str:
    payload = json.dumps(components, sort_keys=True, separators=(",", ":"),
                         allow_nan=False).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def configured_pipeline(service: OCRService) -> PipelineVersion:
    """Capture configuration and runtime identity once per store instance."""
    components = {
        "fingerprint_revision": FINGERPRINT_REVISION,
        **_ocr_configuration(service),
        "python": python_version(),
        "packages": {name: _installed_version(name) for name in RUNTIME_PACKAGES},
        "libreoffice": _converter_identity(),
    }
    return PipelineVersion(pipeline_version=PIPELINE_REVISION,
                           configuration_sha256=_fingerprint(components))


def _route_extension(path: Path) -> str:
    extension = path.suffix.lower()
    return ".jpeg" if extension == ".jpg" else extension


def _now() -> datetime:
    return datetime.now(timezone.utc)


@contextmanager
def _run_lock(path: Path):
    # Keep the lock file itself. Removing it can let two processes lock different inodes.
    with path.open("a+b") as stream:
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise StorageError("Extraction run is locked by another writer.") from None
        yield
        # Closing the handle releases the OS lock, including on process termination.


def _atomic_write(path: Path, payload: bytes, *, replace: bool) -> None:
    """Stage on the destination filesystem, then publish the complete file."""
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    temporary = Path(name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        if replace:
            os.replace(temporary, path)
        elif os.name == "nt":
            os.rename(temporary, path)  # Windows rename refuses an existing destination.
        else:
            # Check-and-replace would race. A hard link publishes only if the name is free.
            os.link(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _outcome(record: PersistedDocument) -> Outcome:
    doc = record.document
    status = doc.extraction_status
    if status == "unsupported":
        return "unsupported"
    if status in {"empty", "failed", "encrypted"} or not doc.original_extracted_text.strip():
        return "failed"
    unresolved = (
        doc.ocr_required or bool(doc.ocr_required_pages)
        or any(block.ocr_required for block in doc.blocks)
        or any(page.ocr_required or page.ocr_status in {
            "failed", "disabled", "low_confidence_orientation_suspect"
        } or page.extraction_status in {"failed", "partial", "ocr_required"} or page.errors
               for page in doc.pages)
    )
    if status == "success" and not unresolved and not doc.errors:
        return "successful"
    return "partial"


def _legacy_outcome(record: PersistedDocument) -> Outcome:
    """Verify checkpoints written by the original 3D.2 reader."""
    status = record.document.extraction_status
    if status == "success" and not record.document.errors and not any(
        page.errors or page.extraction_status in {"failed", "partial"} for page in record.document.pages
    ):
        return "successful"
    if status == "unsupported":
        return "unsupported"
    if status in {"partial", "partial_ocr_required", "ocr_required", "success"}:
        return "partial"
    return "failed"


def _manifest_bytes(manifest: RunManifest) -> bytes:
    # Counts are derived. Validate every supplied field before publishing them.
    wire = manifest.model_dump(exclude={"counts"})
    payload = RunManifest.model_validate(wire).model_dump_json(indent=2).encode("utf-8")
    if len(payload) > MAX_MANIFEST_BYTES:
        raise StorageError("Run manifest exceeds the checkpoint size limit.")
    return payload


def _read_manifest(path: Path) -> RunManifest:
    try:
        with path.open("rb") as stream:
            size = os.fstat(stream.fileno()).st_size
            if size > MAX_MANIFEST_BYTES:
                raise ValueError("Run manifest exceeds the checkpoint size limit.")
            # Atomic publication keeps the opened file stable. Reject in-place
            # edits without allocating the full size budget for a small manifest.
            payload = stream.read(size + 1)
        if len(payload) != size:
            raise ValueError("Run manifest length changed during the read.")
        wire = json.loads(payload)
        if not isinstance(wire, dict):
            raise ValueError("Run manifest must be a JSON object.")
        counts = wire.pop("counts")
        if not isinstance(counts, dict) or any(type(value) is not int for value in counts.values()):
            raise ValueError("Invalid count type")
        manifest = RunManifest.model_validate(wire)
        if counts != manifest.counts:
            raise ValueError("Inconsistent counts")
        return manifest
    except (OSError, ValueError, KeyError, RecursionError):
        raise StorageError("Run manifest is unreadable or invalid.") from None


class ExtractionStore:
    """Run only explicitly supplied inputs and resume by immutable run identity."""

    def __init__(self, root: Path, *, router: FileRouter | None = None,
                 version: PipelineVersion | None = None, router_policy_id: str | None = None):
        if (router is not None and (type(router) is not FileRouter or not router.uses_builtin_policy)
                and router_policy_id is None):
            raise StorageError("A custom router requires an explicit router policy ID.")
        if router_policy_id is not None:
            router_policy_id = TypeAdapter(DocumentId).validate_python(router_policy_id)
        self.root = Path(root).resolve()
        self._owns_router = router is None
        self._router = router if router is not None else FileRouter()
        self._builtin_routes = type(self._router) is FileRouter and self._router.uses_builtin_policy
        self._ocr = self.router.ocr
        self._ocr_root = self._ocr.root
        self._resource_policy = self._ocr.resource_policy
        self.last_resource_usage: ResourceUsage | None = None
        self._ocr_policy = _ocr_configuration(self._ocr)
        runtime = configured_pipeline(self._ocr)
        declared = PipelineVersion.model_validate(version.model_dump()) if version is not None else runtime
        self._version = declared.model_copy()
        if declared != runtime or router_policy_id is not None:
            self._version.configuration_sha256 = _fingerprint({
                "effective_runtime": runtime.model_dump(),
                "declared_version": declared.model_dump() if declared != runtime else None,
                "router_policy_id": router_policy_id,
            })

    @property
    def version(self) -> PipelineVersion:
        """Return the base policy version, before ordered source routes are bound."""
        return self._version.model_copy()

    @property
    def router(self) -> FileRouter:
        return self._router

    def _ensure_ocr_policy(self) -> None:
        try:
            loaded = self._ocr.loaded_model_identity
            expected = (self._ocr_root, self._ocr.settings.language, self._ocr.settings.cpu_threads,
                        self._ocr_policy["ocr_model_catalog_sha256"])
            if (self.router.ocr is self._ocr and self._ocr.root == self._ocr_root
                    and self._ocr.resource_policy == self._resource_policy
                    and self._resource_policy.model_dump() == self._ocr_policy["deployment_resource_policy"]
                    and (loaded is None or loaded == expected)
                    and _ocr_configuration(self._ocr) == self._ocr_policy):
                return
        except (OSError, ValueError):
            pass
        raise StorageError("Extraction configuration changed. Open a new store with a new run ID.")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        if self._owns_router:
            self._ocr.close()

    def _inside(self, relative: str) -> Path:
        path = self.root / relative
        # Also reject symlink aliases within the store so runs cannot share destinations.
        if not path.is_relative_to(self.root) or path.resolve() != path:
            raise StorageError("Unsafe storage path.")
        return path

    def run(self, sources: list[Source], *, run_id: str | None = None) -> RunManifest:
        self.last_resource_usage = None
        if self._version.pipeline_version == _ARCHIVAL_PIPELINE_VERSION:
            raise StorageError("The historical pipeline version is read-only. Use a new run ID and current policy.")
        if len(sources) > MAX_RUN_DOCUMENTS:
            raise StorageError("Extraction run exceeds the document limit.")
        run_id = TypeAdapter(RunId).validate_python(uuid4().hex if run_id is None else run_id)
        paths = [Path(source.path).absolute() for source in sources]
        ids = [TypeAdapter(DocumentId).validate_python(source_document_id(path, source.document_id))
               for path, source in zip(paths, sources, strict=True)]
        if len(set(ids)) != len(ids):
            raise StorageError("Duplicate input document ID.")
        self._ensure_ocr_policy()

        manifest_path = self._inside(f"manifests/{run_id}.json")
        lock = self._inside(f"manifests/{run_id}.lock")
        document_dir = self._inside(f"documents/{run_id}")
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        monitor = ProcessTreeMonitor(self._resource_policy)
        try:
            with _run_lock(lock), deployment_batch(self._resource_policy), monitor, converter_cancellation(monitor.exceeded):
                monitor.require_budget()
                return self._run_locked(paths, ids, run_id, manifest_path, document_dir, monitor)
        finally:
            if monitor.usage is not None:
                self.last_resource_usage = monitor.usage

    def _run_locked(self, paths, ids, run_id, manifest_path, document_dir, monitor):
        started_at = _now()
        new_run = not manifest_path.exists()
        manifest = None if new_run else _read_manifest(manifest_path)
        entries = [self._inspect(path, doc_id) for path, doc_id in zip(paths, ids, strict=True)]
        run_version = self._version.model_copy(update={"configuration_sha256": _fingerprint({
            "configuration_sha256": self._version.configuration_sha256,
            "fingerprint_revision": FINGERPRINT_REVISION,
            "source_route_extensions": [
                _route_extension(path) if self._builtin_routes else path.suffix for path in paths
            ],
        })})
        if manifest is not None:
            if (manifest.run_id != run_id or manifest.version != run_version
                    or self._signatures(entries) != self._signatures(manifest.entries)):
                raise StorageError("Resume input or version differs. Use a new run ID.")
            for entry in manifest.entries:
                if entry.output_path is not None:
                    record, checksum = self._read_record(self._inside(entry.output_path), manifest, entry)
                    if (checksum != entry.output_sha256 or record.document.extraction_status != entry.extraction_status
                            or _outcome(record) != entry.outcome):
                        raise StorageError("Persisted output differs from its checkpoint.")
            if manifest.completed_at is not None:
                return manifest
        else:
            # A result without an initial manifest has no authorized run context.
            if any(document_dir.glob("*.json")):
                raise StorageError("Output already exists without a run manifest.")
            manifest = RunManifest(run_id=run_id, version=run_version, started_at=started_at, entries=entries)
        document_dir.mkdir(parents=True, exist_ok=True)
        monitor.require_budget()
        if new_run:
            _atomic_write(manifest_path, _manifest_bytes(manifest), replace=False)

        for temporary in (*manifest_path.parent.glob(f".{manifest_path.name}.*.tmp"),
                          *document_dir.glob(".*.json.*.tmp")):
            temporary.unlink(missing_ok=True)
        for start in range(0, len(paths), 10):
            window = list(zip(paths[start:start + 10], manifest.entries[start:start + 10], strict=True))
            self._publish_window(window, manifest, manifest_path, monitor)

        manifest.completed_at = max(_now(), manifest.started_at)
        manifest.duration_seconds = (manifest.completed_at - manifest.started_at).total_seconds()
        monitor.require_budget(refresh=True)
        _atomic_write(manifest_path, _manifest_bytes(manifest), replace=True)
        return manifest

    @staticmethod
    def _signatures(entries):
        return [(entry.document_id, entry.source_sha256) for entry in entries]

    @staticmethod
    def _inspect(path, doc_id):
        start = perf_counter()
        entry = RunEntry(document_id=doc_id)
        try:
            entry.source_sha256 = digest_file(path)
        except FileNotFoundError:
            entry.outcome, entry.persistence_status, entry.failure_code = "skipped", "not_written", "missing_source"
        except OSError:
            entry.outcome, entry.persistence_status, entry.failure_code = "failed", "not_written", "source_unreadable"
        entry.hashing_seconds = perf_counter() - start
        return entry

    @staticmethod
    def _artifact_path(run_id, doc_id):
        key = hashlib.sha256(doc_id.encode("utf-8")).hexdigest()
        return f"documents/{run_id}/{key}.json"

    def _legacy_candidates(self, window, run_id):
        if not self._builtin_routes:
            return
        for path, entry in window:
            if (entry.outcome is None and path.suffix.lower() in {".doc", ".rtf"}
                    and not self._inside(self._artifact_path(run_id, entry.document_id)).exists()):
                yield path, entry

    def _extract_legacy(self, path, doc_id, expected_digest, abort, monitor):
        before = self._inspect(path, doc_id)
        if before.source_sha256 != expected_digest:
            return None, before, 0.0
        started = perf_counter()
        with use_resource_policy(self._resource_policy), converter_cancellation(abort, monitor.exceeded):
            document = self.router.extract_legacy(path, doc_id)
        seconds = perf_counter() - started
        after = self._inspect(path, doc_id)
        after.hashing_seconds += before.hashing_seconds
        return document, after, seconds

    def _publish_window(self, window, manifest, manifest_path, monitor):
        unfinished = sum(entry.outcome is None for _, entry in window)
        capacity = min(self._resource_policy.legacy_prefetch_workers, max(0, unfinished - 1))
        candidates = iter(self._legacy_candidates(window, manifest.run_id))
        head = next(candidates, None) if capacity else None
        if head is None:
            for path, entry in window:
                if entry.outcome is None:
                    self._publish_entry(path, manifest, entry, manifest_path, monitor)
            return

        abort = Event()
        pending = {}
        workers = ThreadPoolExecutor(max_workers=capacity, thread_name_prefix="legacy-converter")
        primary = None

        def submit(candidate):
            if candidate is not None:
                path, entry = candidate
                pending[entry.document_id] = workers.submit(
                    self._extract_legacy, path, entry.document_id, entry.source_sha256, abort, monitor,
                )

        try:
            submit(head)
            for _ in range(capacity - 1):
                submit(next(candidates, None))
            for path, entry in window:
                if entry.outcome is None:
                    result = pending.get(entry.document_id)
                    self._publish_entry(path, manifest, entry, manifest_path, monitor, result)
                    if result is not None:
                        pending.pop(entry.document_id)
                        submit(next(candidates, None))
        except BaseException as error:
            primary = error
            raise
        finally:
            abort.set()
            workers.shutdown(wait=True, cancel_futures=True)
            if primary is not None:
                for future in pending.values():
                    if not future.cancelled():
                        notes = getattr(future.exception(), "__notes__", ())
                        for note in (TERMINATION_NOTE, DIRECTORY_CLEANUP_NOTE):
                            if note in notes and note not in getattr(primary, "__notes__", ()):
                                primary.add_note(note)

    def _publish_entry(self, path, manifest, entry, manifest_path, monitor, legacy_result=None):
        monitor.require_budget()
        self._process(path, manifest, entry, monitor, legacy_result)
        monitor.require_budget()
        _atomic_write(manifest_path, _manifest_bytes(manifest), replace=True)

    def _process(self, path, manifest, entry, monitor, legacy_result=None):
        relative = self._artifact_path(manifest.run_id, entry.document_id)
        output = self._inside(relative)
        if output.exists():
            # Recover a complete artifact published just before a checkpoint was interrupted.
            record, checksum = self._read_record(output, manifest, entry)
        else:
            self._ensure_ocr_policy()
            started = perf_counter()
            worker_seconds = None
            try:
                document = None
                if legacy_result is not None:
                    document, worker_hash, worker_seconds = legacy_result.result()
                    entry.hashing_seconds += worker_hash.hashing_seconds
                    if worker_hash.source_sha256 != entry.source_sha256:
                        self._ensure_ocr_policy()
                        self._failure(entry, "source_changed", "not_written")
                        return
                if document is None:
                    started = perf_counter()
                    worker_seconds = None
                    document = self.router.extract(path, document_id=entry.document_id)
            except Exception:
                self._ensure_ocr_policy()
                self._failure(entry, "extraction_error", "not_written")
                return
            finally:
                entry.extraction_seconds = perf_counter() - started if worker_seconds is None else worker_seconds

            monitor.require_budget()
            self._ensure_ocr_policy()
            hashed = self._inspect(path, entry.document_id)
            entry.hashing_seconds += hashed.hashing_seconds
            if hashed.source_sha256 != entry.source_sha256:
                self._failure(entry, "source_changed", "not_written")
                return
            started = perf_counter()
            try:
                record = PersistedDocument(
                    run_id=manifest.run_id, logical_document_id=entry.document_id,
                    source_sha256=entry.source_sha256, version=manifest.version, document=document,
                )
                encoded = record.model_dump_json(indent=2).encode("utf-8")
                record = PersistedDocument.model_validate_json(encoded)
                checksum = hashlib.sha256(encoded).hexdigest()
            except (TypeError, ValueError):
                self._failure(entry, "invalid_document", "failed")
                return
            finally:
                entry.validation_seconds = perf_counter() - started

            entry.extraction_status = record.document.extraction_status
            monitor.require_budget()
            started = perf_counter()
            try:
                _atomic_write(output, encoded, replace=False)
            except FileExistsError:
                # A collision is a storage conflict. Preserve the existing destination.
                raise StorageError("Output appeared during publication.") from None
            except OSError:
                self._failure(entry, "write_error", "failed")
                return
            finally:
                entry.persistence_seconds = perf_counter() - started

        entry.extraction_status = record.document.extraction_status
        entry.outcome = _outcome(record)
        entry.persistence_status = "persisted"
        entry.output_path, entry.output_sha256 = relative, checksum

    @staticmethod
    def _failure(entry, code, state):
        entry.outcome, entry.failure_code, entry.persistence_status = "failed", code, state

    @staticmethod
    def _read_record(path, manifest, entry):
        try:
            payload = path.read_bytes()
            record = PersistedDocument.model_validate_json(payload)
            if (record.run_id != manifest.run_id or record.logical_document_id != entry.document_id
                    or record.source_sha256 != entry.source_sha256 or record.version != manifest.version):
                raise ValueError("Unexpected output identity.")
            return record, hashlib.sha256(payload).hexdigest()
        except (OSError, ValueError):
            raise StorageError("Persisted output is missing, corrupt or mismatched.") from None

    def load_document(self, run_id: str, document_id: str) -> PersistedDocument:
        return self.load_verified_artifact(run_id, document_id).record

    def load_verified_artifact(self, run_id: str, document_id: str) -> VerifiedArtifact:
        run_id = TypeAdapter(RunId).validate_python(run_id)
        document_id = TypeAdapter(DocumentId).validate_python(document_id)
        manifest = _read_manifest(self._inside(f"manifests/{run_id}.json"))
        if manifest.run_id != run_id:
            raise StorageError("Manifest run ID differs from its path.")
        entry = next((e for e in manifest.entries if e.document_id == document_id), None)
        if entry is None or entry.output_path is None:
            raise StorageError("Document has no persisted checkpoint.")
        record, checksum = self._read_record(self._inside(entry.output_path), manifest, entry)
        outcome_matches = _outcome(record) == entry.outcome
        if record.version.pipeline_version == _ARCHIVAL_PIPELINE_VERSION:
            outcome_matches = outcome_matches or _legacy_outcome(record) == entry.outcome
        if (checksum != entry.output_sha256 or record.document.extraction_status != entry.extraction_status
                or not outcome_matches):
            raise StorageError("Persisted output differs from its checkpoint.")
        assert entry.outcome is not None
        return VerifiedArtifact(record, checksum, entry.outcome)
