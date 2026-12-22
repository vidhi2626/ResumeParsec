# Phase 2B — Dataset Validation & Audit: Technical Documentation

> **Project:** ResumeParsec | **Version:** 1.0 | **Last Updated:** 2026-12-22
> **Implementation Status:** Implemented and Verified | **Doc Status:** Complete

---

## 1. Phase Introduction
**Phase 2B** performs lightweight, read-only structural validation, extraction- vs. training-eligibility separation, exact duplicate & test-set leakage auditing, provenance tracking, format readiness assessment, and **corrected process-tree RSS memory profiling** across all **2,718** organized files in `Dataset/`.

- **Why required:** Organizing files by signature does not guarantee internal container validity (e.g., a DOCX missing `[Content_Types].xml`, a PDF missing `%%EOF`, or a ZIP containing `../` path traversal), nor does it block test-set duplicate leakage from future training pools.
- **Depends on:** Phase 2A (`Dataset/` + `Dataset/_Metadata/dataset_manifest.jsonl`).
- **Feeds:** Phase 2C (Pilot Selection) and Phase 3 (Extraction).

## 2. Objectives & Requirements
- **Mandatory:** Read-only validation (no OCR/extraction/modification); separate `extraction_eligibility` from `training_eligibility`; lock authorization as `pending_verification`; block all members of test-linked duplicate groups from training; distinguish confirmed vs. suspected issues; fix Phase 2A venv-launcher RSS measurement.
- **Key targets:** Maintain 8 GB CPU-only production awareness; zero unauthorized training admission.

## 3. Technical Concepts & Fundamentals
- **Confirmed vs. Suspected Issue:** A *confirmed* issue is directly observed (e.g., 0-byte file, missing `[Content_Types].xml`, `../` ZIP entry); a *suspected* issue is a heuristic marker needing deeper parser confirmation (e.g., `/Encrypt` byte string, missing `%%EOF` in last 64 KB).
- **Test-Set Data Leakage:** When an identical (or near-identical) resume appears in both a designated test folder and a training pool, inflating evaluation metrics falsely.
- **ZIP Bomb / Path Traversal:** Malicious archives either use extreme compression ratios to exhaust RAM/disk or contain `../` paths to overwrite files outside the extraction directory.
- **Process-Tree RSS (Resident Set Size):** Actual physical RAM held by the Python interpreter **plus** all recursive child processes.

## 4. Technology & Library Selection
Pure Python 3.11.9 stdlib (`zipfile`, `struct`, `threading`, `time`, `json`) + `psutil` (`ProcessTreeMemoryMonitor`) + `Pydantic` (`ExtractionEligibilityRecord`). Zero heavy ML/OCR libraries used.

## 5. Deep Internal Backend Working
1. **Duplicate-group leakage pass:** Aggregates `duplicate_group_id` across all 2,718 manifest records; flags any group containing ≥ 1 file with `existing_test_set_designation` as a `test_linked_duplicate_group` (`dup_00117`, `dup_01430`, `dup_01551` → 71 files total).
2. **Format-specific lightweight structural checks:**
   - **PDF (`_check_pdf_structure`):** Reads head/tail (64 KB max) checking `%PDF-`, `%%EOF`, and `/Encrypt`.
   - **DOCX (`_check_docx_structure`):** Inspects ZIP central directory for `[Content_Types].xml`, `word/document.xml`, `vbaproject.bin` (macro), and compression ratio (`> 100×` and `> 50 MB`).
   - **PNG/JPEG (`_check_image_structure`):** Checks magic headers, PNG IHDR width/height (`struct.unpack(">II", head[16:24])`), and JPEG EOI (`\xff\xd9`).
   - **Archive (`_check_archive_safety`):** Scans member names for `..` or leading `/` / `\` without extracting.
3. **Eligibility decision engine (`_classify_eligibility`):** Assigns exactly one mutually exclusive `extraction_eligibility` value per file. Precedence: `duplicate_excluded` → `non_resume_excluded` → `invalid_document` → `password_protected` → `review_required` → `deferred_format` → `designated_test_only` → `eligible_for_extraction`.
4. **Tightened training eligibility (Phase 2C refinement):** Only `eligible_for_extraction` stays `pending_review` (`2,144 == 2,144`). All other categories receive explicit `excluded_*` or `blocked_*` labels.
5. **Process-tree RAM monitor (`ProcessTreeMemoryMonitor`):** Background daemon thread polls `self.memory_info().rss` + `children(recursive=True)` every 50 ms inside a Python context manager.

## 6. Architecture Diagrams
```mermaid
flowchart LR
    MAN["dataset_manifest.jsonl (2,718)"] --> LEAK["Test-Linked Duplicate\nGroup Detector"]
    MAN --> STRUCT["Lightweight Structural Checks\n(PDF / DOCX / IMG / OLE / ZIP)"]
    LEAK --> ELIG["Eligibility Classifier\n(Mutually Exclusive)"]
    STRUCT --> ELIG
    ELIG --> REP["7 Private Audit Reports\n(Dataset/_Metadata/)"]
