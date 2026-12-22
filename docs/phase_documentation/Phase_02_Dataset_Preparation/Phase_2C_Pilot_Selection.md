# Phase 2C — Pilot Dataset Selection: Technical Documentation

> **Project:** ResumeParsec | **Version:** 1.0 | **Last Updated:** 2026-12-22
> **Implementation Status:** Implemented and Verified | **Doc Status:** Complete

---

## 1. Phase Introduction
**Phase 2C** deterministically selects a representative **50-resume provisional pilot manifest** (`random_seed: 42`) from the `2,144` `eligible_for_extraction` candidates to guide Phase 3 extractor development and benchmarking—**without copying files, running OCR, or processing the entire 2,718-file corpus**.

- **Why required:** Developing extractors directly on 2,718 files wastes time and risks accidentally touching designated test documents or invalid/duplicate files.
- **Depends on:** Phase 2A (`dataset_manifest.jsonl`) + Phase 2B (`extraction_eligibility.jsonl`).
- **Feeds:** Phase 3 extraction development (once authorized; synthetic fixtures used during Phase 3A/3B meanwhile).

## 2. Objectives & Requirements
- **Quotas (total = 50):** `PDF`: 18, `DOCX`: 12, `DOC`: 7, `RTF`: 3, `JPG`: 3, `JPEG`: 2, `PNG`: 2, `TXT`: 3.
- **Diversity:** Stratified across language tiers (preliminary English prioritized, plus `Unknown_Language` and small sample of other languages), file-size buckets, source folders, and job-role hints.
- **Strict exclusions:** Non-resumes, duplicates, designated test-only files, all test-linked duplicate groups, invalid/corrupt, password-protected, suspicious, and unsupported formats.
- **Authorization:** All 50 pilot files stay `pending_verification` / `pending_authorization` — selection is **not** permission to extract or train.
- **No duplication:** Reference existing `Dataset/` relative paths only.

## 3. Technical Concepts & Fundamentals
- **Stratified Sampling:** Dividing a population into subgroups (strata: format × language tier × size bucket × folder/role) and sampling proportionally so rare formats like `TXT`/`PNG` aren't drowned out by `PDF`/`DOCX`.
- **Deterministic Random Seed:** Initializing Python's PRNG (`random.Random(42)`) ensures identical outputs on every rerun given unchanged inputs.
- **Train–Test Contamination:** Even extraction/tuning heuristics shouldn't be developed against frozen test resumes.

## 4. Technology & Library Selection
Python 3.11.9 stdlib (`random`, `json`, `collections`, `time`) + `PyYAML` + `Pydantic` (`PilotManifestEntry`) + Phase 2B's `ProcessTreeMemoryMonitor`. Zero extra installs.

## 5. Deep Internal Backend Working
1. Loads `dataset_manifest.jsonl`, `extraction_eligibility.jsonl`, and `configs/pilot.yaml`.
2. Filters each record strictly: skips non-canonical copies, skips test-linked or designated test records, skips anything whose `extraction_eligibility != "eligible_for_extraction"`.
3. Within each format quota (`sorted(quotas.keys())`), groups candidates into `english` / `unknown` / `other` tiers, sorts by `document_id`, shuffles with `random.Random(seed)`, and runs `diversify()` to pick unique `(size_bucket, original_folder_category, job_role_hint)` combinations before backfilling.
4. Verifies invariants with assertions (`len(selected_hashes) == len(set(selected_hashes))`).
5. Writes 7 reports into `Dataset/_Metadata/` including `pilot_benchmark_plan.json`.

## 6. Architecture Diagrams
```mermaid
flowchart LR
    M["dataset_manifest.jsonl"] --> F["Strict Exclusion Filter\n(canonical + non-test + eligible)"]
    E["extraction_eligibility.jsonl"] --> F
    C["configs/pilot.yaml\n(seed=42, quotas=50)"] --> S["Stratified Selector\n(tier -> diversify -> backfill)"]
    F --> S
    S --> A["Zero-Dup / Zero-Test Assertion"]
    A --> R["7 Pilot Reports\n(Dataset/_Metadata/)"]
```

## 7. Complete Execution Workflow
`scripts/select_pilot.py` loads manifest + eligibility + config → calls `select_pilot_dataset()` → calls `write_pilot_reports()` → prints privacy-safe aggregate JSON summary.

## 8. Project Folder Structure
- [configs/pilot.yaml](../../../configs/pilot.yaml) — seed, quotas, language tier targets, benchmark plan (note: `pdf` updated to `pypdfium2_or_paddleocr_conditional` in Phase 3A).
- [src/schemas/pilot.py](../../../src/schemas/pilot.py) — 19-field `PilotManifestEntry` Pydantic model.
- [src/ingestion/pilot_selector.py](../../../src/ingestion/pilot_selector.py) — selector, diversity sorter, report writer.
- [scripts/select_pilot.py](../../../scripts/select_pilot.py) — CLI entry point.
- [tests/test_pilot_selector.py](../../../tests/test_pilot_selector.py) — 3 synthetic tests.

## 9. Source Code Explanation
```python
def _lang_tier(proposed_language: str) -> str:
    if proposed_language == "English":
        return "english"
    if proposed_language == "Unknown_Language":
        return "unknown"
    return "other"
```
*Actual code from `src/ingestion/pilot_selector.py`: cleanly separates language priority tiers inside each format quota.*

