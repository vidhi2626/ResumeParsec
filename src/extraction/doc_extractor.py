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

from src.extraction.base_extractor import BaseExtractor, make_error_document, source_document_id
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


def _write_hardened_lo_profile(profile_dir: Path) -> Path:
    """Write explicit LibreOffice security preferences into an isolated temporary profile.

    NOTE: LibreOffice headless mode + isolated profile is defense-in-depth, NOT a full OS sandbox.
    Actual behavior of these keys MUST be verified once LibreOffice is installed.
    """
    user_dir = profile_dir / "user"
    user_dir.mkdir(parents=True, exist_ok=True)
    xcu_path = user_dir / "registrymodifications.xcu"
    xcu_content = """<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry" xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
  <item oor:path="/org.openoffice.Office.Common/Security/Scripting">
    <prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop>
    <prop oor:name="DisableMacrosExecution" oor:op="fuse"><value>true</value></prop>
  </item>
  <item oor:path="/org.openoffice.Office.Writer/Content/Update">
    <prop oor:name="Link" oor:op="fuse"><value>0</value></prop>
  </item>
</oor:items>
"""
    xcu_path.write_text(xcu_content, encoding="utf-8")
    return xcu_path


def convert_via_libreoffice(
    source_path: Path,
    target_format: str = "docx",
    timeout_seconds: int = 30,
    infilter: str | None = None,
) -> tuple[Path | None, Path | None, str | None]:
    """Convert a legacy document using an isolated, hardened LibreOffice profile.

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
    _write_hardened_lo_profile(profile_dir)

    profile_uri = profile_dir.as_uri()
    cmd = [
        soffice,
        "--headless",
        "--nologo",
        "--nofirststartwizard",
        "--norestore",
        "--invisible",
        f"-env:UserInstallation={profile_uri}",
    ]
    if infilter:
        cmd.append(f"--infilter={infilter}")
    cmd.extend(
        [
            "--convert-to",
            target_format,
            "--outdir",
            str(out_dir),
            str(source_path),
        ]
    )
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
        doc_id = source_document_id(file_path, document_id)
        converted, tmp_dir, err = convert_via_libreoffice(
            file_path, target_format="docx", timeout_seconds=self._timeout, infilter="MS Word 97"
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
        return CommonDocument.model_validate(
            {
                **doc.model_dump(),
                "source_format": "doc",
                "source_filename": file_path.name,
                "detected_format": "ole_compound",
                "blocks": [
                    {**block.model_dump(), "extraction_provenance": "converted"}
                    for block in doc.blocks
                ],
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
