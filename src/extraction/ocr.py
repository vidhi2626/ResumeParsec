"""Local English OCR. One serialized predictor per long-lived service."""
import hashlib
import json
import time
import re
import unicodedata
from pathlib import Path
from math import ceil, floor
from statistics import median
from concurrent.futures import ThreadPoolExecutor
from typing import Literal
from threading import Lock

from src.extraction.ocr_geometry import SUSPECT, checked_quad, rectangle, upright_view
from src.extraction.reading_order import _rows, reading_order, ruled_grid

import yaml
from PIL import Image, ImageOps
from pydantic import BaseModel, ConfigDict, Field

from src.extraction.base_extractor import BaseExtractor, TextAssembler, make_error_document, source_document_id
from src.resource_policy import load_resource_policy
from src.schemas.document import CommonDocument, ExtractionPerformance, PageInfo

ROOT = Path(__file__).resolve().parents[2]
DET = "PP-OCRv5_mobile_det"
REC = {"en": "en_PP-OCRv5_mobile_rec"}


class OCRSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    language: Literal["en"] = "en"
    enabled: bool = True
    cpu_threads: int = Field(default_factory=lambda: load_resource_policy().paddleocr_threads, ge=1, le=16)
    pdf_dpi: int = Field(144, ge=72, le=300)
    max_pixels: int = Field(16_000_000, gt=0)
    orientation_threshold: float = Field(.78, ge=0, le=1)
    low_confidence: float = Field(.8, ge=0, le=1)


def inverse_orientation(x, y, w, h, orientation):
    """Map upright pixel edges back to the stored raster (EXIF 1 through 8)."""
    return ((x, y), (w-x, y), (w-x, h-y), (x, h-y),
            (y, x), (y, h-x), (w-y, h-x), (w-y, x))[orientation-1]


