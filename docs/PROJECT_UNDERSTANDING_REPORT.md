# ResumeParsec — Project Understanding & Architecture Report

> **Status:** Planning & architecture assessment complete. Implementation has not started yet.

This report consolidates our understanding of **ResumeParsec** based on the master project instructions, [mermaid-diagram.png](../mermaid-diagram.png), and the read-only inspection of the prior prototype archive [ResumeParserNER.zip](../ResumeParserNER.zip).

---

## 1. Project Overview

**ResumeParsec** is a local-first, CPU-only, multilingual-ready resume parsing platform designed to convert heterogeneous resume documents (digital/scanned PDFs, DOCX, DOC, TXT, and images) into structured, provenance-tracked candidate profiles stored in SQLite and exportable to Excel.

Compared to the prior English-only spaCy prototype in `ResumeParserNER.zip` (which relied on large rule-heavy parsers like `experience.py` at 57 KB, `employment.py` at 46 KB, `education.py` at 26 KB, static `en_core_web_lg` word vectors, and Windows-only Word COM conversion), ResumeParsec introduces:

- A **unified, layout-preserving Common Document Representation (CDR)** with character offsets and page coordinates.
- A **multilingual transformer backbone** (`FacebookAI/xlm-roberta-base`, benchmarked against a multilingual MiniLM alternative) fine-tuned for contextual token classification (NER).
- **Language-independent internal schemas** (entity labels, JSON keys, SQLite columns) paired with **strict original-language preservation** (never auto-translating candidate content) and separate localized display labels.
- **CPU/RAM optimization** for local 8 GB machines via ONNX Runtime, INT8 dynamic quantization, lazy loading, and single-document processing.

---

## 2. Main Objectives and Constraints

### Confirmed Requirements
- **ML-first context-aware extraction:** Semantic extraction (names, titles, companies, skills, degrees, institutions, projects, etc.) must be driven by NLP models. Regex is restricted to supporting validation/normalization (emails, phones, URLs, dates).
- **Target runtime hardware:** 8 GB RAM, no dedicated GPU, CPU inference, 100% local Python deployment with zero paid external AI APIs. (External GPUs may be used for training only.)
- **Language roadmap:** English first until acceptance criteria are met; then progressive expansion to French, German, Spanish, Hindi, Gujarati, Arabic, Chinese, Japanese, and others **without redesigning the core architecture**.
- **Original-language preservation:** Extracted text must stay in its source language; internal labels/schema stay language-independent; provenance (original value, page, char offsets, confidence, method) is retained.
- **Format coverage:** Digital PDF, scanned PDF, DOCX, legacy DOC, TXT, JPG, JPEG, PNG—routed by **actual file signature/content**, not extension alone, with graceful handling of corrupt, encrypted, or unsupported files.
- **Zero fabrication:** Missing data must be `null` or `[]`; directly extracted values must be distinguished from calculated/normalized values.
- **Security & privacy:** Treat resume content as untrusted (no prompt/code execution, prevent Excel formula injection), avoid logging sensitive PII, no hardcoded secrets, and no unauthorized use of private resumes.

### Operational Constraints
- Memory budgets must account for **total process footprint** (Python runtime + FastAPI/Streamlit + OCR + OpenCV + tokenizer + model weights + activations + SQLite), not model weights alone.
- No package installations, large model downloads, file deletions, or architectural pivots without explicit approval.
- Strict phase-gated development with tests and documentation per phase.

---

## 3. Complete System Architecture

This expands the extraction routing sub-diagram in [mermaid-diagram.png](../mermaid-diagram.png) into the full end-to-end ResumeParsec pipeline:

