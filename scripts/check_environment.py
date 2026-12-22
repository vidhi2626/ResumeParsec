"""Read-only environment inspection and verification utility for ResumeParsec."""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import psutil
import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = PROJECT_ROOT / "configs" / "project.yaml"

REQUIRED_DIRS = [
    "configs",
    "data/raw",
    "data/extracted",
    "data/processed",
    "data/annotations",
    "data/splits",
    "src/schemas",
    "src/ingestion",
    "src/extraction",
    "src/preprocessing",
    "src/annotation",
    "src/nlp",
    "src/training",
    "src/evaluation",
    "src/postprocessing",
    "src/database",
    "src/export",
    "src/api",
    "models/pretrained",
    "models/fine_tuned",
    "models/optimized",
    "scripts",
    "tests",
    "docs",
    "requirements",
]

STANDARD_TOOL_PATHS = {
    "libreoffice": [
        r"C:\Program Files\LibreOffice\program\soffice.exe",
        r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
    ],
    "tesseract": [
        r"C:\Program Files\Tesseract-OCR\tesseract.exe",
        r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
    ],
}


def find_executable(name: str, fallback_paths: list[str] | None = None) -> str | None:
    """Return executable path from PATH or known standard locations."""
    found = shutil.which(name)
    if found:
        return found
    for candidate in fallback_paths or []:
        if Path(candidate).exists():
            return candidate
    return None


def inspect_gpu() -> dict[str, Any]:
    """Perform read-only NVIDIA GPU check via nvidia-smi if available."""
    smi = shutil.which("nvidia-smi")
    if not smi:
        return {"nvidia_smi_available": False, "gpus": []}
    try:
        proc = subprocess.run(
            [
                smi,
                "--query-gpu=name,driver_version,memory.total",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if proc.returncode != 0:
            return {"nvidia_smi_available": True, "gpus": [], "error": proc.stderr.strip()}
        gpus = []
        for line in proc.stdout.strip().splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) == 3:
                gpus.append(
                    {
                        "name": parts[0],
                        "driver_version": parts[1],
                        "vram_mb": int(parts[2]) if parts[2].isdigit() else parts[2],
                    }
                )
        return {"nvidia_smi_available": True, "gpus": gpus}
    except (OSError, subprocess.SubprocessError) as exc:
        return {"nvidia_smi_available": True, "gpus": [], "error": str(exc)}


def load_project_config(config_path: Path = CONFIG_PATH) -> dict[str, Any]:
    """Load configs/project.yaml as a dictionary."""
    with config_path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def collect_environment_report(project_root: Path = PROJECT_ROOT) -> dict[str, Any]:
    """Collect safe, non-sensitive environment details."""
    vm = psutil.virtual_memory()
    disk = psutil.disk_usage(str(project_root))

    missing_dirs = [d for d in REQUIRED_DIRS if not (project_root / d).is_dir()]
    config_ok = (project_root / "configs" / "project.yaml").is_file()

    return {
        "os": {
            "system": platform.system(),
            "release": platform.release(),
            "version": platform.version(),
            "machine": platform.machine(),
        },
        "python": {
            "version": platform.python_version(),
            "major_minor": f"{sys.version_info.major}.{sys.version_info.minor}",
            "executable": sys.executable,
            "is_venv": sys.prefix != sys.base_prefix,
        },
        "cpu": {
            "physical_cores": psutil.cpu_count(logical=False),
            "logical_cores": psutil.cpu_count(logical=True),
        },
        "memory": {
            "total_gb": round(vm.total / (1024**3), 2),
            "available_gb": round(vm.available / (1024**3), 2),
        },
        "disk": {
            "root": os.path.splitdrive(str(project_root))[0] or str(project_root),
            "total_gb": round(disk.total / (1024**3), 2),
            "free_gb": round(disk.free / (1024**3), 2),
        },
        "gpu": inspect_gpu(),
        "tools": {
            "git": find_executable("git"),
            "libreoffice": find_executable("soffice", STANDARD_TOOL_PATHS["libreoffice"]),
            "tesseract": find_executable("tesseract", STANDARD_TOOL_PATHS["tesseract"]),
        },
        "project": {
            "root": str(project_root),
            "config_exists": config_ok,
            "missing_dirs": missing_dirs,
            "structure_valid": config_ok and len(missing_dirs) == 0,
        },
    }


def main() -> int:
    report = collect_environment_report()
    print(json.dumps(report, indent=2))
    py_ok = report["python"]["major_minor"] == "3.11"
    struct_ok = report["project"]["structure_valid"]
    return 0 if (py_ok and struct_ok) else 1


if __name__ == "__main__":
    raise SystemExit(main())
