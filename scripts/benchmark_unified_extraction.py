"""Measure the ten-format synthetic workload through the public pipeline API."""

import json
import platform
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import perf_counter
from unittest.mock import patch

import psutil

from scripts.benchmark_extraction_storage import CountingOCRService
from scripts.synthetic_pipeline_fixtures import fixtures
from src.extraction.file_router import FileRouter
from src.pipeline import ExtractionPipeline
from src.storage import extraction

STAGES = ("hashing_seconds", "extraction_seconds", "validation_seconds", "persistence_seconds")


def measure(root):
    sources = fixtures(root / "fixtures")
    process = psutil.Process()
    stopped = Event()
    peak = 0
    fingerprint_times = []

    def sample():
        nonlocal peak
        while not stopped.is_set():
            rss = 0
            for member in [process, *process.children(recursive=True)]:
                try:
                    rss += member.memory_info().rss
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
            peak = max(peak, rss)
            stopped.wait(.02)

    original = extraction.configured_pipeline

    def timed_fingerprint(service):
        start = perf_counter()
        try:
            return original(service)
        finally:
            fingerprint_times.append(perf_counter() - start)

    monitor = Thread(target=sample, name="rss-sampler")
    monitor.start()
    batches = {}
    try:
        start = perf_counter()
        with CountingOCRService() as ocr:
            with patch.object(extraction, "configured_pipeline", timed_fingerprint):
                pipeline = ExtractionPipeline(root / "out", router=FileRouter(ocr),
                                              router_policy_id="benchmark-counting-ocr-v1")
            initialization_seconds = perf_counter() - start
            with pipeline:
                for name in ("cold", "warm"):
                    started = perf_counter()
                    manifest = pipeline.extract_batch(sources)
                    elapsed = perf_counter() - started
                    timings = {}
                    for entry in manifest.entries:
                        stages = {stage: getattr(entry, stage) for stage in STAGES}
                        timings[entry.document_id] = {
                            **stages,
                            "processing_seconds": sum(value or 0 for value in stages.values()),
                            "outcome": entry.outcome,
                            "extraction_status": entry.extraction_status,
                            "failure_code": entry.failure_code,
                        }
                    totals = {stage: sum(info[stage] or 0 for info in timings.values()) for stage in STAGES}
                    batches[name] = {
                        "total_seconds": elapsed, **totals,
                        "manifest_and_overhead_seconds": elapsed - sum(totals.values()),
                        "by_format": timings, "counts": manifest.counts,
                        "cumulative_ocr_initializations": ocr.initialization_count,
                        "cumulative_ocr_calls": ocr.calls,
                        "ocr_initialization_seconds": ocr.init_seconds,
                    }
            threads = ocr.settings.cpu_threads
    finally:
        stopped.set()
        monitor.join()
    return {"cpu": platform.processor(), "platform": platform.platform(),
            "ram_bytes": psutil.virtual_memory().total, "ocr_threads": threads,
            "peak_process_tree_rss_bytes": peak, "pipeline_initialization_seconds": initialization_seconds,
            "fingerprint_invocations": len(fingerprint_times), "fingerprint_seconds": sum(fingerprint_times),
            "batches": batches}


def main():
    attempts = []

    def offline(event, _arguments):
        if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto", "socket.gethostbyname"}:
            attempts.append(event)
            raise RuntimeError("Network disabled for the synthetic benchmark.")

    sys.addaudithook(offline)
    with TemporaryDirectory(prefix="resumeparsec-unified-") as directory:
        result = measure(Path(directory))
    result["audited_python_network_events"] = attempts
    print(json.dumps(result, indent=2))
    return 0 if not attempts and all(batch["counts"]["successful"] == 10
                                     for batch in result["batches"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
