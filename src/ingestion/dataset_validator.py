"""Lightweight read-only structural validation, leakage audit & format readiness (Phase 2B).

Does NOT perform OCR, full text extraction, model inference, or modify source/dataset files.
"""

from __future__ import annotations

import json
import os
import struct
import threading
import time
import zipfile
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import psutil

from src.schemas.validation import ExtractionEligibility, ExtractionEligibilityRecord

DEFAULT_MAX_FILE_SIZE_MB = 15
FORMAT_REQUIREMENTS: dict[str, dict[str, Any]] = {
    "pdf": {
        "readiness": "requires_phase3_install",
        "primary_tool": "PyMuPDF (fitz) — ADR-007 AGPL-3.0 licensing UNRESOLVED",
        "fallback_tool": "PaddleOCR CPU (PP-OCRv5_mobile_det + en_PP-OCRv5_mobile_rec) for scanned pages",
        "installed": False,
        "notes": "Mixed PDFs require per-page digital-text detection before OCR.",
    },
    "docx": {
        "readiness": "requires_phase3_install",
        "primary_tool": "python-docx",
        "fallback_tool": None,
        "installed": False,
        "notes": "Inspect paragraphs, tables, headers/footers; check XML text boxes.",
    },
    "doc": {
        "readiness": "requires_external_tool",
        "primary_tool": "LibreOffice (soffice --headless) -> DOCX/PDF",
        "fallback_tool": None,
        "installed": False,
        "notes": "LibreOffice is NOT installed on this machine; Phase 3 prerequisite.",
    },
    "rtf": {
        "readiness": "requires_external_tool",
        "primary_tool": "LibreOffice (soffice --headless) -> DOCX/PDF",
        "fallback_tool": None,
        "installed": False,
        "notes": "LibreOffice is NOT installed on this machine; planned in Phase 3.",
    },
    "txt": {
        "readiness": "ready_stdlib",
        "primary_tool": "Python stdlib encoding-aware reader",
        "fallback_tool": None,
        "installed": True,
        "notes": "Check UTF-8/BOM and fallback encodings during Phase 3.",
    },
    "jpg": {
        "readiness": "requires_phase3_install",
        "primary_tool": "OpenCV (headless) + PaddleOCR CPU (PP-OCRv5 Mobile)",
        "fallback_tool": "Tesseract (optional, not installed)",
        "installed": False,
        "notes": "Requires lazy-loaded PaddleOCR CPU install in Phase 3.",
    },
    "jpeg": {
        "readiness": "requires_phase3_install",
        "primary_tool": "OpenCV (headless) + PaddleOCR CPU (PP-OCRv5 Mobile)",
        "fallback_tool": "Tesseract (optional, not installed)",
        "installed": False,
        "notes": "Kept separate from JPG folder; same extraction path.",
    },
    "png": {
        "readiness": "requires_phase3_install",
        "primary_tool": "OpenCV (headless) + PaddleOCR CPU (PP-OCRv5 Mobile)",
        "fallback_tool": "Tesseract (optional, not installed)",
        "installed": False,
        "notes": "Requires lazy-loaded PaddleOCR CPU install in Phase 3.",
    },
}


class ProcessTreeMemoryMonitor:
    """Measure actual current Python interpreter RSS + recursive child processes."""

    def __init__(self, interval_sec: float = 0.05) -> None:
        self._proc = psutil.Process(os.getpid())
        self._interval = interval_sec
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.peak_self_rss_bytes = 0
        self.peak_children_rss_bytes = 0
        self.peak_tree_rss_bytes = 0
        self.sample_count = 0

    def _sample_once(self) -> None:
        try:
            self_rss = self._proc.memory_info().rss
            children_rss = 0
            for child in self._proc.children(recursive=True):
                try:
                    children_rss += child.memory_info().rss
                except psutil.Error:
                    continue
            tree_rss = self_rss + children_rss
            self.peak_self_rss_bytes = max(self.peak_self_rss_bytes, self_rss)
            self.peak_children_rss_bytes = max(self.peak_children_rss_bytes, children_rss)
            self.peak_tree_rss_bytes = max(self.peak_tree_rss_bytes, tree_rss)
            self.sample_count += 1
        except psutil.Error:
            pass

    def _run(self) -> None:
        while not self._stop.is_set():
            self._sample_once()
            self._stop.wait(self._interval)

    def __enter__(self) -> ProcessTreeMemoryMonitor:
        self._sample_once()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2.0)
        self._sample_once()


