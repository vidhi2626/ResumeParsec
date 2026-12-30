from src.evaluation.ground_truth.schemas import GroundTruthDocument
from src.evaluation.structure_accuracy import compare_structure
from src.schemas.document import CommonDocument


def reference(text, *, empty_page=False):
    pages = [{"page_number": 1, "reference_text": "\n".join(text), "intentionally_empty": not text}]
    if empty_page:
        pages.append({"page_number": 2, "reference_text": "", "intentionally_empty": True})
    return GroundTruthDocument.model_validate({
        "evaluation_document_id": "ref-synthetic", "source_id": "synthetic", "source_sha256": "a"*64,
        "source_format": "pdf", "language": {"primary_tag": "en"}, "created_at": "2026-01-01T00:00:00Z",
        "schema_version": "1", "annotation": {
            "status": "draft", "annotator_id": "synthetic",
            "provenance": {"method": "synthetic_fixture"},
        }, "pages": pages, "blocks": [
            {"page_number": 1, "block_id": f"b{i}", "reading_order": i, "reference_text": value}
            for i, value in enumerate(text)
        ],
    })


def extraction(lines, pages=(), *, status="success", extra=""):
    text, blocks = "", []
    for index, (page, line) in enumerate(lines):
        blocks.append({"block_id": f"out{index}", "text": line, "page_number": page,
                       "reading_order": index, "char_start": len(text), "char_end": len(text)+len(line),
                       "extraction_method": "pypdfium2"})
        text += line + "\n"
    return CommonDocument(document_id="ref-synthetic", source_filename="synthetic.pdf", source_format="pdf",
                          original_extracted_text=text + extra, extraction_status=status,
                          extraction_method="pypdfium2", pages=list(pages), blocks=blocks)


def test_structural_order_keeps_missing_extra_and_duplicate_denominators():
    ref = reference(["alpha", "beta", "gamma", "delta"])
    doc = extraction([(1, "beta"), (1, "alpha"), (1, "alpha"), (1, "delta"), (3, "extra")],
                     [{"page_number": 1}, {"page_number": 3}])
    result = compare_structure(ref, doc, "physical")
    assert result["concordant_pairs"] == 2 and result["comparable_pairs"] == 3
    assert result["reference_pairs"] == 6
    assert result["extra_pages"] == [3]
    assert result["missing_blocks"] == [2] and result["extra_blocks"] == [2, 4]
    assert result["duplicate_candidates"] == [2]


def test_structural_alignment_audits_split_and_merge_and_internal_unmeasured_order():
    ref = reference(["alpha beta", "gamma", "delta"])
    doc = extraction([(1, "alpha"), (1, "beta"), (1, "gamma delta")], [{"page_number": 1}])
    result = compare_structure(ref, doc, "physical")
    assert [item["kind"] for item in result["matches"]] == ["split", "merged"]
    assert result["matched_reference_blocks"] == result["matched_output_blocks"] == 3
    assert result["reference_pairs"] == 3
    assert result["concordant_pairs"] == result["comparable_pairs"] == 2


def test_empty_page_missing_contaminated_and_uncertain_are_distinct():
    ref = reference(["text"], empty_page=True)
    first = {"page_number": 1}
    for page, lines, key in (
        (None, [], "missing_pages"),
        ({"page_number": 2, "extraction_status": "empty"}, [], "confirmed_empty_pages"),
        ({"page_number": 2, "extraction_status": "failed"}, [], "uncertain_empty_pages"),
        ({"page_number": 2}, [(2, "stray")], "text_on_empty_pages"),
    ):
        pages = [first] + ([page] if page else [])
        result = compare_structure(ref, extraction([(1, "text"), *lines], pages), "physical")
        assert result[key] == [2]


def test_unpaginated_text_and_unspanned_provenance_remain_visible():
    doc = extraction([(None, "line")], extra="lost")
    logical = compare_structure(reference(["line"]), doc, "logical")
    assert logical["matched_reference_blocks"] == 1 and logical["unspanned_non_whitespace_chars"] == 4
    multi = compare_structure(reference(["line"], empty_page=True), doc, "logical")
    assert multi["page_applicability"] == "logical_multi_page_unmeasured"
    assert multi["missing_pages"] == [1, 2] and multi["unplaced_blocks"] == [0]
    physical = compare_structure(reference(["line"]), None, "physical")
    assert physical["missing_pages"] == [1] and physical["missing_blocks"] == [0]
