# Phase 2A — Multilingual Dataset Organization: Technical Documentation

> **Project:** ResumeParsec | **Version:** 1.0 | **Last Updated:** 2026-12-22
> **Implementation Status:** Implemented and Verified | **Doc Status:** Complete

---

## 1. Phase Introduction
**Phase 2A** transformed a deeply nested, heterogeneous source archive (`Resumes-20261219T160504Z-1-001/Resumes`, **2,718 files**, **766.35 MB**) into a clean, deterministic, read-only-copied hierarchy (`Dataset/<Language>/<EXT>/`, plus `_Review/`, `_Non_Resume/`, and `_Metadata/`), accompanied by SHA-256 verification and 9 machine-readable audit artifacts.

- **Why required:** Downstream extraction, language detection, duplicate audits, and pilot selection cannot safely operate on ad-hoc nested folders mixing resumes, invoices, JDs, empty files, macros, and duplicate copies.
- **Depends on:** Phase 1 (`.venv-inference`, `.gitignore`, `src/schemas/`).
- **Feeds:** Phase 2B (structural validation & leakage audit).

## 2. Objectives & Requirements
- **Mandatory:** Organize into `Dataset/<Language>/<EXT>/<File>`; keep `JPG` and `JPEG` separate; preserve original `Resumes/` untouched (copy only); normalize folder-based language aliases without assuming `Dennis` is Danish; detect magic-byte signatures; separate likely non-resumes; compute streamed SHA-256 exact duplicates; handle filename collisions deterministically without overwriting; never execute macros/shortcuts or extract nested archives; exclude `Dataset/` from Git.
- **Targets/Constraints:** Zero candidate PII printed to console; dry-run default before `--apply`; resumable and idempotent execution.

## 3. Technical Concepts & Fundamentals
- **File Signature (Magic Bytes):** Fixed leading bytes inside a file that identify its true format regardless of extension (e.g., `%PDF-` for PDF, `\x89PNG\r\n\x1a\n` for PNG, `PK\x03\x04` for ZIP/OOXML).
- **SHA-256 Hash:** A 256-bit cryptographic digest mapping arbitrary file bytes to a fixed 64-hex-character fingerprint; identical content yields identical digests, enabling exact duplicate detection.
- **Unicode NFKD Normalization:** Splits accented characters (e.g., `ê` → `e` + combining circumflex) so diacritic-insensitive matching maps `português` and `portugues` identically.
- **JSONL (JSON Lines):** One self-contained JSON record per line; ideal for streaming large manifests without loading entire arrays into RAM.
- **Idempotency:** Running the same operation twice produces the exact same end state without overwriting or duplicating files.

## 4. Technology & Library Selection
Implemented using **Python 3.11.9 standard library** (`pathlib`, `hashlib`, `zipfile`, `shutil`, `csv`, `json`, `re`, `unicodedata`) plus `PyYAML` and `Pydantic` (`DatasetManifestEntry`). **Zero heavy ML dependencies** were installed or called (PaddleOCR and FastText are strictly deferred to later phases).

## 5. Deep Internal Backend Working
1. **Dynamic discovery (`discover_source_files`):** Resolves `source_dir` and `dest_dir` with `Path.resolve()`, asserts `dest_dir` is NOT inside `source_dir`, and walks `rglob("*")` sorted case-insensitively by POSIX path for deterministic cross-run ordering.
2. **Streamed SHA-256 (`compute_sha256`):** Reads files in **1 MiB** chunks (`CHUNK_SIZE = 1024 * 1024`) into `hashlib.sha256()` so even a 100 MB PDF uses ~1 MB RAM.
3. **Magic-byte inspection (`detect_file_format`):** Reads first 16 bytes (and for ZIP/OOXML containers, inspects `zf.namelist()[:200]` without extracting). Distinguishes `docx` (`word/`), `xlsx` (`xl/`), and plain `zip_archive`, flags `/Encrypt` markers in PDFs, detects null bytes in `.txt`, and blocks `.docm`/`.lnk`/executables as `suspicious_file`.
4. **Language normalization (`LanguageMapper.infer`):** Strips diacritics via `unicodedata.normalize("NFKD", ...)`, checks folder parts deepest-to-shallowest and 2-letter filename prefixes (`de_01_...`). Conflicting hints route to `Multilingual` (`mul`); ambiguous `dennis` routes to `Unknown_Language` (`und`) with a review note. All outputs remain `verified=False`.
5. **Deterministic collision handling (`_resolve_collision`):** Sanitizes invalid Windows characters and truncates stems > 120 chars; if a path is already reserved, appends `_<sha256[:8]>` (and numeric counter if needed).
6. **Verified copy (`apply_organization_plan`):** Checks `free_bytes >= required_bytes * 1.1`, skips existing destination files whose SHA-256 matches, copies via `shutil.copy2` (preserving timestamps), and re-hashes the destination to verify `dst_sha == entry.sha256`.

