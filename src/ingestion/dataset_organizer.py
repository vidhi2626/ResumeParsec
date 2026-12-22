"""Deterministic, resumable, idempotent dataset organizer for ResumeParsec Phase 2A.

Default mode is dry-run (read-only). Copying only occurs when apply=True.
Never deletes, moves, or overwrites source or destination files.
"""

from __future__ import annotations

import csv
import json
import re
import shutil
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from src.ingestion.document_classifier import (
    SUPPORTED_EXTENSIONS,
    classify_document_type,
    detect_file_format,
    extract_folder_metadata,
)
from src.ingestion.duplicate_detector import DuplicateTracker, compute_sha256
from src.ingestion.language_mapper import LanguageMapper
from src.schemas.dataset import DatasetManifestEntry

_INVALID_WIN_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def sanitize_filename(name: str, max_stem_len: int = 120) -> str:
    """Make filename safe for Windows paths while preserving extension."""
    path = Path(name)
    stem = _INVALID_WIN_CHARS.sub("_", path.stem).strip(" .")
    suffix = _INVALID_WIN_CHARS.sub("_", path.suffix)
    if not stem:
        stem = "file"
    if len(stem) > max_stem_len:
        stem = stem[:max_stem_len].rstrip(" .")
    return f"{stem}{suffix}"


def _ext_folder(ext: str) -> str:
    return ext.upper() if ext else "NO_EXTENSION"


def _compute_destination_dir(entry_info: dict[str, Any]) -> Path:
    """Determine relative target folder inside Dataset/."""
    val_status = entry_info["validation_status"]
    doc_type = entry_info["document_type"]
    ext_dir = _ext_folder(entry_info["original_extension"])
    lang = entry_info["proposed_language"]

    if not entry_info["is_canonical"]:
        return Path("_Review") / "Duplicate_Files" / ext_dir

    # Validation / safety issues take precedence over language folders.
    if val_status == "empty_file":
        return Path("_Review") / "Empty_Files" / ext_dir
    if val_status == "suspicious_file":
        return Path("_Review") / "Suspicious_Files" / ext_dir
    if val_status == "archive_not_extracted":
        return Path("_Review") / "Archives" / ext_dir
    if val_status == "password_protected_suspect":
        return Path("_Review") / "Password_Protected" / ext_dir
    if val_status == "extension_mismatch":
        return Path("_Review") / "Extension_Mismatch" / ext_dir
    if val_status in {"corrupt_suspect", "read_error"}:
        return Path("_Review") / "Invalid_Or_Corrupt" / ext_dir
    if val_status in {"unsupported_format", "deferred_or_unsupported"}:
        return Path("_Review") / "Unsupported_Formats" / ext_dir

    # Non-resume separation
    if doc_type == "cover_letter":
        return Path("_Non_Resume") / "Cover_Letters" / ext_dir
    if doc_type == "job_description":
        return Path("_Non_Resume") / "Job_Descriptions" / ext_dir
    if doc_type == "invoice":
        return Path("_Non_Resume") / "Invoices" / ext_dir
    if doc_type == "non_resume_other":
        return Path("_Non_Resume") / "Other" / ext_dir
    if doc_type == "uncertain":
        return Path("_Review") / "Uncertain_Documents" / ext_dir

    # Resumes organized by Language / EXT
    return Path(lang) / ext_dir


def _resolve_collision(
    dest_dir: Path,
    original_name: str,
    sha256: str,
    reserved_paths: set[str],
) -> tuple[str, str]:
    """Return unique (dest_filename, dest_relative_path) without overwriting."""
    safe_name = sanitize_filename(original_name)
    rel_candidate = (dest_dir / safe_name).as_posix()
    if rel_candidate.lower() not in reserved_paths:
        reserved_paths.add(rel_candidate.lower())
        return safe_name, rel_candidate

    p = Path(safe_name)
    short_hash = sha256[:8]
    unique_name = sanitize_filename(f"{p.stem}_{short_hash}{p.suffix}")
    rel_candidate = (dest_dir / unique_name).as_posix()
    counter = 1
    while rel_candidate.lower() in reserved_paths:
        unique_name = sanitize_filename(f"{p.stem}_{short_hash}_{counter}{p.suffix}")
        rel_candidate = (dest_dir / unique_name).as_posix()
        counter += 1
    reserved_paths.add(rel_candidate.lower())
    return unique_name, rel_candidate


