# Phase 3B — Digital Text Extraction: Technical Documentation

> **Project:** ResumeParsec | **Version:** 1.2 | **Last Updated:** 2026-12-23
> **Implementation Status:** **Verified (`PDF`, `DOCX`, `DOC`, `RTF`, `TXT` — LibreOffice `26.8.4.1` installed & verified)** | **Doc Status:** Complete

---

## 1. Phase Introduction
**Phase 3B** implements ResumeParsec's modular **digital document text extraction layer** and unified **Common Document Representation (CDR)** (`CommonDocument`) across `PDF`, `DOCX`, `DOC`, `RTF`, and `TXT`, behind a signature-based `FileRouter`—**without importing PaddleOCR or PaddlePaddle**, **without downloading OCR weights**, and **without touching any real candidate resumes**.

- **Why required:** Every downstream stage (Phase 3C selective OCR, Phase 4 preprocessing/language ID, Phase 5 annotation, Phase 7 XLM-RoBERTa training, Phase 9 structured extraction) depends on a single, layout-preserving, offset-verified text representation.
- **Depends on:** Phase 3A (`pypdfium2`, `python-docx`, `pillow`, clean OpenCV/NumPy).
- **Feeds:** Phase 3C (PaddleOCR fills pages/images flagged `ocr_required`), Phase 3D (Unified Pipeline).

## 2. Objectives & Requirements
- **Mandatory:** Modular extractors under `src/extraction/`; `pypdfium2` for PDF (no PyMuPDF); `python-docx` for DOCX (preserving order, headings, tables, headers/footers, hyperlinks, embedded image refs — zero invented page numbers/bboxes); sandboxed LibreOffice Headless for `DOC`/`RTF`; encoding-aware `TXT` reader; strict `char_start`/`char_end` offset validation; page-level scanned/mixed/unusable text-layer detection; **zero Paddle/PaddleOCR imports** during digital extraction.
- **Targets (NOT yet end-to-end achieved):** 8 GB RAM CPU-only offline target; upload up to 10 resumes within 10 seconds total.

## 3. Technical Concepts & Fundamentals
- **PDF Internal Structure:** A PDF is a binary object graph (`Catalog` → `Pages` → `Page` → `Contents` stream + `Resources/Font`). Text streams contain glyph codes positioned via 2D transformation matrices (`Tm`), **not** plain paragraphs or columns.
- **Loose vs. Tight Character Bounding Box:** Tight glyph boxes (`get_charbox`) hug ink pixels (so `_` sits low and narrow letters vary wildly in height). Loose boxes (`FPDFText_GetLooseCharBox`) reflect the font's uniform em/ascent-descent box, keeping all characters on the same line aligned vertically.
- **OOXML (`DOCX`) Structure:** A `.docx` file is a ZIP archive containing XML parts: `[Content_Types].xml`, `word/document.xml` (paragraphs `<w:p>` and tables `<w:tbl>`), `word/header*.xml`, `word/footer*.xml`, `word/_rels/*.rels` (hyperlinks), and `word/media/*` (embedded images).
- **Coordinate System Conversion:** PDFium uses **bottom-left origin** (`y` grows upward); normalized CDR uses **top-left origin** (`y0 = page_height - top`, `y1 = page_height - bottom`) so reading order sorts naturally top-to-bottom.
- **Character Offset Invariant:** Every `TextBlock` must satisfy `original_extracted_text[char_start:char_end] == block.text`.

## 4. Technology & Library Selection
| Format | Extractor Module | Library | Implemented & Verified? |
|---|---|---|---|
| **PDF (digital / scan detect)** | `pdf_extractor.py` | `pypdfium2 5.15.2` (PDFium C++) | **Implemented & verified (synthetic)** |
| **DOCX** | `docx_extractor.py` | `python-docx 1.2.0` + `lxml 6.2.1` | **Implemented & verified (synthetic)** |
| **TXT** | `txt_extractor.py` | Python stdlib decoding | **Implemented & verified (synthetic)** |
| **DOC** | `doc_extractor.py` | LibreOffice Headless → `DocxExtractor` | **Implemented, NOT verified** (`soffice` not installed) |
| **RTF** | `rtf_extractor.py` | LibreOffice Headless → `DocxExtractor` | **Implemented, NOT verified** (`soffice` not installed) |
| **JPG / JPEG / PNG** | `file_router.py` | Deferred to Phase 3C PaddleOCR | Routed to `status="ocr_required"` |

