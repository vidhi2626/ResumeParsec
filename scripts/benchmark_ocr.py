"""Run with python -m scripts.benchmark_ocr in a network-disabled environment."""
import json
import os
import platform
import random
import sys
import tempfile
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psutil
import pypdfium2 as pdf
from PIL import Image, ImageDraw, ImageFont, ImageOps, ImageFilter

from src.extraction.file_router import FileRouter
from src.extraction.ocr import OCRService, OCRSettings

LINES = ["Alex Example", "Software Engineer", "alex@example.org", "+1 202 555 0134",
         "2021 - 2025", "Python & SQL", "C++ / C#", "Python & SQL"]
FIELDS = LINES[2:5]
ATTEMPTS = []


def guard(event, args):
    if event in {"socket.connect", "socket.getaddrinfo", "socket.sendto", "socket.gethostbyname"}:
        ATTEMPTS.append(event)
        raise RuntimeError("Network disabled")


def draw(columns=1, sidebar=False, table=False, size=28):
    image = Image.new("RGB", (720, 900), "white")
    pen = ImageDraw.Draw(image)
    font = ImageFont.truetype("arial.ttf", size)
    if sidebar:
        pen.rectangle((0, 0, 330, 899), fill="#d4dfeb")
    rows = (len(LINES)+columns-1)//columns
    for i, line in enumerate(LINES):
        col, row = divmod(i, rows) if not table else (i % columns, i // columns)
        x, y = col*720//columns, row*90
        if table:
            pen.rectangle((x, y, x+359, y+89), outline="black")
        pen.text((x+18, y+25), line, font=font, fill="black")
    return image


def fixtures(root):
    image = draw()
    low = image.resize((288, 360))
    skew = image.rotate(6, expand=True, fillcolor="white")
    faint = image.point(lambda p: 178 + p//5)
    noisy = image.copy()
    rng = random.Random(42)
    for _ in range(11000):
        noisy.putpixel((rng.randrange(720), rng.randrange(900)), (30, 30, 30))
    rotated = image.transpose(Image.Transpose.ROTATE_90)
    items = dict(clean=image, two=draw(2), three=draw(3, size=20), sidebar=draw(2, True),
                 table=draw(2, table=True), small=draw(size=12), low=low, skew=skew,
                 rotated=rotated, noise=noisy, gray=image.convert("L"),
                 resize=low.resize(image.size), faint=faint, contrast=ImageOps.autocontrast(faint),
                 denoise=noisy.filter(ImageFilter.MedianFilter(3)),
                 deskew=skew.rotate(-6, fillcolor="white"), upright=rotated.transpose(Image.Transpose.ROTATE_270))
    items["half"] = image.transpose(Image.Transpose.ROTATE_180)
    items["reverse"] = image.transpose(Image.Transpose.ROTATE_270)
    for name, heading in [("unequal", False), ("heading", True)]:
        canvas = Image.new("RGB", (950, 900), "white")
        pen = ImageDraw.Draw(canvas)
        font = ImageFont.truetype("arial.ttf", 27)
        if heading:
            pen.text((40, 20), "Experience and professional qualifications", font=font, fill="black")
        for i, line in enumerate(LINES):
            pen.text((30 if i < 3 else 410, 120 + 84*(i if i < 3 else i-3)), line, font=font, fill="black")
        items[name] = canvas
    for key, value in items.items():
        value.save(root / (key+".png"))
    for i, value in enumerate(list(items.values())[:10]):
        value.save(root/f"scan{i}.pdf", resolution=144)
    image.save(root/"scan.pdf", resolution=144)
    image.save(root/"multi.pdf", resolution=144, save_all=True, append_images=[image])
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"tests"))
    from test_extractors import _build_minimal_text_pdf
    (root/"digital.pdf").write_bytes(_build_minimal_text_pdf([[(50, 700, "Digital")]]))
    with pdf.PdfDocument(root/"digital.pdf") as doc, pdf.PdfDocument(root/"scan.pdf") as scan:
        doc.import_pages(scan)
        doc.save(root/"mixed.pdf")
    return items


def distance(ref, pred):
    row = list(range(len(pred)+1))
    for i, a in enumerate(ref, 1):
        nxt = [i]
        for j, b in enumerate(pred, 1):
            nxt.append(min(nxt[-1]+1, row[j]+1, row[j-1]+(a != b)))
        row = nxt
    return row[-1]


def metrics(doc, lines):
    ref = "\n".join(lines)
    pred = doc.original_extracted_text
    expected, actual = Counter(lines), Counter(pred.splitlines())
    scores = [b.confidence for b in doc.blocks if b.confidence is not None]
    return dict(cer=distance(ref, pred)/len(ref), wer=distance(ref.split(), pred.split())/len(ref.split()),
                completeness=sum((expected & actual).values())/len(lines),
                excess=sum(max(0, actual[x]-expected[x]) for x in expected),
                fields=sum(x in actual for x in FIELDS), exact_order=pred == ref,
                pages=[p.ocr_status for p in doc.pages], text=pred, confidence=scores,
                boxes=all(b.bbox and 0 <= b.bbox.x0 < b.bbox.x1 <= doc.pages[b.page_number-1].width
                          and 0 <= b.bbox.y0 < b.bbox.y1 <= doc.pages[b.page_number-1].height for b in doc.blocks),
                offsets=all(pred[b.char_start:b.char_end] == b.text for b in doc.blocks),
                errors=doc.errors, warnings=doc.warnings)