def discover_source_files(source_dir: Path, dest_dir: Path) -> list[Path]:
    """Recursively list all files in source_dir while guaranteeing dest_dir exclusion."""
    src_resolved = source_dir.resolve()
    dst_resolved = dest_dir.resolve()
    if dst_resolved == src_resolved or src_resolved in dst_resolved.parents:
        raise ValueError(f"Destination '{dst_resolved}' must be outside source '{src_resolved}'.")

    files: list[Path] = []
    for path in sorted(src_resolved.rglob("*"), key=lambda p: p.as_posix().lower()):
        if path.is_file():
            resolved = path.resolve()
            if dst_resolved in resolved.parents:
                continue
            files.append(resolved)
    return files


def build_organization_plan(
    source_dir: Path,
    dest_dir: Path,
    mapper: LanguageMapper | None = None,
) -> list[DatasetManifestEntry]:
    """Scan source_dir (read-only) and return deterministic manifest plan."""
    src_resolved = source_dir.resolve()
    lang_mapper = mapper or LanguageMapper()
    dup_tracker = DuplicateTracker()
    reserved_paths: set[str] = set()

    files = discover_source_files(src_resolved, dest_dir)
    # First pass: compute hashes and detect duplicates deterministically.
    raw_items: list[dict[str, Any]] = []
    hash_counts: Counter[str] = Counter()

    for idx, fpath in enumerate(files, start=1):
        rel_path = fpath.relative_to(src_resolved)
        sha = compute_sha256(fpath)
        hash_counts[sha] += 1
        group_id, is_canonical = dup_tracker.register(sha, rel_path.as_posix())
        fmt = detect_file_format(fpath)
        dtype = classify_document_type(rel_path)
        lang = lang_mapper.infer(rel_path)
        folder_cat, role_hint, tags, test_desig = extract_folder_metadata(rel_path)

        review_reasons = [r for r in [fmt.review_reason, dtype.reason, lang.review_note] if r]
        if not is_canonical:
            review_reasons.insert(0, f"Exact duplicate of canonical file in {group_id}.")

        raw_items.append(
            {
                "document_id": f"doc_{idx:06d}",
                "original_relative_path": rel_path.as_posix(),
                "original_filename": fpath.name,
                "original_extension": fmt.original_extension,
                "detected_format": fmt.detected_format,
                "file_size_bytes": fpath.stat().st_size,
                "sha256": sha,
                "document_type": dtype.document_type,
                "document_type_status": dtype.status,
                "proposed_language": lang.proposed_language,
                "language_code": lang.language_code,
                "language_detection_method": lang.detection_method,
                "language_confidence": lang.confidence,
                "language_verified": lang.verified,
                "duplicate_group_id_raw": group_id,
                "is_canonical": is_canonical,
                "original_folder_category": folder_cat,
                "job_role_hint": role_hint,
                "test_case_tags": tags,
                "existing_test_set_designation": test_desig,
                "validation_status": fmt.validation_status,
                "review_reason": " | ".join(review_reasons) if review_reasons else None,
            }
        )

    entries: list[DatasetManifestEntry] = []
    for item in raw_items:
        dup_id = item["duplicate_group_id_raw"] if hash_counts[item["sha256"]] > 1 else None
        dest_dir_rel = _compute_destination_dir(item)
        dest_name, dest_rel = _resolve_collision(
            dest_dir_rel, item["original_filename"], item["sha256"], reserved_paths
        )

        eligibility = "pending_review"
        if item["document_type"] in {"cover_letter", "job_description", "invoice", "non_resume_other"}:
            eligibility = "excluded_non_resume"
        elif not item["is_canonical"]:
            eligibility = "excluded_duplicate"
        elif item["validation_status"] != "signature_ok":
            eligibility = "blocked_validation"
        elif item["existing_test_set_designation"] is not None:
            eligibility = "reserved_test_set"

        entries.append(
            DatasetManifestEntry(
                document_id=item["document_id"],
                original_relative_path=item["original_relative_path"],
                original_filename=item["original_filename"],
                destination_relative_path=dest_rel,
                destination_filename=dest_name,
                original_extension=item["original_extension"],
                detected_format=item["detected_format"],
                file_size_bytes=item["file_size_bytes"],
                sha256=item["sha256"],
                document_type=item["document_type"],
                document_type_status=item["document_type_status"],
                proposed_language=item["proposed_language"],
                language_code=item["language_code"],
                language_detection_method=item["language_detection_method"],
                language_confidence=item["language_confidence"],
                language_verified=item["language_verified"],
                duplicate_group_id=dup_id,
                is_canonical=item["is_canonical"],
                original_folder_category=item["original_folder_category"],
                job_role_hint=item["job_role_hint"],
                test_case_tags=item["test_case_tags"],
                existing_test_set_designation=item["existing_test_set_designation"],
                validation_status=item["validation_status"],
                authorization_status="pending_verification",
                training_eligibility=eligibility,
                review_reason=item["review_reason"],
                organization_status="planned",
            )
        )

    return entries


