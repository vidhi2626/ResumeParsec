"""Benchmark quality checks over the same ten synthetic formats as Phase 3D.3."""

import json
import platform
import sys
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import perf_counter

import psutil

from scripts.benchmark_extraction_storage import CountingOCRService
from scripts.synthetic_pipeline_fixtures import fixtures
from src.extraction.file_router import FileRouter
from src.pipeline import ExtractionPipeline
from src.quality import QualityValidator

REPEATS = 5


def quality_pass(validator, pipeline, manifest):
    started = perf_counter()
    documents = {}
    example = None
    for entry in manifest.entries:
        report = validator.validate(pipeline, manifest.run_id, entry.document_id)
        start_serialization = perf_counter()
        encoded = report.model_dump_json()
        documents[entry.document_id] = {
            "retrieval_seconds": report.retrieval_seconds,
            "quality_validation_seconds": report.validation_seconds,
            "serialization_seconds": perf_counter() - start_serialization,
            "status": report.status,
        }
        if entry.document_id == "scanned":
            example = json.loads(encoded)
    return {"seconds": perf_counter()-started, "documents": documents}, example


def summarize(passes):
    fields = ("retrieval_seconds", "quality_validation_seconds", "serialization_seconds")
    return {
        "median_seconds": median(item["seconds"] for item in passes),
        "median_stage_totals": {
            key: median(sum(doc[key] for doc in item["documents"].values()) for item in passes)
            for key in fields
        },
        "document_medians": {
            document_id: {
                **{key: median(item["documents"][document_id][key] for item in passes) for key in fields},
                "status": passes[0]["documents"][document_id]["status"],
            }
            for document_id in passes[0]["documents"]
        },
    }


def measure(root):
    sources = fixtures(root / "fixtures")
    process = psutil.Process()
    stop = Event()
    peak = 0

    def sample():
        nonlocal peak
        while not stop.is_set():
            rss = 0
            for member in [process, *process.children(recursive=True)]:
                try:
                    rss += member.memory_info().rss
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    continue
            peak = max(peak, rss)
            stop.wait(.02)

    sampler = Thread(target=sample, name="rss-sampler")
    sampler.start()
    batches = {}
    example = None
    try:
        started = perf_counter()
        validator = QualityValidator()
        initialization = perf_counter() - started
        with CountingOCRService() as ocr, ExtractionPipeline(root / "store", router=FileRouter(ocr),
                                                            router_policy_id="benchmark-counting-ocr-v1") as pipeline:
            for label in ("cold", "warm"):
                start = perf_counter()
                manifest = pipeline.extract_batch(sources)
                extraction_storage = perf_counter()-start
                first_pass, example = quality_pass(validator, pipeline, manifest)
                combined = perf_counter()-start
                passes = [first_pass] + [quality_pass(validator, pipeline, manifest)[0]
                                         for _ in range(REPEATS-1)]
                batches[label] = {
                    "extraction_storage_seconds": extraction_storage, "combined_first_pass_seconds": combined,
                    "first_quality_pass_seconds": first_pass["seconds"], "extraction_counts": manifest.counts,
                    "quality_counts": {status: sum(doc["status"] == status for doc in first_pass["documents"].values())
                                       for status in ("pass", "review", "fail")},
                    "cumulative_ocr_initializations": ocr.initialization_count,
                    "cumulative_ocr_calls": ocr.calls,
                    "repeated_quality_passes": summarize(passes),
                }
            threads = ocr.settings.cpu_threads
    finally:
        stop.set()
        sampler.join()
    return {
        "cpu": platform.processor(), "platform": platform.platform(),
        "ram_bytes": psutil.virtual_memory().total, "ocr_threads": threads,
        "peak_process_tree_rss_bytes": peak, "quality_initialization_seconds": initialization,
        "quality_passes_per_batch": REPEATS, "batches": batches, "example_quality_report": example,
    }


def main():
    attempts = []

    def offline(event, _arguments):
        if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto", "socket.gethostbyname"}:
            attempts.append(event)
            raise RuntimeError("Network disabled for the synthetic benchmark.")

    sys.addaudithook(offline)
    with TemporaryDirectory(prefix="resumeparsec-quality-") as directory:
        result = measure(Path(directory))
    result["audited_python_network_events"] = attempts
    print(json.dumps(result, indent=2))
    return 0 if not attempts and all(batch["extraction_counts"]["successful"] == 10
                                     and batch["quality_counts"]["fail"] == 0
                                     for batch in result["batches"].values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
