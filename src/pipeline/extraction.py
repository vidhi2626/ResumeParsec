"""Route application requests through the existing persistent extraction store."""

from contextlib import ExitStack
from pathlib import Path
from typing import Sequence

from src.extraction.file_router import FileRouter
from src.resource_policy import ResourceUsage
from src.schemas.extraction_storage import PersistedDocument, RunManifest
from src.storage.extraction import ExtractionStore, Source, VerifiedArtifact


class ExtractionPipeline:
    """Reuse one store and router for explicit extraction runs and artifact reads."""

    def __init__(self, output_dir: Path, *, router: FileRouter | None = None,
                 router_policy_id: str | None = None):
        """Use an explicit, versioned policy ID for custom extraction behavior."""
        self._resources = ExitStack()
        self._store = self._resources.enter_context(
            ExtractionStore(output_dir, router=router, router_policy_id=router_policy_id),
        )
        self._closed = False

    def __enter__(self) -> "ExtractionPipeline":
        self._ensure_open()
        return self

    def __exit__(self, *_exc) -> None:
        self.close()

    def close(self) -> None:
        """Release owned OCR resources. A caller-supplied router remains open."""
        if not self._closed:
            self._closed = True
            self._resources.close()

    @property
    def last_resource_usage(self) -> ResourceUsage | None:
        return self._store.last_resource_usage

    def _ensure_open(self) -> None:
        if self._closed:
            raise RuntimeError("Extraction pipeline is closed.")

    def extract_one(self, source: Source, *, run_id: str | None = None) -> RunManifest:
        return self.extract_batch((source,), run_id=run_id)

    def extract_batch(self, sources: Sequence[Source], *, run_id: str | None = None) -> RunManifest:
        self._ensure_open()
        inputs = list(sources)
        if not inputs:
            raise ValueError("Supply at least one explicit input document.")
        return self._store.run(inputs, run_id=run_id)

    def load_document(self, run_id: str, document_id: str) -> PersistedDocument:
        self._ensure_open()
        return self._store.load_document(run_id, document_id)

    def load_verified_artifact(self, run_id: str, document_id: str) -> VerifiedArtifact:
        self._ensure_open()
        return self._store.load_verified_artifact(run_id, document_id)
