# Phase 3D.4 Extraction Validation and Quality Checks

**Phase 3D.4: APPROVED — Independent Audit Completed — 97/100.**

## 1. Phase introduction and architecture fit

The roadmap separates extraction from downstream preprocessing and learning. Phase 3D.3 already routes explicit inputs and persists outcomes. Phase 3D.4 adds read-only quality review over verified artifacts. Structural validity means the document conforms to schema. Extraction outcome reflects pipeline execution. Integrity binds artifact bytes to the stored checksum and identity. Observable quality checks signal likely issues. Accuracy requires a trusted reference transcript.

## 2. Objectives and requirements

Keep original text, artifacts, manifests and training eligibility intact. Report actionable findings separately from extraction outcomes. Evaluate text, pages, spatial metadata and available OCR confidence without another model, OCR pass or language policy embedded in storage.

## 3. Technical concepts and fundamentals

A verdict concerns observable issues under one policy. A deterministic issue follows a declared invariant, such as no nonblank text. A heuristic issue uses an imperfect proxy, such as overlapping exact text. A heuristic warning requires review and never proves text is wrong. Pass means no enabled check detected an issue.

## 4. Technology and library selection

Use Pydantic for typed reports and Python standard-library functions for Unicode, statistics and hashing. Existing PDF and OCR backends remain unchanged. Ground-truth matching, confidence calibration and semantic scoring are outside this phase.

## 5. Internal backend execution

ExtractionStore reads the manifest and artifact, runs the existing Pydantic envelope validation and verifies identity, recorded outcome and SHA-256. The verifier returns the same object with its verified checksum and outcome. The Python validator uses bounded passes over that in-memory object, with no second disk read of the artifact per validation. JSON serialization uses the report model. No model load or backend inference is required.

## 6. Implemented architecture and workflow diagrams

```mermaid
flowchart TD
    A[Explicit run ID and document ID] --> B[QualityValidator]
    B --> C[ExtractionPipeline verified retrieval]
    C --> D[Existing store and manifest checks]
    D --> E{Verified artifact?}
    E -->|No| F[Categorical fail report]
    E -->|Yes| G[Text, page, geometry, OCR and diagnostics checks]
    G --> H[Pass, review or fail report]
    D --> I[Immutable artifact and manifest]
```

```mermaid
sequenceDiagram
    Caller->>Validator: validate with pipeline and IDs
    Validator->>Store: existing verified artifact retrieval
    Store-->>Validator: envelope plus verified checksum and historical outcome
    Validator-->>Caller: quality report separate from artifact
```

## 7. Execution trace

A fictional scanned PDF is extracted and persisted through the normal 3D.3 API. The validator takes the recorded IDs, retrieves the envelope and compares its checksum through the store. It counts only OCR confidence that the extractor supplied. It then returns a separate report with the original outcome and policy digest. If the artifact cannot be verified, structure and content checks are marked not_run and untrusted metadata stays null.

## 8. Folder structure and responsibilities

src/quality/extraction.py contains the validator and observations. src/schemas/extraction_quality.py defines policy, checks and report schema. The existing pipeline and store expose load_verified_artifact alongside their compatible load_document methods. tests/test_extraction_quality.py and scripts/benchmark_extraction_quality.py exercise the feature.

## 9. Function-level interface

```python
from pathlib import Path
from src.pipeline import ExtractionPipeline
from src.quality import QualityValidator

with ExtractionPipeline(Path("synthetic-results")) as pipeline:
    validator = QualityValidator()
    report = validator.validate(pipeline, run_id, logical_document_id)
    report_json = report.model_dump_json(indent=2)
```

Use a new validator instance for a modified QualityPolicy. Store configuration and policy fingerprints are independent. The caller owns serialized quality reports and should write them separately from any extraction manifest or artifact.

## 10. Validation algorithms and thresholds

Text flags absent nonblank characters as blocking. U+FFFD may indicate a decode replacement and is review-only. C0 and C1 controls outside TAB, LF, FF and CR are review-worthy because those four are conventional layout controls. Unicode format characters and non-ASCII scripts are preserved. Optional metadata remains optional. Numbering gaps, page-order regressions and contradictions between supplied page states and blocks are reported.

Known coordinate frames must agree before comparing extents. A 1-point or 1-pixel tolerance avoids flagging trivial rounding. Distinct frames are flagged for review and are never combined. Degenerate or out-of-page boxes prompt review. Existing schema checks reject non-finite or inverted boxes and invalid offsets.

Suspected duplicate text requires exact Unicode equality on the same page and known frame, plus intersection-over-union of at least 0.70. High overlap limits accidental matches from separate occurrences. The prior eight matching boxes cap work per block. Vertical-order warnings require consecutive same-page boxes with at least 80 percent overlap of the smaller horizontal extent, plus disjoint reverse vertical order outside the tolerance. This strong overlap reduces cross-column warnings. The vertical heuristic can be disabled and neither rule assumes a horizontal reading direction.

