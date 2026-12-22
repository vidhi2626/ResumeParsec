# ResumeParsec — Performance Requirements & Benchmarking Specification

> **Status:** Mandatory engineering acceptance targets (NOT achieved results).

---

## 1. Minimum Production Hardware Target

| Constraint | Requirement |
|---|---|
| Total System RAM | **8 GB** |
| Accelerator | **CPU-only** (no dedicated GPU required) |
| Deployment | Local execution, no dedicated server |
| External APIs | None mandatory |
| Internet during inference | **None mandatory (fully offline)** |

> The development laptop (**23.73 GB RAM, RTX 4060 Laptop GPU**) may be used for development and model training, **never** as proof that minimum hardware requirements are met.

---

## 2. Mandatory End-to-End Latency Targets (Standard 1–3 Page Resumes)

End-to-end measurement covers **all 14 pipeline stages**:
1. Resume input
2. File identification & validation
3. Digital text extraction or PaddleOCR
4. Text preprocessing
5. Language detection
6. Tokenization
7. NLP model inference
8. Entity extraction
9. Section classification
10. Relationship extraction
11. Structured JSON generation
12. Validation
13. Database storage
14. Final output generation

| Metric | Target |
|---|---|
| **Median (P50) end-to-end latency** | **≤ 5 seconds** |
| **P95 end-to-end latency** | **≤ 10 seconds** |
| **Accuracy / completeness rule** | Never silently truncate resumes, skip pages, or omit information to meet latency |

### Separate Benchmark Cohorts
- **Digital resumes** (PDF with usable text, DOCX, TXT)
- **Scanned resumes** (image-only PDF, JPG, JPEG, PNG)
- **Mixed PDFs** (hybrid digital + scanned pages)
- **Outliers** (unusually large > 15 MB, long > 3 pages, or poor-quality scans — reported separately)

---

## 3. Accuracy Engineering Targets

| Metric | Acceptance Target |
|---|---|
| Overall entity-level F1-score | **≥ 95%** |
| Critical contact field exact match (`email`, `phone`, `name`, URLs) | **≥ 98%** |
| Skills, education & experience extraction F1-score | **≥ 95%** |
| Relationship extraction accuracy | **≥ 90%** |
| Fabricated candidate information | **0%** |

*All targets must be measured on the frozen, manually verified, leakage-free gold test set.*

---

## 4. Model Comparison Plan (Within Hardware Budget)

Benchmark side-by-side on the exact same frozen test set with **GPU disabled** during CPU benchmarking:
1. Fine-tuned `FacebookAI/xlm-roberta-base` (FP32)
2. Fine-tuned `FacebookAI/xlm-roberta-base` (ONNX Runtime INT8 dynamic quantization)
3. Fine-tuned Multilingual MiniLM (`microsoft/Multilingual-MiniLM-L12-H384`)
4. Additional lightweight multilingual models only when technically justified

Final selection balances **measured accuracy, end-to-end latency, and peak RAM**—not parameter count.

---

## 5. Optimization Plan

- **OCR:** PaddleOCR Mobile (`PP-OCRv5_mobile_det` + `en_PP-OCRv5_mobile_rec`), conditional per-page OCR on mixed PDFs, disable unused orientation/unwarping sub-models.
- **Model lifecycle:** Persistent singleton reuse (warm path), lazy loading of optional components (OCR, Tesseract fallback), zero duplicate model instances.
- **Inference engine:** ONNX Runtime CPU, INT8 dynamic quantization, dynamic sequence lengths, controlled CPU threading (`OMP_NUM_THREADS` / `intra_op_num_threads`).
- **Chunking & I/O:** Section-aware or efficient overlapping chunking; streaming file handling.
- **Downstream stages:** Lightweight section classification and relationship extraction.
- **Gate:** Measure accuracy **before and after** every major optimization.

---

## 6. Performance Instrumentation (Mandatory from Phase 3 Onward)

Every benchmark run must record:
- Cold-start model loading time
- Warm end-to-end processing time
- Per-stage latency breakdown (stages 1–14)
- P50, P95, and max latency
- Peak process **and child-process** RSS RAM (e.g., LibreOffice subprocess)
- Total system memory usage
- CPU utilization
- OCR processing time
- NLP inference time
- Output generation time (JSON + SQLite + export)
- Accuracy and completeness metrics

### Representative Benchmark Environment
- Disable GPU explicitly (`CUDA_VISIBLE_DEVICES=""` / ONNX `CPUExecutionProvider` / Paddle `device="cpu"`).
- Constrain/validate on an actual 8 GB CPU-only machine (or VM/container capped at 8 GB RAM and documented CPU cores) before signing off Phase 10.
- Document any differences between the constrained benchmark environment and target hardware.

---

## 7. Hardware Escalation Strategy

**If accuracy is insufficient:**
1. Improve dataset quality & annotations.
2. Improve fine-tuning (hyperparameters, imbalance, augmentation).
3. Improve section classification & relationship extraction.
4. Evaluate alternative models.
5. Evaluate higher-precision or larger models only after steps 1–4.

**If latency or memory exceeds budget:**
1. Profile the actual bottleneck stage (OCR vs. tokenization vs. NER vs. I/O).
2. Optimize software (threading, DPI, caching, lazy loading, batch size).
3. Evaluate model compression (INT8, MiniLM, distillation).
4. Recommend additional RAM **only** if memory is proven to be the bottleneck.
5. Recommend GPU acceleration **only** if justified by measured benchmark evidence.