## 5. Deep Internal Backend Working
1. **Routing (`FileRouter.extract`):** Calls Phase 2A's `detect_file_format(file_path)` (magic bytes + container check). Empty → `empty`; suspicious (`.docm`/`.lnk`) → `unsupported`; PNG/JPEG → `ocr_required` (no OCR loaded); PDF/DOCX/DOC/RTF/TXT → lazy-instantiates matching `BaseExtractor` singleton inside `self._extractors`.
2. **PDF Extraction (`PdfExtractor.extract`):**
   - Opens via `pdfium.PdfDocument(str(file_path))` (catches password/corrupt `PdfiumError`).
   - For each page: reads `width`, `height`, `rotation`, raw text length, printable ratio, and counts `FPDF_PAGEOBJ_IMAGE` objects without rendering bitmaps.
   - Flags `unusable_text_layer` (`printable_ratio < 0.80`), `is_scanned_suspect` (`chars < 40 & images > 0` or `chars == 0`), `is_mixed_content` (`chars >= 40 & images > 0`).
   - Calls `_group_chars_into_lines` using **`FPDFText_GetLooseCharBox`** → midpoint baseline row grouping (`row_tol = max(y_tol, 5.5)`) → left-to-right sort → splits wide horizontal column gutters (`gap_split_pt = 36.0`).
   - Calls `_sort_reading_order`: detects two-column pages (both halves ≥ 2 lines, limited spanning lines) and orders `top_span → left_col → right_col → bottom_span`.
   - Explicitly closes `textpage`, `page`, and `doc` in `finally` blocks to free native PDFium C++ heap memory.
3. **DOCX Extraction (`DocxExtractor.extract`):**
   - Pre-scans ZIP for `word/media/` image refs and `vbaproject.bin` macros (warning only, never executed).
   - Walks `doc.sections` headers (deduplicated) → `_iter_block_items(doc)` yielding `<w:p>` and `<w:tbl>` in **true XML body order** (handles merged table cells via `id(cell._tc)`) → extracts `<w:hyperlink>` targets via relationship XML → footers.
   - Leaves `page_number=None` and `bbox=None` because DOCX lacks fixed pagination.
4. **DOC/RTF Extraction (`convert_via_libreoffice`):**
   - Creates isolated `tempfile.mkdtemp(prefix="resumeparsec_lo_")` with separate `lo_profile/` and `out/`.
   - Invokes `soffice --headless --nologo --nofirststartwizard --norestore --invisible -env:UserInstallation=<uri> --convert-to docx --outdir <out> <src>` with `timeout=30s`.
   - Always deletes temp dir in `finally`; enforces `conversion_attempts: 1`.
   - **Status note:** Path verified for graceful `unsupported` return when `soffice` is absent; **actual conversion remains UNVERIFIED until LibreOffice (`TheDocumentFoundation.LibreOffice 26.8.3.1`) is installed and tested.**
5. **Offset Integrity (`CommonDocument.validate_block_offsets`):** Pydantic `model_validator(mode="after")` asserts every block's slice matches `original_extracted_text[char_start:char_end] == blk.text`.

## 6. Architecture Diagrams
```mermaid
flowchart TD
    IN["Input File"] --> RT["FileRouter.extract\n(detect_file_format magic bytes)"]
    RT -->|PDF| PDF["PdfExtractor (pypdfium2)\nLoose boxes + 2-col sort"]
    RT -->|DOCX| DOCX["DocxExtractor (python-docx)\nXML body order + tables + links"]
    RT -->|DOC / RTF| LO["DocExtractor / RtfExtractor\n(LibreOffice Headless — UNVERIFIED)"]
    LO -.->|Converted DOCX| DOCX
    RT -->|TXT| TXT["TxtExtractor\n(UTF-8/16/cp1252/latin-1)"]
    RT -->|JPG / JPEG / PNG| OCRF["ocr_required\n(Deferred Phase 3C — NO OCR loaded)"]
    PDF -->|Page needs OCR| OCRF
    PDF --> CDR["CommonDocument (Pydantic)\nOffset-verified TextBlocks + Provenance"]
    DOCX --> CDR
    TXT --> CDR
```
*(Dashed arrows = pending LibreOffice install or Phase 3C PaddleOCR.)*