def apply_organization_plan(
    entries: list[DatasetManifestEntry],
    source_dir: Path,
    dest_dir: Path,
) -> list[DatasetManifestEntry]:
    """Copy files per plan (resumable, idempotent, SHA-256 verified)."""
    required_bytes = sum(e.file_size_bytes for e in entries)
    dest_dir.mkdir(parents=True, exist_ok=True)
    free_bytes = shutil.disk_usage(dest_dir).free
    if free_bytes < required_bytes * 1.1:
        raise RuntimeError(
            f"Insufficient disk space: required ~{required_bytes / (1024**2):.1f} MB, "
            f"available {free_bytes / (1024**2):.1f} MB."
        )

    updated: list[DatasetManifestEntry] = []
    for entry in entries:
        src = source_dir / entry.original_relative_path
        dst = dest_dir / entry.destination_relative_path
        dst.parent.mkdir(parents=True, exist_ok=True)

        if dst.exists():
            dst_sha = compute_sha256(dst)
            status = "skipped_existing" if dst_sha == entry.sha256 else "error"
            updated.append(entry.model_copy(update={"organization_status": status}))
            continue

        try:
            shutil.copy2(src, dst)
            dst_sha = compute_sha256(dst)
            if dst_sha != entry.sha256:
                raise IOError("SHA-256 mismatch after copy.")
            updated.append(entry.model_copy(update={"organization_status": "copied"}))
        except OSError:
            updated.append(entry.model_copy(update={"organization_status": "error"}))

    return updated