## 10. Algorithms & Mathematical Concepts
- **Proportional allocation:** `want_english = round(quota * 0.50)`, `want_unknown = round(quota * 0.35)`, `want_other = max(0, quota - want_english - want_unknown)`.
- **Diversity ordering:** First pass picks unique `(size_bucket, folder_category, job_role_hint)` keys; second pass appends remaining shuffled items for deterministic backfill.
- **Complexity:** $O(N \log N)$ sort per format pool; negligible memory for $N = 2,718$.

## 11. Data Representation & Storage
7 Git-ignored reports in `Dataset/_Metadata/`: `pilot_manifest.jsonl`, `pilot_selection_report.json`, `pilot_selection_report.md`, `pilot_format_distribution.json`, `pilot_language_distribution.json`, `pilot_exclusion_report.json`, `pilot_benchmark_plan.json`. **Zero files copied.**

## 12. Practical End-to-End Example (Fictional)
Fictional eligible `DOCX` candidate `doc_000099` (`English`, `120 KB`, `Types of Resumes`) is selected under `stratified_english_tier; size=small_50KB_250KB; folder=Types of Resumes`, recorded with `expected_extraction_method: "python_docx"`, `actual_extraction_method: "pending"`, and `pilot_processing_status: "pending_authorization"`.

## 13. Computational Resources *(Actual Measured)*
- **Elapsed:** **`0.024 s`**
- **Peak Python / process-tree RSS:** **`53.38 MB`**
- **Extra disk used for resumes:** **`0 bytes`** (references only).

## 14. Optimization Techniques
- **Implemented:** Reference-only manifest avoids duplicating resume binaries; deterministic seed avoids manual curation churn.

## 15. Testing & Validation
- `pytest -q` → **`39 passed in 1.97s`** (7 Phase 2B + 3 Phase 2C + 29 prior).
- Verified determinism across repeated calls, format quotas, exclusions (duplicates, test-linked, invalid, password-protected, non-resume), quota shortfalls, and report creation.
- **What tests do NOT prove:** Whether selected PDFs are digital vs. scanned, page counts, or actual extraction accuracy.

## 16. Errors, Debugging & Solutions
- Resolved Phase 2B `pending_review` ambiguity and consolidated test gap prior to running pilot selection (see Phase 2B doc, Section 16).

## 17. Security & Privacy
- All 50 pilot files stay `authorization_status: "pending_verification"`; `pilot_manifest.jsonl` is Git-ignored; zero candidate PII emitted to stdout or committed.

## 18. Results & Benchmarks *(Actual Verified)*
- **Selected:** **`50 / 50`** (`0` deviations, `0` duplicates, `0` test-linked items).
- **Formats:** `PDF`: 18, `DOCX`: 12, `DOC`: 7, `RTF`: 3, `JPG`: 3, `JPEG`: 2, `PNG`: 2, `TXT`: 3.
- **Preliminary languages:** `Unknown_Language`: 23, `English`: 21, `Spanish`: 4, `Japanese`: 2.
- **Sizes:** `small_50KB_250KB`: 23, `tiny_<50KB`: 21, `medium_250KB_1MB`: 6.
- **Exclusions (`2,144 + 574 = 2,718`):** `duplicate_copy`: 291, `ineligible_review_required`: 95, `designated_test_or_test_linked_dup`: 85, `ineligible_non_resume_excluded`: 70, `ineligible_deferred_format`: 28, `ineligible_invalid_document`: 3, `ineligible_password_protected`: 2.

## 19. Limitations & Future Improvements
- Actual PDF types (digital vs. scanned vs. mixed) and page counts are unknown until Phase 3 extraction runs on authorized documents.
- `pilot_manifest.jsonl` is **not** our final independent test dataset.

## 20. Connection With Next Phase
Defines the format cohorts and benchmark metrics (`CER`/`WER` requiring manual reference text) for **Phase 3 (Text Extraction)**.

## 21. Reproduction & Execution Guide
```powershell
.\.venv-inference\Scripts\Activate.ps1
pytest tests\test_pilot_selector.py -v
python scripts\select_pilot.py
```

## 22. Technical Glossary
- **Cohort:** Group of test documents sharing a common trait (e.g., digital vs. scanned vs. image).
- **Random Seed:** Fixed starting integer making pseudo-random sampling reproducible.
- **Stratified Sampling:** Sampling proportionally across defined subgroups.

## 23. Technical Interview & Viva Preparation
1. **Why not just take the first 50 files alphabetically?** You would heavily bias toward one folder, format, or language and miss rare formats (`PNG`, `TXT`, `RTF`).
2. **Why exclude `designated_test_only` from the pilot?** Extraction debugging/tuning on test data causes subtle overfitting and invalidates final evaluation integrity.
3. **Why reference paths instead of copying 50 files?** Saves disk, prevents drift from `dataset_manifest.jsonl`, and guarantees single source of truth.

## 24. References
- Python `random`: https://docs.python.org/3/library/random.html
- Project files: `configs/pilot.yaml`, `src/schemas/pilot.py`, `src/ingestion/pilot_selector.py`, `scripts/select_pilot.py`, `tests/test_pilot_selector.py`
