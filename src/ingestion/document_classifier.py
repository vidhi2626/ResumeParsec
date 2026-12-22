"""Lightweight magic-byte format detection, validation, and document-type classification.

Does NOT execute macros, shortcuts, scripts, or extract nested archives.
"""

from __future__ import annotations

import zipfile
from dataclasses import dataclass
from pathlib import Path

SUPPORTED_EXTENSIONS = {"pdf", "doc", "docx", "jpg", "jpeg", "png", "txt", "rtf"}
ARCHIVE_EXTENSIONS = {"zip", "rar", "7z", "tar", "gz"}
SUSPICIOUS_EXTENSIONS = {"lnk", "exe", "bat", "cmd", "ps1", "vbs", "js", "scr", "docm", "xlsm"}

KNOWN_SPECIAL_FOLDERS = {
    "20mb files": "large_file_20mb",
    "_10mbs resumes": "large_file_10mb",
    "blank issue": "blank_issue",
    "cv-problem": "cv_problem",
    "no email and no": "missing_contact_info",
    "without proficiency": "without_proficiency",
    "without proficiency profiles": "without_proficiency_profiles",
    "work experience": "work_experience",
    "semantic resumes": "semantic_resumes",
    "semantic skill resumes": "semantic_skill_resumes",
    "image resumes": "image_resumes",
    "test_resumes_40": "test_resumes_40",
    "40_unique_multilingual_resumes": "multilingual_test_40",
    "types of resumes": "types_of_resumes",
    "converted to doc": "converted_to_doc",
    "converted to docx": "converted_to_docx",
    "converted to pdf": "converted_to_pdf",
    "all in one 2": "all_in_one_2",
    "all types of files": "all_types_of_files",
    "test": "existing_test_folder",
}

ROLE_PARENT_FOLDERS = {
    "all devs - warda",
    "chad-cv_s",
    "celeste developers",
    "kim - dev_s",
    "re",
}


@dataclass(frozen=True)
class FormatInspection:
    original_extension: str
    detected_format: str
    validation_status: str
    review_reason: str | None = None


@dataclass(frozen=True)
class DocTypeClassification:
    document_type: str
    status: str
    reason: str | None = None


def detect_file_format(file_path: Path) -> FormatInspection:
    """Inspect magic bytes & lightweight container metadata without modifying the file."""
    ext = file_path.suffix.lower().lstrip(".")
    size = file_path.stat().st_size

    if size == 0:
        return FormatInspection(ext, "empty", "empty_file", "Zero-byte file.")

    if ext in SUSPICIOUS_EXTENSIONS:
        return FormatInspection(
            ext,
            f"suspicious_{ext}",
            "suspicious_file",
            f"Potentially executable/macro-enabled extension '.{ext}'; never execute.",
        )

    try:
        with file_path.open("rb") as fh:
            header = fh.read(16)
    except OSError as exc:
        return FormatInspection(ext, "unreadable", "read_error", str(exc))

    # Signature detection
    if header.startswith(b"%PDF-"):
        detected = "pdf"
        if ext != "pdf":
            return FormatInspection(ext, detected, "extension_mismatch", f"PDF signature with '.{ext}' extension.")
        # Lightweight encryption marker check in trailing/header bytes (best-effort)
        try:
            with file_path.open("rb") as fh:
                sample = fh.read(min(size, 65536))
                if size > 65536:
                    fh.seek(max(0, size - 65536))
                    sample += fh.read(65536)
            if b"/Encrypt" in sample:
                return FormatInspection(ext, detected, "password_protected_suspect", "PDF contains /Encrypt marker; requires verification.")
        except OSError:
            pass
        return FormatInspection(ext, detected, "signature_ok")

    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        detected = "png"
        status = "signature_ok" if ext == "png" else "extension_mismatch"
        reason = None if status == "signature_ok" else f"PNG signature with '.{ext}' extension."
        return FormatInspection(ext, detected, status, reason)

    if header.startswith(b"\xff\xd8\xff"):
        detected = "jpeg"
        status = "signature_ok" if ext in {"jpg", "jpeg"} else "extension_mismatch"
        reason = None if status == "signature_ok" else f"JPEG signature with '.{ext}' extension."
        return FormatInspection(ext, detected, status, reason)

    if header.startswith(b"{\\rtf"):
        detected = "rtf"
        status = "signature_ok" if ext == "rtf" else "extension_mismatch"
        reason = None if status == "signature_ok" else f"RTF signature with '.{ext}' extension."
        return FormatInspection(ext, detected, status, reason)

    if header.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        detected = "ole_compound"
        if ext in {"doc", "xls", "msg"}:
            status = "signature_ok" if ext == "doc" else "deferred_or_unsupported"
            reason = None if ext == "doc" else f"OLE compound format '.{ext}' is deferred/unsupported in Phase 2A."
            return FormatInspection(ext, detected, status, reason)
        return FormatInspection(ext, detected, "extension_mismatch", f"OLE compound signature with '.{ext}' extension.")

    if header.startswith(b"PK\x03\x04"):
        # Distinguish DOCX/XLSX/ZIP cleanly without extracting files.
        try:
            with zipfile.ZipFile(file_path, "r") as zf:
                names = set(zf.namelist()[:200])
            if any(n.startswith("word/") for n in names):
                detected = "docx"
                status = "signature_ok" if ext == "docx" else "extension_mismatch"
                reason = None if status == "signature_ok" else f"DOCX container with '.{ext}' extension."
                return FormatInspection(ext, detected, status, reason)
            if any(n.startswith("xl/") for n in names):
                return FormatInspection(ext, "xlsx", "deferred_or_unsupported", "Spreadsheet (.xlsx) extraction is deferred.")
            return FormatInspection(ext, "zip_archive", "archive_not_extracted", "Archive file; inspect safely in Phase 2 without auto-extraction.")
        except (zipfile.BadZipFile, OSError):
            return FormatInspection(ext, "corrupt_zip_container", "corrupt_suspect", "ZIP/OOXML header present but archive is unreadable or corrupted.")

    if ext in ARCHIVE_EXTENSIONS:
        return FormatInspection(ext, f"{ext}_archive", "archive_not_extracted", "Archive file; not auto-extracted.")

    if ext == "txt":
        # Exempt valid Unicode BOMs (UTF-16 LE/BE, UTF-8 BOM) before null-byte check.
        has_utf8_bom = header.startswith(b"\xef\xbb\xbf")
        has_utf16_le_bom = header.startswith(b"\xff\xfe")
        has_utf16_be_bom = header.startswith(b"\xfe\xff")
        if has_utf8_bom or has_utf16_le_bom or has_utf16_be_bom:
            return FormatInspection(ext, "txt", "signature_ok")
        # Check for null bytes (likely binary mislabeled as .txt)
        if b"\x00" in header:
            return FormatInspection(ext, "binary_suspect", "extension_mismatch", "Binary null bytes detected in .txt file.")
        return FormatInspection(ext, "txt", "signature_ok")

    if ext not in SUPPORTED_EXTENSIONS:
        return FormatInspection(ext, ext or "no_extension", "unsupported_format", f"Unsupported extension '.{ext or 'none'}'.")

    return FormatInspection(ext, "unknown_signature", "corrupt_suspect", f"File signature did not match expected format '.{ext}'.")


