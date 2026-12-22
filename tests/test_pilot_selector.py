"""Synthetic unit tests for Phase 2C deterministic pilot selection."""

from __future__ import annotations

import sys

PROJECT_ROOT = __import__("pathlib").Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.ingestion.pilot_selector import select_pilot_dataset, write_pilot_reports  # noqa: E402


def _make_pair(
    doc_id: str,
    ext: str,
    sha: str,
    lang: str = "English",
    size: int = 100_000,
    is_canonical: bool = True,
    eligibility: str = "eligible_for_extraction",
    in_test_group: bool = False,
    test_desig: str | None = None,
    folder: str = "English",
) -> tuple[dict, dict]:
    m = {
        "document_id": doc_id,
        "original_relative_path": f"{folder}/{doc_id}.{ext}",
        "destination_relative_path": f"{lang}/{ext.upper()}/{doc_id}.{ext}",
        "original_extension": ext,
        "detected_format": ext,
        "file_size_bytes": size,
        "sha256": sha,
        "proposed_language": lang,
        "is_canonical": is_canonical,
        "duplicate_group_id": None,
        "original_folder_category": folder,
        "job_role_hint": None,
        "test_case_tags": [],
        "existing_test_set_designation": test_desig,
    }
    e = {
        "document_id": doc_id,
        "extraction_eligibility": eligibility,
        "authorization_status": "pending_verification",
        "in_test_linked_duplicate_group": in_test_group,
    }
    return m, e


def _base_config(quotas: dict[str, int], seed: int = 42) -> dict:
    return {
        "random_seed": seed,
        "format_quotas": quotas,
        "language_priority": {"english_share_target": 0.5, "unknown_share_target": 0.35, "other_share_target": 0.15},
        "expected_extraction_methods": {"pdf": "pymupdf_or_paddleocr_conditional", "docx": "python_docx", "txt": "stdlib"},
        "benchmark_plan": {"hardware_target": "8 GB RAM, CPU-only"},
    }


def test_deterministic_selection_and_format_distribution() -> None:
    pairs = [
        _make_pair(f"p{i}", "pdf", f"sha_p{i}", lang="English" if i < 4 else "Unknown_Language", size=50_000 * (i + 1))
        for i in range(6)
    ] + [_make_pair(f"d{i}", "docx", f"sha_d{i}", lang="French") for i in range(3)]
    manifests = [p[0] for p in pairs]
    eligs = [p[1] for p in pairs]
    cfg = _base_config({"pdf": 4, "docx": 2})

    r1 = select_pilot_dataset(manifests, eligs, cfg)
    r2 = select_pilot_dataset(manifests, eligs, cfg)
    assert [e.document_id for e in r1["entries"]] == [e.document_id for e in r2["entries"]]
    assert r1["summary"]["format_distribution"] == {"DOCX": 2, "PDF": 4}
    assert r1["summary"]["total_pilot_selected"] == 6


def test_excludes_duplicates_test_groups_invalid_and_insufficient_quota() -> None:
    pairs = [
        _make_pair("ok1", "pdf", "sha_ok1"),
        _make_pair("dup1", "pdf", "sha_dup1", is_canonical=False, eligibility="duplicate_excluded"),
        _make_pair("tst1", "pdf", "sha_tst1", test_desig="test_resumes_40", eligibility="designated_test_only"),
        _make_pair("leak1", "pdf", "sha_leak1", in_test_group=True, eligibility="eligible_for_extraction"),
        _make_pair("inv1", "pdf", "sha_inv1", eligibility="invalid_document"),
        _make_pair("pwd1", "pdf", "sha_pwd1", eligibility="password_protected"),
        _make_pair("non1", "pdf", "sha_non1", eligibility="non_resume_excluded"),
    ]
    manifests = [p[0] for p in pairs]
    eligs = [p[1] for p in pairs]
    cfg = _base_config({"pdf": 3, "txt": 2})

    res = select_pilot_dataset(manifests, eligs, cfg)
    ids = [e.document_id for e in res["entries"]]
    assert ids == ["ok1"]
    assert res["summary"]["format_deviations"]["PDF"]["selected"] == 1
    assert res["summary"]["format_deviations"]["TXT"]["selected"] == 0
    assert res["entries"][0].authorization_status == "pending_verification"
    assert res["entries"][0].pilot_processing_status == "pending_authorization"
    assert res["entries"][0].language_verified is False


def test_pilot_reports_written(tmp_path) -> None:
    pairs = [_make_pair("ok1", "pdf", "sha_ok1")]
    res = select_pilot_dataset([pairs[0][0]], [pairs[0][1]], _base_config({"pdf": 1}))
    write_pilot_reports(res, tmp_path)
    expected = {
        "pilot_manifest.jsonl",
        "pilot_selection_report.json",
        "pilot_selection_report.md",
        "pilot_format_distribution.json",
        "pilot_language_distribution.json",
        "pilot_exclusion_report.json",
        "pilot_benchmark_plan.json",
    }
    assert expected.issubset({p.name for p in tmp_path.iterdir()})