def _check_pdf_structure(path: Path, size: int) -> tuple[list[str], list[str]]:
    confirmed: list[str] = []
    suspected: list[str] = []
    try:
        with path.open("rb") as fh:
            head = fh.read(min(size, 65536))
            if not head.startswith(b"%PDF-"):
                confirmed.append("missing_pdf_header")
                return confirmed, suspected
            tail = head
            if size > 65536:
                fh.seek(max(0, size - 65536))
                tail = fh.read(65536)
        if b"%%EOF" not in tail:
            suspected.append("missing_eof_marker_in_tail")
        if b"/Encrypt" in head or b"/Encrypt" in tail:
            suspected.append("pdf_encrypt_marker_detected")
    except OSError:
        confirmed.append("unreadable_file")
    return confirmed, suspected


def _check_docx_structure(path: Path) -> tuple[list[str], list[str]]:
    confirmed: list[str] = []
    suspected: list[str] = []
    try:
        with zipfile.ZipFile(path, "r") as zf:
            names = set(zf.namelist())
            if "[Content_Types].xml" not in names:
                confirmed.append("missing_content_types_xml")
            if "word/document.xml" not in names:
                confirmed.append("missing_word_document_xml")
            if any(n.lower().endswith("vbaproject.bin") for n in names):
                confirmed.append("macro_payload_detected")
            # Check decompression ratio safety against zip bombs (metadata only)
            total_uncomp = sum(info.file_size for info in zf.infolist())
            total_comp = max(1, sum(info.compress_size for info in zf.infolist()))
            if total_uncomp / total_comp > 100 and total_uncomp > 50 * 1024 * 1024:
                suspected.append("high_compression_ratio_zip_bomb_risk")
    except zipfile.BadZipFile:
        confirmed.append("bad_zip_container")
    except OSError:
        confirmed.append("unreadable_file")
    return confirmed, suspected


def _check_image_structure(path: Path, expected_ext: str) -> tuple[list[str], list[str]]:
    confirmed: list[str] = []
    suspected: list[str] = []
    try:
        with path.open("rb") as fh:
            head = fh.read(32)
        if expected_ext == "png":
            if not head.startswith(b"\x89PNG\r\n\x1a\n") or len(head) < 24:
                confirmed.append("invalid_png_header")
            else:
                width, height = struct.unpack(">II", head[16:24])
                if width == 0 or height == 0:
                    confirmed.append("zero_image_dimension")
        elif expected_ext in {"jpg", "jpeg"}:
            if not head.startswith(b"\xff\xd8\xff"):
                confirmed.append("invalid_jpeg_header")
            else:
                with path.open("rb") as fh:
                    fh.seek(max(0, path.stat().st_size - 16))
                    tail = fh.read(16)
                if b"\xff\xd9" not in tail:
                    suspected.append("missing_jpeg_eoi_marker")
    except OSError:
        confirmed.append("unreadable_file")
    return confirmed, suspected


def _check_ole_structure(path: Path) -> tuple[list[str], list[str]]:
    confirmed: list[str] = []
    suspected: list[str] = []
    try:
        with path.open("rb") as fh:
            head = fh.read(8)
        if not head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
            confirmed.append("invalid_ole_header")
    except OSError:
        confirmed.append("unreadable_file")
    return confirmed, suspected


def _check_archive_safety(path: Path) -> tuple[list[str], list[str]]:
    confirmed: list[str] = []
    suspected: list[str] = []
    try:
        with zipfile.ZipFile(path, "r") as zf:
            infos = zf.infolist()
            for info in infos:
                if ".." in info.filename.replace("\\", "/").split("/") or info.filename.startswith(("/", "\\")):
                    confirmed.append("unsafe_archive_path_traversal")
                    break
            total_uncomp = sum(i.file_size for i in infos)
            total_comp = max(1, sum(i.compress_size for i in infos))
            if total_uncomp / total_comp > 100 and total_uncomp > 50 * 1024 * 1024:
                suspected.append("high_compression_ratio_zip_bomb_risk")
    except (zipfile.BadZipFile, OSError):
        suspected.append("unreadable_or_non_zip_archive")
    return confirmed, suspected


