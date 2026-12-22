"""Phase 3B synthetic benchmark: cold/warm extraction latency, peak process-tree RAM, and sample CDR JSON."""

from __future__ import annotations

import json
import sys
import tempfile
import zipfile
from pathlib import Path

from docx import Document
from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.extraction.file_router import FileRouter  # noqa: E402
from src.ingestion.dataset_validator import ProcessTreeMemoryMonitor  # noqa: E402
from tests.test_extractors import _add_hyperlink, _build_minimal_text_pdf  # noqa: E402


def main() -> int:
    results = {}
    sample_cdr = None

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)

        # Synthetic fixtures (100% fictional)
        f_txt = tmp / "fictional.txt"
        f_txt.write_text("Alex Fictional\nSoftware Engineer\nSkills: Python, SQL\n日本語\n", encoding="utf-8")

        f_docx = tmp / "fictional.docx"
        d = Document()
        d.sections[0].header.paragraphs[0].text = "Alex Fictional — Resume"
        d.sections[0].footer.paragraphs[0].text = "Fictional Portfolio"
        d.add_heading("Alex Fictional", level=1)
        p = d.add_paragraph("Senior Engineer | ")
        _add_hyperlink(p, "GitHub", "https://example.invalid/alex")
        t = d.add_table(rows=2, cols=2)
        t.cell(0, 0).text = "Company"
        t.cell(0, 1).text = "Role"
        t.cell(1, 0).text = "Example Corp"
        t.cell(1, 1).text = "Backend Engineer"
        d.save(f_docx)

        f_pdf = tmp / "fictional_digital.pdf"
        f_pdf.write_bytes(
            _build_minimal_text_pdf(
                [
                    [
                        (50, 740, "Alex Fictional"),
                        (50, 720, "Senior Software Engineer at Example Corp"),
                        (50, 700, "Experience: 2021 - Present | Python, SQL, FastAPI"),
                    ]
                ]
            )
        )

        f_scan = tmp / "fictional_scanned.pdf"
        Image.new("RGB", (500, 150), "white").save(f_scan, "PDF")

        router = FileRouter()
        with ProcessTreeMemoryMonitor(interval_sec=0.02) as mem:
            for label, path in [
                ("txt", f_txt),
                ("docx", f_docx),
                ("pdf_digital", f_pdf),
                ("pdf_scanned", f_scan),
            ]:
                cold = router.extract(path, document_id=f"bench_{label}")
                warm = router.extract(path, document_id=f"bench_{label}")
                results[label] = {
                    "status": warm.extraction_status,
                    "ocr_required": warm.ocr_required,
                    "ocr_loaded": warm.performance.ocr_loaded,
                    "cold_ms": cold.performance.elapsed_ms,
                    "warm_ms": warm.performance.elapsed_ms,
                    "blocks": len(warm.blocks),
                    "chars": len(warm.original_extracted_text),
                }
                if label == "pdf_digital":
                    sample_cdr = warm.model_dump()

        memory = {
            "peak_python_rss_mb": round(mem.peak_self_rss_bytes / (1024**2), 2),
            "peak_children_rss_mb": round(mem.peak_children_rss_bytes / (1024**2), 2),
            "peak_process_tree_rss_mb": round(mem.peak_tree_rss_bytes / (1024**2), 2),
        }

    print(
        json.dumps(
            {
                "benchmark": results,
                "memory": memory,
                "paddle_loaded": "paddle" in sys.modules,
                "paddleocr_loaded": "paddleocr" in sys.modules,
                "sample_cdr_pdf_digital": sample_cdr,
            },
            indent=2,
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
