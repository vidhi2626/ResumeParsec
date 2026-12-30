from itertools import product

import pytest

from src.evaluation.text_accuracy import TextPolicy, compare_text, edit_counts


@pytest.mark.parametrize(("reference", "hypothesis", "expected"), [
    ("", "abc", (3, 0, 0)), ("abc", "", (0, 3, 0)), ("", "", (0, 0, 0)),
    ("kitten", "sitting", (1, 0, 2)), ("alpha beta", "alpha", (0, 5, 0)),
    ("a", "b", (0, 0, 1)), ("aab", "XabY", (1, 0, 1)),
])
def test_text_edit_count_oracles(reference, hypothesis, expected):
    score = edit_counts(reference, hypothesis)
    assert (score.insertions, score.deletions, score.substitutions) == expected
    assert score.rate == (sum(expected) / len(reference) if reference else None)


def test_exhaustive_short_strings_match_independent_edit_graph():
    values = ["".join(chars) for size in range(4) for chars in product("ab", repeat=size)]
    for source, target in product(values, repeat=2):
        frontier, seen, depth = {source}, {source}, 0
        while target not in frontier:
            neighbors = set()
            for text in frontier:
                for i in range(len(text)):
                    neighbors.add(text[:i] + text[i+1:])
                    neighbors.update(text[:i] + c + text[i+1:] for c in "ab")
                if len(text) < 3:
                    for i in range(len(text)+1):
                        neighbors.update(text[:i] + c + text[i:] for c in "ab")
            frontier = neighbors - seen
            seen.update(frontier)
            depth += 1
        score = edit_counts(source, target)
        assert score.errors == depth
        assert len(source) + score.insertions - score.deletions == len(target)


def test_unicode_whitespace_and_tokenization_keep_raw_errors():
    result = compare_text("Cafe\u0301\r\nSQL,\t東京", "Café SQL, 東京", TextPolicy())
    assert result["raw_cer"].errors > 0 and result["raw_wer"].substitutions == 1
    assert result["normalized_cer"].errors == result["normalized_wer"].errors == 0
    punctuation = compare_text("A,B", "A;B", TextPolicy(tokenizer="unicode_word_punctuation"))
    assert punctuation["raw_wer"].reference_units == 3
    assert punctuation["raw_wer"].substitutions == 1
    assert compare_text("ß-1", "SS-1", TextPolicy())["normalized_cer"].errors > 0
