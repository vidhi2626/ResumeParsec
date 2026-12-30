"""Synthetic fixture generation and categorical integrity verification."""

from collections import Counter
from contextlib import closing
from dataclasses import asdict
from hashlib import sha256
from io import BytesIO
from pathlib import Path, PurePosixPath
import re
import stat
from tempfile import gettempdir
from typing import Literal

from PIL import Image
from pydantic import Field, ValidationError
import pypdfium2 as pdfium
from pypdfium2 import raw as pdf

from src.converter_process import temporary_converter_directory
from src.evaluation.ground_truth.schemas import (
    AnnotationMetadata, AnnotationProvenance, Digest, GroundTruthBlock,
    GroundTruthDocument, GroundTruthDocumentReference, GroundTruthManifest,
    GroundTruthModel, GroundTruthPage, LanguageMetadata, ManifestIntegrity, OpaqueId,
)

from .legacy_word import MAX_DOC_BYTES, fixture_doc_text
from .rendering import FONT_FILES, GenerationError, native_elements, raster_geometry, source_bytes
from .specifications import CREATED, DEFAULT_SEED, HEIGHT, VERSION, WIDTH, Fixture, specifications

PROJECT_ROOT = Path(__file__).resolve().parents[3]
EVALUATION_ROOT = PROJECT_ROOT / "reports" / "evaluation_fixtures"
ARTIFACT_PATH = re.compile(r"(sources|references|negative)/[a-z0-9][a-z0-9.-]*")
NEGATIVES = {
    "truncated.pdf": ("corrupted_source", b"%PDF-1.4\n1 0 obj\n<<"),
    "invalid.pdf": ("invalid_signature", b"synthetic invalid signature\n"),
    "extension.jpg": ("incorrect_extension", None),
    "malformed.json": ("malformed_reference", b"{"),
    "obscured.png": ("destructive_raster", None),
}


class FixtureEntry(GroundTruthModel):
    fixture_id: OpaqueId
    family_id: OpaqueId
    source_format: str
    category: str
    language_tag: str
    layout: str
    features: tuple[str, ...]
    page_count: int = Field(ge=1, strict=True)
    page_convention: Literal["physical", "logical"]
    difficulty: str
    transformations: dict[str, str | float | int | bool]
    seed: int
    source_path: str
    reference_path: str
    source_sha256: Digest
    reference_sha256: Digest
    annotation_status: Literal["draft"] = "draft"
    training_eligible: Literal[False] = False
    limitations: tuple[str, ...]


class NegativeEntry(GroundTruthModel):
    path: str
    category: str
    sha256: Digest


class FixtureInventory(GroundTruthModel):
    generator_version: Literal["2"]
    seed: int = Field(ge=0, le=2**32-1, strict=True)
    fonts: tuple[str, ...]
    ground_truth: GroundTruthManifest
    fixtures: tuple[FixtureEntry, ...]
    negative: tuple[NegativeEntry, ...]

    def coverage(self) -> dict[str, dict[str, int]]:
        """Return aggregate fixture metadata without source or reference text."""
        fields = ("source_format", "category", "layout", "difficulty", "family_id", "annotation_status")
        return {field: dict(sorted(Counter(getattr(item, field) for item in self.fixtures).items()))
                for field in fields}


IssueCode = Literal[
    "unsafe_root", "unsafe_path", "missing_manifest", "invalid_manifest", "unsupported_version",
    "duplicate_fixture_id", "duplicate_reference_id", "manifest_count", "coverage_mismatch",
    "unexpected_artifact", "missing_source", "missing_reference", "source_digest",
    "reference_digest", "invalid_reference", "reference_identity", "reference_mismatch",
    "source_structure", "negative_inventory", "negative_artifact", "unreadable_artifact",
]


class FixtureIssue(GroundTruthModel):
    code: IssueCode
    fixture_id: OpaqueId | None = None


class FixtureCheck(GroundTruthModel):
    issues: tuple[FixtureIssue, ...] = ()
    valid_fixtures: int = 0
    negatives: int = 0

    @property
    def ok(self) -> bool:
        return not self.issues


def _digest(data: bytes) -> str:
    return sha256(data).hexdigest()


