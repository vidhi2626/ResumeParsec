"""Deterministic structural alignment with explicit unmatched evidence."""

from collections import defaultdict, deque
from dataclasses import dataclass

from src.evaluation.ground_truth.schemas import GroundTruthDocument
from src.schemas.document import CommonDocument


@dataclass(frozen=True)
class Unit:
    index: int
    tokens: tuple[str, ...]


def _match_ranges(target: Unit, candidates: list[Unit], used: set[int]) -> tuple[int, ...]:
    """Find the first contiguous open range whose complete token sequence matches."""
    for start in range(len(candidates)):
        combined: tuple[str, ...] = ()
        for stop in range(start, len(candidates)):
            current = candidates[stop]
            if current.index in used:
                break
            combined += current.tokens
            if target.tokens[:len(combined)] != combined:
                break
            if combined == target.tokens:
                if stop > start:
                    return tuple(unit.index for unit in candidates[start:stop + 1])
                break
    return ()


def _align(expected: list[Unit], actual: list[Unit]) -> list[dict]:
    matches = []
    by_tokens = defaultdict(deque)
    for unit in actual:
        by_tokens[unit.tokens].append(unit.index)
    for unit in expected:
        if by_tokens[unit.tokens]:
            matches.append({"kind": "exact_tokens", "reference": (unit.index,),
                            "output": (by_tokens[unit.tokens].popleft(),)})
    used_ref = {m["reference"][0] for m in matches}
    used_out = {m["output"][0] for m in matches}
    for ref in expected:
        if ref.index not in used_ref and (indices := _match_ranges(ref, actual, used_out)):
            matches.append({"kind": "split", "reference": (ref.index,), "output": indices})
            used_ref.add(ref.index)
            used_out.update(indices)
    for out in actual:
        if out.index not in used_out and (indices := _match_ranges(out, expected, used_ref)):
            matches.append({"kind": "merged", "reference": indices, "output": (out.index,)})
            used_ref.update(indices)
            used_out.add(out.index)
    return matches


def _unspanned_text(document: CommonDocument) -> int:
    cursor = count = 0
    for block in document.blocks:
        count += sum(not c.isspace() for c in document.original_extracted_text[cursor:block.char_start])
        cursor = block.char_end
    return count + sum(not c.isspace() for c in document.original_extracted_text[cursor:])


def compare_structure(reference: GroundTruthDocument, document: CommonDocument | None,
                      page_convention: str) -> dict:
    """Physical pages align by stable source ordinal. Logical singletons align as a unit."""
    if page_convention not in {"physical", "logical"}:
        raise ValueError("unsupported_page_convention")
    expected_pages = {page.page_number: page for page in reference.pages}
    output_pages = {page.page_number: page for page in document.pages} if document else {}
    logical = page_convention == "logical"
    if logical:
        # The logical view is document-wide and never claims physical pagination.
        output_page_ids = {1} if document is not None and len(expected_pages) == 1 else set()
    else:
        output_page_ids = set(output_pages)
    paired = sorted(expected_pages.keys() & output_page_ids)
    by_ref, by_out = defaultdict(list), defaultdict(list)
    for index, block in enumerate(reference.blocks):
        by_ref[block.page_number].append(Unit(index, tuple(block.reference_text.split())))
    for index, block in enumerate(document.blocks if document else ()):
        by_out[1 if logical and len(expected_pages) == 1 else block.page_number].append(
            Unit(index, tuple(block.text.split())))

    matches = [match for page in paired for match in _align(by_ref[page], by_out[page])]
    matched_ref = {index for match in matches for index in match["reference"]}
    matched_out = {index for match in matches for index in match["output"]}
    missing_blocks = sorted(unit.index for units in by_ref.values() for unit in units
                            if unit.index not in matched_ref)
    extra_blocks = sorted(unit.index for units in by_out.values() for unit in units
                          if unit.index not in matched_out)
    duplicates = sorted(unit.index for page, units in by_out.items() for unit in units
                        if unit.index not in matched_out
                        and any(unit.tokens == other.tokens for other in by_ref[page]))
    empty_expected = {page.page_number for page in reference.pages if page.intentionally_empty}
    labeled_empty, contaminated, unknown_empty = [], [], []
    unspanned = _unspanned_text(document) if document else 0
    for page in sorted(empty_expected & output_page_ids):
        info = output_pages.get(page)
        observed = bool(document.original_extracted_text.strip()) if logical else bool(by_out[page])
        if observed or (not logical and info is not None and (info.char_count or 0) > 0):
            contaminated.append(page)
        elif (not logical and (unspanned or by_out.get(None) or info.ocr_required
                               or info.extraction_status in {"partial", "failed", "ocr_required"}
                               or not (info.extraction_status == "empty" or info.ocr_status == "blank"
                                       or info.char_count == 0))):
            unknown_empty.append(page)
        elif logical and document.extraction_status not in {"success", "empty"}:
            unknown_empty.append(page)
        else:
            labeled_empty.append(page)

    ordered = sorted(matches, key=lambda match: match["reference"])
    comparable = concordant = 0
    for i, first in enumerate(ordered):
        for second in ordered[i+1:]:
            if first["reference"][-1] < second["reference"][0]:
                weight = len(first["reference"]) * len(second["reference"])
                comparable += weight
                if first["output"][-1] < second["output"][0]:
                    concordant += weight
    reference_pairs = len(reference.blocks) * (len(reference.blocks) - 1) // 2
    return {
        "page_applicability": ("logical_multi_page_unmeasured" if logical and len(expected_pages) != 1
                               else page_convention),
        "paired_pages": paired, "missing_pages": sorted(expected_pages.keys() - output_page_ids),
        "extra_pages": sorted(output_page_ids - expected_pages.keys()),
        "empty_reference_pages": sorted(empty_expected), "confirmed_empty_pages": labeled_empty,
        "text_on_empty_pages": contaminated, "uncertain_empty_pages": unknown_empty,
        "matches": ordered, "missing_blocks": missing_blocks, "extra_blocks": extra_blocks,
        "duplicate_candidates": duplicates, "unplaced_blocks": [unit.index for unit in by_out.get(None, ())],
        "unspanned_non_whitespace_chars": unspanned,
        "reference_blocks": len(reference.blocks), "output_blocks": len(document.blocks) if document else 0,
        "matched_reference_blocks": len(matched_ref), "matched_output_blocks": len(matched_out),
        "reference_pairs": reference_pairs, "comparable_pairs": comparable, "concordant_pairs": concordant,
    }
