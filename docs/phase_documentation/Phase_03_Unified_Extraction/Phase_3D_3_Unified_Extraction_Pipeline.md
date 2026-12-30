# Phase 3D.3 Unified Extraction Pipeline

**Status** — APPROVED — Project-owner approved. Independent engineering audit passed — 99/100 (2026-12-29).

## 1. Phase introduction and architecture fit

Phase 3D.3 adds an application API and a privacy-safe CLI over the audited persistent extraction store. The roadmap describes the broader program, while the active router uses PDFium, python-docx, TXT decoding, LibreOffice and local PaddleOCR. No pipeline package existed at the start of this phase.

The historical independent audit scored **92/100** with **REJECT — CORRECTIONS REQUIRED**. It recorded two Medium blockers and three Low findings, with zero Critical or High findings. Its fresh test runs passed 22 focused and 365 full cases in both entry points. This corrective implementation leaves that audit score and verdict in the historical record.

The subsequent complete independent Phase 3D audit scored **94/100 — CORRECTIONS REQUIRED**. The cross-phase corrective implementation passed 407 cases through each command, reproduced all ten formats and retained historical artifacts. The independent cross-phase re-audit recorded a **provisional 90/100 — AUDIT INCOMPLETE — NOT APPROVED**. It verified that source-route identity was fixed and reproduced an explicit-version policy bypass, a Windows sharing failure after launcher exit, and a descendant-status test race. The old corrective final report and current documentation updates were absent during that re-audit. This section preserves those historical findings. The historical corrective results are retained below.

The final targeted independent re-audit dated 2026-12-28 scored **95/100 — CORRECTIONS REQUIRED**. It identified the cold performance gate and the converter diagnostic gap as blocking findings. This corrective pass retains that verdict as historical evidence. The independent audit dated 2026-12-29 passed all applicable gates with zero blocking defects. The project owner recorded formal approval on 2026-12-29 in the Phase 3D.5.3 authorization. Audit evidence is recorded in reports/verification/phase_3d_critical_path_independent_reaudit/Independent_Critical_Path_Reaudit_Report.md. The audit measured a 6.032-second cold median across five production batches.

## 2. Objectives and requirements

Support explicit single and multiple inputs, caller-supplied logical IDs, resume, and verified retrieval. Preserve CommonDocument Unicode, source geometry, manifest state and training_eligible=false. Keep one ordered local extraction workflow with bounded lookahead for eligible legacy conversions.

## 3. Technical concepts and fundamentals

An extraction request names inputs explicitly. A run manifest records per-document outcomes. Each retained document is independently validated and published. A failure in one document can coexist with successful outputs. Run identity and integrity failures stop the request.

## 4. Technology and library selection

The application layer uses existing Pydantic models and Python context managers. argparse provides a small CLI without a new dependency. ExtractionStore already owns batching, hashing, locks, atomic writes, manifest recovery and validation. The API delegates those responsibilities.

## 5. Internal backend execution

FileRouter identifies signatures through document_classifier. Digital PDFs use native PDFium, DOCX uses python-docx and legacy formats use separate LibreOffice processes. OCR uses the existing CPU predictor on its single owner thread. Storage verifies source hashes, builds a CommonDocument envelope, validates serialized UTF-8 and syncs the file before publication.

## 6. Implemented architecture and workflow diagrams

```mermaid
flowchart TD
  A[Python API or explicit CLI] --> B[ExtractionPipeline]
  B --> C[ExtractionStore]
  C --> D[FileRouter and signature detection]
  D --> E[Digital readers and LibreOffice]
  D --> F[Local PaddleOCR]
  E --> G[CommonDocument]
  F --> G
  G --> H[Validate and publish JSON]
  H --> I[Manifest checkpoint]
  B --> J[Verified artifact retrieval]
  I --> J
  H --> J
```

