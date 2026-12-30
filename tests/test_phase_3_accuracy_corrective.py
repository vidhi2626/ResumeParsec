from copy import deepcopy
from dataclasses import dataclass

from docx import Document
from PIL import Image, ImageDraw

from scripts.evaluate_extraction import main
from src.evaluation.accuracy_gates import AccuracyPolicy, compare_gates
from src.evaluation.accuracy_report import digest_json
from src.evaluation.text_accuracy import TextPolicy, critical_token_counts
from src.extraction.file_router import FileRouter
from src.extraction.ocr import isolated_graphic
from src.extraction.reading_order import reading_order, ruled_grid
from src.schemas.document import BoundingBox
from test_evaluation_accuracy_gates import _configuration, _report
from test_extractors import _build_minimal_text_pdf
from test_ground_truth_review import EDITOR, VERIFIER, act, store


@dataclass(frozen=True)
class Item:
    text: str
    bbox: BoundingBox


def _item(text, x, y, width=55, height=18):
    return Item(text, BoundingBox(x0=x, y0=y, x1=x+width, y1=y+height))


def test_ordering_keeps_isolated_heading_footer_and_columns():
    title = _item("Centered title", 95, 12, 145)
    footer = _item("Footer", 210, 265, 100)
    left = [_item(text, 15, y) for text, y in (("Studies", 75), ("Systems", 107))]
    right = [_item(text, 176, y) for text, y in (("Work", 76), ("Systems", 108))]
    scrambled = [footer, right[1], left[0], title, right[0], left[1]]
    assert reading_order(scrambled) == [title, *left, *right, footer]


def test_ordering_distinguishes_aligned_tables_and_three_columns():
    rows = [[_item(f"field {r}:{c}", 17+122*c, 85+33*r, 82) for c in range(3)] for r in range(3)]
    shuffled = list(reversed([item for row in rows for item in row]))
    assert reading_order(shuffled) == [item for row in rows for item in row]
    three_columns = [item for row in rows[:2] for item in row]
    assert reading_order(three_columns) == [rows[r][c] for c in range(3) for r in range(2)]


def test_local_ruled_grid_and_standalone_shape_checks_preserve_real_small_symbols():
    grid = Image.new("RGB", (400, 500), "white")
    draw = ImageDraw.Draw(grid)
    for x in (70, 150, 230):
        draw.line((x, 170, x, 250), fill="black", width=2)
    for y in (170, 210, 250):
        draw.line((70, y, 230, y), fill="black", width=2)
    assert ruled_grid(grid)
    image = Image.new("RGB", (400, 500), "white")
    ImageDraw.Draw(image).ellipse((230, 230, 295, 295), fill="black")
    prediction = ("•", .95, [(223, 223), (302, 223), (302, 302), (223, 302)])
    assert isolated_graphic(image, prediction)
    assert not isolated_graphic(image, ("0", *prediction[1:]))
    ImageDraw.Draw(image).point((10, 10), fill="black")
    assert not isolated_graphic(image, prediction)
    small = Image.new("RGB", (400, 500), "white")
    ImageDraw.Draw(small).ellipse((25, 25, 40, 40), fill="black")
    assert not isolated_graphic(small, ("•", .99, [(22, 22), (43, 22), (43, 43), (22, 43)]))


def test_uniform_blank_raster_and_pdf_use_consistent_outcomes(tmp_path):
    raster = tmp_path / "blank.png"
    Image.new("RGB", (80, 120), "white").save(raster)
    pdf = tmp_path / "blank-between.pdf"
    pdf.write_bytes(_build_minimal_text_pdf([[(50, 730, "First")], [], [(50, 730, "Third")]]))
    router = FileRouter()
    try:
        blank = router.extract(raster, document_id="blank")
        multi = router.extract(pdf, document_id="blank-between")
    finally:
        router.ocr.close()
    assert blank.extraction_status == "empty" and not blank.ocr_required
    assert multi.extraction_status == "success" and not multi.ocr_required
    assert multi.pages[1].extraction_status == "empty" and not multi.pages[1].ocr_required
    assert multi.original_extracted_text == "First\n\nThird"
    assert multi.blocks[-1].char_start == 7
    assert not blank.performance.ocr_loaded and not multi.performance.ocr_loaded