Scores strictly below 0.80 receive a warning, matching the current OCR service convention. The threshold is a review trigger without calibration. Distribution metrics are minimum, median, mean and maximum over reported OCR scores. Counts expose missing scores and digital blocks receive no score. All tunable thresholds enter a canonical policy fingerprint once per validator.

## 11. Data representation and status classification

| Quality status | Rule |
|---|---|
| pass | All applicable checks have no issues |
| review | One or more warning results and no blocking errors |
| fail | Artifact verification failed, usable text is absent, or the recorded extraction outcome is blocking |

A partial outcome with text receives review. Original success can also receive review. Findings contain codes, severity, deterministic or heuristic type, page numbers and numeric reading-order references. Report schema is version 1 and validator version is 3D.4. training_eligible is always false. Extraction diagnostics are counted across emitted document and page scopes, so a message repeated by the extractor can be counted twice. Raw messages never appear.

## 12. Complete synthetic report example

This example was emitted for a scanned fixture in the mixed-format benchmark. Source and artifact digests come from verified storage.

```json
{
  "report_schema_version": "1",
  "validator_version": "3D.4",
  "logical_document_id": "scanned",
  "run_id": "0283fd21df9746f5986c15e217da52ce",
  "source_sha256": "2b273fac99d1dd8f37564f75f5f1179bfde875cec4f9458e985e80d6200875e3",
  "artifact_sha256": "8dbc0e81c2176a71db0a3da780f070d833fb34717ba56a80bdc688d5867f7120",
  "policy_sha256": "4527a32d1d6ab53cdd281cf9a837271c71fb75b6b7dcb57e628a8b0d1b88b14e",
  "original_outcome": "successful",
  "status": "pass",
  "checks": [
    {
      "check": "artifact_integrity",
      "status": "pass",
      "issues": []
    },
    {
      "check": "structure",
      "status": "pass",
      "issues": []
    },
    {
      "check": "text",
      "status": "pass",
      "issues": []
    },
    {
      "check": "pages",
      "status": "pass",
      "issues": []
    },
    {
      "check": "geometry",
      "status": "pass",
      "issues": []
    },
    {
      "check": "reading_order",
      "status": "pass",
      "issues": []
    },
    {
      "check": "duplicates",
      "status": "pass",
      "issues": []
    },
    {
      "check": "ocr",
      "status": "pass",
      "issues": []
    },
    {
      "check": "diagnostics",
      "status": "pass",
      "issues": []
    }
  ],
  "metrics": {
    "text_characters": 46,
    "recorded_pages": 1,
    "text_blocks": 3,
    "blocks_with_boxes": 3,
    "warnings": 0,
    "errors": 0,
    "ocr_confidence": {
      "ocr_blocks": 3,
      "scored_blocks": 3,
      "missing_scores": 0,
      "low_confidence_blocks": 0,
      "minimum": 0.9896231889724731,
      "median": 0.9997808337211609,
      "mean": 0.9964331189791361,
      "maximum": 0.9998953342437744
    }
  },
  "unavailable_metrics": {},
  "retrieval_seconds": 0.007242499999847496,
  "validation_seconds": 9.659999977884581e-05,
  "training_eligible": false
}
```

## 13. Computational resources

Development host is Windows with an Intel Core i7-13650HX and about 23.73 GiB system RAM. Extraction uses four configured OCR CPU threads. Quality checks are sequential CPU operations with no additional model. Physical 8 GB deployment remains unverified.

## 14. Optimization and measurement boundaries

The validator uses text and block references already in memory. Layout grouping retains at most eight prior boxes per equal-text page and frame key. OCR median sorts reported scores. Benchmark isolates verified retrieval, checks and JSON serialization, records the first combined run, then repeats checks on the same ten persisted documents. Repeats do not run OCR.

## 15. Testing and validation

Synthetic cases cover digital and OCR reports, unavailable scores, Unicode and control observations, geometry, duplicates, legitimate repeats, page and reading order, partial outcomes, schema rejections, identity, immutable artifacts, privacy and failure isolation. Existing model and storage tests remain intact.

## 16. Errors, debugging and recovery

An unreadable artifact, corrupt checksum or invalid serialized CommonDocument yields artifact_unverified. The report gives a generic category and omits exceptions, text, paths and untrusted metadata. A later independent validation still runs. Wrong offsets and inverted geometry remain rejected by the existing schema and are tested at that boundary.

## 17. Security and privacy controls

Reports contain only opaque IDs, digests, timings, categories and numeric references. No text, raw extractor messages, filenames or paths are emitted. Candidate and pilot contents were not opened. All 23 metadata sizes and timestamps match the existing snapshot. All six pinned OCR model digests match. Production data/extracted stayed empty and Git ignore probes covered outputs and reports.

## 18. Actual benchmark and regression results