## 7. Complete Execution Workflow (Fictional PDF)
1. `FileRouter().extract("fictional_digital.pdf", document_id="bench_pdf_digital")` detects `pdf` (`0.181 ms`).
2. `PdfExtractor` opens page 1 (`612×792 pt`, `0` images, `107` chars → `ocr_required: false`).
3. Loose char boxes group into 3 lines (`Alex Fictional`, `Senior Software Engineer at Example Corp`, `Experience: 2021 - Present | Python, SQL, FastAPI`).
4. `TextAssembler` assigns exact offsets (`0..14`, `15..55`, `56..105`).
5. `CommonDocument` validates offsets and returns JSON (`1.943 ms` warm, `ocr_loaded: false`).

## 8. Project Folder Structure
- [configs/extraction.yaml](../../../configs/extraction.yaml) — thresholds, LibreOffice timeout, encoding priority.
- [src/schemas/document.py](../../../src/schemas/document.py) — `BoundingBox`, `TextBlock`, `PageInfo`, `ExtractionPerformance`, `CommonDocument`.
- [src/extraction/base_extractor.py](../../../src/extraction/base_extractor.py) — `BaseExtractor`, `TextAssembler`, `make_error_document`.
- [src/extraction/pdf_extractor.py](../../../src/extraction/pdf_extractor.py) — `PdfExtractor` (`pypdfium2`).
- [src/extraction/docx_extractor.py](../../../src/extraction/docx_extractor.py) — `DocxExtractor`.
- [src/extraction/doc_extractor.py](../../../src/extraction/doc_extractor.py) — `DocExtractor` + `convert_via_libreoffice`.
- [src/extraction/rtf_extractor.py](../../../src/extraction/rtf_extractor.py) — `RtfExtractor`.
- [src/extraction/txt_extractor.py](../../../src/extraction/txt_extractor.py) — `TxtExtractor`.
- [src/extraction/file_router.py](../../../src/extraction/file_router.py) — `FileRouter`.
- [scripts/extract_document.py](../../../scripts/extract_document.py), [scripts/benchmark_phase3b.py](../../../scripts/benchmark_phase3b.py).
- [tests/test_extractors.py](../../../tests/test_extractors.py) — 6 synthetic tests.

## 9. Source Code Explanation
```python
if use_loose:
    rect = pdfium_raw.FS_RECTF()
    ok = pdfium_raw.FPDFText_GetLooseCharBox(textpage.raw, i, rect)
    if ok:
        left, bottom, right, top = rect.left, rect.bottom, rect.right, rect.top
```
*Actual snippet from `src/extraction/pdf_extractor.py`: retrieves PDFium's font-metric loose char box so underscores and kerned characters remain on the exact same reading line.*

## 10. Algorithms & Mathematical Concepts
- **Top-left coordinate transform:**
  $$y_0 = \max(0,\, H - y_{\text{top}}), \quad y_1 = \max(y_0,\, H - y_{\text{bottom}})$$
- **Vertical midpoint row band:** `mid_y = (y0 + y1) * 0.5`; new row starts when `|mid_y - anchor_mid| > max(y_tol, 5.5)`.
- **Horizontal gutter split:** New line token starts when `x0 - cur_x1 > 36.0 pt` (~0.5 in).
- **Printable ratio:** `printable_chars / total_chars` (flags unusable garbled font encodings below `0.80`).
- **Reading-order complexity:** $O(C \log C)$ per page where $C$ is character count.

## 11. Data Representation & Storage
- Output model: `CommonDocument` serialized as UTF-8 JSON (future Phase 3D stores individual files under `data/extracted/`).
- Preserves `original_extracted_text`, `pages`, `blocks` (with `char_start`, `char_end`, `reading_order`, optional `bbox` & `hyperlink_url`), `embedded_image_refs`, `extraction_method`, `ocr_required`, `ocr_required_pages`, `provenance`, `warnings`, `errors`, `extraction_status`, and `performance`.

## 12. Practical End-to-End Example (Fictional)
```json
{
  "document_id": "bench_pdf_digital",
  "source_format": "pdf",
  "original_extracted_text": "Alex Fictional\nSenior Software Engineer at Example Corp\nExperience: 2021 - Present | Python, SQL, FastAPI",
  "blocks": [
    { "block_id": "b_00000", "text": "Alex Fictional", "page_number": 1, "reading_order": 0, "char_start": 0, "char_end": 14, "bbox": { "x0": 50.0, "y0": 42.04, "x1": 115.41, "y1": 54.32, "coordinate_system": "pdf_points_top_left" } }
  ],
  "ocr_required": false,
  "extraction_status": "success"
}
```