def _classify_eligibility(
    entry: dict[str, Any],
    accessible: bool,
    confirmed: list[str],
    suspected: list[str],
    in_test_dup_group: bool,
) -> ExtractionEligibility:
    doc_type = entry["document_type"]
    val_status = entry["validation_status"]
    ext = entry["original_extension"].lower()

    if not entry["is_canonical"]:
        return "duplicate_excluded"
    if doc_type in {"cover_letter", "job_description", "invoice", "non_resume_other"}:
        return "non_resume_excluded"
    if not accessible or val_status in {"empty_file", "corrupt_suspect", "read_error"}:
        return "invalid_document"
    if any(i in confirmed for i in ("missing_pdf_header", "missing_content_types_xml", "missing_word_document_xml", "bad_zip_container", "invalid_png_header", "invalid_jpeg_header", "invalid_ole_header", "zero_image_dimension")):
        return "invalid_document"
    if val_status == "password_protected_suspect" or "pdf_encrypt_marker_detected" in suspected:
        return "password_protected"
    if val_status in {"suspicious_file", "extension_mismatch", "archive_not_extracted"} or doc_type == "uncertain" or "macro_payload_detected" in confirmed:
        return "review_required"
    if val_status in {"unsupported_format", "deferred_or_unsupported"} or ext in {"xls", "xlsx"}:
        return "deferred_format"
    if entry.get("existing_test_set_designation") or in_test_dup_group:
        return "designated_test_only"
    if suspected:
        return "review_required"
    return "eligible_for_extraction"


