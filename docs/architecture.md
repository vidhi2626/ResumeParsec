# ResumeParsec — System Architecture

For the full pre-implementation narrative and OCR deep dive, see:
- [PROJECT_UNDERSTANDING_REPORT.md](./PROJECT_UNDERSTANDING_REPORT.md)
- [OCR_ARCHITECTURE_UPDATE.md](./OCR_ARCHITECTURE_UPDATE.md)
- [DATASET_AND_TRAINING_PLAN.md](./DATASET_AND_TRAINING_PLAN.md)
- [ANNOTATION_GUIDELINES.md](./ANNOTATION_GUIDELINES.md)

## End-to-End Architecture

```mermaid
flowchart TD
    A["Resume Upload"] --> B["Ingestion & Validation\n(Magic bytes, size, zip limits, encryption)"]
    B -->|DOC / RTF later| C1["LibreOffice Conversion\n(max_conversions=1)"]
    C1 --> B
    B -->|DOCX| C2["python-docx"]
    B -->|TXT| C3["Encoding-Aware Reader"]
    B -->|PDF| C4{"Usable digital text\nper page?"}
    C4 -->|Yes| C5["PyMuPDF"]
    C4 -->|No / Hybrid| C6["Selective Render + OpenCV"]
    B -->|JPG / JPEG / PNG| C6
    C6 --> C7["PaddleOCR CPU (Lazy)\nPP-OCRv5_mobile_det + en_PP-OCRv5_mobile_rec"]
    C7 --> C8{"Confidence OK?"}
    C8 -->|No| C9["Optional Tesseract Fallback"]
    C8 -->|Yes| D["Common Document Representation\n(raw_text, bboxes, page #, confidence, reading order)"]
    C9 --> D
    C2 --> D
    C3 --> D
    C5 --> D
    D --> E["Preprocessing (offset map) -> FastText lid.176.ftz"]
    E --> F["Chunking (<=512 tokens) -> Fine-Tuned XLM-R Base (ONNX INT8)"]
    F --> G["Section Classification + Relationship Extraction"]
    G --> H["Pydantic Validation -> Structured JSON + Provenance"]
    H --> I["SQLite DB + field_translations"]
    I --> J["Excel Export (openpyxl) / FastAPI / Streamlit"]
```

## Core Design Principles
- **Shared extraction pipeline:** Dataset preparation reuses the exact same Phase 3 extraction pipeline as production inference to eliminate train–serve skew.
- **ML-first extraction:** Semantic extraction is driven by fine-tuned `FacebookAI/xlm-roberta-base`; regex is restricted to validation/normalization (emails, phones, URLs, date math).
- **Original-language preservation:** Extracted spans stay in their source language; internal labels, JSON keys, and SQLite column names remain language-independent.
- **Target production footprint:** 8 GB RAM, CPU-only, fully offline local execution (no dedicated server, no mandatory paid APIs), lazy model loading, persistent model reuse, controlled CPU threading, `batch_size=1`.
- **Mandatory performance & accuracy targets:** End-to-end P50 ≤ 5 s / P95 ≤ 10 s (1–3 page resumes, no silent truncation); entity F1 ≥ 95%, contact exact match ≥ 98%, skills/edu/exp F1 ≥ 95%, relationship accuracy ≥ 90%, zero fabrication. See [performance.md](./performance.md).
- **Untrusted document handling:** Never execute macros (`.docm`), shortcuts (`.lnk`), or executables; guard `.zip` inspection against path traversal and decompression bombs; neutralize Excel formula injection.
