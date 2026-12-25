"""Versioned JSON envelopes and operational manifests."""
from hashlib import sha256
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, computed_field, model_validator

from src.schemas.document import CommonDocument, ExtractionStatus

Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
RunId = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]
DocumentId = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")]
Duration = Annotated[float, Field(ge=0, allow_inf_nan=False)]
Outcome = Literal["successful", "partial", "failed", "skipped", "unsupported"]
Failure = Literal["missing_source", "source_unreadable", "source_changed",
                  "extraction_error", "invalid_document", "write_error", "invalid_output"]


class StorageModel(BaseModel):
    model_config = ConfigDict(extra="forbid", revalidate_instances="always")


class PipelineVersion(StorageModel):
    schema_version: Literal["1"] = "1"
    pipeline_version: Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")]
    configuration_sha256: Digest


class PersistedDocument(StorageModel):
    run_id: RunId
    logical_document_id: DocumentId
    source_sha256: Digest
    version: PipelineVersion
    training_eligible: Literal[False] = False
    document: CommonDocument

    @model_validator(mode="after")
    def check_identity(self):
        # Rebuild the nested model, including mutable nested fields and model_copy changes.
        self.document = CommonDocument.model_validate(self.document.model_dump(warnings=False))
        if self.document.document_id != self.logical_document_id:
            raise ValueError("Document ID differs from the envelope.")
        return self


class RunEntry(StorageModel):
    document_id: DocumentId
    source_sha256: Digest | None = None
    outcome: Outcome | None = None
    extraction_status: ExtractionStatus | None = None
    persistence_status: Literal["pending", "persisted", "not_written", "failed"] = "pending"
    output_path: str | None = None
    output_sha256: Digest | None = None
    failure_code: Failure | None = None
    extraction_seconds: Duration | None = None
    validation_seconds: Duration | None = None
    persistence_seconds: Duration | None = None
    hashing_seconds: Duration = 0
    training_eligible: Literal[False] = False

    @model_validator(mode="after")
    def check_state(self):
        persisted = self.persistence_status == "persisted"
        if persisted != all(x is not None for x in (
            self.output_path, self.output_sha256, self.source_sha256, self.extraction_status
        )) or (not persisted and (self.output_path is not None or self.output_sha256 is not None)):
            raise ValueError("Persisted entries require complete output metadata.")
        if (self.outcome is None) != (self.persistence_status == "pending"):
            raise ValueError("Only pending entries may lack an outcome.")
        if persisted and (self.failure_code is not None or self.outcome == "skipped"):
            raise ValueError("Persisted entries cannot have a storage failure or skipped outcome.")
        if persisted:
            if self.outcome == "successful" and self.extraction_status != "success":
                raise ValueError("Successful outcomes require successful extraction.")
            if (self.outcome == "unsupported") != (self.extraction_status == "unsupported"):
                raise ValueError("Unsupported outcomes must match extraction status.")
            if self.outcome == "partial" and self.extraction_status in {"empty", "failed", "encrypted"}:
                raise ValueError("Partial outcomes require an extraction status that permits usable text.")
        if not persisted and self.outcome is not None:
            if self.outcome not in {"failed", "skipped"} or self.failure_code is None:
                raise ValueError("Unpersisted terminal entries require a failure code.")
        if self.persistence_status == "pending" and self.failure_code is not None:
            raise ValueError("Pending entries cannot have a failure code.")
        return self


class RunManifest(StorageModel):
    run_id: RunId
    version: PipelineVersion
    started_at: AwareDatetime
    completed_at: AwareDatetime | None = None
    duration_seconds: Duration | None = None
    entries: list[RunEntry]

    @model_validator(mode="after")
    def check_entries(self):
        if len({entry.document_id for entry in self.entries}) != len(self.entries):
            raise ValueError("Duplicate document ID.")
        if (self.completed_at is None) != (self.duration_seconds is None):
            raise ValueError("Completion timestamp and duration must be recorded together.")
        if self.completed_at is not None and (
            self.completed_at < self.started_at or any(e.outcome is None for e in self.entries)
        ):
            raise ValueError("Invalid completed manifest.")
        for entry in self.entries:
            if entry.output_path is not None:
                key = sha256(entry.document_id.encode("utf-8")).hexdigest()
                if entry.output_path != f"documents/{self.run_id}/{key}.json":
                    raise ValueError("Unexpected relative output path.")
        return self

    @computed_field
    @property
    def counts(self) -> dict[str, int]:
        counts = dict.fromkeys(("successful", "partial", "failed", "skipped", "unsupported"), 0)
        for entry in self.entries:
            if entry.outcome is not None:
                counts[entry.outcome] += 1
        return counts
