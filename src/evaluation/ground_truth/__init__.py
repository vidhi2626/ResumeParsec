"""Ground-truth schemas and safe validation for future extraction evaluation."""

from src.evaluation.ground_truth.schemas import (
    AnnotationMetadata,
    AnnotationProvenance,
    AnnotationStatusCounts,
    GroundTruthBlock,
    GroundTruthBoundingBox,
    GroundTruthDocument,
    GroundTruthDocumentReference,
    GroundTruthManifest,
    GroundTruthPage,
    LanguageMetadata,
    ManifestIntegrity,
)
from src.evaluation.ground_truth.validation import (
    GroundTruthIssueCode,
    GroundTruthValidationIssue,
    GroundTruthValidationReport,
    validate_ground_truth,
)

__all__ = [
    "AnnotationMetadata", "AnnotationProvenance", "AnnotationStatusCounts", "GroundTruthBlock",
    "GroundTruthBoundingBox", "GroundTruthDocument", "GroundTruthDocumentReference",
    "GroundTruthIssueCode", "GroundTruthManifest", "GroundTruthPage", "GroundTruthValidationIssue",
    "GroundTruthValidationReport", "LanguageMetadata", "ManifestIntegrity", "validate_ground_truth",
]