def run_phase_2b_audit(
    dataset_root: Path,
    manifest_entries: list[dict[str, Any]],
    max_file_size_mb: int = DEFAULT_MAX_FILE_SIZE_MB,
) -> dict[str, Any]:
    """Run full Phase 2B read-only structural validation & leakage audit."""
    max_bytes = max_file_size_mb * 1024 * 1024
    start = time.perf_counter()

    # Identify exact duplicate groups touching designated test sets
    dup_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for e in manifest_entries:
        if e.get("duplicate_group_id"):
            dup_groups[e["duplicate_group_id"]].append(e)

    test_linked_groups = {
        gid
        for gid, items in dup_groups.items()
        if any(i.get("existing_test_set_designation") for i in items)
    }

    records: list[ExtractionEligibilityRecord] = []
    confirmed_counter: Counter[str] = Counter()
    suspected_counter: Counter[str] = Counter()

    with ProcessTreeMemoryMonitor(interval_sec=0.05) as mem:
        for e in manifest_entries:
            fpath = dataset_root / e["destination_relative_path"]
            accessible = fpath.is_file()
            confirmed: list[str] = []
            suspected: list[str] = []
            ext = e["original_extension"].lower()
            size = e["file_size_bytes"]
            is_oversized = size > max_bytes

            if not accessible:
                confirmed.append("destination_file_missing")
            elif size == 0:
                confirmed.append("empty_file")
            elif e["validation_status"] == "suspicious_file":
                confirmed.append("suspicious_extension_or_macro")
            elif e["validation_status"] == "archive_not_extracted":
                c, s = _check_archive_safety(fpath)
                confirmed.extend(c)
                suspected.extend(s)
            elif e["detected_format"] == "pdf":
                c, s = _check_pdf_structure(fpath, size)
                confirmed.extend(c)
                suspected.extend(s)
            elif e["detected_format"] == "docx":
                c, s = _check_docx_structure(fpath)
                confirmed.extend(c)
                suspected.extend(s)
            elif e["detected_format"] in {"png", "jpeg"}:
                c, s = _check_image_structure(fpath, ext if ext in {"png", "jpg", "jpeg"} else e["detected_format"])
                confirmed.extend(c)
                suspected.extend(s)
            elif e["detected_format"] == "ole_compound" and ext == "doc":
                c, s = _check_ole_structure(fpath)
                confirmed.extend(c)
                suspected.extend(s)

            if is_oversized:
                suspected.append("oversized_file")

            for c_issue in confirmed:
                confirmed_counter[c_issue] += 1
            for s_issue in suspected:
                suspected_counter[s_issue] += 1

            in_test_group = e.get("duplicate_group_id") in test_linked_groups
            eligibility = _classify_eligibility(e, accessible, confirmed, suspected, in_test_group)

            if not confirmed and not suspected:
                struct_status = "structural_ok_preliminary"
            elif confirmed:
                struct_status = "confirmed_issue"
            else:
                struct_status = "suspected_issue"

            # Training eligibility stays strictly locked during Phase 2B
            if in_test_group or e.get("existing_test_set_designation"):
                train_elig = "excluded_test_leakage_risk"
            elif eligibility == "non_resume_excluded":
                train_elig = "excluded_non_resume"
            elif eligibility == "duplicate_excluded":
                train_elig = "excluded_duplicate"
            elif eligibility == "invalid_document":
                train_elig = "excluded_invalid"
            elif eligibility == "deferred_format":
                train_elig = "excluded_deferred_format"
            elif eligibility == "password_protected":
                train_elig = "blocked_password_protected"
            elif eligibility == "review_required":
                train_elig = "blocked_review_required"
            else:
                train_elig = "pending_review"

            records.append(
                ExtractionEligibilityRecord(
                    document_id=e["document_id"],
                    destination_relative_path=e["destination_relative_path"],
                    original_extension=e["original_extension"],
                    detected_format=e["detected_format"],
                    file_size_bytes=size,
                    accessible=accessible,
                    structural_status=struct_status,
                    confirmed_issues=confirmed,
                    suspected_issues=suspected,
                    is_oversized=is_oversized,
                    is_canonical=e["is_canonical"],
                    duplicate_group_id=e.get("duplicate_group_id"),
                    in_test_linked_duplicate_group=in_test_group,
                    existing_test_set_designation=e.get("existing_test_set_designation"),
                    proposed_language=e["proposed_language"],
                    language_verified=False,
                    extraction_eligibility=eligibility,
                    training_eligibility=train_elig,
                    authorization_status="pending_verification",
                    notes=e.get("review_reason"),
                )
            )

    elapsed = time.perf_counter() - start
    elig_counts = Counter(r.extraction_eligibility for r in records)
    train_counts = Counter(r.training_eligibility for r in records)
    struct_counts = Counter(r.structural_status for r in records)

    # Cross-format / conversion-hint metadata tracking (unverified until text extraction)
    conversion_tagged = Counter()
    for e in manifest_entries:
        for tag in e.get("test_case_tags", []):
            if tag.startswith("converted_to_"):
                conversion_tagged[tag] += 1

    # Format readiness counts for canonical resume candidates
    format_counts = Counter(
        r.original_extension.lower()
        for r in records
        if r.is_canonical and r.extraction_eligibility in {"eligible_for_extraction", "designated_test_only"}
    )
    format_readiness = {}
    for fmt, meta in FORMAT_REQUIREMENTS.items():
        format_readiness[fmt.upper()] = {
            **meta,
            "eligible_or_test_count": format_counts.get(fmt, 0),
        }

    # Source provenance summary (no candidate PII)
    source_cats = Counter(e["original_folder_category"] for e in manifest_entries)
    provenance = {
        "known_dataset_root": "Resumes-20261219T160504Z-1-001/Resumes",
        "organized_dataset_root": str(dataset_root),
        "known_license": "unknown",
        "permission_model_training": "pending_verification",
        "permission_internal_evaluation": "pending_verification",
        "permission_redistribution": "pending_verification",
        "authorization_status": "pending_verification",
        "manual_verification_required": [
            "Confirm legal authorization and PII usage rights for internal candidate resume folders.",
            "Confirm source license for multilingual/public resume subsets.",
            "Verify whether non-resume documents may be retained for negative testing.",
        ],
        "original_top_level_folder_counts": dict(source_cats.most_common()),
    }

    leakage = {
        "exact_duplicate_groups_total": len(dup_groups),
        "exact_duplicate_extra_copies": sum(1 for r in records if not r.is_canonical),
        "test_linked_duplicate_groups": len(test_linked_groups),
        "files_in_test_linked_duplicate_groups": sum(len(dup_groups[g]) for g in test_linked_groups),
        "test_linked_group_ids": sorted(test_linked_groups),
        "designated_test_only_canonical": elig_counts.get("designated_test_only", 0),
        "conversion_metadata_tags_unverified": dict(conversion_tagged),
        "semantic_duplicates_note": "Cross-format and near-duplicate semantic checks are deferred until Phase 3/4 text extraction.",
    }

    perf = {
        "elapsed_seconds": round(elapsed, 3),
        "files_audited": len(records),
        "files_per_second": round(len(records) / max(elapsed, 1e-6), 2),
        "peak_python_rss_mb": round(mem.peak_self_rss_bytes / (1024**2), 2),
        "peak_children_rss_mb": round(mem.peak_children_rss_bytes / (1024**2), 2),
        "peak_process_tree_rss_mb": round(mem.peak_tree_rss_bytes / (1024**2), 2),
        "memory_samples_collected": mem.sample_count,
        "measurement_note": "Measured in-process via psutil.Process(os.getpid()) + recursive children (fixes Phase 2A venv-launcher measurement).",
        "hardware_target_ram_gb": 8,
    }

    summary = {
        "total_files_audited": len(records),
        "canonical_resume_candidates": sum(
            1 for e in manifest_entries if e["is_canonical"] and e["document_type"] == "resume" and e["validation_status"] == "signature_ok"
        ),
        "extraction_eligibility_counts": dict(elig_counts.most_common()),
        "training_eligibility_counts": dict(train_counts.most_common()),
        "structural_status_counts": dict(struct_counts.most_common()),
        "confirmed_issue_counts": dict(confirmed_counter.most_common()),
        "suspected_issue_counts": dict(suspected_counter.most_common()),
        "oversized_files_count": sum(1 for r in records if r.is_oversized),
        "oversized_threshold_mb": max_file_size_mb,
        "language_verified_count": sum(1 for r in records if r.language_verified),
        "note_on_language": "All language labels remain preliminary; content-based FastText verification occurs in Phase 4.",
        "note_on_counts": "confirmed_issue_counts and suspected_issue_counts are overlapping flags; extraction_eligibility_counts are mutually exclusive and sum to total_files_audited.",
    }

    return {
        "summary": summary,
        "records": records,
        "provenance": provenance,
        "leakage": leakage,
        "format_readiness": format_readiness,
        "performance": perf,
    }


