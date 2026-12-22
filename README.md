# ResumeParsec

**ResumeParsec** is an AI-powered, local-first, multilingual-ready resume parsing system designed to extract structured candidate profiles from PDF, DOCX, DOC, TXT, and image resumes using NLP and Machine Learning—preserving the original language of every extracted value.

## Current Status
- **Phase 1: Project planning and environment setup** (in progress)
- See [docs/roadmap.md](docs/roadmap.md) for the full 13-phase roadmap.

## Key Architecture Choices
- **Digital PDFs:** PyMuPDF *(note: AGPL-3.0 licensing ADR unresolved — see [docs/decisions.md](docs/decisions.md))*
- **OCR:** PaddleOCR CPU (`PP-OCRv5_mobile_det` + `en_PP-OCRv5_mobile_rec`), OpenCV preprocessing, optional Tesseract fallback
- **NLP:** Custom fine-tuned `FacebookAI/xlm-roberta-base` (benchmarked vs. Multilingual MiniLM)
- **Target Production Runtime:** 8 GB RAM, CPU-only, local offline Python (no dedicated server, no mandatory paid APIs)
- **Performance Targets (1–3 page resumes):** End-to-end P50 **≤ 5 s**, P95 **≤ 10 s** (no silent truncation)
- **Accuracy Targets:** Entity F1 **≥ 95%**, contact exact match **≥ 98%**, skills/edu/exp F1 **≥ 95%**, relationship accuracy **≥ 90%**, zero fabrication
- **Storage & Export:** SQLite (`field_translations`) + `openpyxl` multi-sheet Excel export

## Documentation
- [docs/performance.md](docs/performance.md)
- [docs/architecture.md](docs/architecture.md)
- [docs/roadmap.md](docs/roadmap.md)
- [docs/environment.md](docs/environment.md)
- [docs/decisions.md](docs/decisions.md)
- [docs/PROJECT_UNDERSTANDING_REPORT.md](docs/PROJECT_UNDERSTANDING_REPORT.md)
- [docs/OCR_ARCHITECTURE_UPDATE.md](docs/OCR_ARCHITECTURE_UPDATE.md)
- [docs/DATASET_AND_TRAINING_PLAN.md](docs/DATASET_AND_TRAINING_PLAN.md)
- [docs/ANNOTATION_GUIDELINES.md](docs/ANNOTATION_GUIDELINES.md)

## Phase 1 Environment Setup (Windows, Python 3.11.9)

```powershell
# Create inference/verification environment with explicit Python 3.11
py -3.11 -m venv .venv-inference
.\.venv-inference\Scripts\Activate.ps1

# Install Phase 1 lightweight dependencies only
python -m pip install -r requirements\dev.txt

# Verify environment & run tests
python scripts\check_environment.py
pytest
```

> Heavy ML packages (PaddlePaddle, PaddleOCR, PyTorch, Transformers, Label Studio) are intentionally **not** installed during Phase 1. See `requirements/` for provisional specs.
