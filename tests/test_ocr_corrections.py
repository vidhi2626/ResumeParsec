"""Phase 3C corrective cases with explicit positional ground truth."""
import json
from types import SimpleNamespace

import pytest
from PIL import Image

from src.extraction.file_router import FileRouter
from src.extraction.ocr import OCRService
from src.extraction.ocr_geometry import SUSPECT, checked_quad
from src.extraction.reading_order import reading_order
from test_extractors import _build_minimal_text_pdf
from test_ocr import Fake, sample


def test_digital_worker_lifetime(tmp_path, monkeypatch):
    path = tmp_path / "digital.pdf"
    path.write_bytes(_build_minimal_text_pdf([[(50, 740, "Title")]]))
    with OCRService() as service:
        router = FileRouter(service)
        assert router.extract(path).original_extracted_text == "Title"
        assert service._worker is None
        monkeypatch.setattr(service, "_load", Fake)
        service.predict(Image.new("RGB", (100, 100)))
        worker = service._worker
        assert worker is not None
    service.close()
    assert service._worker is None and not service.loaded
    with pytest.raises(RuntimeError, match="closed"):
        service.predict(None)


def test_root_precedence_and_cwd(tmp_path, monkeypatch):
    config = tmp_path / "configs"
    config.mkdir()
    (config / "extraction.yaml").write_text("limits: {max_pages: 3}\nocr: {cpu_threads: 2}")
    manifest = {"PP-OCRv5_mobile_det": {"directory": "absent", "sha256": {"local.yml": "abc"}}}
    (config / "ocr_models.json").write_text(json.dumps(manifest))
    monkeypatch.chdir(config)
    with OCRService(root=tmp_path) as service:
        assert service.settings.cpu_threads == 2
        assert service.limits["max_pages"] == 3
        with pytest.raises(FileNotFoundError, match="local.yml"):
            service._load()
    with OCRService(root=tmp_path / "absent") as fallback:
        assert fallback.settings.language == "en"


@pytest.mark.parametrize("left,right", [(-.001, 100), (0, 100.009)])
def test_clamp(left, right):
    warnings = []
    q = checked_quad([(left, 0), (right, 0), (right, 10), (left, 10)], 100, 10, warnings, 1)
    assert q == [(0, 0), (100, 0), (100, 10), (0, 10)]
    assert "clamped" in warnings[0]


@pytest.mark.parametrize("points", [
    [(0, 0), (0, 0), (0, 10), (0, 10)],
    [(0, 0), (20, 10), (0, 10), (20, 0)],
    [(0, 0), (10, 0), (10, 10)],
    [(0, 0), (float("nan"), 0), (10, 10), (0, 10)],
    [(-3, 0), (10, 0), (10, 10), (0, 10)],
])
def test_invalid_polygon(points):
    with pytest.raises(ValueError):
        checked_quad(points, 100, 100, [], 1)


@pytest.mark.parametrize("columns,heading,ruled,expected", [
    ([(0, 90)], False, False, "AB"),
    ([(0, 90), (150, 240)], False, False, "ABCD"),
    ([(0, 50), (90, 180), (220, 300)], False, False, "ABCDEF"),
    ([(0, 35), (70, 350)], False, False, "ABCD"),
    ([(0, 135), (160, 215), (240, 500)], False, False, "ABCDEF"),
    ([(0, 90), (150, 240)], False, True, "ACBD"),
    ([(0, 90), (150, 240)], True, False, "HABCD"),
])
def test_layout(columns, heading, ruled, expected):
    blocks = {}
    for col, (left, right) in enumerate(columns):
        for row in range(2):
            top = 40 + row*25 + col
            blocks[chr(65 + col*2 + row)] = SimpleNamespace(x0=left, x1=right, y0=top, y1=top+14)
    if heading:
        blocks["H"] = SimpleNamespace(x0=0, x1=240, y0=0, y1=20)
    original = {key: vars(value).copy() for key, value in blocks.items()}
    assert "".join(reading_order(list(reversed(blocks)), box=blocks.get, ruled=ruled)) == expected
    assert original == {key: vars(value) for key, value in blocks.items()}


@pytest.mark.parametrize("turn,corner", [(0, (10, 20)), (90, (180, 10)),
                                         (180, (190, 80)), (270, (20, 90))])
def test_orientation_inverse(tmp_path, monkeypatch, turn, corner):
    calls = []
    def predict(image):
        calls.append(image.size)
        initial = len(calls) == 1
        tall = initial and turn in (90, 270)
        score = .3 if initial and turn in (180, 270) else .98
        w, h = (10, 55) if tall else (55, 10)
        return [("Example", score, [(10, 20), (10+w, 20), (10+w, 20+h), (10, 20+h)])]

    with OCRService() as service:
        monkeypatch.setattr(service, "predict", predict)
        doc = FileRouter(service).extract(sample(tmp_path / "scan.png"))
        assert doc.extraction_status == "success"
        assert doc.blocks[0].polygon[0] == corner
        assert len(calls) == (2 if turn else 1)


def test_unresolved_orientation(tmp_path):
    with OCRService() as service:
        service._engine = Fake()
        doc = FileRouter(service).extract(sample(tmp_path / "sample.png"))
        assert doc.pages[0].ocr_status == SUSPECT
        assert doc.extraction_status != "success" and doc.ocr_required
        assert service.calls == 2

def test_second_template_real_inference(tmp_path):
    """Exercise another font, vocabulary, line count and page size."""
    from PIL import ImageDraw, ImageFont
    from scripts.benchmark_ocr import distance
    from src.extraction.ocr import ROOT

    if not (ROOT / "models/pretrained/paddleocr").is_dir():
        pytest.skip("Requires local OCR weights")
    image = Image.new("RGB", (840, 620), "white")
    pen = ImageDraw.Draw(image)
    lines = ["Project manager", "Research operations", "Quality assurance",
             "Budget planning", "Team leadership", "Monthly reporting"]
    font = ImageFont.truetype("times.ttf", 34)
    for index, text in enumerate(lines):
        pen.text((65, 40 + index*80), text, font=font, fill="black")
    ref = "\n".join(lines)
    with OCRService() as service:
        router = FileRouter(service)
        for degrees in (0, 90, 180, 270):
            path = tmp_path / f"synthetic-{degrees}.png"
            image.rotate(degrees, expand=True).save(path)
            doc = router.extract(path)
            assert doc.extraction_status == "success", doc.errors or doc.warnings
            assert distance(ref, doc.original_extracted_text)/len(ref) < .08
            if degrees == 0:
                assert service.calls == 1
