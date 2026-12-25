"""Local extraction runs with immutable artifacts and a resumable manifest."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from importlib import metadata
from platform import python_version
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from pydantic import TypeAdapter

from src.extraction.base_extractor import source_document_id
from src.extraction.doc_extractor import find_soffice
from src.extraction.file_router import FileRouter
from src.extraction.ocr import OCRService
from src.schemas.extraction_storage import (
    DocumentId, Outcome, PersistedDocument, PipelineVersion, RunEntry, RunId, RunManifest,
)


class StorageError(RuntimeError):
    """A run cannot safely continue."""


@dataclass(frozen=True)
class Source:
    path: Path
    document_id: str | None = None


def digest_file(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


# Bump the pipeline revision when extraction or its storage classification changes.
PIPELINE_REVISION = "3D.2.1"
FINGERPRINT_REVISION = 2
RUNTIME_PACKAGES = (
    "charset-normalizer", "lxml", "numpy", "opencv-python", "opencv-contrib-python",
    "opencv-python-headless", "opencv-contrib-python-headless", "paddleocr",
    "paddlepaddle", "paddlex", "Pillow", "pydantic", "pydantic-core", "pypdfium2",
    "python-docx", "PyYAML",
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


def configured_pipeline(service: OCRService) -> PipelineVersion:
    """Capture configuration and runtime identity once per store instance."""
    components = {
        "fingerprint_revision": FINGERPRINT_REVISION,
        "extraction_config_sha256": digest_file(service._config("extraction.yaml")),
        # The model catalog includes model names, revisions and all pinned artifact hashes.
        "ocr_model_catalog_sha256": digest_file(service._config("ocr_models.json")),
        "ocr_settings": service.settings.model_dump(),
        "limits": service.limits,
        "python": python_version(),
        "packages": {name: _installed_version(name) for name in RUNTIME_PACKAGES},
        "libreoffice": _converter_identity(),
    }
    payload = json.dumps(components, sort_keys=True, separators=(",", ":"),
                         allow_nan=False).encode("utf-8")
    return PipelineVersion(pipeline_version=PIPELINE_REVISION,
                           configuration_sha256=hashlib.sha256(payload).hexdigest())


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
    return RunManifest.model_validate(wire).model_dump_json(indent=2).encode("utf-8")


def _read_manifest(path: Path) -> RunManifest:
    try:
        wire = json.loads(path.read_bytes())
        counts = wire.pop("counts")
        if not isinstance(counts, dict) or any(type(value) is not int for value in counts.values()):
            raise ValueError("Invalid count type")
        manifest = RunManifest.model_validate(wire)
        if counts != manifest.counts:
            raise ValueError("Inconsistent counts")
        return manifest
    except (OSError, ValueError, KeyError, AttributeError):
        raise StorageError("Run manifest is unreadable or invalid.") from None


class ExtractionStore:
    """Run only explicitly supplied inputs and resume by immutable run identity."""

    def __init__(self, root: Path, *, router: FileRouter | None = None,
                 version: PipelineVersion | None = None):
        self.root = Path(root).resolve()
        self._owns_router = router is None
        self.router = router if router is not None else FileRouter()
        self.version = (PipelineVersion.model_validate(version.model_dump()) if version is not None
                        else configured_pipeline(self.router.ocr))

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        if self._owns_router:
            self.router.ocr.close()

    def _inside(self, relative: str) -> Path:
        path = self.root / relative
        # Also reject symlink aliases within the store so runs cannot share destinations.
        if not path.is_relative_to(self.root) or path.resolve() != path:
            raise StorageError("Unsafe storage path.")
        return path

    def run(self, sources: list[Source], *, run_id: str | None = None) -> RunManifest:
        run_id = TypeAdapter(RunId).validate_python(uuid4().hex if run_id is None else run_id)
        paths = [Path(source.path).absolute() for source in sources]
        ids = [TypeAdapter(DocumentId).validate_python(source_document_id(path, source.document_id))
               for path, source in zip(paths, sources, strict=True)]
        if len(set(ids)) != len(ids):
            raise StorageError("Duplicate input document ID.")

        manifest_path = self._inside(f"manifests/{run_id}.json")
        lock = self._inside(f"manifests/{run_id}.lock")
        document_dir = self._inside(f"documents/{run_id}")
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        with _run_lock(lock):
            document_dir.mkdir(parents=True, exist_ok=True)
            return self._run_locked(paths, ids, run_id, manifest_path, document_dir)

    def _run_locked(self, paths, ids, run_id, manifest_path, document_dir):
        started_at = _now()
        entries = [self._inspect(path, doc_id) for path, doc_id in zip(paths, ids, strict=True)]
        if manifest_path.exists():
            manifest = _read_manifest(manifest_path)
            if (manifest.run_id != run_id or manifest.version != self.version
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
            manifest = RunManifest(run_id=run_id, version=self.version, started_at=started_at, entries=entries)
            _atomic_write(manifest_path, _manifest_bytes(manifest), replace=False)

        for temporary in (*manifest_path.parent.glob(f".{manifest_path.name}.*.tmp"),
                          *document_dir.glob(".*.json.*.tmp")):
            temporary.unlink(missing_ok=True)
        for path, entry in zip(paths, manifest.entries, strict=True):
            if entry.outcome is not None:
                continue
            self._process(path, manifest, entry)
            _atomic_write(manifest_path, _manifest_bytes(manifest), replace=True)

        manifest.completed_at = max(_now(), manifest.started_at)
        manifest.duration_seconds = (manifest.completed_at - manifest.started_at).total_seconds()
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

    def _process(self, path, manifest, entry):
        key = hashlib.sha256(entry.document_id.encode("utf-8")).hexdigest()
        relative = f"documents/{manifest.run_id}/{key}.json"
        output = self._inside(relative)
        if output.exists():
            # Recover a complete artifact published just before a checkpoint was interrupted.
            record, checksum = self._read_record(output, manifest, entry)
        else:
            started = perf_counter()
            try:
                document = self.router.extract(path, document_id=entry.document_id)
            except Exception:
                self._failure(entry, "extraction_error", "not_written")
                return
            finally:
                entry.extraction_seconds = perf_counter() - started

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
        if record.version.pipeline_version == "3D.2":
            outcome_matches = outcome_matches or _legacy_outcome(record) == entry.outcome
        if (checksum != entry.output_sha256 or record.document.extraction_status != entry.extraction_status
                or not outcome_matches):
            raise StorageError("Persisted output differs from its checkpoint.")
        return record
