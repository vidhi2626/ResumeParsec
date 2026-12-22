"""Independent unit tests for Phase 2B structural validation, eligibility, and leakage audit."""

from __future__ import annotations

import sys
import zipfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.ingestion.dataset_organizer import apply_organization_plan, build_organization_plan  # noqa: E402
from src.ingestion.dataset_validator import run_phase_2b_audit, write_phase_2b_reports  # noqa: E402


def _make_valid_docx(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("word/document.xml", "<w:document/>")


def _audit_tree(src: Path, dst: Path) -> dict:
    plan = build_organization_plan(src, dst)
    applied = apply_organization_plan(plan, src, dst)
    return run_phase_2b_audit(dst, [e.model_dump() for e in applied], max_file_size_mb=15)


def test_valid_pdf_and_docx_are_eligible_and_pending_review(tmp_path: Path) -> None:
    src, dst = tmp_path / "Resumes", tmp_path / "Dataset"
    pdf = src / "English" / "good.pdf"
    pdf.parent.mkdir(parents=True, exist_ok=True)
    pdf.write_bytes(b"%PDF-1.4\nhello world\n%%EOF\n")
    _make_valid_docx(src / "English" / "good.docx")

    result = _audit_tree(src, dst)
    by_name = {Path(r.destination_relative_path).name: r for r in result["records"]}
    assert by_name["good.pdf"].extraction_eligibility == "eligible_for_extraction"
    assert by_name["good.pdf"].training_eligibility == "pending_review"
    assert by_name["good.docx"].extraction_eligibility == "eligible_for_extraction"
    assert by_name["good.docx"].training_eligibility == "pending_review"


def test_incomplete_docx_and_empty_file_are_invalid(tmp_path: Path) -> None:
    src, dst = tmp_path / "Resumes", tmp_path / "Dataset"
    bad_docx = src / "English" / "bad.docx"
    bad_docx.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(bad_docx, "w") as zf:
        zf.writestr("word/document.xml", "<w:document/>")
    (src / "English" / "empty.pdf").write_bytes(b"")

    result = _audit_tree(src, dst)
    by_name = {Path(r.destination_relative_path).name: r for r in result["records"]}
    assert by_name["bad.docx"].extraction_eligibility == "invalid_document"
    assert by_name["bad.docx"].training_eligibility == "excluded_invalid"
    assert by_name["empty.pdf"].extraction_eligibility == "invalid_document"
    assert by_name["empty.pdf"].training_eligibility == "excluded_invalid"


def test_password_protected_pdf_is_blocked(tmp_path: Path) -> None:
    src, dst = tmp_path / "Resumes", tmp_path / "Dataset"
    enc = src / "English" / "locked.pdf"
    enc.parent.mkdir(parents=True, exist_ok=True)
    enc.write_bytes(b"%PDF-1.4\n/Encrypt 1 0 R\n%%EOF\n")

    result = _audit_tree(src, dst)
    rec = result["records"][0]
    assert rec.extraction_eligibility == "password_protected"
    assert rec.training_eligibility == "blocked_password_protected"


def test_deferred_format_is_not_pending_review(tmp_path: Path) -> None:
    src, dst = tmp_path / "Resumes", tmp_path / "Dataset"
    p_xlsx = src / "English" / "sheet.xlsx"
    p_xlsx.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(p_xlsx, "w") as zf:
        zf.writestr("xl/workbook.xml", "<workbook/>")

    result = _audit_tree(src, dst)
    rec = result["records"][0]
    assert rec.extraction_eligibility == "deferred_format"
    assert rec.training_eligibility == "excluded_deferred_format"


def test_archive_path_traversal_and_suspicious_blocked(tmp_path: Path) -> None:
    src, dst = tmp_path / "Resumes", tmp_path / "Dataset"
    zpath = src / "English" / "unsafe.zip"
    zpath.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zpath, "w") as zf:
        zf.writestr("../evil.txt", "payload")
    (src / "English" / "macro.docm").write_bytes(b"PK\x03\x04dummy")

    result = _audit_tree(src, dst)
    by_name = {Path(r.destination_relative_path).name: r for r in result["records"]}
    assert "unsafe_archive_path_traversal" in by_name["unsafe.zip"].confirmed_issues
    assert by_name["unsafe.zip"].extraction_eligibility == "review_required"
    assert by_name["unsafe.zip"].training_eligibility == "blocked_review_required"
    assert by_name["macro.docm"].extraction_eligibility == "review_required"
    assert by_name["macro.docm"].training_eligibility == "blocked_review_required"


def test_test_linked_duplicate_precedence_and_non_resume_exclusion(tmp_path: Path) -> None:
    src, dst = tmp_path / "Resumes", tmp_path / "Dataset"
    p_test = src / "Test_Resumes_40" / "shared.pdf"
    p_test.parent.mkdir(parents=True, exist_ok=True)
    p_test.write_bytes(b"%PDF-1.4\nshared test resume\n%%EOF\n")
    p_leak = src / "English" / "shared_copy.pdf"
    p_leak.parent.mkdir(parents=True, exist_ok=True)
    p_leak.write_bytes(b"%PDF-1.4\nshared test resume\n%%EOF\n")
    p_cl = src / "Cover letters" / "cl.pdf"
    p_cl.parent.mkdir(parents=True, exist_ok=True)
    p_cl.write_bytes(b"%PDF-1.4\ncover letter\n%%EOF\n")

    result = _audit_tree(src, dst)
    assert result["leakage"]["test_linked_duplicate_groups"] == 1
    assert result["leakage"]["files_in_test_linked_duplicate_groups"] == 2
    for r in result["records"]:
        if r.in_test_linked_duplicate_group:
            assert r.training_eligibility == "excluded_test_leakage_risk"
        assert r.authorization_status == "pending_verification"
        assert r.language_verified is False
    cl = [r for r in result["records"] if Path(r.destination_relative_path).name == "cl.pdf"][0]
    assert cl.extraction_eligibility == "non_resume_excluded"
    assert cl.training_eligibility == "excluded_non_resume"


def test_manifest_reconciliation_and_reports_written(tmp_path: Path) -> None:
    src, dst = tmp_path / "Resumes", tmp_path / "Dataset"
    p_pdf = src / "English" / "one.pdf"
    p_pdf.parent.mkdir(parents=True, exist_ok=True)
    p_pdf.write_bytes(b"%PDF-1.4\none\n%%EOF\n")

    result = _audit_tree(src, dst)
    assert sum(result["summary"]["extraction_eligibility_counts"].values()) == 1
    assert result["performance"]["peak_python_rss_mb"] > 0
    assert result["performance"]["peak_process_tree_rss_mb"] >= result["performance"]["peak_python_rss_mb"]

    meta = dst / "_Metadata"
    write_phase_2b_reports(result, meta)
    expected = {
        "dataset_validation_report.json",
        "dataset_validation_report.md",
        "extraction_eligibility.jsonl",
        "dataset_provenance.json",
        "leakage_risk_report.json",
        "format_readiness_report.json",
        "validation_performance.json",
    }
    assert expected.issubset({p.name for p in meta.iterdir()})