class OCRService:
    def __init__(self, settings=None, root=ROOT):
        self.root = Path(root).resolve()
        config = yaml.safe_load(self._config("extraction.yaml").read_text("utf8"))
        self.resource_policy = load_resource_policy(self.root)
        self.settings = settings or OCRSettings(**{"cpu_threads": self.resource_policy.paddleocr_threads, **config["ocr"]})
        if self.settings.cpu_threads > self.resource_policy.paddleocr_threads:
            raise ValueError("OCR threads exceed the configured deployment resource limit.")
        self.limits = config["limits"]
        self._lock = Lock()
        self._closed = False
        # oneDNN state can be thread-local even when calls never overlap.
        self._worker = None
        self._engine = None
        self.loaded_model_identity = None
        self.init_seconds = self.predict_seconds = 0.0
        self.calls = 0

    def _config(self, name):
        preferred = self.root / "configs" / name
        return preferred if preferred.exists() else ROOT / "configs" / name

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    @property
    def loaded(self):
        return self._engine is not None

    def _load(self):
        if self.settings.cpu_threads > self.resource_policy.paddleocr_threads:
            raise ValueError("OCR threads exceed the configured deployment resource limit.")
        catalog = self._config("ocr_models.json").read_bytes()
        manifest = json.loads(catalog)
        rec = REC[self.settings.language]
        paths = {}
        for name in (DET, rec):
            directory = self.root / manifest[name]["directory"]
            for file, digest in manifest[name]["sha256"].items():
                path = directory / file
                if not path.is_file():
                    raise FileNotFoundError(f"Missing local OCR artifact {name}/{file}")
                with path.open("rb") as stream:
                    if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                        raise ValueError(f"Invalid OCR checksum {name}/{file}")
            paths[name] = str(directory.resolve())
        # Both model directories are local and verified above. Explicit paths
        # bypass PaddleX model discovery and do not need host environment edits.
        import cv2
        from paddleocr import PaddleOCR

        self.resource_policy.configure_opencv(cv2)

        engine = PaddleOCR(
            text_detection_model_name=DET, text_detection_model_dir=paths[DET],
            text_recognition_model_name=rec, text_recognition_model_dir=paths[rec],
            device="cpu", cpu_threads=self.settings.cpu_threads, enable_mkldnn=True,
            use_doc_orientation_classify=False, use_doc_unwarping=False,
            use_textline_orientation=False, text_rec_score_thresh=0.0,
        )
        self.loaded_model_identity = (self.root, self.settings.language, self.settings.cpu_threads,
                                      hashlib.sha256(catalog).hexdigest())
        return engine

    def predict(self, image):
        with self._lock:
            if self._closed:
                raise RuntimeError("OCR service is closed")
            if self._worker is None:
                self._worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ocr")
            pending = self._worker.submit(self._predict, image)
        return pending.result()

    def _predict(self, image):
        import numpy as np

        if not self.loaded:
            start = time.perf_counter()
            self._engine = self._load()
            self.init_seconds = time.perf_counter() - start
        start = time.perf_counter()
        result, = self._engine.predict(np.asarray(image)[:, :, ::-1].copy())
        self.predict_seconds += time.perf_counter() - start
        self.calls += 1
        return list(zip(result["rec_texts"], result["rec_scores"], result["rec_polys"],
                        strict=True))

    def close(self):
        with self._lock:
            self._closed = True
            if self._worker is not None:
                self._worker.shutdown(wait=True)
                self._worker = None
            self._engine = None
            self.loaded_model_identity = None

    def validate_size(self, width, height):
        if min(width, height) < 1 or max(width, height) > 20000 or (
            width * height > self.settings.max_pixels
        ):
            raise ValueError("OCR raster exceeds dimension or pixel limits")

    def read(self, image, page, assembler, warnings, transform, system, *, embedded=False):
        number = page.page_number
        self.validate_size(*image.size)
        if not self.settings.enabled:
            page.ocr_status = "disabled"
            return
        if all(a == b and a >= 245 for a, b in image.getextrema()):
            page.ocr_status = "blank"
            warnings.append(f"Page {number}: uniform raster, OCR skipped")
            return
        page.ocr_status = "empty"
        def detect(view):
            predictions = [(text, score, checked_quad(points, *view.size, warnings, number))
                    for text, score, points in self.predict(view) if text.strip()]
            if embedded and len(predictions) == 1 and is_solid_shape(view, predictions[0]):
                warnings.append(f"Page {number}: ignored isolated solid shape in embedded image")
                return []
            return predictions

        view, lines, angle, suspect = upright_view(image, detect, self.settings.orientation_threshold)
        if not embedded and len(lines) == 1 and isolated_graphic(view, lines[0]):
            page.ocr_status = "no_text_graphic"
            warnings.append(f"Page {number}: isolated oversized filled graphic, no text detected")
            return
        if angle:
            warnings.append(f"Page {number}: OCR region corrected {angle} degrees counterclockwise")
        orientation = {0: 1, 90: 8, 180: 3, 270: 6}[angle]
        ordered = reading_order(lines, box=ordering_boxes(lines),
                                ruled=len(lines) >= 4 and ruled_grid(view))
        for text, score, points in ordered:
            mapped = [transform(*inverse_orientation(x, y, *image.size, orientation))
                      for x, y in points]
            polygon = checked_quad(mapped, page.width, page.height, warnings, number)
            box = rectangle(polygon, system)
            if any(is_duplicate(block, text, box, number) for block in assembler.blocks):
                warnings.append(f"Page {number}: overlapping OCR line suppressed")
                continue
            if score < self.settings.low_confidence:
                warnings.append(f"Page {number}: low confidence block {len(assembler.blocks)}")
            assembler.add_block(text, block_type="ocr_line", page_number=number, bbox=box,
                                polygon=polygon, confidence=float(score), extraction_method="PaddleOCR",
                                model_id=f"{DET}+{REC[self.settings.language]}")
            page.ocr_status = "success"
        if suspect:
            page.ocr_status = SUSPECT
            warnings.append(f"Page {number}: {SUSPECT}")
        if page.ocr_status == "empty":
            warnings.append(f"Page {number}: no additional OCR text")


def normalized_text(text):
    """Match typographic variants while preserving word and symbol differences."""
    punctuation = str.maketrans({"’": "'", "‘": "'", "–": "-", "—": "-", "‑": "-"})
    folded = unicodedata.normalize("NFKC", text).casefold().translate(punctuation)
    return re.sub(r" *([/\-]) *", r"\1", " ".join(folded.split()))


def is_duplicate(block, text, box, page_number):
    existing = block.bbox
    if (existing is None or block.page_number != page_number
            or existing.coordinate_system != box.coordinate_system
            or normalized_text(block.text) != normalized_text(text)):
        return False
    width = min(existing.x1, box.x1) - max(existing.x0, box.x0)
    height = min(existing.y1, box.y1) - max(existing.y0, box.y0)
    return (width > 0 and height > 0
            and width >= .50 * min(existing.x1-existing.x0, box.x1-box.x0)
            and height >= .70 * min(existing.y1-existing.y0, box.y1-box.y0))


