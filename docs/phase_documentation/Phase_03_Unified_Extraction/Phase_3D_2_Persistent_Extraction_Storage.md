# Phase 3D.2 Persistent Extraction Storage

## 1. Phase introduction and architecture fit

The existing signature router produces a CommonDocument. Phase 3D.2 adds a local repository for validated extraction results and operational checkpoints. It accepts explicit input lists. A phase-wide extraction pipeline and storage consumers are outside this scope.

## 2. Objectives and requirements

Keep every run addressable and protect earlier extraction results. Preserve original Unicode, geometry, reading order and provenance. Record separate extraction and persistence states. Keep run metadata free of extracted text. English is the current extraction policy. Storage keys and validation are language-independent.

## 3. Technical concepts and fundamentals

A logical ID identifies the document for its caller. A SHA-256 digest identifies the observed source bytes. A run ID identifies a distinct attempt. A configuration fingerprint and a schema version identify the execution and wire contract. Two logical IDs can point to identical bytes.

## 4. Technology and library selection

Pydantic provides typed JSON boundaries. Python standard-library hashing, filesystem operations and locking implement the local repository. Direct writes can expose partial JSON. A database would add migration and operational surface outside this phase. No new dependency was added.

## 5. Internal backend execution

The Python service streams each file through hashlib.file_digest and routes the original file through the existing backend. Pydantic serializes with its native core. The operating system flushes staged bytes via fsync and arbitrates publication and run locks. OCR remains on its existing owner thread.

## 6. Implemented architecture and workflow

```mermaid
flowchart TD
    A[Explicit sources] --> B[Fingerprint and freeze input order]
    B --> C[Create or resume locked manifest]
    C --> D[Reuse FileRouter]
    D --> E[Validate document and serialized JSON]
    E --> F[Publish immutable output]
    F --> G[Publish manifest checkpoint]
    G --> H[Finalize run counts]
```

## 7. Execution trace

The caller supplies synthetic-01 and a fictional TXT path. The first checkpoint records its digest as pending. The router emits a digital CommonDocument. The store checks the bytes again, round-trips the envelope, publishes it and checkpoints its digest. A crash after publication can be recovered from the matching complete envelope.

## 8. Folder structure and responsibilities

src/storage/extraction.py owns batches, locking and filesystem writes. src/schemas/extraction_storage.py owns versioned records and manifests. The caller supplies the root, conventionally data/extracted. documents/<run-id>/ holds immutable artifacts and manifests/ stores the checkpoint and coordination file. Tests and benchmarks use temporary roots.

## 9. Function-level interface

ExtractionStore.run takes explicit Source items and an optional run ID. Supply the same run ID and ordered ID and digest pairs to resume. load_document accepts the run ID and logical ID and checks the artifact against the manifest. Closing a store context closes its owned OCR service. Callers own a supplied router.

## 10. Hashing and identity details

digest_file streams source bytes and checks the digest again after extraction. Authorized opaque IDs pass through unchanged. The default is the normalized-path UUID from 3D.1. A supplied ID enables relocation. Output filenames hash logical IDs. Both run and read entry points validate the logical ID and the 32-digit lowercase hexadecimal run ID before accessing the manifest.

Pipeline revision 3D.2.1 is an explicit code version. Schema version 1 and all wire fields remain compatible. Fingerprint recipe 2 emits canonical JSON and hashes it once per store instance. Components include extraction YAML and OCR catalog byte hashes, effective OCR settings and limits, Python and selected installed distribution versions, and the detected LibreOffice launcher and sibling soffice.bin hashes when readable. Missing runtime components use null. The catalog hash binds model names, revisions and expected artifact hashes. The OCR loader continues to verify weights before loading. Native libraries or environment changes outside the captured inputs may still affect extraction.

Historical 3D.2 checkpoints remain readable. On a historical read the old outcome is accepted only if it matches the original classifier and the checksum, source identity, version and raw extraction status all match. Completed manifests keep their historical counts. Resume under a different fingerprint requires a new run ID. Operator-provided versions should describe the actual custom pipeline.

## 11. Data representation and persistence

PersistedDocument wraps CommonDocument. The store round-trips UTF-8 JSON before publication. The raw extraction_status records the extractor's result. persistence_status records what happened to the artifact. outcome supplies the aggregate classification and counts derive from it. Partial text and diagnostics stay intact. training_eligible is false for every entry and envelope.

| Input or transition | Extraction status | Persistence status | Overall outcome and reason |
|---|---|---|---|
| New inspected source | null | pending | Pending and excluded from counts |
| Missing source | null | not_written | Skipped with missing_source |
| Extractor, validation, or write failure | Raw status if known | not_written or failed | Failed with categorical failure code |
| Unsupported source with valid saved result | unsupported | persisted | Unsupported format |
| Explicit empty, failed or encrypted extraction | Raw status | persisted | Failed. For empty, the raw status is the reason |
| No usable text, including unresolved OCR or nominal success | Raw status | persisted | Failed because no nonblank text is available |
| Usable text with partial status, errors, or OCR or page issues | Raw status | persisted | Partial because review or further extraction is needed |
| Usable text and success with no unresolved flags or errors | success | persisted | Successful |