```mermaid
sequenceDiagram
    participant Caller
    participant Pipeline
    participant Store
    Caller->>Pipeline: extract_one or extract_batch
    Pipeline->>Store: run explicit ordered inputs
    loop Each unfinished source
        Store->>Store: Verify identity, route, persist and checkpoint
    end
    Store-->>Caller: RunManifest with aggregate counts
    Caller->>Pipeline: load_document with run and document IDs
    Pipeline->>Store: Validate manifest and artifact SHA-256
    Store-->>Caller: PersistedDocument
```

## 7. Single and batch execution traces

For a fictional digital.pdf, extract_one wraps Source in a one-element list and calls extract_batch. The store dispatches PDFium, persists the verified result and returns its manifest. For a scanned PDF plus TXT and DOC, the same entry point preserves input order. The scanned page initializes OCR, TXT uses its decoder and DOC converts through LibreOffice. Resume verifies source hashes and versions and recovers valid completed output.

## 8. Folder structure and responsibilities

src/pipeline/extraction.py owns application scope. src/pipeline/__init__.py exports ExtractionPipeline and the existing Source. scripts/run_extraction.py parses explicit inputs and prints an operational summary. scripts/synthetic_pipeline_fixtures.py generates the fictional corpus. scripts/benchmark_unified_extraction.py and tests/test_unified_extraction.py verify the integration.

## 9. Function-level interface

Construct ExtractionPipeline(output_dir, router=None, router_policy_id=None). Use extract_one(Source(path, document_id), run_id=None) or extract_batch(sources, run_id=None). load_document(run_id, document_id) uses the same validation and checksum path as direct store reads. close() is idempotent. The context manager closes its owned resources. A caller-supplied router remains caller-owned.

## 10. Identity and status algorithms

ExtractionStore retains default path IDs, caller-supplied IDs, source digests and input ordering. The application rejects empty batches and delegates malformed and duplicate IDs to the store. It retains the 3D.2.1 pipeline fingerprint and schema version 1 because extraction and storage semantics are shared. Usable text with unresolved OCR remains partial. Empty or failed extraction remains failed.

A stock FileRouter with built-in dependencies uses the built-in policy. A subclass or a stock router with injected OCR or extractors supplies a stable router_policy_id. The supported identifier uses the existing logical-ID syntax. Callers retain ownership and must version behavior changes in custom components. The store checks supported configuration and loaded OCR context at admission and around document extraction. It cannot infer arbitrary Python behavior or observe transient changes that are reverted between checks.

RE-A01 exposed the previous explicit version branch. It used the caller's digest in place of the measured runtime. The current store always derives the runtime fingerprint. A matching explicit declaration behaves like an omitted declaration. A distinct declaration remains supported as an additional policy namespace, including its version label, while the effective runtime digest remains bound to execution. An explicit declaration cannot authorize a changed native OCR policy.

The wire schema remains version 1 and the default pipeline label remains 3D.2.1. Fingerprint revision 3 bound exact TXT extraction. Revision 4 added ordered route suffix binding. Revision 5 closed the explicit-version bypass. Revision 6 fingerprints the effective deployment resource policy. NEW-02 reserves the 3D.2 label for archived artifacts. Published historical entries can still be read and verified, including entries in incomplete checkpoints. Continued extraction requires a current policy and a new run ID. Stock aliases fold suffix case and treat .jpg and .jpeg as equivalent. A custom router's literal suffix remains part of its existing contract. Logical IDs, source content hashes and order are independently checked. Historical artifacts are verified against their original checkpoint and digests. Use a fresh run ID to extract after an older fingerprint. The 50,000-document admission cap is separate from the 64 MiB archival checkpoint byte limit, as documented in 3D-A08.

## 11. JSON and manifest integration

The API returns a RunManifest. Artifacts retain original text, status, diagnostics, source and runtime identity. load_document checks the recorded manifest and checksum before returning an envelope. Operational summaries contain the run ID and five aggregate counts. A document can have a persisted diagnostic artifact and an unsuccessful outcome.

