"""Synthetic deployment resource-policy tests."""

from dataclasses import asdict
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Event, Thread
from types import SimpleNamespace

import psutil
import pytest
import yaml

from src import converter_process
from src.extraction.ocr import OCRService, OCRSettings
from src.pipeline import ExtractionPipeline, Source
from src import resource_policy
from src.resource_policy import (
    ProcessTreeMonitor, ResourceLimitError, deployment_batch, load_resource_policy,
)
from src.storage.extraction import ExtractionStore, StorageError


RUN = "5" * 32


def _write_policy(root, **updates):
    path = root / "configs" / "resource_policy.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(load_resource_policy().model_dump() | updates), encoding="utf-8")
    return path


@pytest.mark.parametrize("update", [
    {"hard_cpu_percent": 40}, {"max_concurrent_documents": 4},
    {"max_concurrent_legacy_conversions": 3}, {"max_concurrent_batches": 2},
    {"paddleocr_threads": 0}, {"application_memory_mib": "2048"},
])
def test_reject_invalid_or_unenforceable_policy(tmp_path, update):
    _write_policy(tmp_path, **update)
    with pytest.raises(ValueError, match="Invalid deployment resource policy"):
        load_resource_policy(tmp_path)


def test_cpu_configuration_is_applied_by_runtime_adapter(tmp_path, monkeypatch):
    _write_policy(tmp_path, paddleocr_threads=2, opencv_threads=3, libreoffice_threads=2)
    policy = load_resource_policy(tmp_path)
    assert policy.paddleocr_threads == 2
    with OCRService(root=tmp_path) as service:
        assert service.settings.cpu_threads == 2
    with pytest.raises(ValueError, match="OCR threads exceed"):
        OCRService(root=tmp_path, settings=OCRSettings(cpu_threads=3))

    opencv, torch = [], []
    policy.configure_opencv(SimpleNamespace(setNumThreads=opencv.append))
    assert opencv == [3]
    policy.configure_pytorch(SimpleNamespace(
        set_num_threads=lambda n: torch.append(("intra", n)),
        set_num_interop_threads=lambda n: torch.append(("inter", n)),
        set_default_device=lambda n: torch.append(("device", n)),
    ))
    assert torch == [("intra", 2), ("inter", 1), ("device", "cpu")]
    arguments = policy.onnx_session_arguments(SimpleNamespace(
        SessionOptions=SimpleNamespace, ExecutionMode=SimpleNamespace(ORT_SEQUENTIAL=0),
    ))
    assert arguments["providers"] == ["CPUExecutionProvider"]
    assert vars(arguments["sess_options"]) == {
        "intra_op_num_threads": 2, "inter_op_num_threads": 1, "execution_mode": 0,
    }

    monkeypatch.setenv("MAX_CONCURRENCY", "99")
    monkeypatch.setenv("OMP_NUM_THREADS", "99")
    with deployment_batch(policy):
        report = tmp_path / "child.json"
        command = [
            sys.executable, "-c",
            "import json, os, sys; from pathlib import Path; "
            "Path(sys.argv[1]).write_text(json.dumps([os.environ[k] for k in "
            "('MAX_CONCURRENCY', 'OMP_NUM_THREADS')]))",
            str(report),
        ]
        assert converter_process.wait_for_owned_converter(command, 5, stderr=subprocess.DEVNULL) == 0
    assert json.loads(report.read_bytes()) == ["2", "2"]
    assert os.environ["MAX_CONCURRENCY"] == os.environ["OMP_NUM_THREADS"] == "99"


