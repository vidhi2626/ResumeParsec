"""Pydantic schemas for Phase 2B dataset validation and extraction eligibility."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

ExtractionEligibility = Literal[
    "eligible_for_extraction",
    "deferred_format",
    "invalid_document",
    "password_protected",
    "review_required",
    "duplicate_excluded",
    "non_resume_excluded",
    "designated_test_only",
]


class ExtractionEligibilityRecord(BaseModel):
    """Per-file structural validation & eligibility record (separate from training approval)."""

    document_id: str
    destination_relative_path: str
    original_extension: str
    detected_format: str
    file_size_bytes: int = Field(ge=0)
    accessible: bool
    structural_status: str
    confirmed_issues: list[str] = Field(default_factory=list)
    suspected_issues: list[str] = Field(default_factory=list)
    is_oversized: bool = False
    is_canonical: bool
    duplicate_group_id: str | None = None
    in_test_linked_duplicate_group: bool = False
    existing_test_set_designation: str | None = None
    proposed_language: str
    language_verified: bool = False
    extraction_eligibility: ExtractionEligibility
    training_eligibility: str = "pending_review"
    authorization_status: str = "pending_verification"
    notes: str | None = None