The reader limits a checkpoint to 64 MiB and uses the opened file's measured size. An in-place length change, decoder recursion, malformed JSON, invalid root, nested model errors or inconsistent counts produce the existing categorical StorageError. Ordinary output-envelope validation already rejected a deeply nested stored document. The writer checks the same byte budget and each extraction run accepts up to 50,000 explicit documents. This covers the 2,718-file organized corpus without making the 10-document latency target a capacity limit. Small checkpoints do not allocate the entire byte budget. Rejected checkpoints preserve the existing manifest and publish no document.

## 12. Practical CLI examples

```powershell
python -m scripts.run_extraction --output-dir .\synthetic-results --doc-id sample-a .\digital.pdf
python -m scripts.run_extraction --output-dir .\synthetic-results --doc-id sample-a --doc-id sample-b .\digital.pdf .\scan.png
python -m scripts.run_extraction --output-dir .\synthetic-results --run-id 11111111111111111111111111111111 --doc-id sample-a --doc-id sample-b .\digital.pdf .\scan.png
```

Use the actual returned run ID when resuming and supply the same ordered inputs. A valid supplied ID starts a new run if no matching manifest exists. The CLI requires an output directory and one or more explicit paths. Omit all IDs to use the existing path IDs, or supply one ID per input. Exit 0 means all successful. Exit 1 means a completed run with other outcomes. Exit 2 means rejected arguments or run-level failure. An interruption returns 130.

## 13. Computational resources

The benchmark used a development Windows host with an Intel Core i7-13650HX, 23.73 GiB RAM and four OCR CPU threads. The physical 8 GB deployment constraint remains unverified. The application policy in configs/resource_policy.yaml sets a provisional 2,048 MiB process-tree RSS budget, 20 ms RSS sampling, one admitted batch, one foreground document and up to two in-flight legacy conversions. Windows batch admission is shared within the session. POSIX uses an advisory per-user lock under its temporary directory. The Windows converter remains in its own process job. CPU thread settings do not provide an OS CPU percentage cap.

## 14. Optimization and resource lifecycle

The pipeline constructs one store and one fingerprint, then reuses the router across separate batches. A digital-only request does not create an OCR worker or load a predictor. A warm request reuses the same loaded OCR service. Existing extraction, validation and storage timing fields supply measurement data.

A Windows converter launches suspended, enters a private kill-on-close job, then resumes. The wrapper terminates and drains owned descendants even if the launcher exits first. Job accounting and a closed parent diagnostics stream can precede filesystem release of a descendant's inherited handle. After the job drains, owned directory removal retries only Windows sharing violation 32 and lock violation 33. There are seven attempts with an immediate retry and backoff of 5, 10, 20, 40 and 80 ms. The total sleep budget is 155 ms per directory, plus filesystem call time. Windows access denial 5 and unrelated errors fail immediately. Cleanup exhaustion retains the converter or reader failure and reports the staging problem, or raises the cleanup error when there is no primary failure. Timeout and cancellation preserve their original diagnostic or exception and keep the checkpoint resumable.

RE-A04 was a test observation race. The descendant terminated between the existence and status queries. The regression now accepts psutil.NoSuchProcess as evidence of termination and still checks the tracked processes and unrelated control. The job boundary begins after the interpreter supplies the suspended process handle. External services and POSIX deployment behavior remain outside the verified Windows guarantees.

The installed OCR stack loads the explicitly supplied, checksum-verified local model directories without changing the host's environment. CPU mode and the single owner thread remain in use. No restoration is needed, so simultaneous service lifetimes cannot restore over another caller's setting. Two guarded, real local OCR services verified reuse and closure with unset and configured values. The audit monitors Python network events. It does not attest to all native code or external processes.

