"""Synthetic OCR regression cases. Real inference runs in a network-guarded subprocess."""
from pathlib import Path
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import pypdfium2 as pdf
import pytest
from PIL import Image, ImageDraw

from src.extraction.file_router import FileRouter
from src.extraction.ocr import OCRService, OCRSettings, inverse_orientation
from test_extractors import _build_minimal_text_pdf


def sample(path, orientation=1):
    image = Image.new("L", (200, 100), 255)
    ImageDraw.Draw(image).rectangle((10, 20, 90, 40), fill=0)
    image.getexif()[274] = orientation
    image.save(path, exif=image.getexif())
    return path


class Fake:
    def predict(self, array):
        return [dict(rec_texts=["Test"], rec_scores=[.5],
                     rec_polys=[[(10, 20), (80, 20), (80, 40), (10, 40)]])]


@pytest.mark.parametrize("suffix", ["png", "jpg", "jpeg"])
def test_orientation_offsets_and_confidence(tmp_path, suffix):
    router = FileRouter()
    router.ocr._engine = Fake()
    path = sample(tmp_path / f"image.{suffix}", 6)
    before = path.read_bytes()
    doc = router.extract(path)
    assert doc.blocks[0].polygon[0] == (20, 90)
    assert doc.blocks[0].confidence == .5
    assert "low confidence" in doc.warnings[0]
    assert doc.original_extracted_text == "Test"
    assert before == path.read_bytes()


def test_inverse_corners():
    for n in range(1, 9):
        w, h = (200, 100) if n < 5 else (100, 200)
        assert {inverse_orientation(x, y, 200, 100, n) for x in (0, w) for y in (0, h)} == {
            (0, 0), (200, 0), (200, 100), (0, 100)}


def test_invalid_input(tmp_path):
    with pytest.raises(ValueError):
        OCRSettings(language="fr")
    path = sample(tmp_path / "large.png")
    assert FileRouter(OCRService(OCRSettings(max_pixels=100))).extract(path).extraction_status == "failed"
    path.write_bytes(path.read_bytes()[:20])
    assert FileRouter().extract(path).extraction_status == "failed"


def test_missing_and_corrupt_models(tmp_path):
    router = FileRouter(OCRService(root=tmp_path))
    path = sample(tmp_path / "image.png")
    assert "Missing local" in router.extract(path).errors[0]
    directory = tmp_path / "models/pretrained/paddleocr/detection/PP-OCRv5_mobile_det"
    directory.mkdir(parents=True)
    (directory / "inference.json").write_bytes(b"broken")
    assert "checksum" in router.extract(path).errors[0]
    assert not router.ocr.loaded


def test_concurrent_reuse(tmp_path, monkeypatch):
    router = FileRouter()
    loads = []
    monkeypatch.setattr(router.ocr, "_load", lambda: loads.append(1) or Fake())
    path = sample(tmp_path / "scan.jpg")
    with ThreadPoolExecutor(2) as pool:
        docs = list(pool.map(router.extract, [path]*4))
    assert loads == [1] and all(d.original_extracted_text == "Test" for d in docs)


def test_mixed_and_partial(tmp_path, monkeypatch):
    path = tmp_path / "mixed.pdf"
    with pdf.PdfDocument(_build_minimal_text_pdf([[(50, 740, "Digital")], [(50, 740, "Last")]])) as doc:
        Image.open(sample(tmp_path / "test.jpg")).save(tmp_path / "scan.pdf")
        with pdf.PdfDocument(tmp_path / "scan.pdf") as scan:
            doc.import_pages(scan, index=1)
        doc.save(path)
    router = FileRouter(OCRService(root=tmp_path))
    result = router.extract(path)
    assert result.ocr_required_pages == [2] and result.errors
    assert result.extraction_status == "partial_ocr_required"
    router.ocr._engine = Fake()
    result = router.extract(path)
    assert [b.page_number for b in result.blocks] == [1, 2, 3]
    assert result.blocks[1].bbox.x0 == pytest.approx(5)
    assert not result.errors
    monkeypatch.setattr(router.ocr, "predict", lambda image: [])
    assert router.extract(path).pages[1].ocr_status == "empty"


def test_same_page_image_region(tmp_path):
    path = tmp_path / "hybrid.pdf"
    with pdf.PdfDocument(_build_minimal_text_pdf([[(50, 740, "Digital heading on a page with a raster section")]])) as doc:
        page = doc[0]
        obj = pdf.PdfImage.new(doc)
        obj.load_jpeg(sample(tmp_path / "test.jpg"), inline=True)
        obj.set_matrix(pdf.PdfMatrix(200, 0, 0, 100, 50, 300))
        page.insert_obj(obj)
        page.gen_content()
        doc.save(path)
    router = FileRouter()
    router.ocr._engine = Fake()
    doc = router.extract(path)
    assert not doc.errors
    assert doc.blocks[-1].text == "Test"
    assert doc.blocks[-1].bbox.x0 == pytest.approx(55)


def test_local_inference():
    if not Path("models/pretrained/paddleocr").exists():
        pytest.skip("Requires authorized local weights")
    subprocess.run([sys.executable, "-m", "scripts.benchmark_ocr", "--smoke"], check=True, timeout=120)


def test_spatial_duplicate_and_repeated_lines(tmp_path, monkeypatch):
    router = FileRouter()
    first = [(10, 20), (80, 20), (80, 40), (10, 40)]
    second = [(x, y+45) for x, y in first]
    monkeypatch.setattr(router.ocr, "predict", lambda im: [
        ("Test", .9, first), ("Test", .9, first), ("Test", .9, second)])
    doc = router.extract(sample(tmp_path / "repeat.jpg"))
    assert doc.original_extracted_text == "Test\nTest"
    assert "suppressed" in doc.warnings[0]


def test_pdf_rotation(tmp_path):
    path = tmp_path / "rotated.pdf"
    with pdf.PdfDocument(_build_minimal_text_pdf([[(50, 700, "Title")]])) as doc:
        page = doc[0]
        page.set_rotation(90)
        doc.save(path)
    result = FileRouter().extract(path)
    assert result.pages[0].rotation == 90
    assert 680 < result.blocks[0].bbox.x0 < 710
    assert 45 < result.blocks[0].bbox.y0 < 55
