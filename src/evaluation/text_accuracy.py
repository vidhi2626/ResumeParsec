"""Version 1 text metrics with separate source-preserving and normalized views."""

from collections import Counter
import re
import unicodedata
from typing import Literal, Sequence

from pydantic import Field

from src.evaluation.ground_truth.schemas import GroundTruthDocument, GroundTruthModel, OpaqueId


class TextPolicy(GroundTruthModel):
    version: Literal["1", "2"] = "1"
    unicode_form: Literal["none", "NFC"] = "NFC"
    whitespace: Literal["preserve", "collapse"] = "collapse"
    tokenizer: Literal["whitespace", "unicode_word_punctuation"] = "whitespace"
    page_separator: Literal["\n", "\n\n"] = "\n"
    critical_categories: tuple[OpaqueId, ...] = ("email", "phone", "date", "identifier", "number", "skill")


class Edits(GroundTruthModel):
    reference_units: int = Field(ge=0, strict=True)
    hypothesis_units: int = Field(ge=0, strict=True)
    insertions: int = Field(ge=0, strict=True)
    deletions: int = Field(ge=0, strict=True)
    substitutions: int = Field(ge=0, strict=True)

    @property
    def errors(self) -> int:
        return self.insertions + self.deletions + self.substitutions

    @property
    def rate(self) -> float | None:
        return self.errors / self.reference_units if self.reference_units else None


def edit_counts(reference: Sequence[str], hypothesis: Sequence[str]) -> Edits:
    """Levenshtein with deterministic ties: substitute, delete, then insert."""
    # Transpose to keep row storage proportional to the shorter sequence.
    transposed = len(hypothesis) > len(reference)
    left, right = (hypothesis, reference) if transposed else (reference, hypothesis)
    reference_length, hypothesis_length = len(reference), len(hypothesis)
    # Removing a shared prefix and suffix retains an optimal path.
    start = 0
    while start < len(right) and left[start] == right[start]:
        start += 1
    end = 0
    while end < len(right) - start and left[len(left)-1-end] == right[len(right)-1-end]:
        end += 1
    left, right = left[start:len(left)-end], right[start:len(right)-end]
    row = [(index, index, 0, 0) for index in range(len(right) + 1)]
    for i, expected in enumerate(left, 1):
        next_row = [(i, 0, i, 0)]
        for j, actual in enumerate(right, 1):
            distance, ins, delete, sub = row[j - 1]
            if expected == actual:
                next_row.append(row[j - 1])
                continue
            insertion = next_row[-1]
            deletion = row[j]
            candidates = [(distance + 1, ins, delete, sub + 1)]
            add = (insertion[0] + 1, insertion[1] + 1, insertion[2], insertion[3])
            drop = (deletion[0] + 1, deletion[1], deletion[2] + 1, deletion[3])
            candidates.extend((add, drop) if transposed else (drop, add))
            next_row.append(min(candidates, key=lambda item: item[0]))
        row = next_row
    _, insertions, deletions, substitutions = row[-1]
    if transposed:
        insertions, deletions = deletions, insertions
    return Edits(reference_units=reference_length, hypothesis_units=hypothesis_length,
                 insertions=insertions, deletions=deletions, substitutions=substitutions)


def normalize(text: str, policy: TextPolicy) -> str:
    if policy.unicode_form == "NFC":
        text = unicodedata.normalize("NFC", text)
    return " ".join(text.split()) if policy.whitespace == "collapse" else text


def tokenize(text: str, policy: TextPolicy) -> list[str]:
    if policy.tokenizer == "whitespace":
        return text.split()
    return re.findall(r"\w+|[^\w\s]", text)


def compare_text(reference: str, hypothesis: str, policy: TextPolicy) -> dict[str, Edits]:
    result = {}
    for name, expected, actual in (
        ("raw", reference, hypothesis),
        ("normalized", normalize(reference, policy), normalize(hypothesis, policy)),
    ):
        result[f"{name}_cer"] = edit_counts(expected, actual)
        result[f"{name}_wer"] = edit_counts(tokenize(expected, policy), tokenize(actual, policy))
    return result