## 13. Computational Resources *(Actual Measured — Synthetic Micro-Benchmarks)*
| Format | Status | Cold (ms) | Warm (ms) | Blocks | Chars | OCR Loaded |
|---|---|---:|---:|---:|---:|---|
| `TXT` | `success` | `10.983` | `0.254` | 4 | 56 | `false` |
| `DOCX` | `success` | `28.893` | `10.061` | 9 | 164 | `false` |
| `PDF` (digital) | `success` | `24.553` | `1.943` | 3 | 105 | `false` |
| `PDF` (scanned) | `ocr_required` | `10.825` | `0.622` | 0 | 0 | `false` |

- **Peak Python / process-tree RSS:** **`70.56 MB`** (child: `0.0 MB`, **0.86%** of 8 GB target).
- **Zero OCR framework loaded:** `paddle_loaded: false`, `paddleocr_loaded: false`.
- *Disclaimer: Synthetic 1-page fixtures do NOT prove full 10-resume-in-10-second end-to-end compliance.*

## 14. Optimization Techniques
- **Implemented:** Lazy extractor instantiation in `FileRouter`; zero `paddle`/`paddleocr` imports in digital path; counts image objects without rendering bitmaps; explicit PDFium resource `.close()`.
- **Planned (Phase 3C/10):** Selective page rendering for OCR only, persistent OCR singleton reuse, ONNX Runtime INT8 for NLP.

## 15. Testing & Validation
- `pytest -q` → **`45 passed in 2.04s`** (39 prior + 6 new Phase 3B tests in `tests/test_extractors.py`).
- Proves: no Paddle import on digital path, offset invariant enforcement, UTF-8/Japanese/French TXT round-trip, DOCX tables/headers/footers/hyperlinks/images, single- & two-column PDF reading order, scanned PDF flagged `ocr_required`, corrupt/macro/image routing.
- **Does NOT prove:** Real-world scanned PDF OCR accuracy, complex 3-column PDFs, nested DOCX tables, XML text boxes, or **actual LibreOffice `DOC`/`RTF` conversion**.

## 16. Errors, Debugging & Solutions
1. **PDF line-grouping bug (caught by test):** `round(y0 / y_tol)` split `Skills:` across adjacent buckets. Switched to midpoint row grouping.
2. **Tight glyph box bug (caught by test):** `get_charbox` dropped underscores (`_`) and split kerned letters. **Fix:** Switched to `FPDFText_GetLooseCharBox`.
3. **BUG-3B-01 (`UTF-16` BOM rejected):** `document_classifier.py` flagged null bytes in valid UTF-16 `.txt` files as `binary_suspect`. **Fix:** Exempt UTF-8/UTF-16 LE/BE BOMs before null-byte binary check.
4. **BUG-3B-02 (`cp1252` mojibake as `utf-16`):** `txt_extractor.py` attempted unrestricted `utf-16` decoding without a BOM. **Fix:** Deterministic BOM-first strict decoder (`utf-8-sig`/`utf-16-le`/`utf-16-be` → binary check → strict `utf-8` → explicit `cp1252`/`iso-8859-1` with warning).
5. **BUG-3B-03 (DOCX nested tables & CPython `id()` reuse):** `docx_extractor.py` read `cell.paragraphs` only; initial fix used `id(cell._tc)`, which CPython recycled across rows and dropped `'Acme Lab'`. **Fix:** Recursive `_emit_table_recursive` storing strong `lxml` `_tc` references in `seen_cells: set[object]`.
6. **DOCX floating text boxes (`w:txbxContent`):** Added `_iter_txbx_elements_no_fallback` (using Clark notation for `mc:Fallback` dedup) + explicit visual-order warning.
7. **`detected_format` field added:** `CommonDocument` & `FileRouter` now record `source_format` and `detected_format` separately.
8. **Hardened LibreOffice profile XML:** `_write_hardened_lo_profile` writes `MacroSecurityLevel=3`, `DisableMacrosExecution=true`, and `Link=0` into the isolated temp profile *(runtime behavior unverified until LibreOffice is installed)*.

