# ResumeParsec — OCR Architecture Update (PaddleOCR PP-OCRv5)

> **Status:** Architecture updated. No packages installed, no models downloaded, and no implementation started yet.

**Decision:** **PaddleOCR (PaddlePaddle CPU)** replaces RapidOCR as the **primary OCR engine**. Tesseract remains the **optional fallback** for low-confidence scans or scripts lacking mobile PP-OCRv5 coverage.

---

## 1. Selected OCR Configuration

| Setting | Value |
|---|---|
| OCR framework | PaddleOCR 3.x |
| Backend | PaddlePaddle 3.x CPU (`device="cpu"`) |
| Text detection model | `PP-OCRv5_mobile_det` |
| English recognition model | `en_PP-OCRv5_mobile_rec` |
| Image preprocessing | OpenCV (`opencv-python-headless`) |
| Optional fallback | Tesseract (`tessdata`, lazy-loaded only on fallback) |
| Doc orientation / unwarping | Disabled by default (`use_doc_orientation_classify=False`, `use_doc_unwarping=False`) to save RAM & CPU |
| Fine-tuning policy | Do **not** fine-tune PaddleOCR unless evaluation proves a specific OCR bottleneck |

> Both `PP-OCRv5_mobile_det` and `en_PP-OCRv5_mobile_rec` are verified PP-OCRv5 mobile model names in PaddleOCR 3.x.

---

## 2. Impact on System Architecture

- **Extraction routing:** Digital PDFs continue using **PyMuPDF** (zero OCR overhead). Mixed PDFs inspect text usability **per page** and invoke PaddleOCR **only** on scanned/image-only pages.
- **Image inputs:** JPG, JPEG, and PNG route through OpenCV preprocessing → PaddleOCR CPU.
- **CDR continuity:** PaddleOCR outputs text lines, polygon/bounding boxes, page numbers, and per-line **OCR confidence scores** directly into the Common Document Representation (CDR).
- **NLP layer unchanged:** Downstream language detection (`lid.176.ftz`), chunking, fine-tuned **XLM-RoBERTa Base**, section classification, relation linking, SQLite, and Excel export remain decoupled behind the CDR.

```mermaid
flowchart TD
    A["Input Resume"] --> B["File Identification & Validation"]
    B -->|Digital PDF page| C["PyMuPDF Text & BBox Extraction"]
    B -->|Scanned PDF page / JPG / JPEG / PNG| D["OpenCV Preprocessing\n(Deskew / Denoise / Resize)"]
    D --> E["Lazy-Loaded PaddleOCR CPU\n(PP-OCRv5_mobile_det + en_PP-OCRv5_mobile_rec)"]
    E --> F{"Mean/line confidence\nacceptable?"}
    F -->|Yes| G["Multi-Column Reading Order\n(XY-Cut / Gutter Sort)"]
    F -->|No| H["Optional Tesseract Fallback\n(Lazy-loaded)"]
    H --> G
    C --> G
    G --> I["Common Document Representation\n(raw_text, bboxes, page #, confidence, method)"]
    I --> J["Language Detection -> Chunking -> Fine-Tuned XLM-RoBERTa NER"]
```

---

## 3. CPU Compatibility & Memory Considerations (8 GB RAM)

- **PaddlePaddle CPU overhead:** The PaddlePaddle runtime has a larger install and baseline memory footprint than ONNX-only RapidOCR. On an 8 GB Windows machine, **never preload PaddleOCR, Tesseract, and the XLM-RoBERTa inference session simultaneously**.
- **Disable auxiliary sub-models:** Turn off `use_doc_orientation_classify` and `use_doc_unwarping` by default; toggle `use_textline_orientation` only when skew/rotation detection warrants the extra CPU cost.
- **Selective page rendering & DPI cap:** Render only scanned PDF pages and benchmark 150–200 DPI vs. 300 DPI for CER/WER vs. RAM/latency.
- **Lazy initialization:** Instantiate PaddleOCR on the first scanned page/image request only.
- **Batch size:** Keep conservative CPU line-recognition batching (`batch_size=1`–`4`) to cap activation spikes.

---

## 4. Proposed OCR Implementation Workflow