def classify_document_type(rel_path: Path) -> DocTypeClassification:
    """Classify resume vs non-resume vs uncertain from folder context (conservative)."""
    lowered_parts = [p.lower().strip() for p in rel_path.parts[:-1]]
    joined = "/".join(lowered_parts)

    if any("cover letter" in p for p in lowered_parts):
        return DocTypeClassification("cover_letter", "preliminary_folder", "Originated under Cover letters folder.")
    if any(p == "invoice" or "invoices" in p for p in lowered_parts):
        return DocTypeClassification("invoice", "preliminary_folder", "Originated under Invoice folder.")
    if any(p in {"jds", "job descriptions"} or "job description" in p for p in lowered_parts):
        return DocTypeClassification("job_description", "preliminary_folder", "Originated under JDs / Job Descriptions folder.")
    if any("excel for master data import" in p for p in lowered_parts):
        return DocTypeClassification("non_resume_other", "preliminary_folder", "Master data import spreadsheet folder.")
    if "job board" in joined:
        return DocTypeClassification("uncertain", "needs_review", "Job Board folder may contain resumes or postings; requires content verification.")

    return DocTypeClassification("resume", "preliminary_assumed", None)


def extract_folder_metadata(rel_path: Path) -> tuple[str, str | None, list[str], str | None]:
    """Return (original_folder_category, job_role_hint, test_case_tags, existing_test_set_designation)."""
    parts = rel_path.parts[:-1]
    category = parts[0] if parts else "root"

    tags: list[str] = []
    test_designation: str | None = None
    role_hint: str | None = None

    for idx, part in enumerate(parts):
        low = part.lower().strip()
        if low in KNOWN_SPECIAL_FOLDERS:
            tag = KNOWN_SPECIAL_FOLDERS[low]
            if tag not in tags:
                tags.append(tag)
            if tag in {"test_resumes_40", "multilingual_test_40", "existing_test_folder"}:
                test_designation = tag
        if low in ROLE_PARENT_FOLDERS and idx + 1 < len(parts):
            next_part = parts[idx + 1]
            if next_part.lower().strip() not in {"jpg-jpeg-png", "sent"}:
                role_hint = " / ".join(p for p in parts[idx + 1 :] if p.lower() != "sent")

    return category, role_hint, tags, test_designation
