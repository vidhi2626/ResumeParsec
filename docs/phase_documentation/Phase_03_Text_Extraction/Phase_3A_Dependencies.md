# Phase 3A — Extraction Dependencies Setup: Technical Documentation

> **Project:** ResumeParsec | **Version:** 1.0 | **Last Updated:** 2026-12-22
> **Implementation Status:** Implemented and Verified *(OCR weights NOT downloaded yet; LibreOffice NOT installed yet)* | **Doc Status:** Complete

---

## 1. Phase Introduction
**Phase 3A** installs, verifies, and locks the core extraction and OCR runtime dependencies inside the isolated Python 3.11.9 `.venv-inference` environment—**without** installing PyMuPDF (ADR-007), PyTorch, Transformers, or Label Studio, **without** downloading OCR model weights, and **without** touching any real candidate resumes.

- **Why required:** Native C/C++ ML and document-processing packages (`paddlepaddle`, `paddleocr`, `opencv`, `numpy`, `pypdfium2`) frequently collide on Windows ABI/namespace/version constraints. Verifying them independently before writing extractors isolates environment issues from application bugs.
- **Depends on:** Phase 1 (`.venv-inference`), Phase 2C (pilot format list).
- **Feeds:** Phase 3B (Digital Extraction) and Phase 3C (PaddleOCR Integration).

## 2. Objectives & Requirements
- **Mandatory:** Install `pypdfium2`, `python-docx`, `pillow`, OpenCV, `numpy`, `paddlepaddle` CPU, and `paddleocr` in `.venv-inference` (Python `3.11.9`). Resolve **ADR-007** to `pypdfium2`. Verify PaddlePaddle CPU tensor execution (`cuda_compiled: false`). Measure cold import times and peak process-tree RSS. Report OCR model parameters (`text_detection_model_name`, `text_recognition_model_name`, `*_model_dir`) **before** downloading weights.
- **Production constraints:** 8 GB total system RAM, CPU-only, offline inference, batch target up to 10 resumes within 10 seconds (target, not yet achieved).

## 3. Technical Concepts & Fundamentals
- **Direct vs. Transitive Dependencies:** Packages requested explicitly (`paddleocr`) vs. packages pulled automatically (`paddlex`, `shapely`, `pyclipper`, `pandas`, `huggingface-hub`, etc. — **78 total** in `requirements/inference-lock.txt`).
- **Native Bindings (`ctypes` / C Extensions):** Python packages like `pypdfium2`, `opencv-contrib-python`, and `paddlepaddle` are thin Python wrappers calling compiled C/C++ binaries (`.dll`/`.pyd`) for speed and SIMD acceleration.
- **Namespace Collision:** Two different PyPI distributions (`opencv-python-headless` and `opencv-contrib-python`) both install into the same `cv2/` import folder, causing silent overwrites and unstable upgrades.
- **Lockfile (`requirements/inference-lock.txt`):** Exact `==` pin snapshot of every installed direct and transitive dependency for reproducible builds.

## 4. Technology & Library Selection
| Direct Package | Installed Version | Backend Language | License | Role & Alternatives |
|---|---|---|---|---|
| **`pypdfium2`** | `5.15.2` | C++ (PDFium via `ctypes`) | `BSD-3-Clause, Apache-2.0, dependency licenses` | Primary PDF text & rendering (ADR-007); chosen over AGPL-3.0 `PyMuPDF` |
| **`python-docx`** | `1.2.0` | Python + C (`lxml 6.2.1`) | MIT | DOCX OOXML parsing |
| **`pillow`** | `13.0.0` | Python + C | HPND/MIT-CMU | Image decoding/rendering |
| **`opencv-contrib-python`** | `4.10.0.84` | C++ (`cv2` `.pyd`) | Apache-2.0 | Required by `paddlex==3.8.0`; replaced `opencv-python-headless` in Phase 3B cleanup |
| **`numpy`** | `2.3.5` | C / Fortran | BSD-3-Clause | N-dimensional array core |
| **`paddlepaddle`** | `3.0.0` | C++ (CPU runtime, MKL/oneDNN) | Apache-2.0 | Deep-learning inference engine (`cuda_compiled: false`) |
| **`paddleocr`** | `3.8.0` | Python (wraps `paddlex==3.8.0`) | Apache-2.0 | OCR pipeline orchestrator (weights deferred to Phase 3C) |

*Note on alternatives:* `RapidOCR` was replaced by `PaddleOCR` (`ADR-003`) for PP-OCRv5 mobile accuracy and script-swap multilingual roadmap. `PyMuPDF` was deferred (`ADR-007`) due to AGPL-3.0.