```

## 7. Complete Execution Workflow
1. `scripts/audit_dataset.py` loads `dataset_manifest.jsonl` (never modifying it).
2. `run_phase_2b_audit` runs inside `ProcessTreeMemoryMonitor`.
3. `write_phase_2b_reports` saves all 7 audit files under `Dataset/_Metadata/`.

## 8. Project Folder Structure
- [src/schemas/validation.py](../../../src/schemas/validation.py) — `ExtractionEligibilityRecord` schema.
- [src/ingestion/dataset_validator.py](../../../src/ingestion/dataset_validator.py) — validators, `ProcessTreeMemoryMonitor`, eligibility, provenance, readiness, report writer.
- [scripts/audit_dataset.py](../../../scripts/audit_dataset.py) — CLI entry point.
- [tests/test_dataset_validator.py](../../../tests/test_dataset_validator.py) — 7 independent unit tests.

## 9. Source Code Explanation
```python
class ProcessTreeMemoryMonitor:
    def _sample_once(self) -> None:
        self_rss = self._proc.memory_info().rss
        children_rss = sum(c.memory_info().rss for c in self._proc.children(recursive=True))
        self.peak_self_rss_bytes = max(self.peak_self_rss_bytes, self_rss)
        self.peak_tree_rss_bytes = max(self.peak_tree_rss_bytes, self_rss + children_rss)