Document OCR flags, OCR page references, block flags, page OCR flags and failed or partial page states prevent success. An explicitly empty page with no unresolved work can coexist with a successful document. The validator rejects incompatible persisted outcomes and the manifest reader verifies that count totals match the entries.

## 12. Synthetic end-to-end examples

A generated one-document English example with the complete persisted envelope and complete operational manifest. SHA-256 was computed over the full published artifact. Timings and UTC timestamps are from this synthetic run.

Persisted envelope

```json
{
  "run_id": "11111111111111111111111111111111",
  "logical_document_id": "synthetic-01",
  "source_sha256": "4525fbb52c228c24ea87607c38410b47daf11c04a1df10a268d0bdfb6bb66081",
  "version": {
    "schema_version": "1",
    "pipeline_version": "3D.2.1",
    "configuration_sha256": "e551e1ce8616b553aadb9f0ca2958b9a48608a05778c8a46f44476b40bcf2465"
  },
  "training_eligible": false,
  "document": {
    "document_id": "synthetic-01",
    "source_format": "txt",
    "detected_format": "txt",
    "source_filename": "fictional.txt",
    "original_extracted_text": "Python\nSQL",
    "pages": [],
    "blocks": [
      {
        "block_id": "b_00000",
        "text": "Python",
        "block_type": "plain_text",
        "page_number": null,
        "reading_order": 0,
        "char_start": 0,
        "char_end": 6,
        "bbox": null,
        "extraction_method": "stdlib_txt",
        "ocr_required": false,
        "polygon": null,
        "extraction_provenance": "digital",
        "confidence": null,
        "model_id": null,
        "hyperlink_url": null
      },
      {
        "block_id": "b_00001",
        "text": "SQL",
        "block_type": "plain_text",
        "page_number": null,
        "reading_order": 1,
        "char_start": 7,
        "char_end": 10,
        "bbox": null,
        "extraction_method": "stdlib_txt",
        "ocr_required": false,
        "polygon": null,
        "extraction_provenance": "digital",
        "confidence": null,
        "model_id": null,
        "hyperlink_url": null
      }
    ],
    "embedded_image_refs": [],
    "extraction_method": "stdlib_txt",
    "ocr_required": false,
    "ocr_required_pages": [],
    "provenance": {
      "encoding": "utf-8",
      "file_size_bytes": 11
    },
    "warnings": [],
    "errors": [],
    "extraction_status": "success",
    "performance": {
      "elapsed_ms": 0.811,
      "file_identification_ms": 0.244,
      "extraction_ms": 0.341,
      "peak_python_rss_mb": null,
      "ocr_loaded": false
    }
  }
}
```

Extraction manifest

```json
{
  "run_id": "11111111111111111111111111111111",
  "version": {
    "schema_version": "1",
    "pipeline_version": "3D.2.1",
    "configuration_sha256": "e551e1ce8616b553aadb9f0ca2958b9a48608a05778c8a46f44476b40bcf2465"
  },
  "started_at": "2026-12-25T15:50:45.626071Z",
  "completed_at": "2026-12-25T15:50:45.646595Z",
  "duration_seconds": 0.020524,
  "entries": [
    {
      "document_id": "synthetic-01",
      "source_sha256": "4525fbb52c228c24ea87607c38410b47daf11c04a1df10a268d0bdfb6bb66081",
      "outcome": "successful",
      "extraction_status": "success",
      "persistence_status": "persisted",
      "output_path": "documents/11111111111111111111111111111111/d06f8faa6654653c8ff1af5a818036b9d447fba668311dd2ad3bf7c4af2e5304.json",
      "output_sha256": "5d1e99aa9d35a55ccf7b26609c9767019f308c3dd637f1450723c5e36ce74441",
      "failure_code": null,
      "extraction_seconds": 0.0008952000002864224,
      "validation_seconds": 0.00037500000007639755,
      "persistence_seconds": 0.002608799999961775,
      "hashing_seconds": 0.007859999999709544,
      "training_eligible": false
    }
  ],
  "counts": {
    "successful": 1,
    "partial": 0,
    "failed": 0,
    "skipped": 0,
    "unsupported": 0
  }
}
```

## 13. Computational resources

The measured workload contains eight scanned PDFs and two TXT files. The sequential batch reuses one local OCR service. The benchmark ran on Windows with an Intel Core i7-13650HX, 23.73 GiB RAM and four configured CPU threads. The 8 GB deployment target remains unverified.

## 14. Optimization and timing boundaries

Each entry times source hashing, extraction, validation and document publication separately. The timed persistence stage covers staging, flush and immutable publish. Manifest work is included in batch totals and reported with other overhead. Cold extraction includes model initialization and warm extraction uses the same worker. No multiprocessing or predictor changes were introduced.