## 6. Architecture Diagrams
```mermaid
flowchart TD
    SRC["Resumes/ (Read-Only, 2,718 files)"] --> DISC["discover_source_files\n(sorted, dest excluded)"]
    DISC --> HASH["compute_sha256 (1 MiB stream)\n+ DuplicateTracker"]
    HASH --> FMT["detect_file_format\n(magic bytes + container check)"]
    FMT --> LANG["LanguageMapper.infer\n(configs/language_mapping.yaml)"]
    LANG --> CLS["classify_document_type\n+ extract_folder_metadata"]
    CLS --> PLAN["build_organization_plan\n(collision resolver)"]
    PLAN -->|Dry-Run Default| META["Dataset/_Metadata/ (9 reports)"]
    PLAN -->|--apply| COPY["shutil.copy2 + SHA-256 verify"]
    COPY --> DST["Dataset/<Language>/<EXT>/\n_Review/ | _Non_Resume/"]
```

## 7. Complete Execution Workflow
1. Pre-copy reconciliation confirmed live source count (`2,718`) == manifest count (`2,718`), `0` symlinks, `0` escaping paths, and mutually exclusive buckets summing to `2,718`.
2. `scripts/organize_dataset.py --apply` executed `build_organization_plan` → `apply_organization_plan` → `compute_statistics` → `write_reports`.
3. Post-copy audit re-hashed every source & destination pair: **2,718 / 2,718 exact SHA-256 matches**, **0 mismatches**, **0 failed copies**.

## 8. Project Folder Structure
- [configs/language_mapping.yaml](../../../configs/language_mapping.yaml) — alias table, prefixes, ambiguous aliases (`dennis`).
- [src/schemas/dataset.py](../../../src/schemas/dataset.py) — 27-field `DatasetManifestEntry` Pydantic model.
- [src/ingestion/language_mapper.py](../../../src/ingestion/language_mapper.py) — NFKD folder/prefix mapper.
- [src/ingestion/document_classifier.py](../../../src/ingestion/document_classifier.py) — magic-byte detector, non-resume classifier, folder tagger.
- [src/ingestion/duplicate_detector.py](../../../src/ingestion/duplicate_detector.py) — streamed SHA-256 & `DuplicateTracker`.
- [src/ingestion/dataset_organizer.py](../../../src/ingestion/dataset_organizer.py) — planner, copier, stats, 9-report writer.
- [scripts/organize_dataset.py](../../../scripts/organize_dataset.py) — CLI (`--dry-run` default, `--apply`).
- [tests/test_language_mapper.py](../../../tests/test_language_mapper.py), [tests/test_dataset_organizer.py](../../../tests/test_dataset_organizer.py).

## 9. Source Code Explanation
```python
def compute_sha256(file_path: Path, chunk_size: int = CHUNK_SIZE) -> str:
    digest = hashlib.sha256()
    with file_path.open("rb") as fh:
        while chunk := fh.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()
```
*Actual code from `src/ingestion/duplicate_detector.py`: bounded 1 MiB memory regardless of file size.*

## 10. Algorithms & Mathematical Concepts
- **SHA-256 Exact Deduplication:** Time $O(B)$ total bytes read; Space $O(N)$ unique hashes stored (trivial for $N=2,718$).
- **Deterministic canonical selection:** Sorted traversal assigns the first-seen path per digest as `is_canonical=True`; subsequent matches go to `_Review/Duplicate_Files/<EXT>/`.
- **Collision resolution:** On path conflict, appends first 8 hex chars of SHA-256 (32-bit suffix space, fallback counter eliminates any residual collision).

## 11. Data Representation & Storage
- **Input:** `Resumes-20261219T160504Z-1-001/Resumes/` (read-only).
- **Output files:** `Dataset/<Language>/<EXT>/<filename>`, `Dataset/_Non_Resume/<Cat>/<EXT>/`, `Dataset/_Review/<Cat>/<EXT>/`.
- **9 Metadata Reports (`Dataset/_Metadata/`, Git-ignored):** `dataset_manifest.jsonl`, `dataset_inventory.csv`, `original_path_mapping.csv`, `language_report.json`, `extension_report.json`, `duplicate_report.json`, `non_resume_report.json`, `review_required.json`, `organization_report.md`.

## 12. Practical End-to-End Example (Fictional)
Input: `portuguêsResume/alex_morgan_cv.docx` (valid OOXML containing `word/document.xml`, unique SHA-256).
→ NFKD normalizes folder to `portuguesresume` → `Portuguese` (`pt`, `verified: false`).
→ Signature detects `docx` (`signature_ok`).
→ Copied to `Dataset/Portuguese/DOCX/alex_morgan_cv.docx`, verified SHA-256 match, recorded in `dataset_manifest.jsonl` with `authorization_status: "pending_verification"`.

