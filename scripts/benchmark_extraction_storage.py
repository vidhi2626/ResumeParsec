"""Benchmark ten generated English fixtures in an isolated temporary store."""
import json
import platform
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import perf_counter

import psutil
from PIL import Image, ImageDraw, ImageFont

from src.extraction.file_router import FileRouter
from src.extraction.ocr import OCRService
from src.storage.extraction import ExtractionStore, Source



class CountingOCRService(OCRService):
    """Count successful model loads without changing predictor thread ownership."""

    initialization_count = 0

    def _load(self):
        engine = super()._load()
        self.initialization_count += 1
        return engine


def fixtures(root):
    paths = []
    font = ImageFont.truetype("arial.ttf", 25)
    for index in range(10):
        lines = [f"Synthetic example {index}", "Software Engineer", "Python and SQL", "2022 to 2025"]
        if index < 8:
            path = root / f"scan-{index}.pdf"
            image = Image.new("RGB", (720, 900), "white")
            draw = ImageDraw.Draw(image)
            for row, line in enumerate(lines):
                draw.text((45, 60 + 45*row), line, fill="black", font=font)
            image.save(path, resolution=144)
        else:
            path = root / f"text-{index}.txt"
            path.write_text("\n".join(lines), encoding="utf-8")
        paths.append(Source(path, f"benchmark-{index}"))
    return paths


def measure(root, sources):
    process = psutil.Process()
    stopped = Event()
    peak = 0

    def sample():
        nonlocal peak
        while not stopped.is_set():
            rss = 0
            for member in [process, *process.children(recursive=True)]:
                try:
                    rss += member.memory_info().rss
                except psutil.NoSuchProcess:
                    pass
            peak = max(peak, rss)
            stopped.wait(.02)

    output = {}
    monitor = Thread(target=sample)
    monitor.start()
    try:
        with CountingOCRService() as ocr, ExtractionStore(root / "output", router=FileRouter(ocr),
                                                         router_policy_id="benchmark-counting-ocr-v1") as store:
            for label in ("cold", "warm"):
                start = perf_counter()
                manifest = store.run(sources)
                elapsed = perf_counter() - start
                assert manifest.counts["successful"] == 10, manifest.counts
                measurements = {
                    key: sum(getattr(entry, key) or 0 for entry in manifest.entries)
                    for key in ("hashing_seconds", "extraction_seconds", "validation_seconds",
                                "persistence_seconds")
                }
                output[label] = dict(total_seconds=elapsed, **measurements,
                                     manifest_and_other_seconds=max(0, elapsed-sum(measurements.values())),
                                     successful=manifest.counts["successful"],
                                     ocr_initialized=ocr.loaded,
                                     cumulative_ocr_initializations=ocr.initialization_count,
                                     ocr_initialization_seconds=store.router.ocr.init_seconds,
                                     cumulative_ocr_calls=store.router.ocr.calls)
            return dict(batches=output, cpu=platform.processor(), platform=platform.platform(),
                        system_ram_bytes=psutil.virtual_memory().total, ocr_threads=store.router.ocr.settings.cpu_threads,
                        peak_process_tree_rss_bytes=peak)
    finally:
        stopped.set()
        monitor.join()


def main():
    network_events = []

    def offline(event, _):
        if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto", "socket.gethostbyname"}:
            network_events.append(event)
            raise RuntimeError("Network disabled")

    sys.addaudithook(offline)
    with TemporaryDirectory(prefix="resumeparsec-storage-") as folder:
        root = Path(folder)
        report = measure(root, fixtures(root))
    assert not network_events
    report["audited_network_events"] = network_events
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