```mermaid
flowchart TD
    A["Resume Upload (PDF / DOCX / DOC / TXT / Images)"] --> B["File Identification & Validation\n(Magic bytes, size, corruption, encryption)"]
    B -->|Invalid / Corrupt / Encrypted| ERR["Graceful Error & Warning Record"]

    B -->|DOC| C1["LibreOffice Safe Conversion\n(Sandbox, timeout, loop guard)"]
    C1 -->|Converted DOCX/PDF| B

    B -->|DOCX| C2["python-docx Extractor\n(Paragraphs, tables, headers/footers)"]
    B -->|TXT| C3["Encoding-Aware Reader\n(UTF-8 / BOM / fallback detection)"]
    B -->|PDF| C4{"Usable digital text\nper page?"}
    C4 -->|Yes| C5["PyMuPDF Extractor\n(Text blocks, bboxes, page #)"]
    C4 -->|No / Hybrid| C6["Selective Page Render\n+ OpenCV Preprocessing"]
    B -->|JPG / JPEG / PNG| C6

    C6 --> C7["Primary OCR: PaddleOCR (CPU)\n(PP-OCRv5_mobile_det + en_PP-OCRv5_mobile_rec)"]
    C7 --> C8{"Recognition quality\nacceptable?"}
    C8 -->|No| C9["Optional Fallback: Tesseract\n(Lazy-loaded only if needed)"]
    C8 -->|Yes| D["Common Document Representation\n(Raw text, blocks, bboxes, page #, reading order)"]
    C9 --> D
    C2 --> D
    C3 --> D
    C5 --> D

    D --> E["Text Preprocessing\n(Preserve raw text; maintain offset map)"]
    E --> F["Language Detection\n(FastText lid.176.ftz)"]
    F --> G["Section-Aware / Overlapping Chunking\n(<= 512 tokens, preserves offsets)"]
    G --> H["Context-Aware NER\n(XLM-RoBERTa Base / mMiniLM via ONNX INT8)"]
    H --> I["Merge Chunk Predictions\n& Resolve Overlaps"]
    I --> J["Section Classification\n(Baseline -> Learned Classifier)"]
    J --> K["Relationship Extraction\n(Link Company, Title, Dates, Bullets, Edu)"]
    K --> L["Normalization & Validation\n(Pydantic, regex for email/phone/URL/date math)"]
    L --> M["Structured JSON\n(Schema-validated + Provenance + Warnings)"]
    M --> N["SQLite Database\n(Language-independent schema + field_translations)"]
    N --> O["Excel Export\n(openpyxl, localized headers, formula-injection guard)"]
    N --> P["FastAPI Backend & Streamlit UI"]
```

---

## 4. End-to-End Data Flow

1. **Ingestion & Validation:** Raw bytes/path are checked for size limits, actual MIME/magic bytes, archive integrity (DOCX is a ZIP), and PDF encryption status. A document ID and metadata envelope are created.
2. **Routing & Extraction:** Only the needed extractor runs. Digital PDFs use PyMuPDF; scanned pages are rendered selectively and preprocessed with OpenCV before **PaddleOCR CPU** (`PP-OCRv5_mobile_det` + `en_PP-OCRv5_mobile_rec`, with Tesseract fallback only on low-confidence output). Legacy `.doc` converts via LibreOffice with a strict `max_conversions=1` guard.
3. **Common Document Representation (CDR):** Every extractor emits a uniform structure containing:
   - `raw_text` (immutable original string)
   - Ordered `blocks` / `lines` with `page_number`, `bbox`, `column_id` (when detected), `extraction_method`, and `char_start`/`char_end` into `raw_text`.
4. **Preprocessing & Language Detection:** Cleaning/whitespace normalization produces `normalized_text` alongside an offset mapping back to `raw_text`. FastText `lid.176.ftz` identifies document (and optionally block-level) language(s).
5. **Chunking & NLP Inference:** Text is chunked into windows ≤ 512 tokens (accounting for special tokens) with overlap or section boundaries. Each chunk passes through the lazy-loaded ONNX NER model, producing token-level BIO labels mapped back to character spans in `raw_text`. Duplicate/boundary predictions are merged.
6. **Structure & Relation Linking:** Detected entities and layout blocks feed section classification and relationship extraction (grouping each `JOB_TITLE`, `COMPANY`, `DATE`, and description into an experience record; similarly for education and projects).
7. **Postprocessing & Validation:** Supporting validators check emails, phones, URLs, and compute derived values (`total_experience`, normalized dates) in separate fields from raw extracted text. Pydantic enforces the output contract, preserving `null`/`[]` for missing fields.
8. **Persistence & Delivery:** Validated JSON is written to SQLite (with normalized child tables), exposed via FastAPI, displayed in Streamlit, and exported via `openpyxl` using localized column headers from `field_translations` and formula-injection sanitization.

---

## 5. Proposed Technology Stack & Evaluation Notes