def compute_statistics(entries: list[DatasetManifestEntry]) -> dict[str, Any]:
    """Aggregate privacy-safe summary metrics (no filenames or candidate PII)."""
    lang_counts = Counter(e.proposed_language for e in entries if e.is_canonical and e.document_type == "resume" and e.validation_status == "signature_ok")
    all_lang_counts = Counter(e.proposed_language for e in entries)
    ext_counts = Counter(_ext_folder(e.original_extension) for e in entries)
    doc_type_counts = Counter(e.document_type for e in entries)
    val_counts = Counter(e.validation_status for e in entries)

    dup_groups: dict[str, list[str]] = defaultdict(list)
    for e in entries:
        if e.duplicate_group_id:
            dup_groups[e.duplicate_group_id].append(e.original_relative_path)

    total_bytes = sum(e.file_size_bytes for e in entries)
    canonical_bytes = sum(e.file_size_bytes for e in entries if e.is_canonical)
    folder_counts = Counter(Path(e.destination_relative_path).parts[0] for e in entries)

    return {
        "total_original_files": len(entries),
        "total_size_mb": round(total_bytes / (1024**2), 2),
        "canonical_size_mb": round(canonical_bytes / (1024**2), 2),
        "likely_resumes_total": doc_type_counts.get("resume", 0),
        "likely_resumes_canonical_valid": sum(
            1 for e in entries if e.document_type == "resume" and e.is_canonical and e.validation_status == "signature_ok"
        ),
        "non_resume_files": sum(
            doc_type_counts.get(k, 0) for k in ("cover_letter", "job_description", "invoice", "non_resume_other")
        ),
        "uncertain_documents": doc_type_counts.get("uncertain", 0),
        "exact_duplicate_groups": len(dup_groups),
        "exact_duplicate_extra_copies": sum(1 for e in entries if not e.is_canonical),
        "empty_files": val_counts.get("empty_file", 0),
        "invalid_or_corrupt_suspects": val_counts.get("corrupt_suspect", 0) + val_counts.get("read_error", 0),
        "extension_mismatches": val_counts.get("extension_mismatch", 0),
        "unsupported_or_deferred": val_counts.get("unsupported_format", 0) + val_counts.get("deferred_or_unsupported", 0),
        "archives_not_extracted": val_counts.get("archive_not_extracted", 0),
        "suspicious_files": val_counts.get("suspicious_file", 0),
        "password_protected_suspects": val_counts.get("password_protected_suspect", 0),
        "unknown_language_files": all_lang_counts.get("Unknown_Language", 0),
        "detected_language_categories": len(lang_counts),
        "language_counts_canonical_valid_resumes": dict(lang_counts.most_common()),
        "language_counts_all_files": dict(all_lang_counts.most_common()),
        "extension_counts": dict(ext_counts.most_common()),
        "validation_status_counts": dict(val_counts.most_common()),
        "document_type_counts": dict(doc_type_counts.most_common()),
        "destination_top_level_counts": dict(folder_counts.most_common()),
        "supported_extensions_configured": sorted(SUPPORTED_EXTENSIONS),
    }