def is_solid_shape(image, prediction):
    """Reject a filled blob mistaken for a rounded glyph in an embedded image."""
    text, _, points = prediction
    if text.strip() not in {"0", "O", "o", "\u2022"}:
        return False
    box = rectangle(points)
    crop = image.crop((floor(box.x0), floor(box.y0), ceil(box.x1), ceil(box.y1))).convert("L")
    w, h = crop.size
    if min(w, h) < 12 or not .65 <= w / h <= 1.5:
        return False
    dark, light = crop.getextrema()
    if light - dark < 80:
        return False
    threshold = (dark + light) / 2
    center = crop.crop((w//4, h//4, w-w//4, h-h//4))
    return (sum(crop.histogram()[:ceil(threshold)]) >= .42 * w * h
            and center.getextrema()[1] < threshold)


def isolated_graphic(image, prediction):
    """Require the only visible ink to be inside an oversized filled candidate."""
    text, _, points = prediction
    if text.strip() != "\u2022" or not is_solid_shape(image, prediction):
        return False
    box = rectangle(points)
    if min(box.x1 - box.x0, box.y1 - box.y0) < .12 * min(image.size):
        return False
    gray = image.convert("L")
    crop = gray.crop((floor(box.x0), floor(box.y0), ceil(box.x1), ceil(box.y1)))
    dark, light = crop.getextrema()
    threshold = ceil((dark+light) / 2)
    return sum(gray.histogram()[:threshold]) == sum(crop.histogram()[:threshold])


def ordering_slope(lines):
    """Use corroborating OCR edge angles for ordering without remapping stored boxes."""
    slopes = []
    for _, _, points in lines:
        (x0, y0), (x1, y1), *_ = points
        dx = x1 - x0
        if dx <= max(12, rectangle(points).y1 - rectangle(points).y0):
            continue
        slope = (y1 - y0) / dx
        if .02 <= abs(slope) <= .20:
            slopes.append(slope)
    if len(slopes) < 3:
        return 0
    candidate = median(slopes)
    return candidate if sum(abs(s - candidate) < .04 for s in slopes) >= 3 else 0


def ordering_boxes(lines):
    def original(line):
        return rectangle(line[2])

    slope = ordering_slope(lines)
    if not slope:
        return original

    def projected(line):
        return rectangle([(x + slope*y, y - slope*x) for x, y in line[2]])

    def row_pairs(box):
        return sum(len(row) * (len(row)-1) // 2 for row in _rows(lines, box))

    return projected if row_pairs(projected) > row_pairs(original) else original


class ImageExtractor(BaseExtractor):
    def __init__(self, service):
        self.service = service

    def extract(self, file_path, document_id=None):
        start = time.perf_counter()
        doc_id = source_document_id(file_path, document_id)
        assembler = TextAssembler()
        warnings, errors = [], []
        try:
            if file_path.stat().st_size > self.service.limits["max_file_size_mb"] * 1024**2:
                raise ValueError("Image exceeds file limit")
            with Image.open(file_path, formats=["PNG", "JPEG"]) as src:
                self.service.validate_size(*src.size)
                if getattr(src, "n_frames", 1) != 1:
                    raise ValueError("Animated images unsupported")
                w, h = src.size
                fmt = src.format.lower()
                exif_orientation = src.getexif().get(274)
                orientation = 1 if exif_orientation is None else exif_orientation
                if orientation not in range(1, 9):
                    raise ValueError("Invalid EXIF orientation")
                upright = ImageOps.exif_transpose(src)
                if upright.has_transparency_data:
                    rgba = upright.convert("RGBA")
                    upright = Image.new("RGB", rgba.size, "white")
                    upright.paste(rgba, mask=rgba.getchannel("A"))
                image = upright.convert("RGB")
        except Exception as exc:
            return make_error_document(file_path, document_id=doc_id, source_format=file_path.suffix[1:],
                                       extraction_method="Pillow", status="failed", error=str(exc))
        page = PageInfo(page_number=1, width=w, height=h, image_count=1,
                        coordinate_system="image_pixels_top_left", exif_orientation=exif_orientation)
        try:
            self.service.read(image, page, assembler, warnings,
                              lambda x, y: inverse_orientation(x, y, w, h, orientation),
                              "image_pixels_top_left")
        except Exception as exc:
            page.ocr_status = "failed"
            errors.append(f"Page 1: {exc}")
        page.char_count = len(assembler.full_text)
        page.ocr_required = page.ocr_status not in {"success", "blank", "no_text_graphic"}
        page.errors = errors.copy()
        page.warnings = warnings.copy()
        if errors:
            page.extraction_status = "partial" if assembler.blocks else "failed"
        elif page.ocr_status in {"blank", "no_text_graphic"}:
            page.extraction_status = "empty"
        elif page.ocr_required:
            page.extraction_status = "partial" if assembler.blocks else "ocr_required"
        else:
            page.extraction_status = "success"
        return CommonDocument(
            document_id=doc_id, source_filename=file_path.name, source_format=fmt, detected_format=fmt,
            pages=[page], blocks=assembler.blocks, original_extracted_text=assembler.full_text,
            extraction_method="Pillow+PaddleOCR", warnings=warnings, errors=errors,
            extraction_status=("ocr_required" if page.ocr_required and not errors else page.extraction_status),
            ocr_required=page.ocr_required, ocr_required_pages=[1] if page.ocr_required else [],
            provenance={"coordinate_system": "image_pixels_top_left", "language": "en"},
            performance=ExtractionPerformance(extraction_ms=(time.perf_counter()-start)*1000,
                                              ocr_loaded=self.service.loaded),
        )