PaddleOCR uses four CPU inference threads and the existing serialized, lazily loaded predictor. OpenCV uses one thread. Each LibreOffice child receives capped thread settings through its own environment and runs in an independent job and profile. PyTorch and ONNX CPU settings are defined for runtime startup. No production NLP runtime exists in this phase. Resource usage is available through the pipeline or the CLI's optional --report-resources flag. Peak CPU uses observed one-second windows to avoid inflating the measurement when near-simultaneous RSS samples straddle one OS CPU accounting tick. A detected RSS violation stops further publication and requests cleanup of an active converter. Native OCR can return only after its active call, and an RSS sample does not enforce a hard memory limit.

## 15. Testing and validation

The integration suite checks all ten format cases with local OCR and genuine LibreOffice conversions, including an actual password-protected synthetic PDF. It verifies source classification, Unicode, page data, persisted checksums, training gating, failure isolation, ownership, digital laziness, fingerprint reuse, interrupted checkpoint recovery and privacy-safe CLI output. The first focused run exposed that the synthetic PdfPage needed explicit cleanup. The fixture now uses contextlib.closing. An additional CLI regression verifies that syntactically valid non-object manifest JSON is rejected without a traceback.

TXT preserves the exact decoded payload, including mixed newline characters, blank lines, final terminators, tabs, edge spaces and unnormalized Unicode. Encoding metadata and BOM-first decoding remain authoritative. A transport BOM is consumed by decoding. Offsets refer to the full decoded string. Blocks cover nonblank text lines and leave gaps for separators and blank lines. Whitespace-only payloads remain available and are classified empty, as are zero-byte files.

## 16. Errors, debugging and recovery

A missing source is skipped. Unsupported format is unsupported. Empty, corrupted and password-protected inputs return failed outcomes. If OCR cannot load, a mixed PDF preserves digital text as partial and a scanned-only PDF without text fails. A document write failure is recorded while the batch continues. Malformed identity, conflicting checkpoints and mismatched verified checksums are run-level failures. The manifest reader now rejects a non-object JSON value through its existing integrity error path.

NEW-01 preserves the original launch or timeout category and reports an allowlisted, fixed termination diagnostic independently of directory cleanup. RE-A02 covers the bounded Windows sharing retry after owned process termination. Command lines and arbitrary exception notes stay out of the new diagnostic.

## 17. Security and privacy controls

The CLI takes explicit paths and never enumerates a dataset. It suppresses Python extractor output during the run and reports aggregate counts or categorical errors. Detailed extraction errors remain in local artifacts. The test corpus and benchmark store were temporary. The original implementation left the extraction directory empty. The corrective pass adds the explicitly authorized synthetic demonstration described in section 18. All six pinned model hashes matched and all 23 dataset metadata sizes and timestamps matched. Git ignore probes covered artifacts, manifests and reports.

## 18. Actual results and benchmarks

The focused integration run passed 21 tests in 25.86 s. The later non-object manifest test passed independently. Final python -m pytest passed 187 tests in 56.43 s and final pytest.exe passed 187 in 64.72 s. Both final runs included the 165 earlier tests and 22 new cases, with zero skips and one optional Paddle ccache warning each. The overlapping module run reached 186 passes and failed the existing global LibreOffice temporary-directory assertion while the other process was converting files. The standalone full rerun passed with the assertion intact. pip check reported no broken requirements.

The representative mixed batch used one example of each supported case. The benchmark records one cold run and one warm run. Fixture generation is excluded. Cold extraction includes model initialization. Per-format times sum source hashing, extraction, validation and document persistence. Manifest overhead is reported separately.

| Stage | Cold seconds | Warm seconds |
|---|---:|---:|
| Total batch | 11.9286 | 8.1480 |
| Extraction | 11.7248 | 8.0474 |
| Source hashing | 0.0764 | 0.0104 |
| Validation | 0.0026 | 0.0024 |
| Document persistence | 0.0881 | 0.0575 |
| Manifest and other overhead | 0.0367 | 0.0303 |

