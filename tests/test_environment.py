"""Phase 1 smoke tests for project structure, config, and environment detection."""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.check_environment import (  # noqa: E402
    REQUIRED_DIRS,
    collect_environment_report,
    load_project_config,
)


def test_python_version_is_3_11() -> None:
    assert (sys.version_info.major, sys.version_info.minor) == (3, 11)


def test_running_in_virtual_environment() -> None:
    assert sys.prefix != sys.base_prefix


def test_required_directories_exist() -> None:
    missing = [d for d in REQUIRED_DIRS if not (PROJECT_ROOT / d).is_dir()]
    assert missing == [], f"Missing required directories: {missing}"


def test_project_config_loads_and_matches_decisions() -> None:
    cfg = load_project_config()
    assert cfg["project"]["name"] == "ResumeParsec"
    assert cfg["project"]["initial_language"] == "en"
    assert cfg["hardware_target"]["ram_gb"] == 8
    assert cfg["hardware_target"]["mode"] == "cpu"
    assert cfg["hardware_target"]["offline_inference_required"] is True
    assert cfg["performance_targets"]["e2e_latency_p50_seconds"] == 5.0
    assert cfg["performance_targets"]["e2e_latency_p95_seconds"] == 10.0
    assert cfg["performance_targets"]["entity_f1_min"] == 0.95
    assert cfg["performance_targets"]["contact_exact_match_min"] == 0.98
    assert cfg["ocr"]["primary_engine"] == "paddleocr"
    assert cfg["ocr"]["det_model_name"] == "PP-OCRv5_mobile_det"
    assert cfg["ocr"]["rec_model_name"] == "en_PP-OCRv5_mobile_rec"
    assert cfg["nlp"]["primary_model"] == "FacebookAI/xlm-roberta-base"
    assert cfg["splits"]["train"] == 0.70
    assert cfg["splits"]["val"] == 0.15
    assert cfg["splits"]["test"] == 0.15


def test_environment_report_structure() -> None:
    report = collect_environment_report(PROJECT_ROOT)
    assert report["python"]["major_minor"] == "3.11"
    assert report["memory"]["total_gb"] > 0
    assert report["disk"]["free_gb"] > 0
    assert report["project"]["structure_valid"] is True
    assert "git" in report["tools"]
    assert "gpu" in report


def test_gitignore_protects_sensitive_paths() -> None:
    content = (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8")
    for pattern in [
        "data/raw/",
        "data/extracted/",
        "data/processed/",
        "data/annotations/",
        "data/splits/",
        ".venv-*/",
        "models/",
        "*.sqlite",
        "*.onnx",
        ".env",
        "*.parquet",
        "*.arrow",
    ]:
        assert pattern in content, f"Missing .gitignore rule: {pattern}"
