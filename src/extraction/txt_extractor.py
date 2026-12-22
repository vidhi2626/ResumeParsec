"""Encoding-aware plain-text extractor preserving Unicode characters verbatim."""

from __future__ import annotations

import time
from pathlib import Path

from src.extraction.base_extractor import BaseExtractor, TextAssembler, make_error_document
from src.schemas.document import CommonDocument, ExtractionPerformance

DEFAULT_ENCODINGS = ("utf-8-sig", "utf-8", "utf-16", "cp1252", "latin-1")


class TxtExtractor(BaseExtractor):
    """Extract TXT files with ordered encoding fallback and zero text mutation."""

    def __init__(self, encodings: tuple[str, ...] = DEFAULT_ENCODINGS) -> None:
        self._encodings = encodings

    def extract(self, file_path: Path, document_id: str | None = None) -> CommonDocument:
        t0 = time.perf_counter()
        doc_id = document_id or file_path.stem
        if not file_path.is_file():
            return make_error_document(
                file_path,
                document_id=doc_id,
                source_format="txt",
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
                extraction_method="stdlib_txt",
                status="empty",
                error="Empty TXT file.",
            )

        if b"\x00" in raw_bytes[:512] and not raw_bytes.startswith((b"\xff\xfe", b"\xfe\xff")):
            return make_error_document(
                file_path,
                document_id=doc_id,
                source_format="txt",
                extraction_method="stdlib_txt",
                status="failed",
                error="Binary null bytes detected; file does not appear to be plain text.",
            )

        decoded: str | None = None
        used_encoding = "unknown"
        warnings: list[str] = []
        for enc in self._encodings:
            try:
                decoded = raw_bytes.decode(enc)
                used_encoding = enc
                break
            except UnicodeDecodeError:
                continue

        if decoded is None:
            decoded = raw_bytes.decode("utf-8", errors="replace")
            used_encoding = "utf-8-replace"
            warnings.append("Fallback UTF-8 replacement decoding used; some characters may be corrupted.")

        assembler = TextAssembler()
        lines = decoded.splitlines()
        if not any(line.strip() for line in lines):
            return make_error_document(
                file_path,
                document_id=doc_id,
                source_format="txt",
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