```
*Simplified illustration of `ProcessTreeMemoryMonitor._sample_once` in `src/ingestion/dataset_validator.py` (actual code wraps each child call in `try/except psutil.Error` to handle short-lived child exits).*

## 10. Algorithms & Mathematical Concepts
- **Compression ratio check:** `ratio = sum(uncompressed) / max(1, sum(compressed))`; flags when `ratio > 100` and `uncompressed > 50 MiB`.
- **Throughput:** `files_per_second = files_audited / max(elapsed_seconds, 1e-6)`.
- **Set intersection for leakage:** `test_linked_groups = {gid for gid, items in dup_groups.items() if any(i.get("existing_test_set_designation") for i in items)}`.

## 11. Data Representation & Storage
7 Git-ignored reports in `Dataset/_Metadata/`: `dataset_validation_report.json`, `dataset_validation_report.md`, `extraction_eligibility.jsonl`, `dataset_provenance.json`, `leakage_risk_report.json`, `format_readiness_report.json`, `validation_performance.json`.

## 12. Practical End-to-End Example (Fictional)
Fictional `Test_Resumes_40/shared.pdf` and `English/shared_copy.pdf` share identical SHA-256 → grouped into `dup_00001`. Because one member carries `existing_test_set_designation: "test_resumes_40"`, **both** members receive `in_test_linked_duplicate_group: true` and `training_eligibility: "excluded_test_leakage_risk"`.

## 13. Computational Resources *(Actual Measured — Refreshed Run)*
- **Elapsed:** **`0.357 s`** (**`7,615.09 files/s`** with warm OS page cache; initial cold-disk run was `41.437 s` / `65.59 files/s`).
- **Peak Python RSS:** **`51.21 MB`** | **Peak children RSS:** **`0.0 MB`** | **Peak process-tree RSS:** **`51.21 MB`** (0.6% of 8 GB target).

## 14. Optimization Techniques
- **Implemented:** Reads only 64 KB head/tail of large PDFs instead of full files; inspects ZIP central directory without decompressing entries; caches exact `manifest` hashes from Phase 2A.

## 15. Testing & Validation
- Expanded to **7 independent unit tests** in `tests/test_dataset_validator.py`: valid PDF/DOCX, incomplete DOCX/empty invalid, password-protected blocked, deferred `.xlsx` blocked, ZIP path traversal & `.docm` blocked, test-linked duplicate precedence + non-resume exclusion, manifest reconciliation + report generation.
- **What tests do NOT prove:** Deep PDF object-table validity, actual DOCX XML text readability, or semantic/near-duplicate equivalence.

## 16. Errors, Debugging & Solutions
- **Bug caught (Phase 2B):** Non-canonical copy in a test-linked duplicate group received `excluded_duplicate` instead of `excluded_test_leakage_risk`. **Fix:** Gave `in_test_group` highest precedence.
- **Review finding fixed (Phase 2C):** `deferred_format`, `password_protected`, and `review_required` originally fell through to `pending_review`. **Fix:** Added explicit `excluded_deferred_format`, `blocked_password_protected`, and `blocked_review_required` statuses so `pending_review == eligible_for_extraction == 2,144`.

## 17. Security & Privacy
- Read-only across `Dataset/` and `Resumes/`. No extraction of untrusted ZIPs or macros. Authorization strictly `pending_verification` (`known_license: "unknown"`). All reports Git-ignored.

## 18. Results & Benchmarks *(Actual Verified, Sum = `2,718`)*
- **Extraction eligibility:** `eligible_for_extraction`: **2,144**, `duplicate_excluded`: **291**, `review_required`: **95**, `designated_test_only`: **85**, `non_resume_excluded`: **70**, `deferred_format`: **28**, `invalid_document`: **3**, `password_protected`: **2**.
- **Training eligibility (refreshed):** `pending_review`: **2,144**, `excluded_duplicate`: **223**, `excluded_test_leakage_risk`: **153**, `blocked_review_required`: **95**, `excluded_non_resume`: **70**, `excluded_deferred_format`: **28**, `excluded_invalid`: **3**, `blocked_password_protected`: **2**.
- **Overlapping flags:** Confirmed (`empty_file`: 12, `suspicious_extension_or_macro`: 2); Suspected (`oversized_file`: 6, `missing_eof_marker_in_tail`: 2, `pdf_encrypt_marker_detected`: 2, `missing_jpeg_eoi_marker`: 1).
- **Leakage:** 184 exact duplicate groups; **3 test-linked groups (`dup_00117`, `dup_01430`, `dup_01551`) = 71 files**.

## 19. Limitations & Future Improvements
- Near-duplicate/cross-format semantic deduplication requires Phase 3/4 extracted text.
- Language verification remains `0` verified until Phase 4 FastText.

## 20. Connection With Next Phase
`extraction_eligibility.jsonl` directly gates **Phase 2C (Pilot Selection)** so only clean `eligible_for_extraction` documents enter the pilot.

## 21. Reproduction & Execution Guide
```powershell
.\.venv-inference\Scripts\Activate.ps1
pytest tests\test_dataset_validator.py -v
python scripts\audit_dataset.py
```

## 22. Technical Glossary
- **EOI:** End-of-Image marker (`\xff\xd9`) in JPEG streams.
- **Path Traversal:** Malicious `../` archive entry targeting parent directories.
- **RSS:** Resident Set Size — physical RAM pages actively mapped to a process.
- **Test-set Leakage:** Contamination of training candidates with evaluation documents.

## 23. Technical Interview & Viva Preparation
1. **Why separate extraction eligibility from training eligibility?** A technically valid file might belong to a designated test set or lack legal training permission; it may be extractable for evaluation without being training-eligible.
2. **Why did Phase 2A report 4.14 MB RSS while Phase 2B reported 51.21 MB?** Phase 2A sampled Windows' thin venv launcher stub externally; Phase 2B monitors `os.getpid()` + recursive children in-process.
3. **Why keep overlapping flags separate from mutually exclusive buckets?** One file can be both empty and a duplicate; overlapping flags preserve full diagnostics while buckets sum cleanly to `2,718`.

## 24. References
- `psutil` Process API: https://psutil.readthedocs.io/
- Python `zipfile` & `struct`: https://docs.python.org/3/library/
- Project files: `src/schemas/validation.py`, `src/ingestion/dataset_validator.py`, `scripts/audit_dataset.py`, `tests/test_dataset_validator.py`