1. **Per-page digital check (PDFs):** Inspect text length, printable character ratio, and image-area ratio via PyMuPDF. Only route pages below threshold to OCR.
2. **Preprocess (OpenCV):** Convert to grayscale/BGR as required, optional mild denoise, deskew if tilted, and clamp max image dimensions.
3. **Detect & recognize (PaddleOCR):** Run `PP-OCRv5_mobile_det` + `en_PP-OCRv5_mobile_rec` on CPU, capturing `(text, bbox/poly, confidence)`.
4. **Quality gate:** Check average confidence and garbage/short-token ratio. Trigger optional Tesseract fallback only when confidence falls below a configurable threshold.
5. **Layout & reading order:** Sort recognized text boxes using gutter/column detection (XY-cut / projection profile) before building `raw_text` and character offsets.
6. **Emit CDR:** Store `raw_text`, `page`, `bbox`, `confidence`, and `extraction_method` (`"paddleocr"` / `"tesseract"` / `"pymupdf"`).

---

## 5. Dataset Preparation Integration

- `scripts/extract_corpus.py` **must** use this exact same PyMuPDF + PaddleOCR CPU extraction pipeline when preparing training and evaluation data from PDFs/images.
- This prevents **train–serve skew**: the fine-tuned XLM-RoBERTa model learns to tolerate realistic PP-OCRv5 line-breaking, spacing, and minor recognition artifacts present in production.
- OCR confidence scores and `extraction_method` are preserved in dataset metadata so low-quality scans can be audited or stratified separately during validation and 70/15/15 splitting.
- Original recognized text is never translated before annotation or training.

---

## 6. Multilingual Expansion Strategy

- Keep `PP-OCRv5_mobile_det` as the shared detection backbone and swap **only** the recognition model (`text_recognition_model_name`) via config (`configs/ocr_config.yaml`):
  - **English (initial):** `en_PP-OCRv5_mobile_rec`
  - **French / German / Spanish (Latin):** `latin_PP-OCRv5_mobile_rec`
  - **Hindi (Devanagari):** `devanagari_PP-OCRv5_mobile_rec`
  - **Arabic / Chinese / Japanese / Gujarati:** Verify exact PP-OCRv5 mobile model names and CER/WER during Phase 14; use **Tesseract** language packs (e.g., `guj`) as fallback where mobile PP-OCRv5 coverage is unavailable or weaker.
- Never load multiple recognition models into RAM simultaneously; swap on demand based on detected/configured language.

---

## 7. Installation Requirements (Verify Before Installing)

*(Do not install yet — for Phase 1/3 approval only.)*

- Python **3.10 or 3.11** (verify exact wheel support for `paddlepaddle==3.0.0` CPU on Windows).
- `paddlepaddle==3.0.0` from the official CPU index:
  `https://www.paddlepaddle.org.cn/packages/stable/cpu/`
- `paddleocr` (3.x)
- `opencv-python-headless`
- Optional fallback: Tesseract binary + `pytesseract` (only if fallback testing is enabled).

---

## 8. Testing & Benchmarking Plan

Benchmark on a fixed local fixture set (clean scans, low-DPI scans, skewed scans, 2-column resumes, mixed digital+scanned PDFs):

- **Accuracy:** CER, WER, and multi-column reading-order accuracy vs. ground-truth text.
- **Confidence calibration:** Correlation between PaddleOCR line confidence and actual errors (to tune Tesseract fallback threshold).
- **Performance:** Model cold-start load time, per-page warm OCR time (median/p95), render+preprocess time.
- **Memory:** Idle RSS, peak RSS during single-page OCR, peak RSS during multi-page mixed PDF.
- **Zero-OCR check:** Confirm digital PDFs bypass PaddleOCR completely (`0` model loads).

---

## 9. Technical Risks & Limitations

| Risk | Mitigation |
|---|---|
| Larger runtime/RAM footprint than ONNX-only RapidOCR | Strict lazy loading, disable doc unwarping/orientation sub-models, measure peak RSS early in Phase 3 |
| Windows/Python wheel compatibility for PaddlePaddle 3.x CPU | Pin exact Python 3.10/3.11 version and verify install in an isolated venv first |
| First-run model downloads from remote hubs | Cache models locally inside `models/ocr/` (gitignored) and document offline mode |
| Multi-column merging errors | Rely on polygon/bbox coordinates + XY-cut sorting; test specifically on 2-column fixtures |
| Gujarati / low-resource script gaps in PP-OCRv5 mobile | Verify availability in Phase 14; keep Tesseract fallback path ready |
| Lower-accuracy scans leaking into NER | Track OCR confidence in CDR, trigger fallback below threshold, and surface extraction warnings |