| Component | Proposed Tech | Purpose | Suitability / Notes |
|---|---|---|---|
| Language | Python | Core ecosystem | Verify version (3.10–3.12) against ONNX Runtime, PyTorch, and FastText wheels on Windows. |
| Digital PDF | PyMuPDF (`fitz`) | Fast text/block/bbox extraction & selective page rendering | Excellent CPU speed; note AGPL-3.0 license vs commercial use (`pypdfium2`/`pdfplumber` are permissive alternatives). |
| DOCX | `python-docx` | Paragraphs, tables, metadata extraction | Lightweight and reliable; verify XML text-box handling for stylized resumes. |
| Legacy DOC | LibreOffice | Safe headless `.doc` → `.docx`/`.pdf` conversion | Cross-platform (preferred over Windows-only `pywin32` COM); adds external binary dependency and subprocess RAM spikes. |
| Primary OCR | PaddleOCR (PaddlePaddle CPU) | Primary lightweight mobile OCR (`PP-OCRv5_mobile_det` + `en_PP-OCRv5_mobile_rec`) | Verified PP-OCRv5 mobile models in PaddleOCR 3.x; strong multilingual roadmap via script-family models. Disable unused doc-unwarping/orientation classifiers to save RAM/CPU. |
| OCR Fallback | Tesseract | Optional secondary OCR on poor scans or unsupported scripts | Broadest language packs (`tessdata`, e.g., Gujarati `guj`), lazy-loaded only when needed. |
| Former Candidate | RapidOCR | Replaced as primary by PaddleOCR | Retained only as historical reference from `ResumeParserNER.zip`. |
| Image Prep | OpenCV | Deskew, denoise, binarization, contrast | Use `opencv-python-headless` to save memory and avoid GUI dependencies. |
| Language ID | FastText `lid.176` | Fast CPU language detection | Use `lid.176.ftz` (~900 KB) instead of `lid.176.bin` (~126 MB). Verify Windows wheel availability. |
| Primary NLP | `FacebookAI/xlm-roberta-base` | Multilingual contextual NER backbone | 100-language transfer learning; ~278M params (~1.1 GB FP32, ~280 MB INT8 ONNX). |
| Alt NLP | Multilingual MiniLM | Lightweight benchmark alternative | e.g., `microsoft/Multilingual-MiniLM-L12-H384` (~118M params); benchmark on same dataset. |
| Training / ML | PyTorch + HF Transformers/Datasets | Fine-tuning & dataset management | Training/dev dependency only. **Exclude PyTorch from lean CPU inference runtime where ONNX Runtime serves predictions.** |
| Annotation | Label Studio | Manual annotation & weak-label review | Clean span-level character annotation exporting JSON. |
| Optimization | ONNX Runtime + INT8 dynamic quantization | Fast, low-RAM CPU inference | Eliminates PyTorch overhead at inference; measure accuracy drop per entity. |
| Storage | SQLite | Local relational storage | Zero-config, tiny footprint; enable `PRAGMA foreign_keys = ON`. |
| Validation | Pydantic | Strict JSON/API/config schemas | Enforces typed contracts end-to-end. |
| Export | `openpyxl` | Multi-sheet Excel export | Sanitize leading `=`, `+`, `-`, `@`, `\t`, `\r` against formula injection. |
| API / UI | FastAPI + Streamlit | Backend service & local UI | Profile combined RAM footprint on 8 GB Windows. |
| Testing | `pytest` | Unit, integration, regression tests | Standard and lightweight. |

---

## 6. Why XLM-RoBERTa Base Was Selected

- **Cross-lingual pretraining across 100 languages** (Latin, Devanagari, Gujarati, Arabic, Chinese, Japanese) via a shared 250k SentencePiece vocabulary.
- **Contextual token representations** that disambiguate entities by surrounding syntax rather than dictionaries.
- **Transfer learning efficiency:** English fine-tuning establishes a unified NER head adaptable to additional languages with less target-language data.
- **Verbatim span extraction:** Token classification predicts BIO tags over source tokens, preserving original language and avoiding generative hallucination.
- **ONNX compatibility:** Standard encoder architecture supporting ONNX export and INT8 dynamic quantization.

---

## 7. Limitations of XLM-RoBERTa & Alternatives

### Limitations
- **Embedding matrix size:** ~278M total parameters, of which ~192M sit in the 250k-token embedding table (`250,002 × 768`), inflating disk and cold-start RAM footprint.
- **512-token context limit:** Long resumes (and Indic-script resumes with higher subword fertility) require chunking and overlap merging.
- **No native visual layout understanding:** Depends on CDR reading-order reconstruction for multi-column resumes.
- **Requires fine-tuning:** Not a turnkey resume parser; multilingual pretraining does not guarantee uniform accuracy across low-resource scripts.
- **No native relation extraction:** Tags spans independently; record linking requires downstream section classification and relation extraction.
- **CPU latency:** Unquantized FP32 inference across multiple chunks can be slow without ONNX/INT8 optimization.

### Alternatives to Benchmark
- **`microsoft/Multilingual-MiniLM-L12-H384`** (~118M params, 384 hidden dim) — distilled from XLM-R, faster CPU inference and lower activation RAM.
- **Teacher–student distillation** — train XLM-R Base on GPU, distill to MiniLM for local 8 GB CPU deployment.

