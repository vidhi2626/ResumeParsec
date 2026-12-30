"""Versioned records for human review of version-1 ground truth."""

from hashlib import sha256
import json
from typing import Annotated, Literal

from pydantic import AwareDatetime, Field

from src.evaluation.ground_truth.schemas import (
    Digest, GroundTruthDocument, GroundTruthManifest, GroundTruthModel, OpaqueId, PageNumber,
)


def review_bytes(model: GroundTruthModel) -> bytes:
    """Serialize exact text in a stable UTF-8 JSON representation."""
    return json.dumps(model.model_dump(mode="json"), sort_keys=True,
                      ensure_ascii=False, separators=(",", ":")).encode("utf-8")


ReviewNote = Annotated[str, Field(min_length=1, max_length=2048, pattern=r"\S")]
ReviewAction = Literal["intake", "annotate", "dispute", "adjudicate", "verify"]


class SourceBinding(GroundTruthModel):
    fixture_id: OpaqueId
    manifest_sha256: Digest
    draft_sha256: Digest
    source_path: str
    draft_path: str
    page_count: PageNumber
    page_convention: Literal["physical", "logical"]


class ReviewEvidence(GroundTruthModel):
    """A human-supplied locator at document, page or block scope."""

    locator: ReviewNote
    page_number: PageNumber | None = None
    block_id: OpaqueId | None = None


class ReviewRevision(GroundTruthModel):
    workflow_schema_version: Literal["1"] = "1"
    parent_revision_id: Digest | None
    action: ReviewAction
    actor_id: OpaqueId | None
    recorded_at: AwareDatetime
    reason: ReviewNote
    binding: SourceBinding
    reference: GroundTruthDocument
    evidence: tuple[ReviewEvidence, ...] = ()
    alternative: GroundTruthDocument | None = None
    resolves_dispute_id: Digest | None = None
    training_eligible: Literal[False] = False

    @property
    def revision_id(self) -> str:
        return sha256(review_bytes(self)).hexdigest()


class ReviewSelection(GroundTruthModel):
    document_id: OpaqueId
    revision_id: Digest


class PublishedReference(GroundTruthModel):
    revision_id: Digest
    reviewed_revision_id: Digest
    source_binding: SourceBinding
    reference_json: str


class ReviewPublication(GroundTruthModel):
    publication_schema_version: Literal["1"] = "1"
    manifest: GroundTruthManifest
    references: tuple[PublishedReference, ...]
    training_eligible: Literal[False] = False