def test_deployment_slot_blocks_a_second_process_and_releases(tmp_path):
    source = tmp_path / "synthetic.txt"
    source.write_text("Synthetic resource test", encoding="utf-8")
    command = [
        sys.executable, "-m", "scripts.run_extraction", str(source), "--report-resources",
        "--output-dir", str(tmp_path / "store"), "--run-id", RUN,
    ]
    with deployment_batch(load_resource_policy()):
        blocked = subprocess.run(command, capture_output=True, text=True, timeout=15)
        assert blocked.returncode == 2 and not blocked.stdout
        assert json.loads(blocked.stderr) == {"error": "deployment_resource_limit"}
    result = subprocess.run(command, capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr
    report = json.loads(result.stdout)["resources"]
    assert report["samples"] >= 2 and report["elapsed_seconds"] > 0
    assert report["peak_rss_bytes"] > 0
    assert report["mean_host_cpu_percent"] >= 0 and report["peak_host_cpu_percent"] >= 0
    assert report["memory_budget_exceeded"] is False and report["observation_incomplete"] is False
    assert "Synthetic" not in result.stdout and str(tmp_path) not in result.stdout


def test_observed_memory_limit_stops_before_checkpoint_publication(tmp_path, monkeypatch):
    paths = [tmp_path / f"{name}.txt" for name in ("first", "second")]
    for path in paths:
        path.write_text("Synthetic", encoding="utf-8")
    sources = [Source(path, path.stem) for path in paths]
    root = tmp_path / "out"
    with ExtractionPipeline(root) as pipeline:
        original = pipeline._store.router.extract
        start = ProcessTreeMonitor.__enter__
        active = []

        def capture(monitor):
            active.append(monitor)
            return start(monitor)

        def extract(path, **kwargs):
            if path == paths[1]:
                active[0].exceeded.set()
            return original(path, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(ProcessTreeMonitor, "__enter__", capture)
            patch.setattr(pipeline._store.router, "extract", extract)
            with pytest.raises(ResourceLimitError, match="memory budget"):
                pipeline.extract_batch(sources, run_id=RUN)
        assert asdict(pipeline.last_resource_usage)["memory_budget_exceeded"] is True
        checkpoint = json.loads((root / "manifests" / f"{RUN}.json").read_bytes())
        assert [row["outcome"] for row in checkpoint["entries"]] == ["successful", None]
        assert len(list((root / "documents" / RUN).glob("*.json"))) == 1
        resumed = pipeline.extract_batch(sources, run_id=RUN)
        assert resumed.counts["successful"] == 2


def test_real_process_tree_rss_limit_is_sticky_and_fails_before_extraction():
    policy = load_resource_policy().model_copy(update={"application_memory_mib": 1})
    with ProcessTreeMonitor(policy) as monitor:
        assert monitor.exceeded.is_set()
        with pytest.raises(ResourceLimitError, match="memory budget"):
            monitor.require_budget()
    assert monitor.usage.memory_budget_exceeded and monitor.usage.peak_rss_bytes > 2**20


def test_cpu_peak_uses_a_full_window_when_counters_advance_during_refresh(monkeypatch):
    clock = iter([0, .0001, .5, 1])
    cpu = iter([0, .015625, .10, .20])
    process = SimpleNamespace(
        pid=1, create_time=lambda: 0,
        children=lambda recursive: [],
        memory_info=lambda: SimpleNamespace(rss=0),
        cpu_times=lambda: SimpleNamespace(user=next(cpu), system=0),
    )
    monkeypatch.setattr(resource_policy, "monotonic", lambda: next(clock))
    monitor = ProcessTreeMonitor(load_resource_policy())
    monitor._root = process
    monitor._cores = 1
    for _ in range(4):
        monitor._sample()
    assert monitor._peak_cpu == pytest.approx(20)


def test_policy_change_invalidates_execution_but_preserves_artifact_read(tmp_path):
    config = _write_policy(tmp_path)
    source = tmp_path / "synthetic.txt"
    source.write_text("Synthetic", encoding="utf-8")
    root = tmp_path / "out"
    inputs = [Source(source, "synthetic")]
    from src.extraction.file_router import FileRouter

    with OCRService(root=tmp_path) as ocr, ExtractionStore(
        root, router=FileRouter(ocr), router_policy_id="resource-test",
    ) as old:
        manifest = old.run(inputs, run_id=RUN)
        output = root / manifest.entries[0].output_path
        checkpoint = root / "manifests" / f"{RUN}.json"
        before = [file.read_bytes() for file in (output, checkpoint)]
        _write_policy(tmp_path, opencv_threads=2)
        with pytest.raises(StorageError, match="configuration changed"):
            old.run(inputs, run_id=RUN)
    with OCRService(root=tmp_path) as ocr, ExtractionStore(
        root, router=FileRouter(ocr), router_policy_id="resource-test",
    ) as new:
        assert new.version.configuration_sha256 != old.version.configuration_sha256
        with pytest.raises(StorageError, match="version differs"):
            new.run(inputs, run_id=RUN)
        assert new.load_verified_artifact(RUN, "synthetic").outcome == "successful"
    assert [file.read_bytes() for file in (output, checkpoint)] == before


def test_resource_cancellation_stops_real_owned_descendant(tmp_path):
    from concurrent.futures import CancelledError

    marker = tmp_path / "child"
    script = (
        "import subprocess, sys; from pathlib import Path; "
        "p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(20)']); "
        "Path(sys.argv[1]).write_text(str(p.pid)); p.wait()"
    )
    stopped = Event()
    finished = Event()

    def cancel():
        while not finished.wait(.02):
            if marker.exists():
                stopped.set()
                return

    watcher = Thread(target=cancel)
    watcher.start()
    try:
        with converter_process.converter_cancellation(stopped):
            with pytest.raises(CancelledError):
                converter_process.wait_for_owned_converter(
                    [sys.executable, "-c", script, str(marker)], 5, stderr=subprocess.DEVNULL,
                )
        pid = int(marker.read_text())
        try:
            process = psutil.Process(pid)
            assert not process.is_running() or process.status() == psutil.STATUS_ZOMBIE
        except psutil.NoSuchProcess:
            pass
    finally:
        finished.set()
        watcher.join()
