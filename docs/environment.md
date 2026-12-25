# ResumeParsec — Development & Target Environment

> All facts below were gathered via read-only inspection on **2026-12-19**. No GPU drivers, CUDA toolkits, or heavy ML packages were installed.

## 1. Development Machine (Verified Facts)

| Component | Verified Value |
|---|---|
| OS | Microsoft Windows 11 Home Single Language, `10.0.26300`, Build `26300`, 64-bit |
| CPU | 13th Gen Intel(R) Core(TM) i7-13650HX — 14 physical cores, 20 logical processors |
| RAM | 23.73 GB total (9.81 GB free at inspection time) |
| Disk (`D:`) | 94.5 GB free (145.5 GB used) |
| Disk (`C:`) | 69.7 GB free (165.01 GB used) |
| GPU (Discrete) | **NVIDIA GeForce RTX 4060 Laptop GPU** |
| Dedicated VRAM | **8188 MiB (~8 GB)** via `nvidia-smi` (`Win32_VideoController.AdapterRAM` caps at 4 GB) |
| NVIDIA Driver | `560.94` (WDDM) |
| CUDA Driver Version | `12.6` (reported by `nvidia-smi`) |
| `nvcc` (CUDA Toolkit) | Not installed system-wide *(not required for PyTorch CUDA wheels, which bundle CUDA runtime)* |
| Integrated GPU | Intel(R) UHD Graphics (driver `32.0.101.6881`) |
| Python 3.12 | `3.12.7` (`C:\Users\Legion\AppData\Local\Programs\Python\Python312\python.exe`, `py` default) |
| Python 3.11 | **`3.11.9`** (`C:\Users\Legion\AppData\Local\Programs\Python\Python311\python.exe`, selected for project) |
| pip | `26.3.1` (bound to Python 3.11) |
| Git | `2.56.0.windows.3` |
| LibreOffice | **`26.8.4.1`** (`C:\Program Files\LibreOffice\program\soffice.exe`, `700.3 MB`, installed Phase 3B) |
| Tesseract | **Not found** (optional fallback in Phase 3) |

## 2. Production Target Environment (Confirmed Constraint)

- **RAM:** **8 GB total system RAM**
- **GPU:** None (CPU-only inference; GPU must be disabled during CPU benchmarking)
- **Deployment:** Local Python execution, no dedicated server, no mandatory paid APIs, **no mandatory internet connection during inference**
- **Latency targets (1–3 page resumes):** End-to-end P50 ≤ 5 s, P95 ≤ 10 s (see [performance.md](./performance.md))

> **Training note:** The dev machine's **RTX 4060 Laptop GPU (8 GB VRAM, CUDA 12.6)** makes local GPU fine-tuning of `FacebookAI/xlm-roberta-base` (with `fp16`/`bf16` + gradient accumulation) feasible in Phase 7. External GPUs (Colab/Kaggle) remain optional backups. Production inference benchmarking must still enforce the **8 GB CPU-only** target.

## 3. Isolated Environment Strategy

| Environment | Status | Purpose |
|---|---|---|
| `.venv-inference` | Created in Phase 1 (Python 3.11.9) | Phase 1 verification deps now; CPU extraction, OCR & ONNX inference later |
| `.venv-train` | Deferred to Phase 7 | PyTorch, Hugging Face, `seqeval`, ONNX export |
| `.venv-annotate` | Deferred to Phase 5 | Label Studio (isolated from `pydantic>=2` / `transformers` conflicts) |

## 4. Dependency Compatibility Status

### Verified in Phase 1 (Installed inside `.venv-inference`)
- `pyyaml`, `pydantic`, `pytest`, `psutil` — installed and verified via `pip check` and `pytest`.

### Provisional (NOT Installed or Verified Yet — Test in Later Phases)
| Package | Proposed Range | Official Docs / Reference | Conflict / Verification Note |
|---|---|---|---|
| `paddlepaddle` (CPU) | Provisional (`==3.0.0` candidate) | [PaddlePaddle Install](https://www.paddlepaddle.org.cn/en/install/quick) | Verify exact 3.x Windows Python 3.11 CPU wheel & NumPy compatibility in Phase 3 |
| `paddleocr` | Provisional (`>=3.0`) | [PaddleOCR Docs](https://github.com/PaddlePaddle/PaddleOCR) | Confirm exact `PP-OCRv5_mobile_det` / `en_PP-OCRv5_mobile_rec` API args in Phase 3 |
| `numpy` | Provisional (`>=1.26,<2.0`) | [NumPy Docs](https://numpy.org/doc/) | Check whether chosen `paddleocr` + `opencv` minors support NumPy 2.x before locking |
| `opencv-python-headless` | Provisional (`>=4.9`) | [OpenCV PyPI](https://pypi.org/project/opencv-python-headless/) | Verify wheel compatibility with selected `numpy` version |
| `pymupdf` | Provisional (`>=1.24`) | [PyMuPDF Docs](https://pymupdf.readthedocs.io/) | **AGPL-3.0 licensing ADR unresolved** |
| `python-docx` | Provisional (`>=1.1`) | [python-docx Docs](https://python-docx.readthedocs.io/) | Test tables/XML text boxes in Phase 3 |
| `fasttext-wheel` | Provisional (`>=0.9.2`) | [FastText](https://fasttext.cc/) | Verify prebuilt Windows Python 3.11 wheel in Phase 4 |
| `torch` | Provisional (`>=2.2`) | [PyTorch Get Started](https://pytorch.org/get-started/locally/) | Select CUDA 12.x wheel (for RTX 4060) or CPU wheel inside `.venv-train` only; keep separate from PaddlePaddle |
| `transformers` / `datasets` | Provisional | [HF Transformers](https://huggingface.co/docs/transformers) | Test in `.venv-train` during Phase 7 |
| `onnxruntime` / `optimum` | Provisional | [ONNX Runtime](https://onnxruntime.ai/docs/) | Verify INT8 dynamic quantization & accuracy delta in Phase 10 |
| `label-studio` | Provisional | [Label Studio Docs](https://labelstud.io/guide/install) | Isolate in `.venv-annotate` or Docker in Phase 5 |
| `openpyxl` / `fastapi` / `streamlit` | Provisional | Official PyPI docs | Test in Phases 11–12 |