def monitor(stop, stats, temp):
    proc = psutil.Process()
    while not stop.is_set():
        try:
            rss = sum(p.memory_info().rss for p in [proc, *proc.children(recursive=True)])
            stats["rss_bytes"] = max(stats.get("rss_bytes", 0), rss)
            disk = sum(p.stat().st_size for p in temp.rglob("*") if p.is_file())
            stats["temp_bytes"] = max(stats.get("temp_bytes", 0), disk)
        except (OSError, psutil.Error):
            pass
        stop.wait(.025)


def main(root):
    sys.addaudithook(guard)
    temp = root/"scratch"
    temp.mkdir()
    tempfile.tempdir = str(temp)
    os.environ["TEMP"] = os.environ["TMP"] = str(temp)
    cases = fixtures(root)
    Path("reports/verification").mkdir(parents=True, exist_ok=True)
    if "--preview" in sys.argv:
        sheet = Image.new("RGB", (4*360, 6*450))
        for i, im in enumerate(cases.values()):
            sheet.paste(im.resize((360, 450)), (i%4*360, i//4*450))
        sheet.save("reports/verification/ocr_preview.png")
        return
    service = OCRService(OCRSettings(cpu_threads=int(os.getenv("OCR_THREADS", "4"))))
    router = FileRouter(service)
    stats = dict(cpu=platform.processor(), memory=psutil.virtual_memory().total,
                 threads=service.settings.cpu_threads, network_events=ATTEMPTS)
    stop = threading.Event()
    watcher = threading.Thread(target=monitor, args=(stop, stats, temp), daemon=True)
    watcher.start()
    times = {}

    def batch(label, names, workers=1):
        paths = [root/name for name in names]
        before = service.predict_seconds
        start = time.perf_counter()
        if workers == 1:
            docs = list(map(router.extract, paths))
        else:
            with ThreadPoolExecutor(workers) as pool:
                docs = list(pool.map(router.extract, paths))
        times[label] = dict(elapsed=time.perf_counter()-start, predict=service.predict_seconds-before,
                            errors=[err for d in docs for err in d.errors],
                            successful=sum(d.extraction_status == "success" for d in docs))
        return docs[0]

    scans = [f"scan{i}.pdf" for i in range(10)]
    if "--cold-ten" in sys.argv:
        batch("cold_ten", scans)
        stop.set()
        watcher.join()
        stats.update(init=service.init_seconds, calls=service.calls, timings=times)
        service.close()
        print(json.dumps(stats))
        Path("reports/verification/ocr_cold.json").write_text(json.dumps(stats, indent=2))
        assert not ATTEMPTS and times["cold_ten"]["successful"] == 10
        return
    cold = batch("cold", ["scan.pdf"])
    assert "Alex" in cold.original_extracted_text, cold.errors or cold.warnings
    import paddle
    assert not paddle.is_compiled_with_cuda() and paddle.device.get_device() == "cpu"
    engine = service._engine
    warm = batch("warm", ["scan.pdf"])
    assert warm.original_extracted_text == cold.original_extracted_text
    if "--smoke" in sys.argv:
        batch("concurrent", ["scan.pdf"]*2, 2)
        assert times["concurrent"]["successful"] == 2, times
    else:
        results = {}
        for name in cases:
            reference = (["Experience and professional qualifications"] if name == "heading" else []) + LINES
            calls = service.calls
            doc = router.extract(root/(name+".png"))
            result = metrics(doc, reference)
            # Compare pairs of matched lines after whitespace removal, matching repetitions in order.
            remaining = ["".join(line.split()) for line in reference]
            indices = []
            for block in doc.blocks:
                key = "".join(block.text.split())
                if key in remaining:
                    idx = remaining.index(key)
                    remaining[idx] = None
                    indices.append(idx)
            pairs = [x < y for i, x in enumerate(indices) for y in indices[i+1:]]
            result.update(ms=doc.performance.elapsed_ms, calls=service.calls-calls,
                          matched=len(indices), order=sum(pairs)/len(pairs) if pairs else None)
            results[name] = result
        results["scan"] = metrics(cold, LINES)
        results["multi"] = metrics(batch("multi", ["multi.pdf"]), LINES*2)
        results["mixed"] = metrics(batch("mixed", ["mixed.pdf"]), ["Digital"]+LINES)
        stats["warm_samples"] = []
        for _ in range(20):
            batch("repeat", ["scan.pdf"])
            stats["warm_samples"].append(times["repeat"]["elapsed"])
        for workers in (1, 2):
            batch(f"ten_{workers}", scans, workers)
            batch(f"mix10_{workers}", [f"scan{i//2}.pdf" if i%2 else "digital.pdf" for i in range(10)], workers)
        stats["results"] = results
    stop.set()
    watcher.join()
    assert engine is service._engine and not ATTEMPTS, ATTEMPTS
    service.close()
    stats.update(init=service.init_seconds, calls=service.calls, timings=times, device=paddle.device.get_device())
    print(json.dumps({k:v for k,v in stats.items() if k not in ("results", "warm_samples")}))
    if "--smoke" not in sys.argv:
        Path(f"reports/verification/ocr_cpu_{stats['threads']}.json").write_text(json.dumps(stats, indent=2))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        main(Path(folder))