| Format | Cold seconds | Warm seconds |
|---|---:|---:|
| digital | 0.0106 | 0.0044 |
| scanned | 3.7044 | 0.2855 |
| mixed | 0.3554 | 0.2954 |
| docx | 0.0134 | 0.0258 |
| doc | 3.3687 | 3.2059 |
| rtf | 3.5000 | 3.4151 |
| txt | 0.0031 | 0.0021 |
| png | 0.3271 | 0.2707 |
| jpg | 0.2880 | 0.3019 |
| jpeg | 0.3212 | 0.3110 |

Successful documents numbered 10 cold and 10 warm, with 0 and 0 failures. Pipeline initialization took 0.0276 s, including 0.0255 s for 1 fingerprint. Peak process-tree RSS was 837,816,320 bytes at a 20 ms sampling interval. Cumulative OCR initializations were 1 after cold and 1 after warm. The Python network audit recorded zero attempts.

### Corrective findings

| Audit finding | Severity | Before | Verified correction |
|---|---|---|---|
| D33-01 | Medium | A nested 2.4 KB checkpoint leaked RecursionError and a CLI traceback. | Bounded parse, structural validation, categorical StorageError and CLI exit 2. |
| D33-02 | Medium | Interruption left the converter profile and a staged file. | Owned process-tree termination and directory cleanup propagate cancellation, preserve unrelated processes and support resume. |
| D33-03 | Low | A custom routing policy changed during a run without changing its digest. | The caller's policy ID binds the extraction fingerprint. Missing custom IDs and mismatched resume policies are rejected. |
| D33-04 | Low | TXT line endings, empty lines and final terminators were lost. | Preserve exact decoded text and source-relative offsets through verified loading. |
| D33-05 | Low | Local OCR modified two host environment variables at initialization. | Explicit pinned model paths bypass discovery and leave the host environment unchanged. |

### Corrective verification

| Verification | Result |
|---|---|
| Affected suites | 137 passed, 1 warning in 69.81s (0:01:09) |
| Full python -m pytest | 387 passed, 1 warning in 179.73s (0:02:59) |
| Full pytest.exe | 387 passed, 1 warning in 180.84s (0:03:00) |
| Bare collection | 387 tests collected in 0.37s |
| pip check and git diff --check | Passed |

The audit baseline's 365 test IDs are preserved. The corrective tests add 22 cases. Both full runs had zero failures, skips and xfails. The existing optional Paddle ccache warning remains.

| Quiet repetition | Cold | Warm | Peak process-tree RSS | Cold converter wait |
|---|---:|---:|---:|---:|
| 1 | 11.863 s | 8.312 s | 801.6 MiB | 6.704 s |
| 2 | 11.690 s | 8.199 s | 803.2 MiB | 6.646 s |
| 3 | 11.694 s | 8.195 s | 823.1 MiB | 6.614 s |

Cold median 11.694 s (11.690–11.863 s). Warm median 8.199 s (8.195–8.312 s). Peak process-tree RSS median 803.2 MiB (801.6–823.1 MiB). Median pipeline setup was 0.028 s and OCR initialization was 2.997 s. Digital-only and warm OCR-only medians were 0.034 s and 1.226 s. Median cold and warm persistence plus other overhead were 0.104 s and 0.095 s.

These are sequential fresh processes on the same ten-format workload, sampled at 20 ms without an overlapping regression run. Each cold batch initialized OCR once. The warm batch reused it. Each combined batch launched LibreOffice twice. Median cold converter wait was 6.646 s, covering startup and conversion together. Those historical measurements supported retaining serial execution at the time. Bounded overlap was evaluated separately in the current corrective measurements. The 10-second cold engineering target was not achieved in the median run. Physical 8 GB deployment remains unverified.

### Persistent synthetic demonstration

The authorized demonstration run is 39564642a0c44ff38b0801886fccec57. It intentionally supersedes the empty extracted-output baseline for this synthetic run alone. The run has 10 independently verified envelopes, one manifest and its coordination lock, with all outputs ignored by Git.

Manifest path: data/extracted/manifests/39564642a0c44ff38b0801886fccec57.json