## 5. Deep Internal Backend Working
- **Python → `pypdfium2` → PDFium:** Python calls auto-generated `ctypes` bindings in `pypdfium2.raw` directly against bundled `pdfium.dll` (no subprocess, zero temp files).
- **Python → `paddleocr` → `paddlex` → `paddlepaddle` CPU:** `paddleocr 3.8.0` delegates model lifecycle/preprocessing/postprocessing to `paddlex 3.8.0`, which executes compiled C++ CPU kernels inside `paddlepaddle 3.0.0` (`device="cpu"`).
- **Verified `PaddleOCR.__init__` (3.8.0) parameters** (inspected directly via `inspect.signature`):
  - `text_detection_model_name` / `text_detection_model_dir`
  - `text_recognition_model_name` / `text_recognition_model_dir`
  - `use_doc_orientation_classify` / `use_doc_unwarping` / `use_textline_orientation`
  - Note: Offline mode passes local `*_model_dir` paths explicitly.

## 6. Architecture Diagrams
```mermaid
flowchart TD
    PY["Python 3.11.9 (.venv-inference)"] --> PD["pypdfium2 5.15.2 (ctypes)"] --> PDFDLL["Bundled PDFium C++ DLL"]
    PY --> DX["python-docx 1.2.0"] --> LXML["lxml 6.2.1 (libxml2 C)"]
    PY --> CV["opencv-contrib-python 4.10.0.84"] --> NP["numpy 2.3.5"]
    PY --> POCR["paddleocr 3.8.0"] --> PDX["paddlex 3.8.0"] --> PP["paddlepaddle 3.0.0 (CPU)"]
```

## 7. Complete Execution Workflow
1. Created/updated ADR-007 (`pypdfium2`), `configs/project.yaml`, `configs/pilot.yaml`, and `requirements/inference.txt`.
2. Installed base extraction deps (`numpy<2.0`, `pillow`, `opencv-python-headless`, `pypdfium2`, `python-docx`).
3. Custom Paddle index failed DNS (`Errno 11002`), switched to official PyPI (`paddlepaddle>=3.0,<3.1`, `paddleocr>=3.0,<4.0`).
4. Ran `scripts/smoke_test_phase3a.py` verifying CPU tensor `matmul`, OpenCV+Pillow grayscale round-trip, synthetic PDF rendering, synthetic DOCX read/write, and `PaddleOCR` class availability.
5. In Phase 3B preamble, resolved duplicate OpenCV distribution and saved `requirements/inference-lock.txt` (**78 packages**).

## 8. Project Folder Structure
- [requirements/inference.txt](../../../requirements/inference.txt) — direct resolved inference deps.
- [requirements/inference-lock.txt](../../../requirements/inference-lock.txt) — exact 78-package reproducible snapshot.
- [scripts/smoke_test_phase3a.py](../../../scripts/smoke_test_phase3a.py) — synthetic smoke test (zero candidate data, zero model downloads).
- [docs/decisions.md](../../../docs/decisions.md) — ADR-007 updated to `pypdfium2`.

## 9. Source Code Explanation
- `scripts/smoke_test_phase3a.py` uses `_timed_import(module_name)` to capture cold import latency in ms, wraps execution in `ProcessTreeMemoryMonitor`, runs `paddle.matmul(a, a)` on `[[1,2],[3,4]]` expecting `[[7,10],[15,22]]`, renders a synthetic 1-page PDF via `pypdfium2`, reads a synthetic 2-paragraph DOCX, and prints JSON without downloading OCR weights.

## 10. Algorithms & Mathematical Concepts
- **Smoke-test matrix multiplication:**
  $$\begin{bmatrix}1 & 2 \\ 3 & 4\end{bmatrix} \times \begin{bmatrix}1 & 2 \\ 3 & 4\end{bmatrix} = \begin{bmatrix}7 & 10 \\ 15 & 22\end{bmatrix}$$
  Validates native C++ CPU kernel dispatch and NumPy tensor interoperability.

## 11. Data Representation & Storage
- All smoke-test artifacts (`synthetic_resume.png`, `.pdf`, `.docx`) are created inside `tempfile.TemporaryDirectory()` and automatically deleted on exit.
- `.venv-inference/` disk usage: **`886.29 MB`** (Git-ignored).

## 12. Practical End-to-End Example
`smoke_test_phase3a.py` draws `"Fictional Candidate - Software Engineer"` onto a `600×120` white RGB Pillow canvas, saves PNG → loads grayscale via `cv2.imread` (`[120, 600]`), saves PDF → renders page 0 via `pypdfium2` (`[432, 87]`), and writes/reads a 2-paragraph DOCX for `"Alex Fictional"`.

## 13. Computational Resources *(Actual Measured — Cold Imports, No OCR Weights)*
| Import | Cold Time (ms) |
|---|---:|
| `PIL` | `1.38` |
| `docx` | `123.03` |
| `pypdfium2` | `125.68` |
| `cv2` | `406.91` |
| `numpy` | `931.04` |
| `paddle` | **`2,036.83`** |
| `paddleocr` | **`4,263.66`** |

