"""Encoding-aware plain-text extractor preserving Unicode characters verbatim.

Deterministic BOM-first decoding strategy (BUG-3B-01 / BUG-3B-02 fix):
1. Detect explicit Unicode BOMs (UTF-8 BOM, UTF-16 LE/BE BOM).
2. Reject genuine binary files (null bytes without a UTF-16 BOM or high control-byte ratio).
3. Attempt strict UTF-8 decoding when no BOM exists.
4. Fall back only to explicit legacy single-byte encodings (cp1252, latin-1) with warnings.
Never run unrestricted UTF-16 decoding on arbitrary BOM-less bytes, and never silently drop characters.
"""

from __future__ import annotations

import codecs
import time
from pathlib import Path

from src.extraction.base_extractor import BaseExtractor, TextAssembler, make_error_document, source_document_id
from src.schemas.document import CommonDocument, ExtractionPerformance

LEGACY_ENCODINGS = ("cp1252", "iso-8859-1")


def _detect_bom_encoding(raw_bytes: bytes) -> str | None:
    """Return explicit encoding matching a leading Unicode BOM, if present."""
    if raw_bytes.startswith(codecs.BOM_UTF8):
        return "utf-8-sig"
    if raw_bytes.startswith(codecs.BOM_UTF16_LE):
        return "utf-16-le"
    if raw_bytes.startswith(codecs.BOM_UTF16_BE):
        return "utf-16-be"
    return None


def _looks_binary(raw_bytes: bytes, sample_size: int = 1024) -> bool:
    """Heuristic binary detector for BOM-less byte buffers."""
    sample = raw_bytes[:sample_size]
    if b"\x00" in sample:
        return True
    # High density of non-whitespace C0 control characters indicates binary payload.
    ctrl = sum(1 for b in sample if b < 32 and b not in (9, 10, 13))
    return bool(sample) and (ctrl / len(sample)) > 0.05


def _decode_bytes(raw_bytes: bytes) -> tuple[str | None, str, list[str], str | None]:
    """Decode bytes strictly and deterministically.

    Returns (decoded_text_or_none, encoding_name, warnings, error_message).
    """
    warnings: list[str] = []
    bom_enc = _detect_bom_encoding(raw_bytes)
    if bom_enc is not None:
        # Strip BOM explicitly when using utf-16-le / utf-16-be so U+FEFF is not leaked into text.
        payload = raw_bytes[2:] if bom_enc in {"utf-16-le", "utf-16-be"} else raw_bytes
        if bom_enc in {"utf-16-le", "utf-16-be"} and len(payload) % 2 != 0:
            return None, bom_enc, warnings, f"Truncated {bom_enc} byte sequence (odd byte count after BOM)."
        try:
            text = payload.decode(bom_enc, errors="strict")
        except UnicodeDecodeError as exc:
            return None, bom_enc, warnings, f"Strict {bom_enc} decoding failed: {exc}"
        if bom_enc in {"utf-16-le", "utf-16-be"}:
            # Guard against arbitrary binary data prefixed with 0xFF 0xFE or 0xFE 0xFF
            if _looks_binary_text(text):
                return None, bom_enc, warnings, f"Decoded {bom_enc} payload resembles binary data, not readable text."
        return text, bom_enc, warnings, None

    # No BOM present: reject obvious binary files first.
    if _looks_binary(raw_bytes):
        return None, "binary", warnings, "Binary null or control bytes detected; file is not plain text."

    # Strict UTF-8 first
    try:
        return raw_bytes.decode("utf-8", errors="strict"), "utf-8", warnings, None
    except UnicodeDecodeError:
        pass

    # Explicit legacy single-byte fallbacks (never BOM-less utf-16!)
    for enc in LEGACY_ENCODINGS:
        try:
            decoded = raw_bytes.decode(enc, errors="strict")
            warnings.append(
                f"No BOM or valid UTF-8 found; decoded using legacy fallback '{enc}'. Verify accented characters."
            )
            return decoded, enc, warnings, None
        except UnicodeDecodeError:
            continue

    return None, "unknown", warnings, "Could not reliably decode TXT bytes without losing characters."


def _looks_binary_text(text: str) -> bool:
    """Detect decoded Unicode strings dominated by control characters or unassigned NULs."""
    if not text:
        return False
    bad = sum(1 for ch in text[:512] if (ord(ch) < 32 and ch not in "\t\n\r") or ch == "\x00")
    return (bad / min(len(text), 512)) > 0.05


class TxtExtractor(BaseExtractor):
    """Extract TXT files with deterministic BOM-first decoding and zero text mutation."""

    def extract(self, file_path: Path, document_id: str | None = None) -> CommonDocument:
        t0 = time.perf_counter()
        doc_id = source_document_id(file_path, document_id)
        if not file_path.is_file():
            return make_error_document(
                file_path,
                document_id=doc_id,
                source_format="txt",
                detected_format="missing",
                extraction_method="stdlib_txt",
                status="failed",
                error=f"File not found: {file_path.name}",
            )

        raw_bytes = file_path.read_bytes()
        if not raw_bytes:
            return make_error_document(
                file_path,
                document_id=doc_id,
                source_format="txt",
                detected_format="empty",
                extraction_method="stdlib_txt",
                status="empty",
                error="Empty TXT file.",
            )

        decoded, used_encoding, warnings, err = _decode_bytes(raw_bytes)
        if err is not None or decoded is None:
            return make_error_document(
                file_path,
                document_id=doc_id,
                source_format="txt",
                detected_format="binary_suspect" if used_encoding == "binary" else "txt",
                extraction_method="stdlib_txt",
                status="failed",
                error=err or "TXT decoding failed.",
                warnings=warnings,
                provenance={"encoding": used_encoding, "file_size_bytes": len(raw_bytes)},
            )

        assembler = TextAssembler()
        lines = decoded.splitlines()
        if not any(line.strip() for line in lines):
            return make_error_document(
                file_path,
                document_id=doc_id,
                source_format="txt",
                detected_format="txt",
                extraction_method="stdlib_txt",
                status="empty",
                error="TXT file contains only whitespace.",
            )

        for line in lines:
            if line.strip():
                assembler.add_block(
                    line,
                    block_type="plain_text",
                    page_number=None,
                    bbox=None,
                    extraction_method="stdlib_txt",
                )

        elapsed_ms = round((time.perf_counter() - t0) * 1000, 3)
        return CommonDocument(
            document_id=doc_id,
            source_format="txt",
            detected_format="txt",
            source_filename=file_path.name,
            original_extracted_text=assembler.full_text,
            pages=[],
            blocks=assembler.blocks,
            extraction_method="stdlib_txt",
            extraction_status="success",
            warnings=warnings,
            provenance={"encoding": used_encoding, "file_size_bytes": len(raw_bytes)},
            performance=ExtractionPerformance(elapsed_ms=elapsed_ms, extraction_ms=elapsed_ms),
        )
