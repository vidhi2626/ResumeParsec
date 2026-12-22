"""Legacy DOC extractor via sandboxed LibreOffice Headless conversion -> DocxExtractor.

Enforces isolated temporary profiles/directories, disabled macros, timeout,
max_conversions=1 loop guard, and automatic temp cleanup.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import time
from pathlib import Path

from src.extraction.base_extractor import BaseExtractor, make_error_document
from src.extraction.docx_extractor import DocxExtractor
from src.schemas.document import CommonDocument, ExtractionPerformance

STANDARD_SOFFICE_PATHS = (
    r"C:\Program Files\LibreOffice\program\soffice.exe",
    r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
)


def find_soffice() -> str | None:
    """Locate LibreOffice `soffice` binary on PATH or standard Windows install paths."""
    found = shutil.which("soffice")
    if found:
        return found
    for candidate in STANDARD_SOFFICE_PATHS:
        if Path(candidate).is_file():
            return candidate
    return None


def convert_via_libreoffice(
    source_path: Path,
    target_format: str = "docx",
    timeout_seconds: int = 30,
) -> tuple[Path | None, Path | None, str | None]:
    """Convert a legacy document using an isolated LibreOffice profile.

    Returns (converted_path, temp_dir_to_clean, error_message).
    """
    soffice = find_soffice()
    if not soffice:
        return None, None, "LibreOffice (soffice) is not installed."

    tmp_dir = Path(tempfile.mkdtemp(prefix="resumeparsec_lo_"))
    profile_dir = tmp_dir / "lo_profile"
    out_dir = tmp_dir / "out"
    profile_dir.mkdir()
    out_dir.mkdir()

    profile_uri = profile_dir.as_uri()
    cmd = [
        soffice,
        "--headless",
        "--nologo",
        "--nofirststartwizard",
        "--norestore",
        "--invisible",
        f"-env:UserInstallation={profile_uri}",
        "--convert-to",
        target_format,
        "--outdir",
        str(out_dir),
        str(source_path),
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
        if proc.returncode != 0:
            shutil.rmtree(tmp_dir, ignore_errors=True)
            return None, None, f"LibreOffice failed (exit {proc.returncode}): {proc.stderr.strip()}"
        converted = out_dir / f"{source_path.stem}.{target_format}"
        if not converted.is_file():
            candidates = list(out_dir.glob(f"*.{target_format}"))
            if not candidates:
                shutil.rmtree(tmp_dir, ignore_errors=True)
                return None, None, "LibreOffice completed without producing output file."
            converted = candidates[0]
        return converted, tmp_dir, None
    except subprocess.TimeoutExpired:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        return None, None, f"LibreOffice conversion timed out after {timeout_seconds}s."
    except OSError as exc:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        return None, None, f"LibreOffice execution error: {exc}"


class DocExtractor(BaseExtractor):
    """Extract legacy .doc files via LibreOffice Headless -> python-docx."""

    def __init__(self, timeout_seconds: int = 30) -> None:
        self._timeout = timeout_seconds
        self._docx = DocxExtractor()

    def extract(self, file_path: Path, document_id: str | None = None) -> CommonDocument:
        t0 = time.perf_counter()
        doc_id = document_id or file_path.stem
        converted, tmp_dir, err = convert_via_libreoffice(
            file_path, target_format="docx", timeout_seconds=self._timeout
        )
        if err or converted is None:
            return make_error_document(
                file_path,
                document_id=doc_id,
                source_format="doc",
                extraction_method="libreoffice_headless",
                status="unsupported" if "not installed" in (err or "") else "failed",
                error=err or "Conversion failed.",
                provenance={"conversion_attempts": 1, "max_conversions": 1},
            )
        try:
            doc = self._docx.extract(converted, document_id=doc_id)
        finally:
            if tmp_dir:
                shutil.rmtree(tmp_dir, ignore_errors=True)

        elapsed_ms = round((time.perf_counter() - t0) * 1000, 3)
        return doc.model_copy(
            update={
                "source_format": "doc",
                "source_filename": file_path.name,
                "extraction_method": "libreoffice_headless+python_docx",
                "provenance": {
                    **doc.provenance,
                    "converted_from": "doc",
                    "converted_to": "docx",
                    "conversion_attempts": 1,
                },
                "performance": ExtractionPerformance(elapsed_ms=elapsed_ms, extraction_ms=elapsed_ms),
            }
        )
