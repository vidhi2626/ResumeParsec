# Phase 3D.5.1 Ground-Truth Evaluation Schema

**APPROVED — Project-owner approved; independent audit completed — 98/100 (2026-12-27).**

## 1. Phase introduction and architecture fit

Phase 3D.5.1 defines the reference-data contract for future ground-truth evaluation. CommonDocument remains the application extraction result. ExtractionStore and QualityReport continue to describe persistence and observable quality. A reference document provides independent annotation evidence and has a separate lifecycle.

## 2. Objectives and requirements

Preserve explicit source identity, page text, block order, coordinates and reviewer metadata. Reject inconsistent reference structures and unsupported versions. A ground-truth reference and its manifest are evaluation-only, and training_eligible is always false.

## 3. Technical concepts and fundamentals

A source identifier distinguishes the logical source. Its SHA-256 identifies source bytes. An evaluation document ID distinguishes a reference record. A reference digest can bind a manifest entry to exact UTF-8 JSON bytes. Annotations record what the reviewer approved.

## 4. Technology and library selection

Use existing Pydantic and Python dependencies. Frozen models and tuple collections reduce accidental mutation. Schema version 1 rejects unknown fields. The package has independent types and no imports from OCR, extraction, quality or storage.

## 5. Internal backend execution

Python supplies mappings, model objects or UTF-8 JSON to Pydantic. Its native core validates individual fields and JSON syntax. Python model validators check relationships. The diagnostic wrapper maps validation failures to stable issue codes and safe schema locations. This workflow opens no source or reference file.

## 6. Implemented architecture and workflow diagrams

```mermaid
flowchart TD
    A[Caller-supplied reference or manifest] --> B[Independent GroundTruth models]
    B --> C[Field and relationship validation]
    C --> D[Typed reference or manifest]
    C --> E[Categorical validation report]
    F[Existing extraction pipeline] --> G[CommonDocument and quality reports]
    D -. Future accuracy evaluation .-> H[Later evaluation stage]
    G -. Future accuracy evaluation .-> H
```

```mermaid
stateDiagram-v2
    [*] --> draft
    draft --> annotated: annotation time and completed pages
    annotated --> verified: verifier ID and verification time
```

## 7. Execution trace

A caller supplies a fictional draft with an opaque actor ID and provenance. On completion, a transition adds the annotation time and validates the page content. Verification records the actor and time while preserving the annotation history and reference text. A separate manifest references the resulting document and declares its digest.

## 8. Folder structure and responsibilities

src/evaluation/ground_truth/schemas.py defines documents, pages, blocks, annotation metadata and manifests. validation.py defines safe diagnostics and validate_ground_truth. The package init exposes the public interface. tests/test_ground_truth_schema.py contains synthetic regression cases.

## 9. Source code and function-level interface

```python
from src.evaluation.ground_truth import GroundTruthDocument, validate_ground_truth

report = validate_ground_truth(payload, kind="document")
if report.status == "valid":
    reference = GroundTruthDocument.model_validate_json(payload)
    serialized = reference.model_dump_json()
```

The wrapper also accepts a mapping or model instance. Use kind="manifest" for dataset manifests. Use transition_annotation to advance an existing document. The function returns a new validated reference and keeps the original reference intact.

## 10. Algorithms and validation rules

Source and reference digests use exactly 64 lowercase hexadecimal characters. Pages start at one and appear contiguously in order. Reading order starts at zero and is contiguous across the document. Block and evaluation document IDs are unique within their document and manifest scopes. Blocks refer to existing pages and follow page sequence. Optional page dimensions must be supplied together with a frame. Boxes require positive finite extents in an explicit frame and must fit recorded page bounds when dimensions exist. Blank reference text after draft requires an intentionally empty page. Such pages cannot contain text blocks. All checks preserve the original characters and whitespace.

## 11. Data representation and integrity

GroundTruthDocument embeds ordered pages and blocks, language metadata, source identity, and AnnotationMetadata. GroundTruthManifest holds typed document references and declared exact-byte digests. Required document_count and derived or supplied annotation-status counts must agree with the references. Timestamp fields require timezone information and follow creation, annotation and verification order. Verification requires a verifier ID and timestamp. Version 1 must be supplied explicitly on documents and manifests.

## 12. Complete synthetic examples

The source digest below describes a temporary synthetic PDF containing a fictional line and a blank second page. Page two demonstrates the explicit blank-page convention. The manifest reference digest describes the exact document JSON block as UTF-8 with no terminal newline. The last example shows the report produced after removing the verifier ID.

Document

```json
{
  "evaluation_document_id": "reference-01",
  "source_id": "fixture-01",
  "source_sha256": "d7aa6157dfc7a51f5e3f87d6839d9f90f8222810dfd0b6fdb4813590d2f2fe33",
  "source_format": "pdf",
  "language": {
    "primary_tag": "en",
    "additional_tags": []
  },
  "annotation": {
    "status": "verified",
    "annotator_id": "actor-01",
    "provenance": {
      "method": "synthetic_fixture",
      "reference_id": "fixture-revision-1"
    },
    "annotated_at": "2026-01-01T11:00:00Z",
    "verifier_id": "actor-02",
    "verified_at": "2026-01-01T12:00:00Z"
  },
  "created_at": "2026-01-01T10:00:00Z",
  "schema_version": "1",
  "pages": [
    {
      "page_number": 1,
      "reference_text": "Synthetic engineer",
      "intentionally_empty": false
    },
    {
      "page_number": 2,
      "reference_text": "",
      "intentionally_empty": true
    }
  ],
  "blocks": [
    {
      "block_id": "b0",
      "page_number": 1,
      "reference_text": "Synthetic engineer",
      "reading_order": 0,
      "block_type": "paragraph"
    }
  ],
  "training_eligible": false
}
```