## 15. Tests and validation

The original 19 storage tests cover Unicode, round trips, relocation, content changes, invalid schemas, crash recovery, disk failures and concurrency. The corrective tests first reproduced success for a contradictory OCR-required page and whitespace-only success. OCR-required extraction with no text was previously classified partial. Existing empty status counted as failed, with the extractor status retained. A malformed logical read ID previously reached file lookup. The original version fingerprint omitted package and converter identity. All 21 additions exercise outcome and count transitions, ID checks, immutable historical reads and changes to runtime and effective settings. Existing suites exercise real local OCR and genuine LibreOffice conversion on synthetic fixtures.

## 16. Errors, atomicity and recovery

A same-directory temporary file is flushed and synced before publication. Windows uses no-clobber rename for immutable files. The POSIX branch uses a hard link. Manifest updates use os.replace under a run lock. A Windows sandbox denial on hard links in the first targeted run led to native rename. The OS releases the run lock if the process exits. Resume ignores and cleans abandoned staging files. An already published matching output is verified and checkpointed. Corrupt manifests or completed outputs stop the run. Completed terminal failures are retained for audit and can be retried in a new run. Recovery leaves original timings null where they cannot be reconstructed.

## 17. Privacy and authorization

Run manifests store opaque logical IDs, relative paths, digests, statuses, timing and categorical error codes. They contain no input paths or extracted content. Document artifacts may contain personal data and belong inside an access-controlled local root. Use trusted directories and opaque IDs free of candidate information. The production extraction directory remained empty. The 23 dataset metadata files retained sizes and timestamps. No candidate contents, pilot or full dataset were read. Git ignore covers document files, manifests, lock files, staging files and verification reports.

## 18. Actual measurements and verification

| Stage | Cold, seconds | Warm, seconds |
|---|---:|---:|
| Total extraction and storage | 7.0590 | 2.6056 |
| Extraction | 6.8460 | 2.5092 |
| Source hashing | 0.1159 | 0.0049 |
| Validation and serialization | 0.0065 | 0.0038 |
| Document persistence | 0.0436 | 0.0398 |
| Manifest and other overhead | 0.0469 | 0.0479 |

Both fresh batches persisted ten results. The prior cold and warm totals were 6.2540 s and 2.3173 s. Each batch was measured once. The cold run recorded one successful OCR initialization in 4.018 s. The warm run recorded none and reused the worker. Peak process-tree RSS was 634,458,112 bytes at a 20 ms sampling interval. No audited Python socket attempts occurred. These are extraction and storage timings on the development host.

The baseline storage run passed 19 tests in 1.05 s. The corrected focused run passed 40 in 3.70 s. Each full run passed 165 tests with zero failures or skips and one optional ccache warning. python -m pytest took 41.27 s and pytest.exe took 42.71 s. pip check found no broken requirements. All six pinned OCR SHA-256 digests matched.

## 19. Limitations and unresolved risks

The store assumes a trusted local filesystem and syncs file contents before publication. Cross-platform power-loss durability and the POSIX publication branch remain untested. Source hashing cannot detect an exact edit and revert between reads. A relocated source may retain the earlier filename after resume. No version digest covers every native library, operating system component or environmental dependency. The full product latency, 8 GB deployment and the previous 15.62 s LibreOffice workload remain unresolved. Successful extraction does not establish OCR accuracy.

The stray Phase_3C_PaddleOCR_Corrective.docx predates the canonical document's final corrective and Mixed PDF closeout sections. It is an obsolete documentation snapshot and was retained.

## 20. Connection to later phases

This release uses an English-only PaddleOCR recognition configuration. The storage contract treats extracted text as Unicode and uses no language-specific keys, validation rules or translation. Future multilingual expansion can opt into different models and configuration policies through the existing extraction interface. Training admission and later phases remain outside this corrective work.

## 21. Reproduction commands

```powershell
.venv-inference/Scripts/python.exe -m pytest -q --tb=short
.venv-inference/Scripts/pytest.exe -q --tb=short
.venv-inference/Scripts/python.exe -m pip check
.venv-inference/Scripts/python.exe -m scripts.benchmark_extraction_storage
```

## 22. Technical glossary

An artifact is a versioned extracted JSON file. A checkpoint records recoverable run progress. A digest fingerprints bytes. Atomic publication changes name visibility as one operation. RSS measures memory resident in the process tree.

## 23. Interview questions and answers

Why preserve distinct IDs for equal bytes? Matching bytes do not establish the same logical record. Why record a checksum and revalidate? The checksum detects artifact changes while schema validation checks structure and text offsets. Why keep OCR initialization inside the extraction sum? The first real extraction pays that cost. Why record a partial result? Its available text and diagnostics support review.

## 24. Verified references

Read src/storage/extraction.py, src/schemas/extraction_storage.py, tests/test_extraction_storage.py, scripts/benchmark_extraction_storage.py and the verification output in reports/verification. The Phase 3D.1 schema documentation describes the nested CommonDocument contract.
