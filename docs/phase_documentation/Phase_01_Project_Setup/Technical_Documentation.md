# Phase 1 — Project Planning & Environment Setup: Technical Documentation

> **Project:** ResumeParsec | **Version:** 1.0 | **Last Updated:** 2026-12-22
> **Implementation Status:** Implemented and Verified | **Doc Status:** Complete

---

## 1. Phase Introduction
**Phase 1** establishes the engineering foundation for **ResumeParsec**: verified hardware/software inspection, Python version pinning (`3.11.9`), isolated virtual environment creation (`.venv-inference`), modular directory scaffolding, centralized YAML configuration (`configs/project.yaml`), Architecture Decision Records (`docs/decisions.md`), privacy hardening (`.gitignore`), and automated environment smoke tests (`scripts/check_environment.py`, `tests/test_environment.py`).

- **Why required:** Without locking Python versions, isolating conflicting ML runtimes, and protecting PII before touching data, later phases suffer silent DLL/NumPy crashes, accidental candidate-data commits to Git, and unreproducible benchmarks.
- **What happens if skipped:** Developers install PyTorch, PaddlePaddle, and Label Studio into a single global interpreter, risking broken wheels, leaked resumes in Git history, and unmeasured production assumptions.
- **Depends on:** None (entry phase).
- **Feeds:** All downstream phases (2A–13).

## 2. Objectives & Requirements
- **Mandatory:** Local offline execution; **8 GB RAM, CPU-only** production target; Python **3.11.9** isolated `.venv-inference`; modular `src/` layout including `src/schemas/`; strict Git privacy rules excluding raw resumes, models, venvs, databases, and secrets; zero heavy ML installs in Phase 1.
- **Proposed engineering targets (NOT achieved results):** Upload up to **10 resumes** at a time; complete processing within **10 seconds** (also standard 1–3 page P50 ≤ 5 s / P95 ≤ 10 s); entity F1 ≥ 95%, contact exact match ≥ 98%, skills/edu/exp F1 ≥ 95%, relationship accuracy ≥ 90%, 0% fabrication.

## 3. Technical Concepts & Fundamentals
- **Virtual Environment (`venv`):** An isolated directory containing a symlink/copy of the Python interpreter and its own `site-packages/` so project dependencies never collide with system Python or other projects.
- **Python Wheel (`.whl`):** A pre-built binary/archive distribution format installed by `pip` without running C/C++ compilers locally.
- **Transitive Dependency:** A package pulled in automatically because a direct dependency declares it (e.g., `pydantic` pulls `pydantic-core`).
- **Development vs. Deployment Hardware:** The dev machine has 23.73 GB RAM and an RTX 4060 Laptop GPU; the deployment target has 8 GB RAM and **no GPU**. Dev timings never prove production compliance.
- **YAML & Pydantic:** YAML stores human-readable configuration (`configs/project.yaml`); Pydantic validates structured data schemas at runtime using Python type hints backed by a Rust validator core (`pydantic-core`).
- **Architecture Decision Record (ADR):** A short durable log capturing *what* was decided, *why*, and *trade-offs* (`docs/decisions.md`).

## 4. Technology & Library Selection
| Tool | Version (Phase 1) | Role | License | Why Selected / Alternatives |
|---|---|---|---|---|
| **Python** | `3.11.9` | Core runtime | PSF | Broader Windows wheel coverage than `3.12.7` for Paddle/ML packages (ADR-001) |
| **PyYAML** | `6.0.5` *(later `6.0.2` in Phase 3A)* | Config parsing | MIT | Standard, lightweight YAML loader |
| **Pydantic** | `2.14.4` | Schema validation | MIT | Rust-backed speed (`pydantic-core`), strict runtime guarantees |
| **psutil** | `7.2.2` | CPU/RAM/disk/process-tree metrics | BSD-3-Clause | Cross-platform OS resource inspection without shell parsing |
| **pytest** | `9.2.0` | Automated testing | MIT | Concise fixtures, parametrization, clear assertion diffs |
| **Git** | `2.56.0.windows.3` | Version control | GPL-2.0 | Source tracking with `.gitignore` privacy boundary |

## 5. Deep Internal Backend Working
1. **Virtual environment isolation:** `C:\Users\Legion\AppData\Local\Programs\Python\Python311\python.exe -m venv .venv-inference` writes `pyvenv.cfg` pointing `home` to Python 3.11.9, copies a lightweight launcher stub (`Scripts\python.exe`), and creates an empty `Lib\site-packages`. At runtime, `sys.prefix != sys.base_prefix` confirms isolation.
2. **Environment inspection (`scripts/check_environment.py`):**
   - `platform` queries Windows kernel version strings; `psutil.virtual_memory()` and `psutil.disk_usage()` invoke native Win32 APIs (`GlobalMemoryStatusEx`, `GetDiskFreeSpaceExW`) via C extensions.
   - `inspect_gpu()` spawns `nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv,noheader,nounits` with `timeout=5` rather than trusting `Win32_VideoController.AdapterRAM` (which caps at 4 GB uint32).
