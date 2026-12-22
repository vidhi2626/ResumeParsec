# ResumeParsec — Architecture Decision Records (ADRs)

## ADR-001: Python 3.11.9 as Primary Development Version
- **Status:** Accepted
- **Decision:** Use **Python 3.11.9** explicitly for `.venv-inference` (and future `.venv-train` / `.venv-annotate`).
- **Context:** Both Python 3.11.9 and 3.12.7 are installed; 3.12 is the `py` launcher default. Python 3.11 provides broader prebuilt wheel coverage on Windows for PaddlePaddle, ONNX Runtime, FastText, and Label Studio.

## ADR-002: Three Isolated Python Virtual Environments
- **Status:** Accepted
- **Decision:** Separate `.venv-inference`, `.venv-train`, and `.venv-annotate`. Only `.venv-inference` is created in Phase 1.
- **Context:** Prevents OpenMP/MKL/DLL conflicts between PaddlePaddle and PyTorch on Windows, avoids `numpy` 1.x vs. 2.x conflicts, isolates Label Studio's dependency pins, and keeps production inference lean.

## ADR-003: PaddleOCR (PP-OCRv5 Mobile) as Primary OCR Engine
- **Status:** Accepted (pending Phase 3 empirical benchmarking)
- **Decision:** Use **PaddleOCR CPU** with `PP-OCRv5_mobile_det` + `en_PP-OCRv5_mobile_rec`, OpenCV preprocessing, and optional Tesseract fallback.
- **Context:** Replaces RapidOCR to gain strong PP-OCRv5 mobile accuracy and a script-swap multilingual roadmap. Guardrails: lazy loading, disable `use_doc_orientation_classify` and `use_doc_unwarping`, selective per-page OCR on mixed PDFs.

## ADR-004: `FacebookAI/xlm-roberta-base` as Primary NLP Model
- **Status:** Accepted (benchmark vs. Multilingual MiniLM in Phase 7/8)
- **Decision:** Fine-tune `FacebookAI/xlm-roberta-base` for custom contextual BIO NER, preserving source-language spans verbatim.
- **Context:** Provides 100-language transfer learning without building separate parsers per language. Mitigate 512-token limit via chunking and CPU latency/RAM via ONNX Runtime INT8 quantization.

## ADR-005: Shared `src/schemas/` Package & Pydantic Validation
- **Status:** Accepted
- **Decision:** Add `src/schemas/` using Pydantic v2 for Common Document Representation (CDR), provenance, and structured output validation.

## ADR-006: Local GPU Training Option (RTX 4060 Laptop GPU)
- **Status:** Accepted for Phase 7 evaluation
- **Decision:** Dev host has an **NVIDIA GeForce RTX 4060 Laptop GPU (8188 MiB VRAM, CUDA driver 12.6)**. Evaluate local GPU fine-tuning with `fp16`/`bf16` before relying on external cloud GPUs. Production inference **must** remain local CPU-only within an **8 GB RAM** target.

## ADR-007: Primary PDF Library (`pypdfium2`) & Modular Interface
- **Status:** Accepted (Phase 3A)
- **Decision:** Use **`pypdfium2`** (Apache-2.0 / BSD-3-Clause with bundled PDFium notices) as the primary PDF text extraction and page-rendering library. Keep the PDF extractor behind a modular interface so `PyMuPDF` can be evaluated later if needed. **Do not install PyMuPDF** at this stage.
- **Context:** Avoids PyMuPDF's **AGPL-3.0** obligation for potential commercial/closed-source distribution while providing fast CPU text extraction and built-in page rendering for PaddleOCR.

## ADR-008: Raw Dataset Edge-Case Format Handling
- **Status:** Accepted
- **Decision:**
  - `.rtf`: Plan LibreOffice conversion in Phase 3.
  - `.xls` / `.xlsx`: Defer extraction support.
  - `.zip`: Safe inspection only in Phase 2 (path-traversal & decompression limits).
  - `.docm`: Never execute macros.
  - `.lnk` and executables: Never execute.
  - Unsupported formats: Report and exclude without deleting.

## ADR-009: Minimum Hardware-First & Latency/Accuracy Acceptance Targets
- **Status:** Accepted
- **Decision:** Enforce **8 GB RAM, CPU-only, offline local inference** with end-to-end latency targets of **P50 ≤ 5 s / P95 ≤ 10 s** (1–3 page resumes, zero silent truncation) and accuracy targets of **≥ 95% entity F1, ≥ 98% contact exact match, ≥ 95% skills/edu/exp F1, ≥ 90% relationship accuracy, 0% fabrication**.
- **Context:** Dev laptop resources (23.73 GB RAM, RTX 4060 Laptop GPU) must never be used to validate minimum hardware compliance. Final model selection (XLM-R Base FP32 vs. ONNX INT8 vs. Multilingual MiniLM) depends on measured accuracy, latency, and peak RAM. Follow the documented hardware escalation strategy in [performance.md](./performance.md).