## 16A. Final Verification Summary (2026-12-23 — LibreOffice `26.8.4.1`)
- **LibreOffice installed:** `C:\Program Files\LibreOffice\program\soffice.exe` (`26.8.4.1`, `700.3 MB`).
- **Genuine `DOC` & `RTF` round-trip:** **`16/16`** fields present (`0` missing), hyperlinks & all 8 multilingual scripts preserved, `offsets_ok: true`, `0` leftover temp dirs. Added `--infilter="MS Word 97"` in `DocExtractor` so corrupt OLE bytes fail cleanly instead of importing as raw text.
- **Process-tree RSS (incl. `soffice.bin` child):** Python **`70.18 MB`** + child **`362.64 MB`** = **`431.83 MB` peak** (5.3% of 8 GB target).
- **Latency finding:** Single `DOC` **`3.57 s`**, single `RTF` **`3.72 s`**, 10 mixed all-5-formats **`15.62 s`** (exceeds 10 s batch target due to 4× sequential cold LO launches — optimize via batched LO invocation in Phase 3D/10).
- **`pytest`:** **51/51 verified passing** | **`pip check`:** clean | `paddle_loaded: false`, `paddleocr_loaded: false`.
- See [phase_3b_final_verification_report.md](../../../reports/verification/phase_3b_final_verification_report.md).

## 17. Security & Privacy
- Zero real candidate resumes extracted; macros never executed (`vbaproject.bin` triggers warning only); isolated LibreOffice temp profile + timeout + cleanup; no external network calls.

## 18. Results & Benchmarks *(Actual Measured)*
See Section 13 table. `pip check`: `No broken requirements found.` `pytest`: `45 passed in 2.04s`.

## 19. Limitations & Future Improvements
- **`DOC` and `RTF` extraction remain UNVERIFIED** until `TheDocumentFoundation.LibreOffice` (`26.8.3.1`) is installed and tested on synthetic `.doc`/`.rtf` fixtures.
- Multi-column heuristic currently targets 2-column layouts; 3-column or heavily stylized resumes may need recursive XY-cut in Phase 3C/3D.
- DOCX floating text boxes (`<w:txbxContent>`) are not extracted yet.
- Explicit macro-blocking flags inside LibreOffice profile (`MacroExecutionMode`) should be tested once LibreOffice is installed.

## 20. Connection With Next Phase
Produces `CommonDocument` objects with `ocr_required` and `ocr_required_pages` flags directly consumed by **Phase 3C (PaddleOCR Integration)**.

## 21. Reproduction & Execution Guide
```powershell
.\.venv-inference\Scripts\Activate.ps1
pytest tests\test_extractors.py -v
python scripts\benchmark_phase3b.py
python scripts\extract_document.py path\to\synthetic_resume.pdf
```

## 22. Technical Glossary
- **CDR:** Common Document Representation — unified Pydantic output schema across all formats.
- **Em-box / Loose Char Box:** Font-metric character bounding box independent of ink stroke height.
- **OOXML:** Office Open XML — ZIP+XML format used by `.docx`.
- **PDFium:** Open-source C++ PDF rendering/text engine originally from Google Chrome.

## 23. Technical Interview & Viva Preparation
1. **Why use `FPDFText_GetLooseCharBox` instead of `get_charbox`?** Tight glyph ink boxes vary wildly between ascenders, lowercase letters, and underscores, breaking horizontal line grouping; loose font-metric boxes share consistent baselines.
2. **Why leave `page_number` and `bbox` as `null` for DOCX?** Word documents reflow dynamically by viewer/printer; inventing fake coordinates violates provenance integrity.
3. **How do we prove digital extraction avoids OCR overhead?** A subprocess unit test imports `FileRouter` and asserts `'paddle' not in sys.modules` and `'paddleocr' not in sys.modules`.

## 24. References
- `pypdfium2` & PDFium C API: https://pypdfium2.readthedocs.io/
- `python-docx`: https://python-docx.readthedocs.io/
- LibreOffice CLI docs: https://help.libreoffice.org/latest/en-US/text/shared/guide/start_parameters.html
- Project files: `configs/extraction.yaml`, `src/schemas/document.py`, `src/extraction/*.py`, `scripts/benchmark_phase3b.py`, `tests/test_extractors.py`