Artifact directory: data/extracted/documents/39564642a0c44ff38b0801886fccec57/

The exact output paths, source digests, artifact digests and durations are listed in reports/verification/phase_3d3_corrective_demo.json. Source copies are retained under reports/verification/phase_3d3_synthetic_demo_sources/39564642a0c44ff38b0801886fccec57/. Candidate and pilot files were unopened.

| Logical ID | Route | Characters | Recorded pages | Extraction seconds |
|---|---|---:|---:|---:|
| digital | pypdfium2 | 18 | 1 | 0.0024 |
| scanned | pypdfium2+PaddleOCR | 46 | 1 | 3.1423 |
| mixed | pypdfium2+PaddleOCR | 65 | 2 | 0.2676 |
| docx | python_docx | 18 | 0 | 0.0120 |
| doc | libreoffice_headless+python_docx | 18 | 0 | 3.1902 |
| rtf | libreoffice_headless+python_docx | 33 | 0 | 3.5157 |
| txt | stdlib_txt | 37 | 0 | 0.0003 |
| png | Pillow+PaddleOCR | 46 | 1 | 0.2938 |
| jpg | Pillow+PaddleOCR | 46 | 1 | 0.2644 |
| jpeg | Pillow+PaddleOCR | 46 | 1 | 0.2623 |

Protected-file verification matched all 168 files outside the intentional corrective changes. All 23 metadata records and six pinned OCR model checksums matched. Each corpus still contains 2,718 files.

### Final targeted corrective verification

The affected suites returned 340 passed, 1 warning in 205.14s (0:03:25). The sequential full commands returned 429 passed, 1 warning in 210.45s (0:03:30) and 429 passed, 1 warning in 198.66s (0:03:18). All 407 pre-correction IDs and all 387 historical IDs remain, and 22 cases were added. Both full suites had zero failures, skips, expected failures or unexpected passes. The existing Paddle ccache warning remains. Collection, pip check and git diff --check passed.

The first targeted smoke attempt failed in fixture staging when a real inherited staged-file handle delayed deletion. The helper was then applied to both wrappers and fixture staging. The targeted rerun and independent cleanup checks passed. Twenty independent invocations each re-exercised production early exit with inherited streams and a staged file, plus both KeyboardInterrupt and unexpected wait failure cases. They verified recorded process identities, source hashes, private profile removal, original exceptions and unrelated-process survival.

The existing ten-artifact synthetic demonstration was verified without modification. A fresh disposable CLI run verified all ten cases in 12.421 seconds. Both dataset inventories counted 2,718 files. All 23 historical metadata records and six pinned models matched. Candidate and pilot contents remained unopened.

| Pair | Cold seconds | Warm seconds | Peak process-tree RSS MiB | Cold converter seconds |
|---|---:|---:|---:|---:|
| 1 | 12.532 | 8.932 | 817.9 | 7.078 |
| 2 | 12.379 | 8.646 | 812.9 | 6.991 |
| 3 | 12.568 | 8.817 | 822.6 | 7.111 |
| 4 | 12.243 | 8.706 | 800.5 | 6.893 |
| 5 | 12.380 | 8.786 | 800.3 | 6.969 |

Cold median 12.380 seconds. Warm median 8.786 seconds. Peak process-tree RSS median 812.9 MiB. The mandatory ten-second cold gate failed. The previous independent medians were 14.106 seconds cold and 10.255 seconds warm. No target exception or physical 8 GB deployment claim is recorded.

Median cold converter work was 6.991 seconds, local OCR startup 3.290 seconds and base fingerprint work 0.027 seconds. In a separate two-converter experiment, the serial median was 7.059 seconds and the parallel median 4.153 seconds. The isolated experiment excluded OCR, persistence, ordered checkpointing and mixed failures. Production remained sequential for those historical measurements. Each five-pair cold run began in a fresh process and initialized OCR once. Warm runs reused it. Process-tree RSS was sampled every 20 ms. Host-wide load does not identify antivirus or individual background-process effects.