_CRITICAL_LEXEME = re.compile(r"[+\-€£$]?[\w]+(?:[.@/:'’\-–—][\w]+)*(?:[+#%]+)?")
_CRITICAL_SHAPES = {
    "email": re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"),
    "date": re.compile(r"\d{4}(?:[-–—/]\d{1,4}){0,2}|\d{1,2}[-/]\d{1,2}[-/]\d{2,4}"),
    "number": re.compile(r"[+\-€£$]?\d+(?:\.\d+)?%?"),
    "identifier": re.compile(r"(?=[\w-]*\d)(?=[\w-]*[^\W\d_])[\w]+(?:-[\w]+)*"),
}
_PHONE = re.compile(r"(?:\+\d{1,3}[ -])?(?:\(\d{3}\)|\d{3})[ .-]\d{3}[ .-]\d{4}")


def _critical_occurrences(text: str, tokens: set[str], category: str):
    # Marks are lexical constituents even in scripts where NFC cannot compose them.
    boundary_text = "".join("_" if unicodedata.category(char).startswith("M") else char for char in text)
    lexemes = tuple(_CRITICAL_LEXEME.finditer(boundary_text))
    starts = {item.start() for item in lexemes}
    ends = {item.end() for item in lexemes}
    candidates = [(match.start(), match.end(), token) for token in tokens
                  for match in re.finditer(re.escape(token), text)
                  if match.start() in starts and match.end() in ends]
    pattern = _CRITICAL_SHAPES.get(category)
    if category == "email":
        candidates.extend((m.start(), m.end(), m.group()) for m in pattern.finditer(text)
                          if m.start() in starts and m.end() in ends)
    elif pattern is not None:
        candidates.extend((m.start(), m.end(), text[m.start():m.end()]) for m in lexemes
                          if pattern.fullmatch(text[m.start():m.end()]))
    elif category == "phone":
        candidates.extend((m.start(), m.end(), m.group()) for m in _PHONE.finditer(text)
                          if (m.start() in starts or m.group().startswith("(")
                              and (m.start() == 0 or not text[m.start()-1].isalnum()))
                          and m.end() in ends)
    # Prefer the longest occurrence when a tagged phrase and a shorter token
    # overlap. One hypothesis span cannot satisfy two occurrences in a category.
    result = Counter()
    end = 0
    for start, stop, value in sorted(set(candidates), key=lambda item: (item[0], -item[1], item[2])):
        if start >= end:
            result[value] += 1
            end = stop
    return result


def critical_token_counts(reference: GroundTruthDocument, hypothesis: str,
                          policy: TextPolicy) -> dict[str, dict[str, int]]:
    """Score only explicit verified critical-* blocks, without echoing token values."""
    if reference.annotation_status != "verified":
        return {}
    labels = {f"critical-{category}": category for category in policy.critical_categories}
    def text_view(value):
        return unicodedata.normalize("NFC", value) if policy.version == "2" and policy.unicode_form == "NFC" else value

    expected = Counter((labels[block.block_type], text_view(block.reference_text)) for block in reference.blocks
                       if block.block_type in labels)
    hypothesis = text_view(hypothesis)
    result: dict[str, dict[str, int]] = {}
    if policy.version == "2":
        for category in sorted({category for category, _ in expected}):
            wanted = Counter({token: count for (label, token), count in expected.items() if label == category})
            found = _critical_occurrences(hypothesis, set(wanted), category)
            result[category] = {"expected": wanted.total(), "matched": (wanted & found).total(),
                                "missing": (wanted - found).total(), "extra": (found - wanted).total()}
        return result
    for (category, token), count in sorted(expected.items()):
        actual = len(re.findall(r"(?<!\w)" + re.escape(token) + r"(?!\w)", hypothesis))
        totals = result.setdefault(category, {"expected": 0, "matched": 0, "missing": 0, "extra": 0})
        totals["expected"] += count
        totals["matched"] += min(count, actual)
        totals["missing"] += max(0, count - actual)
        totals["extra"] += max(0, actual - count)
    return result