## 13. Computational Resources *(Actual Measured)*
- **Files processed:** `2,718` (`766.35 MB` total; `685.30 MB` canonical unique).
- **Wall-clock `--apply` time:** **`90.55 s`** (includes full streamed read + copy + post-copy SHA-256 verification).
- **Peak RSS note:** Reported `4.14 MB` in Phase 2A because `psutil` sampled the **Windows venv launcher stub**, not the spawned base Python interpreter — **fixed in Phase 2B** using in-process `ProcessTreeMemoryMonitor`.
- **Disk free on `D:` after copy:** `93.68 GB`.

## 14. Optimization Techniques
- **Implemented:** 1 MiB streamed SHA-256 reads (prevents OOM on 100 MB PDFs); lazy manifest-only dry-run; skip-existing idempotent copies; zero ML/OCR imports.

## 15. Testing & Validation
- `pytest -q` → **`29 passed in 1.56s`** (`test_language_mapper.py`: 21 cases incl. `Dennis` ambiguity & conflict → `Multilingual`; `test_dataset_organizer.py`: dry-run, collisions, dupes, non-resumes, empty/mismatch/macro, SHA verify, idempotency, 9 reports).
- **What tests do NOT prove:** True document language inside file content, PDF/DOCX text readability, or semantic cross-format duplicates.

## 16. Errors, Debugging & Solutions
1. **YAML 1.1 boolean key bug:** Unquoted `no:` (Norwegian) parsed as Python `False` → `TypeError: normalize() argument 2 must be str, not bool`. **Fix:** Quoted `"no"` in `configs/language_mapping.yaml` and cast `str(k)` in `language_mapper.py`.
2. **Test assumption on canonical order:** Alphabetical sorting picked `Candidates_Resumes/copy_of_resume.pdf` before `English/resume.pdf`. Updated unit test to assert the exact canonical/duplicate pair invariant.

## 17. Security & Privacy
- Original `Resumes/` never modified or deleted; macros (`.docm`) and shortcuts (`.lnk`) isolated under `_Review/Suspicious_Files/` and never executed; nested archives never auto-extracted.
- `Dataset/` and `Dataset/_Metadata/` ignored by `.gitignore` (verified via `git check-ignore -v`). Console output emits aggregate counts only.

## 18. Results & Benchmarks *(Actual Verified)*
- **2,718** source == **2,718** manifest == **2,718** copied == **2,718** SHA-256 matches (**0** failed, **0** missing, **0** orphans, **0** empty dirs).
- Mutually exclusive buckets: `Canonical_Resume_Candidates`: **2,235** (`Unknown_Language`: 1,595, `Japanese`: 210, `English`: 188, `Spanish`: 154, `Portuguese`: 32, `German`: 15, `French`: 7, `Italian`: 4, 16 other langs: 1–2 each) | `_Review/`: **416** (`Duplicate_Files`: 291, `Uncertain_Documents`: 84, `Unsupported_Formats`: 31, `Extension_Mismatch`: 3, `Invalid_Or_Corrupt`: 2, `Password_Protected`: 2, `Suspicious_Files`: 2, `Empty_Files`: 1) | `_Non_Resume/`: **67** (`Job_Descriptions`: 62, `Invoices`: 3, `Cover_Letters`: 2).

## 19. Limitations & Future Improvements
- Language labels are **preliminary folder/prefix hints only** (`1,595` canonical candidates sit in `Unknown_Language`).
- Canonical selection picks first alphabetical path rather than preferring known-language folder when duplicates span folders.
- Phase 2A parent RSS measurement captured only the venv launcher stub (corrected in Phase 2B).

## 20. Connection With Next Phase
Produces the physically verified `Dataset/` tree and immutable `dataset_manifest.jsonl` consumed read-only by **Phase 2B (Dataset Validation & Audit)**.

## 21. Reproduction & Execution Guide
```powershell
.\.venv-inference\Scripts\Activate.ps1
pytest tests\test_language_mapper.py tests\test_dataset_organizer.py -v
python scripts\organize_dataset.py           # dry-run (default)
python scripts\organize_dataset.py --apply   # idempotent copy + SHA-256 verify
```

## 22. Technical Glossary
- **Canonical copy:** The single chosen representative file in an exact-duplicate group.
- **Magic bytes:** File header bytes revealing true format.
- **NFKD:** Unicode Normalization Form Compatibility Decomposition.
- **SHA-256:** Cryptographic 256-bit hash algorithm.

## 23. Technical Interview & Viva Preparation
1. **Why keep `JPG` and `JPEG` separate?** Preserves original extension fidelity and matches manifest/filesystem audit parity 1:1.
2. **Why wasn't `Dennis` mapped to Danish?** Folder name could denote a person/source; assuming a language without content evidence corrupts multilingual evaluation.
3. **Why stream SHA-256 in 1 MiB chunks?** Bounds peak RAM even on 100 MB PDFs while keeping I/O throughput high.

## 24. References
- Python `hashlib`, `pathlib`, `zipfile`, `unicodedata` docs: https://docs.python.org/3/library/
- Project files: `configs/language_mapping.yaml`, `src/schemas/dataset.py`, `src/ingestion/{language_mapper,document_classifier,duplicate_detector,dataset_organizer}.py`, `scripts/organize_dataset.py`