def write_reports(
    entries: list[DatasetManifestEntry],
    stats: dict[str, Any],
    metadata_dir: Path,
    mode: str,
) -> None:
    """Write all required reports into the Git-ignored metadata directory."""
    metadata_dir.mkdir(parents=True, exist_ok=True)

    # 1. dataset_manifest.jsonl
    with (metadata_dir / "dataset_manifest.jsonl").open("w", encoding="utf-8") as fh:
        for e in entries:
            fh.write(json.dumps(e.model_dump(), ensure_ascii=False) + "\n")

    # 2. dataset_inventory.csv
    inv_fields = [
        "document_id", "original_extension", "detected_format", "file_size_bytes",
        "sha256", "document_type", "proposed_language", "language_code",
        "language_confidence", "is_canonical", "duplicate_group_id",
        "validation_status", "training_eligibility", "organization_status",
    ]
    with (metadata_dir / "dataset_inventory.csv").open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=inv_fields)
        writer.writeheader()
        for e in entries:
            row = e.model_dump()
            writer.writerow({k: row[k] for k in inv_fields})

    # 3. original_path_mapping.csv
    map_fields = ["document_id", "original_relative_path", "destination_relative_path", "original_folder_category", "job_role_hint", "test_case_tags"]
    with (metadata_dir / "original_path_mapping.csv").open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=map_fields)
        writer.writeheader()
        for e in entries:
            writer.writerow(
                {
                    "document_id": e.document_id,
                    "original_relative_path": e.original_relative_path,
                    "destination_relative_path": e.destination_relative_path,
                    "original_folder_category": e.original_folder_category,
                    "job_role_hint": e.job_role_hint or "",
                    "test_case_tags": ";".join(e.test_case_tags),
                }
            )

    # 4-8. JSON reports
    (metadata_dir / "language_report.json").write_text(
        json.dumps(
            {
                "detected_language_categories": stats["detected_language_categories"],
                "unknown_language_files": stats["unknown_language_files"],
                "canonical_valid_resumes": stats["language_counts_canonical_valid_resumes"],
                "all_files": stats["language_counts_all_files"],
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (metadata_dir / "extension_report.json").write_text(
        json.dumps(stats["extension_counts"], indent=2), encoding="utf-8"
    )
    dup_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for e in entries:
        if e.duplicate_group_id:
            dup_groups[e.duplicate_group_id].append(
                {
                    "document_id": e.document_id,
                    "is_canonical": e.is_canonical,
                    "original_relative_path": e.original_relative_path,
                    "destination_relative_path": e.destination_relative_path,
                }
            )
    (metadata_dir / "duplicate_report.json").write_text(
        json.dumps(
            {
                "exact_duplicate_groups": stats["exact_duplicate_groups"],
                "exact_duplicate_extra_copies": stats["exact_duplicate_extra_copies"],
                "groups": dict(dup_groups),
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    non_resumes = [
        e.model_dump(include={"document_id", "document_type", "document_type_status", "original_relative_path", "destination_relative_path", "review_reason"})
        for e in entries
        if e.document_type in {"cover_letter", "job_description", "invoice", "non_resume_other"}
    ]
    (metadata_dir / "non_resume_report.json").write_text(
        json.dumps({"count": len(non_resumes), "items": non_resumes}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    review_items = [
        e.model_dump(include={"document_id", "validation_status", "document_type", "proposed_language", "original_relative_path", "destination_relative_path", "review_reason"})
        for e in entries
        if e.validation_status != "signature_ok" or e.document_type == "uncertain" or e.review_reason
    ]
    (metadata_dir / "review_required.json").write_text(
        json.dumps({"count": len(review_items), "items": review_items}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )

    # 9. Privacy-safe organization_report.md (counts only, no PII/filenames)
    lines = [
        f"# ResumeParsec — Phase 2A Organization Report ({mode.upper()})",
        "",
        f"- **Total original files:** {stats['total_original_files']}",
        f"- **Total size (all copies):** {stats['total_size_mb']} MB",
        f"- **Canonical valid resumes:** {stats['likely_resumes_canonical_valid']}",
        f"- **Confirmed non-resume files:** {stats['non_resume_files']}",
        f"- **Uncertain documents:** {stats['uncertain_documents']}",
        f"- **Exact duplicate groups:** {stats['exact_duplicate_groups']} ({stats['exact_duplicate_extra_copies']} extra copies)",
        f"- **Empty files:** {stats['empty_files']}",
        f"- **Invalid/corrupt suspects:** {stats['invalid_or_corrupt_suspects']}",
        f"- **Extension mismatches:** {stats['extension_mismatches']}",
        f"- **Unsupported/deferred formats:** {stats['unsupported_or_deferred']}",
        f"- **Archives (not extracted):** {stats['archives_not_extracted']}",
        f"- **Suspicious/macro/executable files:** {stats['suspicious_files']}",
        f"- **Password-protected PDF suspects:** {stats['password_protected_suspects']}",
        f"- **Unknown-language files (all):** {stats['unknown_language_files']}",
        "",
        "## Canonical Valid Resumes by Proposed Language",
    ]
    for lang, cnt in stats["language_counts_canonical_valid_resumes"].items():
        lines.append(f"- `{lang}`: {cnt}")
    lines.append("\n## File Counts by Extension")
    for ext, cnt in stats["extension_counts"].items():
        lines.append(f"- `{ext}`: {cnt}")
    (metadata_dir / "organization_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