3. **Config loading:** `yaml.safe_load()` parses `configs/project.yaml` without permitting arbitrary Python object instantiation (`safe_load` vs unsafe `load`).

## 6. Architecture Diagrams
```mermaid
flowchart TD
    DEV["Dev Laptop (23.73 GB RAM, RTX 4060 8 GB VRAM)"] --> VENV[".venv-inference (Python 3.11.9)"]
    DEV -.->|Deferred Phase 7| TRAIN[".venv-train (PyTorch + HF)"]
    DEV -.->|Deferred Phase 5| ANN[".venv-annotate (Label Studio)"]
    VENV --> CFG["configs/project.yaml"]
    VENV --> CHK["scripts/check_environment.py"]
    VENV --> TST["tests/test_environment.py"]
    CHK --> OS["Windows 11 Win32 APIs / nvidia-smi"]
```
*(Solid = implemented & verified; dashed = planned/deferred.)*

## 7. Complete Execution Workflow
1. Developer activates `.venv-inference` (`Python 3.11.9`).
2. `scripts/check_environment.py` calls `collect_environment_report(PROJECT_ROOT)`.
3. Report aggregates `os`, `python`, `cpu`, `memory`, `disk`, `gpu`, `tools` (`git`, `libreoffice`, `tesseract`), and `project.missing_dirs`.
4. JSON report prints to stdout; process exits `0` iff Python is `3.11` and all 25 required directories + `configs/project.yaml` exist.
5. `pytest tests/test_environment.py -v` validates all invariants automatically.

## 8. Project Folder Structure
- `configs/` — YAML configs (`project.yaml`, later `language_mapping.yaml`, `pilot.yaml`, `extraction.yaml`).
- `data/{raw,extracted,processed,annotations,splits}/` — Git-ignored pipeline data stages.
- `src/{schemas,ingestion,extraction,preprocessing,annotation,nlp,training,evaluation,postprocessing,database,export,api}/` — modular Python packages.
- `models/{pretrained,fine_tuned,optimized}/` — Git-ignored model artifacts.
- `requirements/{dev,inference,train,annotate}.txt` — split environment specifications.
- `scripts/` — CLI entry points; `tests/` — pytest suite; `docs/` — architecture, ADRs, roadmap, environment, performance.

## 9. Source Code Explanation
- **[scripts/check_environment.py](../../../scripts/check_environment.py)**
  - `find_executable(name, fallback_paths)`: uses `shutil.which` then checks standard Windows install paths for `soffice.exe` and `tesseract.exe`.
  - `inspect_gpu()`: safely executes `nvidia-smi` CSV query with 5 s timeout; handles missing binary or subprocess errors gracefully.
  - `collect_environment_report(project_root)`: returns structured dict without printing secrets or environment variables.
  - `main()`: emits indented JSON and returns exit `0` only if `major_minor == "3.11"` and `structure_valid is True`.
- **[tests/test_environment.py](../../../tests/test_environment.py)**: 6 focused tests checking Python `3.11`, venv isolation, required directories, `configs/project.yaml` values (including 8 GB CPU target, latency/accuracy targets), report schema keys, and `.gitignore` coverage.

```python
def test_running_in_virtual_environment() -> None:
    assert sys.prefix != sys.base_prefix
```
*Snippet from `tests/test_environment.py`: confirms Python resolves packages from `.venv-inference`, not system Python.*

## 10. Algorithms & Mathematical Concepts
- **Memory unit conversion:** Bytes → GiB via `bytes / (1024 ** 3)` (binary gibibyte, consistent with Windows task memory reporting).
- **Exit-code boolean gate:** `exit_code = 0 if (py_ok and struct_ok) else 1` — deterministic CI-friendly contract.

## 11. Data Representation & Storage
- Configuration: `configs/project.yaml` (UTF-8 YAML).
- Environment output: Ephemeral JSON printed to stdout (no candidate data stored).
- Proposed downstream storage layout (future phases): `Dataset/` (organized resumes), `data/extracted/` (CommonDocument JSON), `data/processed/` (normalized JSON), `data/annotations/` (JSONL), `data/splits/` (`train.jsonl`, `validation.jsonl`, `test.jsonl`), `data/model_ready/` (tokenized datasets), `models/`, SQLite DB.

## 12. Practical End-to-End Example
Running `python scripts/check_environment.py` inside `.venv-inference` emits JSON verifying Python `3.11.9`, `is_venv: true`, `14` physical / `20` logical cores, `23.73 GB` RAM, `94.45 GB` free on `D:`, `NVIDIA GeForce RTX 4060 Laptop GPU` (`8188 MB` VRAM), `libreoffice: null`, `tesseract: null`, and `structure_valid: true`.

## 13. Computational Resources *(Actual Measured)*
- Dev hardware: Intel Core i7-13650HX (14C/20T), `23.73 GB` RAM (`9.59 GB` free), `D:` `94.45 GB` free, RTX 4060 Laptop GPU (`8188 MiB` VRAM, driver `560.94`, CUDA `12.6`).
- Phase 1 test runtime: **`0.15 s`** (`6 passed`).
- Lightweight dependency footprint: 13 packages total (minimal RAM/disk).
- **Production target note:** 8 GB RAM CPU-only constraint enforced in `configs/project.yaml` (`ram_gb: 8`, `mode: cpu`, `offline_inference_required: true`).

