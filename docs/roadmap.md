# ResumeParsec — Project Roadmap (13 Phases)

| Phase | Name | Status | Summary |
|---|---|---|---|
| **1** | Project planning and environment setup | Complete | Architecture, ADRs, `.gitignore`, folder skeleton, `.venv-inference` (Python 3.11.9), lightweight deps, env check & tests |
| **2** | Existing dataset preparation | Pending | Verify dataset licenses/PII, safe ZIP/file inspection, dedup, format audit, reserve non-English & frozen test pool |
| **3** | Resume text extraction | Pending | PyMuPDF, `python-docx`, TXT reader, LibreOffice `.doc`/`.rtf` conversion, OpenCV + PaddleOCR CPU (`PP-OCRv5_mobile_det` + `en_PP-OCRv5_mobile_rec`), optional Tesseract fallback **+ start performance instrumentation** |
| **4** | Data preprocessing | Pending | Common Document Representation (CDR), multi-column reading order, immutable `raw_text` + offset map, FastText `lid.176.ftz` |
| **5** | Dataset annotation | Pending | Isolated `.venv-annotate` (Label Studio), canonical entity guidelines, gold test set + silver human-reviewed training data |
| **6** | Model-ready dataset preparation | Pending | Validation gate (offsets, overlaps, leakage), 70/15/15 resume-level split, chunking & BIO conversion |
| **7** | Custom model training | Pending | Isolated `.venv-train`, fine-tune `FacebookAI/xlm-roberta-base` (evaluate local RTX 4060 8 GB VRAM vs. external GPU) & Multilingual MiniLM |
| **8** | Model evaluation and improvement | Pending | Compare XLM-R Base (FP32 & INT8) vs. Multilingual MiniLM vs. baselines (`seqeval` F1 ≥ 95%, contact ≥ 98%, core ≥ 95%, relations ≥ 90%, latency & RSS) |
| **9** | Complete resume information extraction | Pending | Section classification, relationship extraction, Pydantic JSON schema, provenance, derived vs. extracted fields |
| **10** | CPU optimization | Pending | ONNX export, INT8 dynamic quantization, persistent reuse, dynamic seq lengths, controlled threading, constrained 8 GB CPU-only E2E benchmark (P50 ≤ 5 s, P95 ≤ 10 s) |
| **11** | Database and Excel export | Pending | SQLite schema + `field_translations`, multi-sheet `openpyxl` exporter + formula-injection guard |
| **12** | Application development | Pending | FastAPI backend, Streamlit local UI, PII-safe logging & temp cleanup |
| **13** | Multilingual expansion | Pending | Swap PP-OCRv5 mobile recognition models (`latin`, `devanagari`, etc.) + Tesseract fallback, multilingual training & per-language acceptance gates |