def _json(model: GroundTruthModel) -> bytes:
    return (model.model_dump_json(indent=2) + "\n").encode("utf-8")


def _no_links(path: Path) -> bool:
    for part in (*reversed(path.parents), path):
        try:
            flags = getattr(part.lstat(), "st_file_attributes", 0)
            if part.is_symlink() or flags & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                return False
        except FileNotFoundError:
            continue
    return True


def _approved_root(value: str | Path) -> Path:
    path = Path(value)
    if ".." in path.parts or (path.drive and not path.is_absolute()):
        raise GenerationError("unsafe_root")
    path = path.absolute()
    temp = Path(gettempdir()).resolve()
    evaluation_output = path != EVALUATION_ROOT and path.is_relative_to(EVALUATION_ROOT)
    temporary_output = path != temp and path.is_relative_to(temp) and not path.is_relative_to(PROJECT_ROOT)
    if not (evaluation_output or temporary_output):
        raise GenerationError("unsafe_root")
    if any(name.endswith((".", " ")) or ":" in name for name in path.parts[1:]) or path.is_reserved():
        raise GenerationError("unsafe_root")
    if not _no_links(path) or path.resolve() != path:
        raise GenerationError("unsafe_root")
    return path


def _member(root: Path, relative: str) -> Path:
    if not ARTIFACT_PATH.fullmatch(relative):
        raise GenerationError("unsafe_path")
    path = root.joinpath(*PurePosixPath(relative).parts)
    if not _no_links(path) or path.resolve() != path:
        raise GenerationError("unsafe_path")
    return path


def _source_path(spec: Fixture) -> str:
    return f"sources/{spec.fixture_id}.{spec.extension}"


def _reference_path(spec: Fixture) -> str:
    return f"references/{spec.fixture_id}.json"


def reference_for(spec: Fixture, source_sha256: str) -> GroundTruthDocument:
    """Build draft expectations from authored anchors and text without opening source files."""
    pages, blocks = [], []
    for page_number, page in enumerate(spec.pages, 1):
        dimensions, frame, boxes = (None, None), None, [None] * len(page.lines)
        if spec.extension in {"png", "jpg", "jpeg"}:
            dimensions, boxes = raster_geometry(page, spec.transform)
            frame = "image_pixels_top_left"
        elif spec.extension == "pdf":
            dimensions, frame = (WIDTH, HEIGHT), "pdf_points_top_left"
        pages.append(GroundTruthPage(
            page_number=page_number, reference_text=spec.newline.join(line.text for line in page.lines),
            width=dimensions[0], height=dimensions[1], coordinate_frame=frame,
            intentionally_empty=not page.lines,
        ))
        for index, (line, box) in enumerate(zip(page.lines, boxes, strict=True)):
            blocks.append(GroundTruthBlock(
                block_id=f"p{page_number}-b{index}", page_number=page_number,
                reference_text=line.text, reading_order=len(blocks), bbox=box,
                coordinate_frame=frame if box is not None else None, block_type=line.kind,
            ))
    return GroundTruthDocument(
        evaluation_document_id=f"ref-{spec.fixture_id}", source_id=spec.fixture_id,
        source_sha256=source_sha256, source_format=spec.extension,
        language=LanguageMetadata(primary_tag=spec.language), created_at=CREATED,
        annotation=AnnotationMetadata(
            status="draft", annotator_id="synthetic-generator",
            provenance=AnnotationProvenance(method="synthetic_fixture", reference_id=spec.family.key),
        ),
        schema_version="1", pages=tuple(pages), blocks=tuple(blocks), training_eligible=False,
    )


def _entry(spec: Fixture, seed: int, source_hash: str, reference_hash: str) -> FixtureEntry:
    limits = {
        "pdf": ("authored-reading-order", "visual-whitespace", "page-geometry-only"),
        "docx": ("logical-page", "no-geometry"),
        "doc": ("logical-page", "no-geometry", "converter-metadata-may-vary"),
        "rtf": ("logical-page", "no-geometry", "reader-dependent-layout"),
        "txt": ("logical-page", "no-geometry"),
    }.get(spec.extension, ("font-metric-boxes",))
    if spec.language == "und":
        limits += ("unicode-serialization-only",)
    difficulty = {"scanned": "clean-scan", "mixed": "mixed", "hybrid": "hybrid"}.get(
        spec.category, spec.transform.name,
    )
    return FixtureEntry(
        fixture_id=spec.fixture_id, family_id=spec.family.key, source_format=spec.extension,
        category=spec.category, language_tag=spec.language, layout=spec.family.layout,
        features=spec.family.features, page_count=len(spec.pages),
        page_convention="logical" if spec.extension in {"docx", "doc", "rtf", "txt"} else "physical",
        difficulty=difficulty, transformations=asdict(spec.transform), seed=seed,
        source_path=_source_path(spec), reference_path=_reference_path(spec),
        source_sha256=source_hash, reference_sha256=reference_hash, limitations=limits,
    )