## 14. Optimization Techniques
- **Implemented:** Three-environment split (`ADR-002`) keeps PyTorch, PaddlePaddle, and Label Studio strictly separated, preventing OpenMP/DLL clashes and bloated production installs.
- **Planned:** ONNX Runtime INT8 quantization, lazy model loading, persistent model reuse, and controlled CPU threading in Phases 3C & 10.

## 15. Testing & Validation
- `pytest tests/test_environment.py -v` → **`6 passed in 0.15s`** (exit `0`).
- `pip check` → **`No broken requirements found.`** (exit `0`).
- **What tests prove:** Environment is Python 3.11.9 inside `.venv-inference`, structure and config match decisions, `.gitignore` rules exist.
- **What tests do NOT prove:** Extraction accuracy, OCR speed, ML training compatibility, or 8 GB end-to-end compliance.

## 16. Errors, Debugging & Solutions
- **Issue:** `Win32_VideoController.AdapterRAM` reported `4 GB` for the RTX 4060 Laptop GPU.
  - **Root cause:** 32-bit unsigned integer overflow/cap (`4,294,967,295` bytes) in Windows WMI CIM class.
  - **Solution:** Cross-checked with `nvidia-smi`, which reported exact dedicated VRAM **`8188 MiB`**. Integrated `nvidia-smi` into `scripts/check_environment.py`.

## 17. Security & Privacy
- **Implemented & verified:** `.gitignore` blocks raw resumes (`Resumes-*/`, `*.zip`), `data/*`, `models/*`, `.venv-*/`, `*.db`, `*.sqlite*`, `*.onnx`, `*.parquet`, `*.arrow`, `*.xlsx`, `.env*`, `*.pem`, `*.key`, `logs/`.
- Verified via `git ls-files` and `git log --all` — only 8 non-sensitive files ever tracked in history.
- `check_environment.py` never prints environment variables, tokens, or personal filenames.

## 18. Results & Benchmarks *(Actual Measured)*
| Check | Result |
|---|---|
| `check_environment.py` | Exit `0`, `structure_valid: true` |
| `pytest tests/test_environment.py -v` | `6 passed in 0.15s` |
| `pip check` | `No broken requirements found.` |
| Git history PII scan | 0 sensitive files across entire history |

## 19. Limitations & Future Improvements
- `LibreOffice` and `Tesseract` not installed on host (flagged `null`).
- `nvcc` CUDA Toolkit not installed system-wide (not required for PyTorch CUDA wheels, which bundle runtime libs).
- Pre-existing workspace change `D mermaid-diagram.png` left untouched.

## 20. Connection With Next Phase
Phase 1 provides `.venv-inference`, `configs/project.yaml`, hardened `.gitignore`, and `src/schemas/` consumed directly by **Phase 2A (Dataset Organization)**.

## 21. Reproduction & Execution Guide
```powershell
py -3.11 -m venv .venv-inference
.\.venv-inference\Scripts\Activate.ps1
python -m pip install -r requirements\dev.txt
python scripts\check_environment.py
pytest tests\test_environment.py -v
python -m pip check
```

## 22. Technical Glossary
- **ADR:** Architecture Decision Record — documented technical decision with rationale.
- **CUDA:** NVIDIA GPU parallel computing platform/API.
- **GIL / Runtime:** Python interpreter execution environment.
- **Pydantic:** Runtime data validation library using Python type hints.
- **Venv:** Isolated Python virtual environment.
- **VRAM:** Dedicated GPU video memory.

## 23. Technical Interview & Viva Preparation
1. **Why Python 3.11.9 instead of the default 3.12.7?** Prebuilt Windows wheel availability for ML/OCR dependencies (PaddlePaddle, Label Studio, ONNX tools) is historically more mature on 3.11.
2. **Why three separate venvs?** To prevent `libiomp5md.dll`/OpenMP clashes between PaddlePaddle and PyTorch, avoid NumPy 1.x vs 2.x conflicts, isolate Label Studio's legacy pins, and keep the inference deployment lean.
3. **Why can't we use our RTX 4060 / 24 GB laptop to certify production speed?** Production targets 8 GB RAM CPU-only offline hosts; dev hardware masks OOM and latency bottlenecks.
4. **Why verify Git history with `git log --all` instead of only `git status`?** `git status` only shows uncommitted working-tree changes; `git log` proves no sensitive resume was ever committed earlier.

## 24. References
- Python `venv` documentation: https://docs.python.org/3/library/venv.html
- Pydantic v2 documentation: https://docs.pydantic.dev/latest/
- `psutil` documentation: https://psutil.readthedocs.io/
- Project files: `configs/project.yaml`, `docs/decisions.md`, `scripts/check_environment.py`, `tests/test_environment.py`