---

## 8. Minimizing Computational Cost on 8 GB CPU-Only Hardware

Target **≤ 1.5–2.5 GB peak RSS** for the entire ResumeParsec process on Windows 8 GB:

1. Split training dependencies (PyTorch, HF Trainer/Datasets) from production inference dependencies (ONNX Runtime + `tokenizers`).
2. Apply **INT8 dynamic quantization** (and verify per-entity accuracy impact).
3. Use **strict lazy loading & singleton lifecycle** — never preload PaddleOCR, Tesseract, and the NER model simultaneously. Disable unused PaddleOCR sub-models (`use_doc_orientation_classify=False`, `use_doc_unwarping=False`).
4. Run **selective page OCR** only on image-only/low-text pages of hybrid PDFs.
5. Use **`lid.176.ftz`** (~900 KB) instead of `lid.176.bin` (~126 MB).
6. Process sequentially (`batch_size=1`) to bound activation memory.
7. Cap OCR render DPI (benchmark 150–200 DPI vs 300 DPI).
8. Measure **whole-pipeline peak RSS**, not isolated model weights.

---

## 9. Preserving Original-Language Information

- Immutable `raw_text` layer with explicit Unicode handling (protecting Devanagari/Gujarati/Arabic combining marks).
- Bidirectional character offset mapping between `normalized_text` and `raw_text`.
- Source-span extraction only (never silently translated or regenerated).
- Provenance envelope per field: `value`, optional `normalized_value`, `page`, `char_start`, `char_end`, `confidence`, `extraction_method`, and `is_derived`.
- Language-independent internal schema/DB columns; localized display headers stored in `field_translations`.

---

## 10. Handling Long & Multi-Column Resumes

- **Multi-column digital PDFs:** Extract PyMuPDF block bounding boxes, detect gutters/columns (XY-cut / projection profile), and sort column-by-column.
- **DOCX:** Traverse paragraphs and table cells explicitly (stylized resumes frequently use borderless multi-column tables).
- **Scanned PDFs / Images:** Use OCR bounding boxes for layout/reading-order sorting while retaining bboxes in the CDR.
- **Long resumes (> 512 tokens):** Prefer section-aware chunking (≤ 450 tokens) with sliding-window fallback (`max_length=512`, `stride=128`), offset mapping, and overlap merging favoring central window predictions.

---

## 11. Associating Companies, Job Titles, Dates & Records

1. Preserve block boundaries, line breaks, and spatial geometry in the CDR.
2. Perform **Section Classification** (baseline → learned multilingual classifier) into `PERSONAL`, `SUMMARY`, `EXPERIENCE`, `EDUCATION`, `SKILLS`, `PROJECTS`, `CERTIFICATIONS`, `LANGUAGES`.
3. Segment entries inside each section and run **Relationship Extraction** (baseline linker → evaluated learned pairwise relation classifier) to bind `(company, job_title, start_date, end_date, location, description)`.
4. Compute derived metrics (`total_experience` with date-overlap merging) deterministically after linking, flagged as `is_derived: true`.

---

## 12. Evaluation Methodology

- **OCR:** CER, WER, multi-column reading-order fidelity.
- **NER:** Strict entity-level Precision, Recall, F1 (`seqeval`), **per-entity F1**, macro F1.
- **Section Classification:** Accuracy and Macro F1.
- **Relationship Extraction:** Pairwise/record-level Precision, Recall, F1.
- **End-to-End Parser:** Field-level exact match, normalized match, extraction completeness, unsupported/hallucinated value rate.
- **Performance:** Cold-start load time, warm inference latency (median/p95), total processing time per resume, peak RSS RAM, model size on disk.

---

## 13. Contradictions, Missing Requirements & Technical Risks

| Category | Finding | Impact / Mitigation |
|---|---|---|
| Schema vs. Entity List | Prose fields (`professional_summary`, `work_description`, `project_description`, `achievements`) and attributes (`url`, `specialization`, `academic_score`) aren't covered by the original 13 NER tags. | Expanded canonical taxonomy in [ANNOTATION_GUIDELINES.md](./ANNOTATION_GUIDELINES.md); prose blocks routed to Section Classification + Relation Linking. |
| Conversion Loop Risk | `mermaid-diagram.png` loops `.doc` conversion back into `File identification` with no retry cap. | Enforce `max_conversions=1`. |
| PyMuPDF License | PyMuPDF is **AGPL-3.0**. | Confirm internal/OSS vs commercial closed-source distribution before locking in. |
| Windows Packaging | `fasttext` can require MSVC Build Tools; LibreOffice requires external install + `PATH`. | Verify prebuilt wheels/binaries early in Phase 1 / Phase 3. |
| Indic / Arabic Subwords | Gujarati/Hindi scripts generate far more SentencePiece tokens per word than English. | Account for higher chunk counts and OCR normalization needs in Phase 14. |
| Missing Operational Limits | Max file size, max page count, PII retention policy, and exact numeric F1/latency/RAM gates not yet finalized. | Define before writing acceptance tests. |