def _negative_bytes(name: str, seed: int) -> bytes:
    _, data = NEGATIVES[name]
    if data is not None:
        return data
    if name == "extension.jpg":
        blank = next(spec for spec in specifications() if spec.fixture_id == "quiet-png")
        return source_bytes(blank, seed)
    # A fully obscured image has no transcription reference.
    image = Image.new("L", (120, 80), 0)
    result = BytesIO()
    image.save(result, "PNG")
    return result.getvalue()


def _pdf_structure(spec: Fixture, data: bytes) -> bool:
    with pdfium.PdfDocument(data) as document:
        if len(document) != len(spec.pages):
            return False
        for index, authored in enumerate(spec.pages):
            with closing(document[index]) as page:
                kinds = Counter(obj.type for obj in page.get_objects())
                scanned = spec.category == "scanned" or (spec.category == "mixed" and index == 2)
                hybrid = spec.category == "hybrid"
                digital_lines = [line.text for line in authored.lines if not scanned and not (hybrid and line.raster)]
                if kinds[pdf.FPDF_PAGEOBJ_IMAGE] != int(scanned or hybrid):
                    return False
                if kinds[pdf.FPDF_PAGEOBJ_TEXT] != len(digital_lines) or page.get_size() != (WIDTH, HEIGHT):
                    return False
                if digital_lines:
                    with closing(page.get_textpage()) as text:
                        digital_text = text.get_text_range()
                        if any(line not in digital_text for line in digital_lines):
                            return False
    return True


def _source_matches(spec: Fixture, seed: int, data: bytes) -> bool:
    if spec.extension == "doc":
        story = []
        for kind, value in native_elements(spec):
            if kind == "table":
                for left, right in zip(value[::2], value[1::2], strict=True):
                    story.append(f"{left}\x07{right}\x07\x07")
            else:
                story.append(value.text + "\r")
        return fixture_doc_text(data) == "".join(story)
    if data != source_bytes(spec, seed):
        return False
    if spec.extension == "pdf":
        return data.startswith(b"%PDF-") and _pdf_structure(spec, data)
    if spec.extension in {"png", "jpg", "jpeg"}:
        with Image.open(BytesIO(data)) as image:
            image.load()
            return (image.format == ("PNG" if spec.extension == "png" else "JPEG")
                    and image.mode == ("L" if spec.transform.grayscale else "RGB")
                    and image.size == raster_geometry(spec.pages[0], spec.transform)[0])
    if spec.extension == "docx":
        return data.startswith(b"PK\x03\x04")
    if spec.extension == "rtf":
        return data.startswith(b"{\\rtf1") and data.endswith(b"}")
    return True


def _validation_codes(error: ValidationError, *, manifest: bool) -> set[str]:
    specific = {
        "duplicate_document_id": "duplicate_reference_id",
        "manifest_document_count_mismatch": "manifest_count",
        "manifest_annotation_counts_mismatch": "manifest_count",
    }
    return {
        "unsupported_version" if item["loc"] and item["loc"][-1] in {"schema_version", "generator_version"}
        else specific.get(item["type"], "invalid_manifest" if manifest else "invalid_reference")
        for item in error.errors(include_input=False, include_context=False, include_url=False)
    }


