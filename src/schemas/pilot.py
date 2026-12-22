"""Pydantic schema for Phase 2C provisional pilot dataset manifest."""

from __future__ import annotations

from pydantic import BaseModel, Field


class PilotManifestEntry(BaseModel):
    """Reference entry for a selected pilot resume (no file duplication)."""

    document_id: str
    dataset_relative_path: str
    original_relative_path: str
    file_extension: str
    detected_format: str
    file_size_bytes: int = Field(ge=0)
    sha256: str
    proposed_language: str
    language_verified: bool = False
    duplicate_group_id: str | None = None
    extraction_eligibility: str
    authorization_status: str = "pending_verification"
    selection_reason: str
    original_folder_category: str
    test_case_tags: list[str] = Field(default_factory=list)
    expected_extraction_method: str
    actual_extraction_method: str = "pending"
    actual_page_count: str = "pending"
    pilot_processing_status: str = "pending_authorization"