Manifest

```json
{
  "dataset_id": "synthetic-reference-set",
  "schema_version": "1",
  "created_at": "2026-01-01T12:00:00Z",
  "documents": [
    {
      "evaluation_document_id": "reference-01",
      "source_id": "fixture-01",
      "source_sha256": "d7aa6157dfc7a51f5e3f87d6839d9f90f8222810dfd0b6fdb4813590d2f2fe33",
      "reference_sha256": "e63aa9421d23f87aef2b19f472fff87a2a421a8dfcdb545b5b7e0eba9d42d787",
      "annotation_status": "verified"
    }
  ],
  "annotation_status_counts": {
    "draft": 0,
    "annotated": 0,
    "verified": 1
  },
  "integrity": {
    "algorithm": "sha256",
    "reference_digest_scope": "exact_json_bytes",
    "document_count": 1
  },
  "training_eligible": false
}
```

Validation report

```json
{
  "schema_version": "1",
  "payload_kind": "document",
  "status": "invalid",
  "issues": [
    {
      "code": "missing_verification_metadata",
      "location": [
        "annotation"
      ]
    }
  ],
  "training_eligible": false
}
```

## 13. Computational resources

The schema only validates in-memory data and parses JSON. The 8 GB and ten-document product performance goals remain separate. No throughput or RSS benchmark was taken for this schema-only phase.

## 14. Optimization and implementation choices

Page checks build one lookup and block validation walks the input sequence once. Manifest uniqueness and counters use linear passes. Normal validation does not sort pages or rewrite block order. Annotation transitions reconstruct and revalidate the model to protect its invariants.

## 15. Testing and validation

Synthetic tests cover valid and malformed contracts, explicit lifecycle transitions, verified metadata, Unicode including decomposed characters and non-Latin scripts, page references, duplicate identities, geometry, timestamps, serialization and diagnostic privacy. Extraction regressions use the existing synthetic tests.

## 16. Errors, debugging and lifecycle

validate_ground_truth emits codes such as duplicate_block_id, invalid_page_reference, missing_verification_metadata and unsupported_schema_version. It discards raw exception inputs and messages. Direct model validation remains useful for trusted development. A standalone imported snapshot can demonstrate state consistency. It cannot establish the actual transition history. Use the explicit transition method to enforce succession within this API.

## 17. Security and privacy controls

Diagnostic reports contain categories and schema coordinates only. They omit reference text, actor IDs, source IDs and unexpected key names. Reference documents themselves contain text and must be treated as private. Tests used synthetic fixtures only. All 23 metadata size and timestamp records matched the prior snapshot, and all six model digests matched. Git ignore probes covered the existing private annotations, extraction output and report paths.

## 18. Actual results and measurements

The focused run passed 40 tests in 0.22 s. The first focused run exposed a missing invalid-JSON issue mapping. It was corrected before the full regressions. The two sequential runs each passed 256 tests, including all 216 prior tests, with no failures or skips. The module run took 67.70 s and the console run took 72.31 s. Each emitted one existing optional Paddle ccache warning. pip check reported no broken requirements. No extraction accuracy, throughput or RSS metric was taken for this schema-only phase.

## 19. Limitations and future improvements

Manifest validation checks declared metadata and counts. It does not read and verify referenced JSON or source bytes. Language tags receive syntactic checks without a language registry or detection. Source format and block kind use flexible tokens. The schema cannot establish transcription correctness, physical page completeness or that a block is a contiguous page substring. Imported verification claims require an external trust process. For an unpaginated source, a caller may declare a single logical reference page. This phase adds no corpus persistence or evaluation engine.

## 20. Connection to later phases

A later approved subphase can align versioned references with verified extraction artifacts using opaque source identity and byte digests. Language metadata and coordinate frames are explicit, so later multilingual references need no extraction workflow changes. Scoring and corpus-level approval stay separate.

## 21. Reproduction commands

```powershell
.venv-inference/Scripts/python.exe -m pytest -q tests/test_ground_truth_schema.py --tb=short
.venv-inference/Scripts/python.exe -m pytest -q --tb=short
.venv-inference/Scripts/pytest.exe -q --tb=short
.venv-inference/Scripts/python.exe -m pip check
git diff --check
```

## 22. Technical glossary

Ground truth is the intended reference annotation. A coordinate frame specifies origin and units. An opaque identifier carries no participant name or source path. A digest fingerprints bytes. A lifecycle transition records movement between annotation states.

## 23. Interview questions and answers

Why separate ground truth from CommonDocument? Evaluation references and predictions serve different roles and evolve independently. Why preserve whitespace? A future scorer can explicitly choose normalization. Why keep expected digests and safe diagnostics separate? Integrity comparisons need byte identity, while operational logs should reveal only what failed.

## 24. Verified references

See src/evaluation/ground_truth/schemas.py, src/evaluation/ground_truth/validation.py and tests/test_ground_truth_schema.py. Phase 3D.4 describes observable extraction quality and the previous verified baseline.