---

## 14. Recommended Structural Refinements

1. Add `src/schemas/` for shared Pydantic models, CDR structures, provenance types, and config schemas.
2. Split `requirements.txt` into `requirements-inference.txt` and `requirements-train.txt`.
3. Use `opencv-python-headless` and FastText `lid.176.ftz`.
4. Enforce `max_conversions=1` guard on `.doc` → LibreOffice conversion.
5. Audit `data/train.jsonl` and `data/dev.jsonl` inside `ResumeParserNER.zip` before collecting external data from scratch.

---

## 15. Phase-Wise Implementation Plan

| Phase | Scope | Key Deliverables | Acceptance Criteria |
|---|---|---|---|
| **1** | Requirements & env setup | Finalized schema, project skeleton, split requirements, Python/RAM baseline | Clean venv, verified versions, approved structure |
| **2** | File ID & validation | Magic-byte detector, size/corruption/encryption checks, `pytest` suite | 100% accurate routing incl. spoofed/corrupt/encrypted files |
| **3** | Text extraction & OCR | PyMuPDF, `python-docx`, LibreOffice `.doc`, TXT reader, OpenCV + PaddleOCR CPU (`PP-OCRv5_mobile_det` + `en_PP-OCRv5_mobile_rec`) + optional Tesseract fallback | CER/WER, confidence, reading order, latency & RAM report |
| **4** | CDR & preprocessing | CDR models, multi-column reading order, immutable `raw_text` + offset map | 100% offset round-trip tests pass |
| **5** | Language detection | FastText `lid.176.ftz` wrapper (doc & block level) | Verified accuracy & memory delta |
| **6** | Pretrained NLP baseline | Baseline NER runner + `seqeval`/RSS eval harness | Reproducible baseline report |
| **7** | Dataset prep & annotation | Audit zip + public datasets, Label Studio workflow, deduplicated 70/15/15 splits | Leakage-free splits + `DATASET_CARD.md` |
| **8** | Custom XLM-R fine-tuning | BIO alignment, chunking, XLM-R Base vs mMiniLM comparison | Entity P/R/F1 & per-entity report |
| **9** | Sections & relations | Section classifier + record linker | Macro F1 & record-level P/R/F1 |
| **10** | JSON & validation | Full Pydantic output, provenance, derived flags | 100% schema-valid JSON, zero fabrication |
| **11** | SQLite & Excel export | Normalized DB + `field_translations`, multi-sheet `openpyxl` + injection guard | FK tests & sanitization verified |
| **12** | CPU optimization | ONNX export, INT8 quantization, lazy loading, full-pipeline benchmark | Accuracy delta, latency & RSS within budget |
| **13** | FastAPI & Streamlit | REST API, local UI, PII-safe logging & temp cleanup | End-to-end tests pass locally |
| **14** | Multilingual expansion | Target-language data, OCR/script checks, evaluation | Per-language acceptance gates met sequentially |

---

## 16. Open Questions Before Starting Phase 1

1. **Licensing:** Internal/open-source or commercial closed-source distribution? (Affects PyMuPDF AGPL-3.0.)
2. **Existing Zip Data:** Are `data/train.jsonl` and `data/dev.jsonl` inside `ResumeParserNER.zip` legally cleared for PII and reuse?
3. **Performance Targets:** Desired caps for (a) seconds per digital/scanned resume, (b) peak RSS RAM, and (c) minimum English F1 before Phase 14?
4. **Operational Limits:** Default max file size (e.g., 10 MB) and max page count (e.g., 15 pages)?
5. **Structure Changes:** Approve adding `src/schemas/` and splitting `requirements-inference.txt` vs `requirements-train.txt`?
6. **LibreOffice:** Installed or acceptable to install on the target Windows host for legacy `.doc` conversion?
7. **Entity Scope:** Confirm extracting long prose fields (`professional_summary`, `work_description`, `project_description`, `achievements`) via Section Classification + Relation Linking rather than BIO NER.