def test_docx_significant_xml_whitespace_and_spans(tmp_path):
    path = tmp_path / "whitespace.docx"
    doc = Document()
    doc.add_paragraph("  Written\ttext ")
    doc.add_paragraph("    ")
    doc.add_paragraph("Next")
    doc.save(path)
    router = FileRouter()
    try:
        out = router.extract(path, document_id="whitespace")
    finally:
        router.ocr.close()
    assert out.original_extracted_text == "  Written\ttext \nNext"
    assert all(out.original_extracted_text[b.char_start:b.char_end] == b.text for b in out.blocks)


def test_critical_boundaries_nfc_and_unexpected_values(store):
    draft = store.intake("spaces-lf")
    proposal = draft.reference.model_dump()
    tags = [("skill", "C++"), ("date", "2021"), ("skill", "Café"), ("skill", "Café")]
    proposal["pages"][0]["reference_text"] = "\n".join(value for _, value in tags)
    proposal["blocks"] = [
        {"page_number": 1, "reading_order": index, "block_id": f"tag-{index}",
         "reference_text": value, "block_type": f"critical-{category}"}
        for index, (category, value) in enumerate(tags)
    ]
    reference = act(store, "verify", act(store, "annotate", draft, EDITOR, proposal=proposal), VERIFIER).reference
    text = "C+++ 2021-2024 Cafe\u0301 and Café Café 2025."
    modern = critical_token_counts(reference, text, TextPolicy(version="2"))
    assert modern["date"] == {"expected": 1, "matched": 0, "missing": 1, "extra": 2}
    assert modern["skill"] == {"expected": 3, "matched": 2, "missing": 1, "extra": 1}
    exact = critical_token_counts(reference, text, TextPolicy(version="2", unicode_form="none"))
    assert exact["skill"]["extra"] == 0
    legacy = critical_token_counts(reference, text, TextPolicy(version="1"))
    assert legacy["date"]["matched"] == 1 and legacy["skill"]["matched"] == 3


def test_null_report_path_returns_category_without_traceback(capsys):
    assert main(["--fixtures", "unused", "--extraction", "unused", "--run-id", "unused",
                 "--output", "private\x00input"]) == 2
    assert capsys.readouterr().err == '{"error":"evaluation_input_or_output_rejected"}\n'


def test_acceptance_requires_micro_rules_even_with_macro_rules_present():
    report = _report()
    raw, policy, _, attestation = _configuration(report)
    data = policy.model_dump()
    data["rules"] = tuple(rule | {"aggregation": "macro"} if rule["metric"] == "raw_cer" else rule
                          for rule in data["rules"])
    macro = AccuracyPolicy.model_validate(data)
    result = compare_gates(report, raw, macro, approved_policy_sha256=digest_json(macro.model_dump(mode="json")),
                           attestation_bytes=attestation)
    assert result["engineering_evidence_issues"] == ["missing_segment_thresholds"]


def test_decimal_regression_boundary_accepts_exact_delta_and_rejects_above():
    baseline = _report()
    baseline["totals"]["text"]["raw_cer"]["micro"] = .05
    current = deepcopy(baseline)
    raw, policy, _, attestation = _configuration(baseline)
    data = policy.model_dump()
    data["rules"] = tuple(rule | {"maximum_regression": .01} for rule in data["rules"])
    policy = AccuracyPolicy.model_validate(data)
    options = {"approved_policy_sha256": digest_json(policy.model_dump(mode="json")), "attestation_bytes": attestation}
    current["totals"]["text"]["raw_cer"]["micro"] = .06
    assert compare_gates(current, raw, policy, **options)["status"] == "passed"
    current["totals"]["text"]["raw_cer"]["micro"] = .06000000000000001
    assert compare_gates(current, raw, policy, **options)["status"] == "failed"
