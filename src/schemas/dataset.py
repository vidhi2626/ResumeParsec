"""Pydantic schemas for Phase 2A dataset organization manifests and reports."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

DocumentType = Literal[
    "resume",
    "cover_letter",
    "job_description",
    "invoice",
    "non_resume_other",
    "uncertain",
]

ConfidenceLevel = Literal["high", "medium", "low", "unknown"]


class DatasetManifestEntry(BaseModel):
    """Single source-file entry in dataset_manifest.jsonl."""

    document_id: str
    original_relative_path: str
    original_filename: str
    destination_relative_path: str
    destination_filename: str
    original_extension: str
    detected_format: str
    file_size_bytes: int = Field(ge=0)
    sha256: str
    document_type: DocumentType
    document_type_status: str
    proposed_language: str
    language_code: str
    language_detection_method: str
    language_confidence: ConfidenceLevel
    language_verified: bool = False
    duplicate_group_id: str | None = None
    is_canonical: bool = True
    original_folder_category: str
    job_role_hint: str | None = None
    test_case_tags: list[str] = Field(default_factory=list)
    existing_test_set_designation: str | None = None
    validation_status: str
    authorization_status: str = "pending_verification"
    training_eligibility: str = "pending_review"
    review_reason: str | None = None
    organization_status: Literal["planned", "copied", "skipped_existing", "error"] = "planned"