def _verify(root: Path) -> FixtureCheck:
    issues = []

    def issue(code, fixture_id=None):
        issues.append(FixtureIssue(code=code, fixture_id=fixture_id))

    marker = root / "manifest.json"
    if not _no_links(marker):
        return FixtureCheck(issues=(FixtureIssue(code="unsafe_path"),))
    try:
        inventory = FixtureInventory.model_validate_json(marker.read_bytes())
    except FileNotFoundError:
        return FixtureCheck(issues=(FixtureIssue(code="missing_manifest"),))
    except ValidationError as error:
        return FixtureCheck(issues=tuple(FixtureIssue(code=code)
                                        for code in sorted(_validation_codes(error, manifest=True))))
    except OSError:
        return FixtureCheck(issues=(FixtureIssue(code="unreadable_artifact"),))

    specs = {item.fixture_id: item for item in specifications()}
    entries = {item.fixture_id: item for item in inventory.fixtures}
    links = {item.source_id: item for item in inventory.ground_truth.documents}
    if len(entries) != len(inventory.fixtures):
        issue("duplicate_fixture_id")
    if len(links) != len(inventory.ground_truth.documents):
        issue("duplicate_reference_id")
    if len(inventory.fixtures) != len(inventory.ground_truth.documents):
        issue("manifest_count")
    if (entries.keys() != specs.keys() or links.keys() != specs.keys()
            or inventory.fonts != tuple(FONT_FILES.values())
            or inventory.ground_truth.dataset_id != "synthetic-evaluation-v1"
            or inventory.ground_truth.created_at.isoformat() != CREATED.replace("Z", "+00:00")):
        issue("coverage_mismatch")

    def read(path, missing_code, fixture_id=None, *, limit=None):
        try:
            member = _member(root, path)
            if limit is None:
                return member.read_bytes()
            with member.open("rb") as stream:
                data = stream.read(limit+1)
            if len(data) > limit:
                issue("source_structure", fixture_id)
                return None
            return data
        except GenerationError:
            issue("unsafe_path", fixture_id)
        except FileNotFoundError:
            issue(missing_code, fixture_id)
        except OSError:
            issue("unreadable_artifact", fixture_id)
        return None

    good = 0
    for key, spec in specs.items():
        entry = entries.get(key)
        if entry is None:
            continue
        before = len(issues)
        if entry != _entry(spec, inventory.seed, entry.source_sha256, entry.reference_sha256):
            issue("coverage_mismatch", key)
        source_path, reference_path = _source_path(spec), _reference_path(spec)
        for supplied, expected in ((entry.source_path, source_path), (entry.reference_path, reference_path)):
            if supplied != expected:
                issue("unsafe_path" if not ARTIFACT_PATH.fullmatch(supplied) else "coverage_mismatch", key)
        source = read(source_path, "missing_source", key,
                      limit=MAX_DOC_BYTES if spec.extension == "doc" else None)
        reference = read(reference_path, "missing_reference", key)
        if source is not None:
            if _digest(source) != entry.source_sha256:
                issue("source_digest", key)
            else:
                try:
                    if not _source_matches(spec, inventory.seed, source):
                        issue("source_structure", key)
                except (RuntimeError, OSError, ValueError, pdfium.PdfiumError):
                    issue("source_structure", key)
        link = links.get(key)
        if (link is None or link.evaluation_document_id != f"ref-{key}"
                or link.annotation_status != entry.annotation_status
                or link.source_sha256 != entry.source_sha256
                or link.reference_sha256 != entry.reference_sha256):
            issue("reference_identity", key)
        if reference is not None:
            if _digest(reference) != entry.reference_sha256:
                issue("reference_digest", key)
            try:
                model = GroundTruthDocument.model_validate_json(reference)
            except ValidationError as error:
                for code in sorted(_validation_codes(error, manifest=False)):
                    issue(code, key)
            else:
                if (model.evaluation_document_id != f"ref-{key}" or model.source_id != key
                        or model.source_sha256 != entry.source_sha256 or model.annotation_status != "draft"):
                    issue("reference_identity", key)
                if model != reference_for(spec, entry.source_sha256):
                    issue("reference_mismatch", key)
        good += len(issues) == before

    negatives = {entry.path: entry for entry in inventory.negative}
    expected_negative = {f"negative/{name}" for name in NEGATIVES}
    if negatives.keys() != expected_negative or len(negatives) != len(inventory.negative):
        issue("negative_inventory")
    if any(not ARTIFACT_PATH.fullmatch(path) for path in negatives):
        issue("unsafe_path")
    negative_good = 0
    for name, (category, _) in NEGATIVES.items():
        path = f"negative/{name}"
        expected = _negative_bytes(name, inventory.seed)
        data = read(path, "negative_artifact")
        if negatives.get(path) != NegativeEntry(path=path, category=category, sha256=_digest(expected)) or data != expected:
            issue("negative_artifact")
        else:
            negative_good += 1

    expected_roots = {
        "sources": {Path(_source_path(spec)).name for spec in specs.values()},
        "references": {Path(_reference_path(spec)).name for spec in specs.values()},
        "negative": {Path(path).name for path in expected_negative},
    }
    try:
        if {item.name for item in root.iterdir()} - (expected_roots.keys() | {"manifest.json"}):
            issue("unexpected_artifact")
        for folder, names in expected_roots.items():
            directory = root / folder
            if _no_links(directory) and directory.is_dir() and {item.name for item in directory.iterdir()} - names:
                issue("unexpected_artifact")
    except OSError:
        issue("unreadable_artifact")
    return FixtureCheck(issues=tuple(issues), valid_fixtures=good, negatives=negative_good)


