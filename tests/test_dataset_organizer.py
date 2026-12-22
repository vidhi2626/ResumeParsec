"""Synthetic integration tests for Phase 2A dataset organizer."""

from __future__ import annotations

import sys
import zipfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.ingestion.dataset_organizer import (  # noqa: E402
    apply_organization_plan,
    build_organization_plan,
    compute_statistics,
    write_reports,
)
from src.ingestion.duplicate_detector import compute_sha256  # noqa: E402


def _make_fake_docx(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("word/document.xml", f"<w:document>{body}</w:document>")


def _build_synthetic_dataset(src: Path) -> None:
    # 1. Valid English PDF
    f1 = src / "English" / "resume.pdf"
    f1.parent.mkdir(parents=True, exist_ok=True)
    f1.write_bytes(b"%PDF-1.4\nEnglish candidate resume content\n")

    # 2. Filename collision with different content
    f2 = src / "Test_Resumes_40" / "English" / "resume.pdf"
    f2.parent.mkdir(parents=True, exist_ok=True)
    f2.write_bytes(b"%PDF-1.4\nDifferent English resume content\n")

    # 3. Exact duplicate of #1
    f3 = src / "Candidates_Resumes" / "copy_of_resume.pdf"
    f3.parent.mkdir(parents=True, exist_ok=True)
    f3.write_bytes(b"%PDF-1.4\nEnglish candidate resume content\n")

    # 4. Valid French DOCX
    _make_fake_docx(src / "French" / "cv_fr.docx", "CV Francais")

    # 5. JPG vs JPEG kept separate
    j1 = src / "English" / "scan1.jpg"
    j1.write_bytes(b"\xff\xd8\xff\xe0jpgdata")
    j2 = src / "English" / "scan2.jpeg"
    j2.write_bytes(b"\xff\xd8\xff\xe0jpegdata")

    # 6. Non-resume cover letter & invoice
    cl = src / "Cover letters" / "letter.pdf"
    cl.parent.mkdir(parents=True, exist_ok=True)
    cl.write_bytes(b"%PDF-1.4\nCover letter\n")

    inv = src / "Invoice" / "inv1.pdf"
    inv.parent.mkdir(parents=True, exist_ok=True)
    inv.write_bytes(b"%PDF-1.4\nInvoice\n")

    # 7. Uncertain Job Board document
    jb = src / "Job Board" / "item.pdf"
    jb.parent.mkdir(parents=True, exist_ok=True)
    jb.write_bytes(b"%PDF-1.4\nJob board item\n")

    # 8. Empty file
    empty = src / "English" / "empty.pdf"
    empty.write_bytes(b"")

    # 9. Extension mismatch (PNG bytes named .pdf)
    mismatch = src / "English" / "fake.pdf"
    mismatch.write_bytes(b"\x89PNG\r\n\x1a\nfake")

    # 10. Suspicious macro file
    macro = src / "English" / "macro.docm"
    macro.write_bytes(b"PK\x03\x04dummy")


def test_dry_run_does_not_modify_source_or_copy(tmp_path: Path) -> None:
    src = tmp_path / "Resumes"
    dst = tmp_path / "Dataset"
    _build_synthetic_dataset(src)

    entries = build_organization_plan(src, dst)
    assert len(entries) == 12
    assert not dst.exists()

    # Check manifest covers duplicates, collisions, non-resumes, uncertain, mismatches, empty, macro
    by_orig = {e.original_relative_path: e for e in entries}
    # Exactly one of the two identical files is canonical; the other goes to Duplicate_Files
    e_eng = by_orig["English/resume.pdf"]
    e_dup = by_orig["Candidates_Resumes/copy_of_resume.pdf"]
    assert e_eng.duplicate_group_id == e_dup.duplicate_group_id is not None
    assert (e_eng.is_canonical, e_dup.is_canonical) in {(True, False), (False, True)}
    dup_entry = e_dup if not e_dup.is_canonical else e_eng
    assert dup_entry.destination_relative_path.startswith("_Review/Duplicate_Files/PDF/")
    assert by_orig["Test_Resumes_40/English/resume.pdf"].destination_relative_path.startswith("English/PDF/resume")
    assert by_orig["Test_Resumes_40/English/resume.pdf"].existing_test_set_designation == "test_resumes_40"
    assert by_orig["English/scan1.jpg"].destination_relative_path.startswith("English/JPG/")
    assert by_orig["English/scan2.jpeg"].destination_relative_path.startswith("English/JPEG/")
    assert by_orig["Cover letters/letter.pdf"].destination_relative_path.startswith("_Non_Resume/Cover_Letters/PDF/")
    assert by_orig["Invoice/inv1.pdf"].destination_relative_path.startswith("_Non_Resume/Invoices/PDF/")
    assert by_orig["Job Board/item.pdf"].destination_relative_path.startswith("_Review/Uncertain_Documents/PDF/")
    assert by_orig["English/empty.pdf"].destination_relative_path.startswith("_Review/Empty_Files/PDF/")
    assert by_orig["English/fake.pdf"].destination_relative_path.startswith("_Review/Extension_Mismatch/PDF/")
    assert by_orig["English/macro.docm"].destination_relative_path.startswith("_Review/Suspicious_Files/DOCM/")


def test_apply_copies_verifies_sha_and_is_idempotent(tmp_path: Path) -> None:
    src = tmp_path / "Resumes"
    dst = tmp_path / "Dataset"
    _build_synthetic_dataset(src)

    plan = build_organization_plan(src, dst)
    first = apply_organization_plan(plan, src, dst)
    assert all(e.organization_status == "copied" for e in first)
    assert len(first) == 12

    # Verify source untouched and destination hashes match
    for e in first:
        src_file = src / e.original_relative_path
        dst_file = dst / e.destination_relative_path
        assert src_file.is_file()
        assert dst_file.is_file()
        assert compute_sha256(src_file) == compute_sha256(dst_file) == e.sha256

    # Second run must skip existing files idempotently
    second = apply_organization_plan(plan, src, dst)
    assert all(e.organization_status == "skipped_existing" for e in second)

    # Verify report generation writes all 9 required artifacts
    stats = compute_statistics(second)
    meta = dst / "_Metadata"
    write_reports(second, stats, meta, mode="apply")
    expected_reports = {
        "dataset_manifest.jsonl",
        "dataset_inventory.csv",
        "original_path_mapping.csv",
        "language_report.json",
        "extension_report.json",
        "duplicate_report.json",
        "non_resume_report.json",
        "review_required.json",
        "organization_report.md",
    }
    assert expected_reports.issubset({p.name for p in meta.iterdir()})