def write_phase_2b_reports(result: dict[str, Any], metadata_dir: Path) -> None:
    """Write all 7 Phase 2B reports into Git-ignored Dataset/_Metadata/ without altering dataset_manifest.jsonl."""
    metadata_dir.mkdir(parents=True, exist_ok=True)
    summary = result["summary"]
    records: list[ExtractionEligibilityRecord] = result["records"]

    (metadata_dir / "dataset_validation_report.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    with (metadata_dir / "extraction_eligibility.jsonl").open("w", encoding="utf-8") as fh:
        for r in records:
            fh.write(json.dumps(r.model_dump(), ensure_ascii=False) + "\n")
    (metadata_dir / "dataset_provenance.json").write_text(
        json.dumps(result["provenance"], indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (metadata_dir / "leakage_risk_report.json").write_text(
        json.dumps(result["leakage"], indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (metadata_dir / "format_readiness_report.json").write_text(
        json.dumps(result["format_readiness"], indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (metadata_dir / "validation_performance.json").write_text(
        json.dumps(result["performance"], indent=2, ensure_ascii=False), encoding="utf-8"
    )

    lines = [
        "# ResumeParsec — Phase 2B Validation & Audit Report",
        "",
        f"- **Total files audited:** {summary['total_files_audited']}",
        f"- **Canonical resume candidates:** {summary['canonical_resume_candidates']}",
        f"- **Oversized files (> {summary['oversized_threshold_mb']} MB):** {summary['oversized_files_count']}",
        f"- **Language-verified files:** {summary['language_verified_count']} *(content verification deferred to Phase 4)*",
        "",
        "## Mutually Exclusive Extraction Eligibility",
    ]
    for k, v in summary["extraction_eligibility_counts"].items():
        lines.append(f"- `{k}`: {v}")
    lines.append("\n## Training Eligibility (Locked Pending Verification)")
    for k, v in summary["training_eligibility_counts"].items():
        lines.append(f"- `{k}`: {v}")
    lines.append("\n## Performance")
    perf = result["performance"]
    lines.append(f"- Elapsed: **{perf['elapsed_seconds']} s** ({perf['files_per_second']} files/s)")
    lines.append(f"- Peak Python RSS: **{perf['peak_python_rss_mb']} MB**")
    lines.append(f"- Peak process-tree RSS: **{perf['peak_process_tree_rss_mb']} MB**")
    (metadata_dir / "dataset_validation_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