def verify_corpus(output_root: str | Path) -> FixtureCheck:
    """Verify published fixtures and return categorical, content-free diagnostics."""
    try:
        root = _approved_root(output_root)
    except (GenerationError, OSError, ValueError):
        return FixtureCheck(issues=(FixtureIssue(code="unsafe_root"),))
    return _verify(root)


def generate_corpus(output_root: str | Path, *, seed: int = DEFAULT_SEED) -> FixtureInventory:
    """Build a complete corpus in a fresh directory and publish its manifest last."""
    if isinstance(seed, bool) or not isinstance(seed, int) or not 0 <= seed < 2**32:
        raise GenerationError("invalid_seed")
    root = _approved_root(output_root)
    boundary = EVALUATION_ROOT if root.is_relative_to(EVALUATION_ROOT) else Path(gettempdir()).resolve()
    if root.exists() or any((parent / "manifest.json").exists() for parent in root.parents
                            if parent != boundary and parent.is_relative_to(boundary)):
        raise GenerationError("output_conflict")
    root.parent.mkdir(parents=True, exist_ok=True)
    with temporary_converter_directory(prefix=".fixture-build-", parent=root.parent) as stage:
        for subdir in ("sources", "references", "negative"):
            (stage / subdir).mkdir()
        entries, links = [], []
        for spec in specifications():
            source = source_bytes(spec, seed, stage)
            source_hash = _digest(source)
            reference = reference_for(spec, source_hash)
            reference_data = _json(reference)
            entry = _entry(spec, seed, source_hash, _digest(reference_data))
            (stage / entry.source_path).write_bytes(source)
            (stage / entry.reference_path).write_bytes(reference_data)
            entries.append(entry)
            links.append(GroundTruthDocumentReference(
                evaluation_document_id=reference.evaluation_document_id, source_id=spec.fixture_id,
                source_sha256=source_hash, reference_sha256=entry.reference_sha256, annotation_status="draft",
            ))
        negatives = []
        for name, (category, _) in NEGATIVES.items():
            path = f"negative/{name}"
            data = _negative_bytes(name, seed)
            (stage / path).write_bytes(data)
            negatives.append(NegativeEntry(path=path, category=category, sha256=_digest(data)))
        inventory = FixtureInventory(
            generator_version=VERSION, seed=seed, fonts=tuple(FONT_FILES.values()),
            fixtures=tuple(entries), negative=tuple(negatives),
            ground_truth=GroundTruthManifest(
                dataset_id="synthetic-evaluation-v1", schema_version="1", created_at=CREATED,
                documents=tuple(links), integrity=ManifestIntegrity(document_count=len(links)),
            ),
        )
        (stage / "manifest.json").write_bytes(_json(inventory))
        checked = _verify(stage)
        if not checked.ok:
            codes = ",".join(sorted({item.code for item in checked.issues}))
            raise GenerationError(f"generated_corpus_invalid ({codes})")
        try:
            root.mkdir(exist_ok=False)
        except FileExistsError:
            raise GenerationError("output_conflict") from None
        for name in ("sources", "references", "negative", "manifest.json"):
            (stage / name).rename(root / name)
    return inventory
