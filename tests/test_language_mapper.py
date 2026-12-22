"""Unit tests for Phase 2A language alias normalization."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.ingestion.language_mapper import LanguageMapper  # noqa: E402


@pytest.fixture()
def mapper() -> LanguageMapper:
    return LanguageMapper()


@pytest.mark.parametrize(
    ("rel_path", "expected_lang", "expected_code"),
    [
        ("English/sample.pdf", "English", "en"),
        ("French/sample.docx", "French", "fr"),
        ("German/sample.pdf", "German", "de"),
        ("Japan/sample.doc", "Japanese", "ja"),
        ("Japanese_Resume/04-12-2017/sample.doc", "Japanese", "ja"),
        ("português/sample.pdf", "Portuguese", "pt"),
        ("portugues/Untitled Folder/sample.pdf", "Portuguese", "pt"),
        ("portuguêsResume/sample.docx", "Portuguese", "pt"),
        ("resume spanish/sample.pdf", "Spanish", "es"),
        ("SpanishResume/sample.docx", "Spanish", "es"),
        ("resume-dif-lang/Bahasa Melayu/sample.pdf", "Malay", "ms"),
        ("resume-dif-lang/Greece/sample.pdf", "Greek", "el"),
        ("resume-dif-lang/Iceland/sample.pdf", "Icelandic", "is"),
        ("resume-dif-lang/Italy/sample.pdf", "Italian", "it"),
        ("resume-dif-lang/Mandarin Chinese/sample.pdf", "Chinese", "zh"),
        ("resume-dif-lang/Romania/sample.pdf", "Romanian", "ro"),
        ("resume-dif-lang/Sweden/sample.pdf", "Swedish", "sv"),
        ("40_Unique_Multilingual_Resumes/de_01_candidate.pdf", "German", "de"),
        ("40_Unique_Multilingual_Resumes/en_02_candidate.pdf", "English", "en"),
    ],
)
def test_language_normalization(
    mapper: LanguageMapper, rel_path: str, expected_lang: str, expected_code: str
) -> None:
    result = mapper.infer(Path(rel_path))
    assert result.proposed_language == expected_lang
    assert result.language_code == expected_code
    assert result.verified is False


def test_dennis_is_not_assumed_danish(mapper: LanguageMapper) -> None:
    result = mapper.infer(Path("resume-dif-lang/Dennis/cv.pdf"))
    assert result.proposed_language == "Unknown_Language"
    assert result.language_code == "und"
    assert result.review_note is not None


def test_conflicting_language_hints_become_multilingual(mapper: LanguageMapper) -> None:
    result = mapper.infer(Path("English/fr_01_candidate.pdf"))
    assert result.proposed_language == "Multilingual"
    assert result.language_code == "mul"
    assert result.confidence == "low"
