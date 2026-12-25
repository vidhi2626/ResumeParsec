"""Synthetic Phase 3C closeout. Characterize known ordering and overlap failures."""

import pypdfium2 as pdf
import pytest
from PIL import Image, ImageDraw, ImageFont

from src.extraction.file_router import FileRouter
from src.extraction.ocr import OCRService, ROOT
from test_extractors import _build_minimal_text_pdf


def hybrid(tmp_path, pages):
    """Each image occupies 200 by 60 points, with a known top-left origin."""
    dest = tmp_path / "hybrid.pdf"
    with pdf.PdfDocument(_build_minimal_text_pdf([text for text, _ in pages])) as doc:
        for index, (_, regions) in enumerate(pages):
            page = doc[index]
            for x, y, label in regions:
                im = Image.new("RGB", (400, 120), "white")
                pen = ImageDraw.Draw(im)
                if label:
                    pen.text((20, 30), label, font=ImageFont.truetype("arial.ttf", 34), fill="black")
                else:
                    pen.ellipse((150, 20, 240, 100), fill="navy")
                path = tmp_path / f"region-{index}-{x}-{y}.jpg"
                im.save(path, quality=98)
                obj = pdf.PdfImage.new(doc)
                obj.load_jpeg(path, inline=True)
                obj.set_matrix(pdf.PdfMatrix(200, 0, 0, 60, x, 792-y-60))
                page.insert_obj(obj)
            page.gen_content()
            page.close()
        doc.save(dest)
    return dest


def line(text, x=20, y=20, w=100, h=20):
    return text, .99, [(x, y), (x+w, y), (x+w, y+h), (x, y+h)]


def validate(doc):
    assert not doc.errors
    for i, b in enumerate(doc.blocks):
        assert b.reading_order == i
        assert doc.original_extracted_text[b.char_start:b.char_end] == b.text
        assert b.bbox.coordinate_system == "pdf_points_top_left"
        assert 0 <= b.bbox.x0 < b.bbox.x1 <= 612
        assert 0 <= b.bbox.y0 < b.bbox.y1 <= 792
        if b.polygon:
            assert all(b.bbox.x0 <= x <= b.bbox.x1 and b.bbox.y0 <= y <= b.bbox.y1
                       for x, y in b.polygon)


@pytest.fixture(scope="module")
def hybrid_groups(tmp_path_factory):
    tmp_path = tmp_path_factory.mktemp("hybrid")
    if not (ROOT / "models/pretrained/paddleocr").exists():
        pytest.skip("Requires authorized weights")
    path = hybrid(tmp_path, [
        ([(40, 740, "Overview")], [(320, 30, "")]),
        ([(40, 740, "Contact")], [(320, 30, "Software")]),
        ([(40, 740, "Start"), (40, 500, "End")], [(40, 120, "Training")]),
        ([(40, 740, "Left"), (320, 740, "Right")],
         [(40, 120, "Python"), (320, 120, "Python SQL")]),
    ])
    with OCRService() as service:
        doc = FileRouter(service).extract(path)
    validate(doc)
    assert len(doc.pages) == 4 and all(p.is_mixed_content for p in doc.pages)
    assert [b.page_number for b in doc.blocks] == sorted(b.page_number for b in doc.blocks)
    groups = [[b for b in doc.blocks if b.page_number == n] for n in range(1, 5)]
    print("Groups", [[b.text for b in group] for group in groups], doc.warnings)
    return groups


def test_real_hybrid_pages(hybrid_groups):
    groups = hybrid_groups
    assert [b.text for b in groups[1]] == ["Contact", "Software"]
    for group, labels, origins in [
        (groups[2], ["Start", "Training", "End"], [(40, 120)]),
        (groups[3], ["Left", "Python", "Right", "Python SQL"], [(40, 120), (320, 120)]),
    ]:
        assert sorted(b.text for b in group) == sorted(labels)
        raster = [b for b in group if b.polygon]
        for b, (x, y) in zip(raster, origins, strict=True):
            assert x <= b.bbox.x0 < b.bbox.x1 <= x+200
            assert y <= b.bbox.y0 < b.bbox.y1 <= y+60


@pytest.mark.parametrize("page,expected", [
    (1, ["Overview"]),
    (3, ["Start", "Training", "End"]),
    (4, ["Left", "Python", "Right", "Python SQL"]),
])
def test_visual_transcript(hybrid_groups, page, expected):
    assert [b.text for b in hybrid_groups[page-1]] == expected


def test_repeated_margins_and_skills(tmp_path, monkeypatch):
    path = hybrid(tmp_path, [([(40, 740, "Header"), (40, 30, "Footer")],
                              [(40, 150, "Python"), (320, 150, "Python")])]*2)
    with OCRService() as service:
        monkeypatch.setattr(service, "predict", lambda image: [line("Python")])
        doc = FileRouter(service).extract(path)
    validate(doc)
    for page in (1, 2):
        blocks = [b for b in doc.blocks if b.page_number == page]
        assert [b.text for b in blocks].count("Header") == 1
        assert [b.text for b in blocks].count("Footer") == 1
        assert [(b.bbox.x0, b.bbox.y0) for b in blocks if b.text == "Python"] == [(50, 160), (330, 160)]


@pytest.mark.parametrize("shift,label,kept", [
    (0, "Python", 1), (20, "Python", 1), (44, "Python", 1),
    (45, "Python", 1), (50, "Python", 1), (20, "Rust", 2),
    (80, "Rust", 2), (200, "Python SQL", 2),
])
def test_overlap_preserves_information(tmp_path, monkeypatch, shift, label, kept):
    # Two detections of one line should collapse. Distinct lines should survive.
    path = hybrid(tmp_path, [([(40, 740, "Title")], [(40, 120, "Python")])])
    with OCRService() as service:
        monkeypatch.setattr(service, "predict", lambda image: [line("Python"), line(label, 20+shift)])
        doc = FileRouter(service).extract(path)
    validate(doc)
    assert [b.text for b in doc.blocks if b.polygon] == ["Python", label][:kept]
    assert any("suppressed" in w for w in doc.warnings) == (kept == 1)


@pytest.mark.parametrize("label", ["Software", "Database"])
def test_overlapping_digital_layer(tmp_path, monkeypatch, label):
    # Text baseline is at top-origin y=142. Place a smaller OCR box within it.
    path = hybrid(tmp_path, [([(50, 650, "Software")], [(40, 120, label)])])
    with OCRService() as service:
        monkeypatch.setattr(service, "predict", lambda image: [line(label, 22, 28, 78, 16)])
        doc = FileRouter(service).extract(path)
    validate(doc)
    expected = ["Software"] if label == "Software" else ["Software", label]
    assert [b.text for b in doc.blocks] == expected
    assert any("suppressed" in w for w in doc.warnings) == (label == "Software")


def test_ocr_margins_across_pages(tmp_path, monkeypatch):
    page = ([(50, 450, "Body")], [(40, 15, "Header"), (40, 715, "Footer")])
    path = hybrid(tmp_path, [page, page])
    labels = iter(["Header", "Footer"] * 2)
    with OCRService() as service:
        monkeypatch.setattr(service, "predict", lambda im: [line(next(labels))])
        doc = FileRouter(service).extract(path)
    validate(doc)
    assert [(b.page_number, b.text) for b in doc.blocks if b.polygon] == [
        (1, "Header"), (1, "Footer"), (2, "Header"), (2, "Footer")]
