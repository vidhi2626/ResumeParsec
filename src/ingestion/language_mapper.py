"""Preliminary language normalization using folder names and filename prefixes.

Does NOT run ML models or read candidate content; content-based verification
occurs in Phases 3 and 4 after text extraction.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

DEFAULT_MAPPING_PATH = Path(__file__).resolve().parents[2] / "configs" / "language_mapping.yaml"


def _normalize_token(text: str) -> str:
    """Lowercase, strip diacritics, and collapse separators to single spaces."""
    decomposed = unicodedata.normalize("NFKD", text)
    ascii_ish = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    cleaned = re.sub(r"[_\-\./\\]+", " ", ascii_ish.lower())
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


@dataclass(frozen=True)
class LanguageHypothesis:
    proposed_language: str
    language_code: str
    detection_method: str
    confidence: str
    evidence_source: str | None
    verified: bool = False
    review_note: str | None = None


class LanguageMapper:
    """Map folder names and filename prefixes to standardized English language names."""

    def __init__(self, mapping_path: Path = DEFAULT_MAPPING_PATH) -> None:
        with mapping_path.open("r", encoding="utf-8") as fh:
            data: dict[str, Any] = yaml.safe_load(fh)
        self._aliases: dict[str, dict[str, str]] = {
            _normalize_token(str(k)): {"name": str(v["name"]), "code": str(v["code"])}
            for k, v in (data.get("aliases") or {}).items()
        }
        self._prefixes: dict[str, dict[str, str]] = {
            str(k).lower(): {"name": str(v["name"]), "code": str(v["code"])}
            for k, v in (data.get("filename_prefixes") or {}).items()
        }
        self._ambiguous: dict[str, str] = {
            _normalize_token(str(k)): str(v)
            for k, v in (data.get("ambiguous_aliases") or {}).items()
        }

    def infer(self, rel_path: Path) -> LanguageHypothesis:
        """Infer preliminary document language from relative folder parts and filename prefix."""
        folder_parts = rel_path.parts[:-1]
        filename = rel_path.name

        matched_langs: list[tuple[str, str, str]] = []
        ambiguous_note: str | None = None

        # Check folder components from deepest to shallowest for specificity.
        for part in reversed(folder_parts):
            norm = _normalize_token(part)
            if norm in self._ambiguous and not ambiguous_note:
                ambiguous_note = self._ambiguous[norm]
            if norm in self._aliases:
                entry = self._aliases[norm]
                pair = (entry["name"], entry["code"], f"folder:{part}")
                if (pair[0], pair[1]) not in [(m[0], m[1]) for m in matched_langs]:
                    matched_langs.append(pair)

        # Check explicit 2-letter filename prefix (e.g., de_01_..., en_02_...)
        prefix_match = re.match(r"^([a-zA-Z]{2})[_\-]\d+", filename)
        if prefix_match:
            code_key = prefix_match.group(1).lower()
            if code_key in self._prefixes:
                entry = self._prefixes[code_key]
                pair = (entry["name"], entry["code"], f"filename_prefix:{code_key}")
                if (pair[0], pair[1]) not in [(m[0], m[1]) for m in matched_langs]:
                    matched_langs.append(pair)

        if len(matched_langs) > 1:
            names = ", ".join(m[0] for m in matched_langs)
            sources = "; ".join(m[2] for m in matched_langs)
            return LanguageHypothesis(
                proposed_language="Multilingual",
                language_code="mul",
                detection_method="path_and_prefix_conflict",
                confidence="low",
                evidence_source=sources,
                verified=False,
                review_note=f"Conflicting preliminary language hints: {names}",
            )

        if len(matched_langs) == 1:
            name, code, source = matched_langs[0]
            method = "folder_name" if source.startswith("folder:") else "filename_prefix"
            return LanguageHypothesis(
                proposed_language=name,
                language_code=code,
                detection_method=method,
                confidence="medium",
                evidence_source=source,
                verified=False,
                review_note=None,
            )

        return LanguageHypothesis(
            proposed_language="Unknown_Language",
            language_code="und",
            detection_method="none",
            confidence="unknown",
            evidence_source=None,
            verified=False,
            review_note=ambiguous_note,
        )