- **Critical finding:** Importing `paddle` + `paddleocr` alone takes **`~6.3 s` cold**! Therefore, production **must** lazy-load OCR only when a page requires OCR and reuse a persistent singleton across requests to hit the **10-second target**.
- **Peak process-tree RSS (no OCR weights):** **`292.46 MB`** (child: `5.77 MB`).
- **`.venv-inference` disk usage:** **`886.29 MB`**.

## 14. Optimization Techniques
- **Implemented:** Kept PyTorch completely out of `.venv-inference`; verified `cuda_compiled: false` CPU build; resolved duplicate OpenCV package; zero OCR weights loaded during setup.

## 15. Testing & Validation
- `smoke_test_phase3a.py` → exit `0`, all 5 checks passed.
- `pip check` → `No broken requirements found.`
- `pytest -q` → `39 passed in 1.09s`.
- **What this does NOT prove:** Actual `PP-OCRv5_mobile_det` / `en_PP-OCRv5_mobile_rec` download, model architecture loading, OCR CER/WER, or memory with loaded OCR weights (all deferred to Phase 3C).

## 16. Errors, Debugging & Solutions
1. **Custom Paddle index DNS failure:** `www.paddlepaddle.org.cn` failed `getaddrinfo` (`Errno 11002`). **Solution:** Installed `paddlepaddle==3.0.0` (CPU wheel) and `paddleocr==3.8.0` from standard PyPI.
2. **Duplicate OpenCV namespace:** `paddlex 3.8.0` pulled `opencv-contrib-python==4.10.0.84` alongside manually installed `opencv-python-headless==4.11.0.86`. **Solution (in Phase 3B preamble):** Uninstalled `opencv-python-headless` and force-reinstalled `opencv-contrib-python==4.10.0.84`; verified `cv2 4.10.0` + `numpy 2.3.5` cleanly.
3. **NumPy auto-upgrade:** `paddlex` allows `numpy<2.4,>=1.24`, while `pandas 3.1.2` requires `numpy>=2.0.2`, so `pip` upgraded `1.26.4` → `2.3.5` and downgraded `PyYAML` `6.0.5` → `6.0.2`. Both verified cleanly with `pip check` and smoke tests.
4. **No `ccache` UserWarning from Paddle:** Harmless warning when C++ extension JIT compiler isn't used.

## 17. Security & Privacy
- Zero candidate resumes touched; zero OCR weights downloaded from unapproved sources; `pypdfium2` permissive license adopted (ADR-007).

## 18. Results & Benchmarks *(Actual Measured)*
See Section 13 table. All 5 synthetic smoke checks passed; `pip check` clean; `39 passed`.

## 19. Limitations & Future Improvements
- **`PP-OCRv5_mobile_det` / `en_PP-OCRv5_mobile_rec` NOT downloaded or inference-tested yet.**
- **`LibreOffice` (`26.8.3.1` via `winget`) NOT installed yet.**
- Heavy transitive footprint (`pandas`, `modelscope`, `huggingface-hub`, `aiohttp` pulled by `paddlex[ocr-core]`) contributes to `886.29 MB` venv size.

## 20. Connection With Next Phase
Provides the verified `pypdfium2`, `python-docx`, and `pillow` packages consumed by **Phase 3B (Digital Text Extraction)**, while leaving `paddleocr` lazily deferred until **Phase 3C**.

## 21. Reproduction & Execution Guide
```powershell
.\.venv-inference\Scripts\Activate.ps1
python -m pip install -r requirements\inference-lock.txt
python scripts\smoke_test_phase3a.py
python -m pip check
```

## 22. Technical Glossary
- **ABI:** Application Binary Interface — binary-level compatibility between compiled C/C++ libraries.
- **Lockfile:** Exact `package==version` file guaranteeing reproducible environments.
- **Namespace Collision:** Two packages writing files into the same Python import directory (e.g., `cv2/`).
- **Transitive Dependency:** Indirect package installed automatically as a requirement of another package.

## 23. Technical Interview & Viva Preparation
1. **Why did we inspect `paddlex` metadata instead of just keeping `opencv-python-headless`?** Removing a declared requirement of `paddlex` breaks `pip check` and risks missing `cv2` contrib symbols; removing the duplicate headless wheel eliminated the conflict cleanly.
2. **Why is the 6.3 s cold import time for `paddle` + `paddleocr` architecturally decisive?** If imported eagerly at startup or per resume, digital PDFs would suffer massive latency; lazy singleton loading keeps digital extraction in milliseconds.
3. **Why choose `pypdfium2` over `PyMuPDF`?** `pypdfium2` uses permissive BSD-3-Clause/Apache-2.0 licensing (avoiding AGPL-3.0 commercial obligations) while supporting fast C++ text extraction and page rendering.

## 24. References
- `pypdfium2`: https://pypdfium2.readthedocs.io/
- `python-docx`: https://python-docx.readthedocs.io/
- PaddleOCR / PaddleX: https://github.com/PaddlePaddle/PaddleOCR
- Project files: `requirements/inference.txt`, `requirements/inference-lock.txt`, `scripts/smoke_test_phase3a.py`, `docs/decisions.md`