The focused quality run passed 29 tests in 3.00 s. The full module run passed 216 tests in 62.34 s. The subsequent console run passed 216 in 58.63 s. Both full runs included all 187 existing tests, with zero failures or skips and one optional Paddle ccache warning. pip check reported no broken requirements.

Run boundaries include fresh extraction and storage once per batch, then five quality passes over existing files per batch. The table gives seconds. Stage medians are calculated independently and can differ from their sum. Quality duration measures checking and metrics before report construction. The first quality pass includes Python report construction and loop overhead.

| Stage | Cold | Warm |
|---|---:|---:|
| Extraction and storage | 11.688868 | 8.017668 |
| First quality pass including retrieval and serialization | 0.108522 | 0.105236 |
| Combined through first quality pass | 11.797394 | 8.122911 |
| Median verified retrieval | 0.014833 | 0.015831 |
| Median quality checks | 0.000499 | 0.000525 |
| Median report serialization | 0.000106 | 0.000110 |

Quality initialization took 0.000162 s. Peak combined process-tree RSS was 848,084,992 bytes at 20 ms sampling. Both batches extracted ten successful documents. Cold quality outcomes were {'pass': 10, 'review': 0, 'fail': 0} and warm outcomes were {'pass': 10, 'review': 0, 'fail': 0}. One OCR initialization served both batches, with 5 calls after cold and 10 after warm. Zero audited Python network attempts. Phase 3D.3 reported 11.9286 s cold, 8.1480 s warm and 799.0 MiB RSS for extraction and storage. The input generator is shared. These are independent runs, and the current RSS includes quality checks.

Median quality checking time per document, seconds

| Format | Cold artifact batch | Warm artifact batch |
|---|---:|---:|
| digital | 0.000042 | 0.000044 |
| scanned | 0.000059 | 0.000060 |
| mixed | 0.000063 | 0.000062 |
| docx | 0.000038 | 0.000037 |
| doc | 0.000037 | 0.000041 |
| rtf | 0.000037 | 0.000037 |
| txt | 0.000040 | 0.000037 |
| png | 0.000061 | 0.000062 |
| jpg | 0.000059 | 0.000067 |
| jpeg | 0.000059 | 0.000058 |

## 19. Limitations and false positives or negatives

A replacement graphic may be intentional. Overlap can be legitimate or differ slightly enough to evade detection. Top-to-bottom heuristics can misread complex layouts and can be disabled. Unavailable coordinates, pages and scores limit coverage. Missing interior and leading pages may be signaled, but unknown trailing page counts cannot be inferred. Manifest checks detect inconsistency, not intentional rewriting of both a document and its manifest by a trusted writer. Neither verified storage nor a quality pass establishes text accuracy. Prior LibreOffice conversion latency remains unchanged. Physical deployment and full-product latency remain unverified.

## 20. Connection to later phases

Reporting stays language independent and preserves Unicode. The existing OCR service still selects English models. Later language policies can adjust vertical heuristics and thresholds without changing envelope contracts. Ground-truth evaluation and later ingestion or training gates remain outside this phase.

## 21. Reproduction commands

```powershell
.venv-inference/Scripts/python.exe -m pytest -q tests/test_extraction_quality.py --tb=short
.venv-inference/Scripts/python.exe -m pytest -q --tb=short
.venv-inference/Scripts/pytest.exe -q --tb=short
.venv-inference/Scripts/python.exe -m pip check
.venv-inference/Scripts/python.exe -m scripts.benchmark_extraction_quality
```

## 22. Technical glossary

IoU is intersection area divided by union area. A policy digest identifies the enabled rules and settings. A check can be not_run when its input is unverified, or not_applicable when optional evidence is absent. RSS samples resident process-tree memory.

## 23. Interview questions and answers

Why keep original outcome? It reports execution and remains immutable. Why compare duplicate geometry? Repeated text can be intentional at different locations. Why retain missing confidence? A synthetic score would distort the distribution. Why is pass insufficient for training? It only reflects enabled proxy checks, while review and ground-truth validation have distinct roles.

## 24. Verified references

See src/quality/extraction.py, src/schemas/extraction_quality.py, src/storage/extraction.py and tests/test_extraction_quality.py. Phase 3D.3 records the extraction and storage baseline. scripts/benchmark_extraction_quality.py and the verification logs record this phase's workload and measured results.

### Project-owner sign-off

The project owner approved Phase 3D.4 based on the independent audit. The audit recorded 216 passing tests through both regression commands, a passing pip check, passing Git hygiene and privacy checks, verified dataset integrity, six matching OCR model checksums, and synchronized documentation.

Open items remain. OCRConfidenceMetrics cross-field validation is a minor future improvement. Cold combined execution took 11.797 seconds against the 10-second engineering target. Physical 8 GB deployment, full-product latency, and ground-truth extraction accuracy remain unverified.

Phase 3D.3 requires its own independent audit and approval record. Confirm any separate approval against its own evidence before changing its status.
