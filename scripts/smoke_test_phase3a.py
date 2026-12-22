"""Phase 3A synthetic smoke test (NO actual candidate resumes, NO OCR weight downloads)."""

from __future__ import annotations

import importlib.metadata
import json
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.ingestion.dataset_validator import ProcessTreeMemoryMonitor  # noqa: E402


def _timed_import(module_name: str) -> tuple[Any, float]:
    t0 = time.perf_counter()
    mod = __import__(module_name)
    return mod, round((time.perf_counter() - t0) * 1000, 2)


def main() -> int:
    report: dict[str, Any] = {"imports_ms": {}, "versions": {}, "checks": {}}
    with ProcessTreeMemoryMonitor(interval_sec=0.05) as mem:
        np, report["imports_ms"]["numpy"] = _timed_import("numpy")
        pil, report["imports_ms"]["PIL"] = _timed_import("PIL")
        cv2, report["imports_ms"]["cv2"] = _timed_import("cv2")
        pdfium, report["imports_ms"]["pypdfium2"] = _timed_import("pypdfium2")
        docx, report["imports_ms"]["docx"] = _timed_import("docx")
        paddle, report["imports_ms"]["paddle"] = _timed_import("paddle")
        paddleocr, report["imports_ms"]["paddleocr"] = _timed_import("paddleocr")

        for pkg in ["numpy", "pillow", "opencv-python-headless", "pypdfium2", "python-docx", "paddlepaddle", "paddleocr"]:
            try:
                report["versions"][pkg] = importlib.metadata.version(pkg)
            except importlib.metadata.PackageNotFoundError:
                report["versions"][pkg] = "NOT_INSTALLED"

        # 1. PaddlePaddle CPU tensor check
        t0 = time.perf_counter()
        dev = paddle.device.get_device()
        a = paddle.to_tensor([[1.0, 2.0], [3.0, 4.0]])
        b = paddle.matmul(a, a)
        report["checks"]["paddle_cpu"] = {
            "device": dev,
            "cuda_compiled": bool(paddle.is_compiled_with_cuda()),
            "matmul_ok": b.numpy().tolist() == [[7.0, 10.0], [15.0, 22.0]],
            "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
        }

        # 2. pypdfium2 synthetic PDF create + render (zero candidate data)
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            from PIL import Image, ImageDraw

            img = Image.new("RGB", (600, 120), color="white")
            draw = ImageDraw.Draw(img)
            draw.text((20, 40), "Fictional Candidate - Software Engineer", fill="black")
            png_path = tmp / "synthetic_resume.png"
            img.save(png_path)

            # OpenCV grayscale + numpy round-trip
            cv_img = cv2.imread(str(png_path), cv2.IMREAD_GRAYSCALE)
            report["checks"]["opencv_pillow"] = {
                "shape": list(cv_img.shape) if cv_img is not None else None,
                "ok": cv_img is not None and cv_img.shape == (120, 600),
            }

            # Synthetic PDF saved via Pillow -> read & render via pypdfium2
            pdf_path = tmp / "synthetic_resume.pdf"
            img.save(pdf_path, "PDF", resolution=100.0)
            doc = pdfium.PdfDocument(str(pdf_path))
            page = doc[0]
            bitmap = page.render(scale=1.0)
            pil_rendered = bitmap.to_pil()
            report["checks"]["pypdfium2"] = {
                "page_count": len(doc),
                "rendered_size": list(pil_rendered.size),
                "ok": len(doc) == 1 and pil_rendered.size[0] > 0,
            }
            doc.close()

            # Synthetic DOCX create & read via python-docx
            docx_path = tmp / "synthetic_resume.docx"
            d = docx.Document()
            d.add_heading("Alex Fictional", level=1)
            d.add_paragraph("Senior Software Engineer | Python | SQL")
            d.save(docx_path)
            d2 = docx.Document(docx_path)
            texts = [p.text for p in d2.paragraphs if p.text.strip()]
            report["checks"]["python_docx"] = {
                "paragraphs": len(texts),
                "ok": len(texts) == 2 and "Alex Fictional" in texts[0],
            }

        # 3. PaddleOCR class/API availability check (NO model download!)
        report["checks"]["paddleocr_api"] = {
            "has_PaddleOCR": hasattr(paddleocr, "PaddleOCR"),
            "version_attr": getattr(paddleocr, "__version__", "unknown"),
        }

        # 4. pypdfium2 licensing metadata check
        meta = importlib.metadata.metadata("pypdfium2")
        report["checks"]["pypdfium2_license"] = {
            "license": meta.get("License") or meta.get("License-Expression") or "see bundled notices",
        }

    report["memory"] = {
        "peak_python_rss_mb": round(mem.peak_self_rss_bytes / (1024**2), 2),
        "peak_children_rss_mb": round(mem.peak_children_rss_bytes / (1024**2), 2),
        "peak_process_tree_rss_mb": round(mem.peak_tree_rss_bytes / (1024**2), 2),
    }

    print(json.dumps(report, indent=2))
    all_ok = (
        report["checks"]["paddle_cpu"]["matmul_ok"]
        and report["checks"]["opencv_pillow"]["ok"]
        and report["checks"]["pypdfium2"]["ok"]
        and report["checks"]["python_docx"]["ok"]
        and report["checks"]["paddleocr_api"]["has_PaddleOCR"]
    )
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
