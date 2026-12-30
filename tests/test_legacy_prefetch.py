"""Ordered publication, interruption and resource bounds for legacy lookahead."""

from pathlib import Path
from threading import Event, get_ident
from time import monotonic, sleep
import json
import subprocess
import sys

import psutil
import pytest

from src import converter_process
from src.extraction import doc_extractor
from src.extraction.base_extractor import make_error_document
from src.pipeline import ExtractionPipeline, Source
from src.storage import extraction

RUN = "3" * 32


def _inputs(folder):
    first = folder / "first.txt"
    first.write_text("Fictional digital text", encoding="utf-8")
    legacy = [folder / "slow.doc", folder / "fast.rtf"]
    legacy[0].write_bytes(bytes.fromhex("d0cf11e0a1b11ae1") + b"fictional")
    legacy[1].write_bytes(b"{\\rtf1 fictional}")
    return [Source(first, "first"), Source(legacy[0], "slow"), Source(legacy[1], "fast")]


def _outcomes(root):
    manifest = root / "manifests" / f"{RUN}.json"
    return [item["outcome"] for item in json.loads(manifest.read_bytes())["entries"]]


@pytest.mark.parametrize("mode", ["all-success", "conversion-failure", "mutation", "write-failure", "interrupted"])
def test_legacy_prefetch_keeps_publication_order_and_recovers(tmp_path, monkeypatch, mode):
    items = _inputs(tmp_path)
    root = tmp_path / "out"
    owner = get_ident()
    ready = Event()
    thread_ids = []
    checkpoints = []
    original = extraction._atomic_write

    with ExtractionPipeline(root) as pipeline:
        router = pipeline._store.router
        normal_extract = router.extract
        extract_legacy = pipeline._store._extract_legacy

        def extract(path, document_id):
            assert get_ident() == owner
            assert ready.wait(5)
            assert _outcomes(root) == [None, None, None]
            if mode == "mutation":
                items[-1].path.write_bytes(b"{\\rtf1 changed}")
            return normal_extract(path, document_id)

        def legacy(path, doc_id):
            assert get_ident() != owner
            thread_ids.append(get_ident())
            if doc_id == "slow":
                assert ready.wait(5)
                if mode == "conversion-failure":
                    return make_error_document(path, document_id=doc_id, source_format="doc",
                                               extraction_method="libreoffice_headless", status="failed",
                                               error="LibreOffice conversion timed out.")
            return normal_extract(items[0].path, document_id=doc_id).model_copy(update={"source_filename": path.name})

        def observe_worker(path, doc_id, *args):
            result = extract_legacy(path, doc_id, *args)
            if doc_id == "fast":
                ready.set()
            return result

        def write(path, payload, *, replace):
            if mode == "write-failure" and path.name == extraction.hashlib.sha256(b"slow").hexdigest() + ".json":
                raise OSError("Synthetic write failure")
            original(path, payload, replace=replace)
            if replace and path.suffix == ".json" and path.parent.name == "manifests":
                checkpoints.append(_outcomes(root))
                if mode == "interrupted" and len(checkpoints) == 1:
                    raise KeyboardInterrupt("Synthetic interruption after the first checkpoint")

        with monkeypatch.context() as patch:
            patch.setattr(router, "extract", extract)
            patch.setattr(router, "extract_legacy", legacy)
            patch.setattr(pipeline._store, "_extract_legacy", observe_worker)
            patch.setattr(extraction, "_atomic_write", write)
            if mode == "interrupted":
                with pytest.raises(KeyboardInterrupt, match="Synthetic interruption"):
                    pipeline.extract_batch(items, run_id=RUN)
                first = list((root / "documents" / RUN).glob("*.json"))
                assert len(first) == 1 and _outcomes(root) == ["successful", None, None]
            else:
                manifest = pipeline.extract_batch(items, run_id=RUN)
                middle = "failed" if mode in {"conversion-failure", "write-failure"} else "successful"
                last = "failed" if mode == "mutation" else "successful"
                assert checkpoints[:3] == [["successful", None, None], ["successful", middle, None],
                                           ["successful", middle, last]]
                if mode == "mutation":
                    assert manifest.entries[-1].failure_code == "source_changed"
                if mode == "write-failure":
                    assert manifest.entries[1].failure_code == "write_error"
        assert 1 <= len(set(thread_ids)) <= 2 and len(thread_ids) == 2
        if mode == "interrupted":
            saved = first[0].read_bytes()
            monkeypatch.setattr(router, "extract_legacy", legacy)
            result = pipeline.extract_batch(items, run_id=RUN)
            assert result.counts["successful"] == 3 and first[0].read_bytes() == saved


def test_mislabeled_legacy_candidate_stays_on_owner_route(tmp_path, monkeypatch):
    items = _inputs(tmp_path)
    items[1].path.write_bytes(items[0].path.read_bytes())
    # TXT with a DOC extension has no legacy signature and cannot enter an OCR/native worker route.
    with ExtractionPipeline(tmp_path / "out") as pipeline:
        router = pipeline._store.router
        original = router.extract_legacy
        fallbacks = []

        def classify(path, document_id):
            if document_id == "slow":
                result = original(path, document_id)
                fallbacks.append(result)
                return result
            return router.extract(items[0].path, document_id)

        monkeypatch.setattr(router, "extract_legacy", classify)
        result = pipeline.extract_batch(items, run_id=RUN)
        assert fallbacks == [None]
        assert result.entries[1].outcome == "unsupported"
        assert not router.ocr.loaded


def test_owner_interruption_drains_two_real_worker_process_trees(tmp_path, monkeypatch):
    items = _inputs(tmp_path)
    root = tmp_path / "out"
    stage = tmp_path / "owned"
    stage.mkdir()
    launched = []
    real_popen = subprocess.Popen
    branch = (
        "import json, subprocess, sys, time; from pathlib import Path; "
        "p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(25)']); "
        "marker=Path(sys.argv[1]); tmp=marker.with_suffix('.partial'); "
        "tmp.write_text(str(p.pid)); tmp.replace(marker); p.wait()"
    )

    def controlled(args, **kwargs):
        source = Path(args[-1])
        marker = tmp_path / (source.stem + ".pid")
        process = real_popen([sys.executable, "-c", branch, str(marker)], **kwargs)
        launched.append(process)
        return process

    def interrupt(path, document_id):
        deadline = monotonic() + 8
        while not all((tmp_path / (item + ".pid")).exists() for item in ("slow", "fast")):
            assert monotonic() < deadline
            sleep(.02)
        raise KeyboardInterrupt("Synthetic owner interruption")

    with monkeypatch.context() as patch:
        patch.setattr(converter_process.subprocess, "Popen", controlled)
        patch.setattr(doc_extractor.tempfile, "tempdir", str(stage))
        patch.setattr(doc_extractor, "find_soffice", lambda: "soffice")
        with ExtractionPipeline(root) as pipeline:
            patch.setattr(pipeline._store.router, "extract", interrupt)
            with pytest.raises(KeyboardInterrupt, match="Synthetic owner interruption"):
                pipeline.extract_batch(items, run_id=RUN)
    assert _outcomes(root) == [None, None, None]
    assert len(launched) == 2 and all(p.poll() is not None for p in launched)
    assert not list(stage.iterdir())
    for stem in ("slow", "fast"):
        pid = int((tmp_path / (stem + ".pid")).read_text())
        try:
            child = psutil.Process(pid)
            assert not child.is_running() or child.status() == psutil.STATUS_ZOMBIE
        except psutil.NoSuchProcess:
            pass