The historical scores remain unchanged. That pass remains documented in reports/verification/phase_3d_final_targeted_corrective/. The latest evidence is in reports/verification/phase_3d_critical_path_corrective/.

The 3D-A04 critical-path experiment identified independent LibreOffice conversions and cold OCR initialization in the ten-format workload. Direct startup and higher-thread experiments did not establish a safe improvement. The built-in route may start up to two DOC/RTF jobs ahead of their ordered checkpoint within a ten-entry window. User-supplied routers run serially. The owner handles OCR, rechecks source identity and writes each artifact and checkpoint in manifest order. Cancellation joins both converter workers before returning. Timing results for the current pipeline appear below and in the standalone corrective report.

Five current production API pairs returned **7.594 s cold** (7.312–7.858 s) and **5.533 s warm**. All ten formats succeeded in each pair. The median observed cold process-tree CPU utilization was 34.40% of host logical CPU capacity. The five-pair peak RSS median was 1119.2 MiB and the maximum was 1165.9 MiB. The 15-page scanned PDF plus genuine DOC and RTF used 1094.4 MiB peak RSS in 8.922 s. The workload reported 57.27% mean and 97.40% peak sampled host-normalized CPU utilization using one-second peak windows. No sampled memory violation occurred. Physical 8 GB deployment and a hard CPU ceiling remain unverified.

The current complete module run passed 456 tests in 223.85 seconds. The standalone entry point passed 456 tests in 221.56 seconds. All 429 earlier test identities were retained. The initial module run overlapped a process-lifecycle check and failed due to batch admission contention. Both final runs used exclusive test intervals. Twenty independent runs also exercised real process-tree cancellation with two converter workers.

## 19. Limitations and unresolved risks

The original implementation measured one pair. Subsequent audit passes used three pairs. This final check used five fresh paired processes on the same ten-format workload. The older 7.0590 s cold and 2.6056 s warm storage benchmark used eight scanned PDFs and two text files, so it is a different workload. Separate LibreOffice conversions dominate legacy document timing. Native network activity, power-loss behavior, POSIX publication, and complete product performance remain unverified. OCR still uses English recognition and geometric orientation and reading-order heuristics. Sparse, rotated, complex or borderless layouts can remain ambiguous.

## 20. Connection to later phases

Storage and orchestration are language independent. Current model selection remains English-only. The local model directory and checksums come from the catalog. The currently supported names and English recognition option live in OCRService. Future language support can extend the OCR model selection and policy through a supplied router. Future NLP can select its own models independently. No candidate training admission or later-phase consumer is included.

## 21. Reproduction commands

```powershell
.venv-inference/Scripts/python.exe -m pytest -q --tb=short
.venv-inference/Scripts/pytest.exe -q --tb=short
.venv-inference/Scripts/python.exe -m pip check
.venv-inference/Scripts/python.exe -m scripts.benchmark_unified_extraction
```

## 22. Technical glossary

An artifact is a persisted extraction envelope. A checkpoint records recoverable progress. A fingerprint binds pipeline and configuration identity. RSS measures resident memory. Run-level integrity failures stop publication or resume.

## 23. Interview questions and answers

Why does single extraction use a batch? Both share one storage contract and failure policy. Why distinguish a persisted artifact from success? A failed or partial document can provide useful diagnostics. Who closes an injected router? Its caller. Why exclude fixture generation? The measured product operation receives existing files.

## 24. Verified references

See src/pipeline/extraction.py, scripts/run_extraction.py, src/storage/extraction.py, tests/test_unified_extraction.py and scripts/benchmark_unified_extraction.py. The preceding Phase 3D.2 documentation defines wire contracts. See the official Python JSON and subprocess references for parser bounds and process handling. See the official LibreOffice PDF export parameter reference for the fixture generation options. https://help.libreoffice.org/latest/en-US/text/shared/guide/pdf_params.html
