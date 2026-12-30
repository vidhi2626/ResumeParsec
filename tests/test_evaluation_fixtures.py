from contextlib import closing
from hashlib import sha256
from pathlib import Path
from struct import pack_into, unpack_from
from time import monotonic, sleep
from xml.etree import ElementTree
import json
import os
import shutil
import subprocess
import sys

from docx import Document
from PIL import Image
import pypdfium2 as pdfium
from pypdfium2 import raw as pdf
import pytest
import psutil

from scripts.generate_evaluation_fixtures import main
from src.evaluation.fixtures import GenerationError, generate_corpus, verify_corpus
from src.evaluation.fixtures import corpus as module, rendering
from src.evaluation.fixtures.legacy_word import MAX_DOC_BYTES, InvalidWordDocument, fixture_doc_lines
from src.evaluation.ground_truth.schemas import GroundTruthDocument


@pytest.fixture(scope="module")
def corpus(tmp_path_factory):
    root = tmp_path_factory.mktemp("evaluation") / "corpus"
    return root, generate_corpus(root)


def _read(root, key):
    return GroundTruthDocument.model_validate_json((root / "references" / f"{key}.json").read_bytes())


def test_corpus_formats_status_and_checksums(corpus):
    root, inventory = corpus
    assert inventory.coverage()["source_format"] == {
        "doc": 2, "docx": 2, "jpeg": 6, "jpg": 6, "pdf": 26, "png": 14, "rtf": 2, "txt": 3,
    }
    assert len(inventory.coverage()["family_id"]) == 18
    assert inventory.ground_truth.annotation_status_counts.model_dump() == {
        "draft": 61, "annotated": 0, "verified": 0,
    }
    result = verify_corpus(root)
    assert result.ok and (result.valid_fixtures, result.negatives) == (61, 5)
    assert inventory.ground_truth.schema_version == "1"
    assert not inventory.ground_truth.training_eligible
    for item in inventory.fixtures:
        assert not item.training_eligible
        assert sha256((root / item.source_path).read_bytes()).hexdigest() == item.source_sha256
        assert sha256((root / item.reference_path).read_bytes()).hexdigest() == item.reference_sha256
        reference = _read(root, item.fixture_id)
        assert reference.annotation.status == "draft" and reference.annotation.verified_at is None
        assert reference.training_eligible is False
    assert {file.name for file in (root / "negative").iterdir()} == {
        "truncated.pdf", "invalid.pdf", "extension.jpg", "malformed.json", "obscured.png",
    }
    with Image.open(root / "negative/extension.jpg") as image:
        assert image.format == "PNG"


@pytest.mark.parametrize(("name", "expected"), [
    ("atlas-digital", [(8, 0)]), ("atlas-scanned", [(0, 1)]),
    ("harbor-mixed", [(3, 0), (0, 0), (0, 1)]), ("linen-hybrid", [(2, 1)]),
])
def test_pdf_objects_distinguish_digital_scan_and_hybrid(corpus, name, expected):
    root, _ = corpus
    with pdfium.PdfDocument(root / "sources" / (name + ".pdf")) as document:
        actual = []
        for page in document:
            with closing(page):
                kinds = [obj.type for obj in page.get_objects()]
                with closing(page.get_textpage()) as layer:
                    if name == "linen-hybrid":
                        assert "Digital project summary" in layer.get_text_range()
                        assert "Raster certificate" not in layer.get_text_range()
                actual.append((kinds.count(pdf.FPDF_PAGEOBJ_TEXT), kinds.count(pdf.FPDF_PAGEOBJ_IMAGE)))
        assert actual == expected


def test_golden_reading_order_and_empty_pages(corpus):
    root, _ = corpus
    beacon = _read(root, "beacon-digital")
    assert beacon.pages[0].reference_text == (
        "Milo Beacon\nSkills\nPython\nData modeling\nExperience\nBeacon Studio\n"
        "Built test dashboards\nFictional portfolio - 2025"
    )
    harbor = _read(root, "harbor-mixed")
    assert [(p.page_number, p.intentionally_empty) for p in harbor.pages] == [(1, False), (2, True), (3, False)]
    assert [(b.page_number, b.reading_order, b.reference_text) for b in harbor.blocks] == [
        (1, 0, "Harbor study"), (1, 1, "Page one"), (1, 2, "Shared header exercise"),
        (3, 3, "Harbor study"), (3, 4, "Page three"), (3, 5, "Invented diploma"),
    ]
    assert harbor.pages[1].reference_text == ""
    kelp = _read(root, "kelp-raster")
    assert kelp.blocks[1].reference_text == kelp.blocks[2].reference_text == "Python"
    assert kelp.blocks[1].bbox.x1 < kelp.blocks[2].bbox.x0
    for key in ("quiet-png", "mark-png"):
        reference = _read(root, key)
        assert reference.pages[0].intentionally_empty and not reference.blocks
    with Image.open(root / "sources/quiet-png.png") as blank, Image.open(root / "sources/mark-png.png") as graphic:
        assert blank.convert("L").getextrema() == (255, 255)
        assert graphic.convert("L").getextrema() == (65, 255)


def test_golden_native_documents(corpus):
    root, _ = corpus
    docx = Document(root / "sources/mosaic-docx.docx")
    assert docx.paragraphs[0].style.name == "Heading 1"
    assert docx.paragraphs[-1].text == "\u2022 Built sample index"
    assert [[cell.text for cell in row.cells] for row in docx.tables[0].rows] == [
        ["Skill", "Level"], ["Python", "Advanced"],
    ]
    rtf = (root / "sources/mosaic-rtf.rtf").read_bytes()
    assert rtf.startswith(b"{\\rtf1") and b"\\u8226? Built sample index" in rtf
    assert b"\\intbl Skill\\cell Level\\cell\\row" in rtf
    for name in ("mosaic", "nova"):
        raw = (root / "sources" / f"{name}-doc.doc").read_bytes()
        assert raw[:8] == bytes.fromhex("d0cf11e0a1b11ae1")
        assert "WordDocument".encode("utf-16-le") in raw
        assert _read(root, f"{name}-doc").pages[0].width is None


def test_golden_text_bytes_unicode_and_whitespace(corpus):
    root, _ = corpus
    expected = "  Fictional Caf\u00e9  \nCafe\u0301\tPython  SQL\nrepeat repeat\nrepeat repeat\nDates: 2021\u20132024"
    for variant, newline in (("lf", "\n"), ("crlf", "\r\n")):
        key = f"spaces-{variant}"
        text = expected.replace("\n", newline)
        assert (root / "sources" / f"{key}.txt").read_bytes() == text.encode()
        assert _read(root, key).pages[0].reference_text == text
    unicode = _read(root, "scripts-utf8")
    assert unicode.language.primary_tag == "und"
    assert unicode.pages[0].reference_text == "Schema example: \u6771\u4eac \u2022 \u0628\u062d\u062b"


@pytest.mark.parametrize(("key", "size"), [
    ("atlas-low-resolution", (446, 570)), ("beacon-rotate-90", (920, 720)),
    ("cobalt-rotate-180", (720, 920)), ("delta-rotate-270", (920, 720)),
    ("ember-skew-positive", (784, 968)), ("fjord-skew-negative", (784, 968)),
])
def test_raster_dimensions_and_transformed_ink(corpus, key, size):
    root, inventory = corpus
    entry = next(entry for entry in inventory.fixtures if entry.fixture_id == key)
    document = _read(root, key)
    with Image.open(root / entry.source_path) as source:
        assert source.size == size
        assert (document.pages[0].width, document.pages[0].height) == size
        for block in document.blocks:
            box = block.bbox
            region = source.crop((int(box.x0), int(box.y0), round(box.x1), round(box.y1))).convert("L")
            assert region.getextrema()[0] < 100
    if key == "beacon-rotate-90":
        assert document.blocks[-1].bbox.x0 > 800


def test_independent_generation_and_reproducibility(corpus, tmp_path, capsys):
    first, inventory = corpus
    second = tmp_path / "second"
    assert main(["generate", "--output-dir", str(second)]) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["valid_fixtures"] == 61 and output["negatives"] == 5
    forbidden = ("src.extraction", "src.pipeline", "src.quality", "src.storage", "paddle", "paddleocr")
    code = """
import json, sys
from src.evaluation.fixtures import verify_corpus
report = verify_corpus(sys.argv[1])
assert report.ok
print(json.dumps(list(sys.modules)))
"""
    result = subprocess.run([sys.executable, "-c", code, str(second)], capture_output=True, check=True)
    assert not any(name == stem or name.startswith(stem + ".")
                   for name in json.loads(result.stdout) for stem in forbidden)
    again = module.FixtureInventory.model_validate_json((second / "manifest.json").read_bytes())
    assert inventory.coverage() == again.coverage()
    assert inventory == again
    paths = sorted(path.relative_to(first) for path in first.rglob("*") if path.is_file())
    assert paths == sorted(path.relative_to(second) for path in second.rglob("*") if path.is_file())
    assert len(paths) == 128
    for path in paths:
        assert (first / path).read_bytes() == (second / path).read_bytes(), path
    for a, b in zip(inventory.fixtures, again.fixtures, strict=True):
        assert _read(first, a.fixture_id) == _read(second, b.fixture_id)


def test_noise_is_the_seeded_raster_variant():
    spec = next(spec for spec in module.specifications() if spec.fixture_id == "grove-noise")
    a = module.source_bytes(spec, 27)
    assert module.source_bytes(spec, 27) == a != module.source_bytes(spec, 28)
    assert module.reference_for(spec, "a"*64).pages[0].reference_text.startswith("Grove milestones\n")


def test_reference_generation_without_production_or_renderer_calls(monkeypatch):
    def fail(*args):
        pytest.fail("reference generator attempted source rendering")

    monkeypatch.setattr(module, "source_bytes", fail)
    doc = module.reference_for(module.specifications()[0], "a"*64)
    assert doc.blocks[0].reference_text == "Iris Vector"
    assert doc.annotation.provenance.method == "synthetic_fixture"


def _edit_manifest(root, edit):
    file = root / "manifest.json"
    manifest = json.loads(file.read_bytes())
    edit(manifest)
    file.write_text(json.dumps(manifest), encoding="utf-8")


def _replace_reference(root, edit, key="atlas-digital"):
    path = root / "references" / f"{key}.json"
    document = json.loads(path.read_bytes())
    edit(document)
    path.write_bytes(json.dumps(document).encode())
    digest = sha256(path.read_bytes()).hexdigest()

    def change(manifest):
        next(f for f in manifest["fixtures"] if f["fixture_id"] == key)["reference_sha256"] = digest
        next(d for d in manifest["ground_truth"]["documents"] if d["source_id"] == key)["reference_sha256"] = digest

    _edit_manifest(root, change)


@pytest.mark.parametrize(("mutation", "expected"), [
    ("corrupt-source", "source_digest"), ("missing-source", "missing_source"),
    ("missing-reference", "missing_reference"), ("bad-json", "invalid_reference"),
    ("changed-reference", "reference_digest"), ("duplicate-fixture", "duplicate_fixture_id"),
    ("duplicate-reference", "duplicate_reference_id"), ("count", "manifest_count"),
    ("wrong-page", "invalid_reference"), ("bad-order", "invalid_reference"),
    ("bad-box", "invalid_reference"), ("schema", "unsupported_version"),
    ("verified-without-proof", "invalid_reference"), ("ineligible", "invalid_reference"),
    ("absolute-path", "unsafe_path"), ("traversal", "unsafe_path"),
    ("unexpected", "unexpected_artifact"), ("rehashed-reference", "reference_mismatch"),
    ("rehashed-source", "source_structure"), ("negative-corruption", "negative_artifact"),
])
def test_integrity_rejects_tampering(corpus, tmp_path, mutation, expected):
    original, _ = corpus
    root = shutil.copytree(original, tmp_path / "modified")
    source = root / "sources/atlas-digital.pdf"
    reference = root / "references/atlas-digital.json"
    marker = "PRIVATE_SENTINEL_MUST_NOT_APPEAR"
    if mutation in {"corrupt-source", "rehashed-source"}:
        source.write_bytes((root / "sources/beacon-digital.pdf").read_bytes())
        if mutation == "rehashed-source":
            new_hash = sha256(source.read_bytes()).hexdigest()
            _replace_reference(root, lambda d: d.update(source_sha256=new_hash))

            def change(data):
                data["fixtures"][0]["source_sha256"] = new_hash
                data["ground_truth"]["documents"][0]["source_sha256"] = new_hash

            _edit_manifest(root, change)
    elif mutation == "missing-source":
        source.unlink()
    elif mutation == "missing-reference":
        reference.unlink()
    elif mutation == "bad-json":
        reference.write_text("{" + marker)
    elif mutation == "changed-reference":
        reference.write_bytes(reference.read_bytes() + b" ")
    elif mutation == "duplicate-fixture":
        _edit_manifest(root, lambda d: d["fixtures"].append(d["fixtures"][0]))
    elif mutation == "duplicate-reference":
        _edit_manifest(root, lambda d: d["ground_truth"]["documents"][1].update(
            evaluation_document_id=d["ground_truth"]["documents"][0]["evaluation_document_id"],
        ))
    elif mutation == "count":
        _edit_manifest(root, lambda d: d["ground_truth"]["integrity"].update(document_count=60))
    elif mutation == "wrong-page":
        _replace_reference(root, lambda d: d["blocks"][0].update(page_number=2))
    elif mutation == "bad-order":
        _replace_reference(root, lambda d: d["blocks"][0].update(reading_order=10))
    elif mutation == "bad-box":
        _replace_reference(root, lambda d: d["blocks"][0].update(
            bbox={"x0": 100, "y0": 0, "x1": 80, "y1": 40}, coordinate_frame="pdf_points_top_left",
        ))
    elif mutation == "schema":
        _replace_reference(root, lambda d: d.update(schema_version="2"))
    elif mutation == "verified-without-proof":
        _replace_reference(root, lambda d: d["annotation"].update(status="verified", verifier_id=marker))
    elif mutation == "ineligible":
        _replace_reference(root, lambda d: d.update(training_eligible=True))
    elif mutation in {"absolute-path", "traversal"}:
        path = f"C:/{marker}.pdf" if mutation == "absolute-path" else f"sources/../{marker}.pdf"
        _edit_manifest(root, lambda d: d["fixtures"][0].update(source_path=path))
    elif mutation == "unexpected":
        (root / f"{marker}.pdf").touch()
    elif mutation == "rehashed-reference":
        _replace_reference(root, lambda d: d["pages"][0].update(reference_text=marker))
    elif mutation == "negative-corruption":
        (root / "negative/truncated.pdf").write_bytes(b"x")
    result = verify_corpus(root)
    assert not result.ok and expected in {item.code for item in result.issues}
    assert marker not in result.model_dump_json()


def test_output_conflicts_and_location_restrictions(tmp_path):
    foreign = tmp_path / "occupied"
    foreign.mkdir()
    sentinel = foreign / "keep.txt"
    sentinel.write_bytes(b"kept")
    with pytest.raises(GenerationError, match="output_conflict"):
        generate_corpus(foreign)
    assert sentinel.read_bytes() == b"kept"
    for path in (Path("Dataset"), Path("data/extracted/fixture"), module.EVALUATION_ROOT, tmp_path / "../escape"):
        with pytest.raises(GenerationError, match="unsafe_root"):
            generate_corpus(path)
        assert verify_corpus(path).issues[0].code == "unsafe_root"


def test_generation_failure_does_not_publish(tmp_path, monkeypatch):
    original = module.source_bytes
    calls = 0

    def fail(spec, seed, work=None):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise GenerationError("synthetic_failure")
        return original(spec, seed, work)

    monkeypatch.setattr(module, "source_bytes", fail)
    output = tmp_path / "corpus"
    with pytest.raises(GenerationError, match="synthetic_failure"):
        generate_corpus(output)
    assert not list(tmp_path.iterdir())
    assert verify_corpus(output).issues[0].code == "missing_manifest"


def test_directory_link_is_never_followed(tmp_path):
    target = tmp_path / "real"
    target.mkdir()
    link = tmp_path / "sources"
    if os.name == "nt":
        subprocess.run(["cmd.exe", "/d", "/c", "mklink", "/J", str(link), str(target)],
                       capture_output=True, check=True)
    else:
        link.symlink_to(target, target_is_directory=True)
    try:
        with pytest.raises(GenerationError, match="unsafe_root"):
            generate_corpus(link / "child")
        assert verify_corpus(link / "child").issues[0].code == "unsafe_root"
        with pytest.raises(GenerationError, match="unsafe_path"):
            module._member(tmp_path, "sources/file.pdf")
        assert not list(target.iterdir())
    finally:
        if os.name == "nt":
            link.rmdir()
        else:
            link.unlink()


def test_cli_exit_codes_and_redacted_diagnostics(tmp_path, capsys):
    root = tmp_path / "missing-private-marker"
    assert main(["verify", "--output-dir", str(root)]) == 1
    assert "missing_manifest" in capsys.readouterr().out
    with pytest.raises(SystemExit) as invalid:
        main(["generate", "--output-dir", str(root), "--seed", "-1"])
    assert invalid.value.code == 2
    assert root.name not in capsys.readouterr().err

def test_genuine_word_streams_and_full_roundtrip(corpus, tmp_path, monkeypatch):
    root, _ = corpus
    expected = {
        "mosaic": [
            "Nora Mosaic", "Synthetic professional summary", "Experience: mosaic labs",
            "Skill", "Level", "Python", "Advanced", "\u2022 Built sample index",
        ],
        "nova": [
            "Nova fictional record", "Education: Cafe\u0301 Academy", "Award \u2014 Sample certificate",
            "Skills  SQL\tPython", "  Additional training  ",
        ],
    }
    profiles = []
    original = rendering._run_conversion

    def observe(args, timeout):
        profile = tmp_path / f"profile-{len(profiles)}"
        assert args[1:] == [
            "--headless", "--nologo", "--nofirststartwizard", "--norestore", "--invisible",
            f"-env:UserInstallation={profile.as_uri()}", "--convert-to", "docx:Office Open XML Text",
            "--outdir", str(tmp_path), str(tmp_path / f"{next(iter(expected)) if not profiles else 'nova'}.doc"),
        ]
        configuration = profile / "user/registrymodifications.xcu"
        assert _lo_settings(configuration) == {
            "MacroSecurityLevel": "3", "DisableMacrosExecution": "true",
            "DisableActiveContent": "true", "Link": "0",
        }
        assert timeout == 45
        original(args, timeout)
        profiles.append(profile)

    monkeypatch.setattr(rendering, "_run_conversion", observe)
    for i, (family, lines) in enumerate(expected.items()):
        file = root / "sources" / f"{family}-doc.doc"
        raw = file.read_bytes()
        directory = 512 * (1 + unpack_from("<I", raw, 48)[0])
        size = unpack_from("<I", raw, directory + 5*128 + 120)[0]
        assert (size >= 4096) == (family == "mosaic")
        assert fixture_doc_lines(raw) == tuple(lines)
        source = tmp_path / f"{family}.doc"
        source.write_bytes(raw)
        converted = rendering._convert_local(source, "docx:Office Open XML Text", tmp_path / f"profile-{i}")
        doc = Document(converted)
        flattened = []
        for item in doc.iter_inner_content():
            if hasattr(item, "rows"):
                assert len(item.rows) == 2
                flattened.extend(cell.text for row in item.rows for cell in row.cells)
            elif item.text:
                flattened.append(item.text)
        assert flattened == lines
        assert doc.paragraphs[0].style.name == "Heading 1"
        assert _read(root, f"{family}-doc").pages[0].reference_text == "\n".join(lines)
    assert len(set(profiles)) == 2


def _lo_settings(file):
    ns = "{http://openoffice.org/2001/registry}"
    root = ElementTree.parse(file).getroot()
    values = {}
    for item in root.findall("item"):
        for prop in item.findall("prop"):
            name = prop.attrib[f"{ns}name"]
            group = ("/org.openoffice.Office.Writer/Content/Update" if name == "Link"
                     else "/org.openoffice.Office.Common/Security/Scripting")
            assert item.attrib[f"{ns}path"] == group
            assert prop.attrib[f"{ns}op"] == "fuse"
            values[name] = prop.findtext("value")
    return values


def _fabricated_word():
    # The audit demonstrated marker-only acceptance with this form of synthetic corruption.
    strings = b"Nora Mosaic\0Synthetic professional summary\0Experience: mosaic labs\0Skill\0Level\0Python\0Advanced"
    return bytes.fromhex("d0cf11e0a1b11ae1") + bytes(504) + "WordDocument".encode("utf-16le") + strings


def _rehash_source(root, key, extension, payload):
    (root / "sources" / f"{key}.{extension}").write_bytes(payload)
    digest = sha256(payload).hexdigest()
    _replace_reference(root, lambda d: d.update(source_sha256=digest), key=key)

    def update(manifest):
        next(f for f in manifest["fixtures"] if f["fixture_id"] == key)["source_sha256"] = digest
        next(d for d in manifest["ground_truth"]["documents"] if d["source_id"] == key)["source_sha256"] = digest

    _edit_manifest(root, update)


@pytest.mark.parametrize("mutation", [
    "fabricated", "missing-word", "invalid-fib", "invalid-fib-size", "invalid-clx", "invalid-unicode",
    "bad-fat", "bad-mini-fat", "fat-loop", "mini-fat-loop", "short-header",
    "short-stream", "bad-length", "missing-table", "malformed-directory", "directory-loop", "oversize",
])
def test_word_structure_rejects_malformed_local_fixtures(corpus, mutation):
    root, _ = corpus
    family = "nova" if "mini-fat" in mutation else "mosaic"
    payload = bytearray((root / "sources" / f"{family}-doc.doc").read_bytes())
    u32 = lambda offset: unpack_from("<I", payload, offset)[0]
    sector = lambda index: (index+1) * 512
    directory = sector(u32(48))
    fat = sector(u32(76))
    mini_fat = sector(u32(60))
    word_entry = directory + 5 * 128
    table_entry = directory + 3 * 128
    word_sector = u32(word_entry+116)
    word = sector(word_sector)
    if mutation == "fabricated":
        payload = _fabricated_word()
    elif mutation == "missing-word":
        payload[word_entry] = ord("X")
    elif mutation == "invalid-fib":
        pack_into("<H", payload, word, 0)
    elif mutation == "invalid-fib-size":
        pack_into("<H", payload, word+152, 65535)
    elif mutation == "invalid-clx":
        pack_into("<I", payload, word+0x1A2, len(payload))
    elif mutation == "invalid-unicode":
        pack_into("<H", payload, word+u32(word+24), 0xDC00)
    elif mutation in {"bad-fat", "fat-loop"}:
        pack_into("<I", payload, fat+4*word_sector, 0x10000 if mutation == "bad-fat" else word_sector)
    elif mutation in {"bad-mini-fat", "mini-fat-loop"}:
        pack_into("<I", payload, mini_fat+4*word_sector, 0x10000 if mutation == "bad-mini-fat" else word_sector)
    elif mutation == "short-header":
        payload = payload[:511]
    elif mutation == "short-stream":
        pack_into("<I", payload, fat+4*word_sector, 0xFFFFFFFE)
    elif mutation == "bad-length":
        pack_into("<I", payload, word_entry+120, 0xFFFFFFFF)
    elif mutation == "missing-table":
        payload[table_entry] = ord("0")
    elif mutation == "malformed-directory":
        pack_into("<H", payload, word_entry+64, 63)
    elif mutation == "directory-loop":
        pack_into("<I", payload, word_entry+68, 5)
    elif mutation == "oversize":
        payload = bytes(payload).ljust(MAX_DOC_BYTES+512, b"\0")
    data = bytes(payload)
    start = monotonic()
    with pytest.raises(InvalidWordDocument, match="^invalid_fixture_doc$"):
        fixture_doc_lines(data)
    assert monotonic()-start < 1


@pytest.mark.parametrize("kind", ["doc", "oversize-doc", "same-size-raster"])
def test_rehashed_source_validation(corpus, tmp_path, kind):
    root = shutil.copytree(corpus[0], tmp_path / "copy")
    if kind == "same-size-raster":
        payload = (root / "sources/beacon-raster.png").read_bytes()
        key, ext = "atlas-raster", "png"
    else:
        payload = _fabricated_word()
        if kind == "oversize-doc":
            payload = payload.ljust(MAX_DOC_BYTES+512, b"\0")
        key, ext = "mosaic-doc", "doc"
    _rehash_source(root, key, ext, payload)
    result = verify_corpus(root)
    assert not result.ok
    assert [(issue.code, issue.fixture_id) for issue in result.issues] == [("source_structure", key)]


def test_grayscale_jpeg_keeps_single_channel_geometry_and_reference(corpus):
    root, inventory = corpus
    entry = next(f for f in inventory.fixtures if f.fixture_id == "linen-grayscale")
    path = root / entry.source_path
    reference = _read(root, entry.fixture_id)
    assert reference.pages[0].reference_text == (
        "Linen work record\nDigital project summary\nRaster certificate\nRaster award 2024"
    )
    with Image.open(path) as image:
        assert image.format == "JPEG" and image.mode == "L" and image.getbands() == ("L",)
        assert image.size == (720, 920) == (reference.pages[0].width, reference.pages[0].height)
        for block in reference.blocks:
            box = block.bbox
            ink = image.crop((int(box.x0), int(box.y0), round(box.x1), round(box.y1)))
            assert ink.getextrema()[0] < 35 and ink.getextrema()[1] > 220
    assert entry.source_sha256 == reference.source_sha256 == sha256(path.read_bytes()).hexdigest()
    assert entry.reference_sha256 == sha256((root / entry.reference_path).read_bytes()).hexdigest()


@pytest.mark.parametrize(("family", "variant", "bounds"), [
    ("delta", "digital", (590, 655, 666, 731)),
    ("delta", "raster", (590, 655, 666, 731)),
    ("delta", "scanned", (590, 655, 666, 731)),
    ("delta", "rotate-270", (189, 590, 265, 666)),
    ("juniper", "digital", (590, 655, 666, 731)),
    ("juniper", "raster", (590, 655, 666, 731)),
    ("juniper", "scanned", (590, 655, 666, 731)),
    ("juniper", "blur", (590, 655, 666, 731)),
])
def test_decorative_ellipse_rendered_geometry(corpus, family, variant, bounds):
    root, inventory = corpus
    key = f"{family}-{variant}"
    entry = next(item for item in inventory.fixtures if item.fixture_id == key)
    path = root / entry.source_path
    if path.suffix == ".pdf":
        with pdfium.PdfDocument(path) as doc, closing(doc[0]) as page, closing(page.render()) as pixels:
            grayscale = pixels.to_pil().convert("L")
    else:
        with Image.open(path) as source:
            grayscale = source.convert("L")
    x0, y0, x1, y1 = bounds
    region = grayscale.crop((x0-3, y0-3, x1+3, y1+3))
    mask = region.point(lambda value: 255 if value < 160 else 0)
    assert all(abs(a-b) <= 1 for a,b in zip(mask.getbbox(), (3, 3, 79, 79), strict=True))
    assert all(region.getpixel(point) > 220 for point in ((8, 8), (8, 74), (74, 8), (74, 74)))
    assert abs(region.getpixel((40, 40)) - 65) <= 4
    assert _read(root, key).pages[0].reference_text == _read(root, family+"-digital").pages[0].reference_text


@pytest.mark.parametrize(("probe", "expected"), [
    ("swapped-identity", "reference_identity"),
    ("bad-transform", "coverage_mismatch"),
    ("bad-family", "coverage_mismatch"),
    ("missing-fixture", "coverage_mismatch"),
    ("manifest-version", "unsupported_version"),
    ("missing-version", "unsupported_version"),
])
def test_manifest_adversarial_probes(corpus, tmp_path, probe, expected):
    root = shutil.copytree(corpus[0], tmp_path / "copy")

    def mutate(manifest):
        entry = manifest["fixtures"][0]
        if probe == "swapped-identity":
            source = manifest["ground_truth"]["documents"]
            source[0]["source_id"], source[1]["source_id"] = source[1]["source_id"], source[0]["source_id"]
        elif probe == "bad-transform":
            entry["transformations"]["rotation"] = 45
        elif probe == "bad-family":
            entry["family_id"] = "beacon"
        elif probe == "missing-fixture":
            manifest["fixtures"].pop(0)
        elif probe == "missing-version":
            manifest.pop("generator_version")
        else:
            manifest["generator_version"] = "999"

    _edit_manifest(root, mutate)
    result = verify_corpus(root)
    assert not result.ok and expected in {issue.code for issue in result.issues}


def test_legacy_process_timeout_terminates_owned_subtree(tmp_path):
    marker = tmp_path / "child-pid"
    script = (
        "import pathlib, subprocess, sys; "
        "child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)']); "
        "pathlib.Path(sys.argv[1]).write_text(str(child.pid)); child.wait()"
    )
    with pytest.raises(GenerationError, match="^legacy_doc_conversion_timed_out$"):
        rendering._run_conversion([sys.executable, "-c", script, str(marker)], timeout=3)
    pid = int(marker.read_text())
    assert not psutil.pid_exists(pid) or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE


@pytest.mark.parametrize("failure", ["legacy_doc_conversion_failed", "legacy_doc_conversion_timed_out"])
def test_failed_legacy_conversion_keeps_unrelated_files_and_cleans_profile(tmp_path, monkeypatch, failure):
    marker = tmp_path / "keep.txt"
    marker.write_text("preserved")
    fixture = next(s for s in module.specifications() if s.fixture_id == "nova-doc")

    def stop(args, timeout):
        assert list(tmp_path.glob("legacy-*/profile/user/registrymodifications.xcu"))
        raise GenerationError(failure)

    monkeypatch.setattr(rendering, "_run_conversion", stop)
    with pytest.raises(GenerationError, match=f"^{failure}$"):
        rendering._legacy_doc(fixture, tmp_path)
    assert list(tmp_path.iterdir()) == [marker] and marker.read_text() == "preserved"


def test_symlink_rejected_before_read(tmp_path, monkeypatch):
    outsider = tmp_path / "other"
    outsider.mkdir()
    (outsider / "private.pdf").write_text("outside marker")
    alias = tmp_path / "sources"
    actual_link = True
    try:
        alias.symlink_to(outsider, target_is_directory=True)
    except OSError as error:
        if getattr(error, "winerror", None) != 1314:
            raise
        # Windows without symlink privilege still exercises the symlink predicate.
        actual_link = False
        alias.mkdir()
        original = Path.is_symlink
        monkeypatch.setattr(Path, "is_symlink", lambda path: path == alias or original(path))
    try:
        with pytest.raises(GenerationError, match="^unsafe_path$"):
            module._member(tmp_path, "sources/private.pdf")
        assert verify_corpus(alias / "new").issues[0].code == "unsafe_root"
        assert (outsider / "private.pdf").read_text() == "outside marker"
    finally:
        if actual_link:
            alias.unlink()


def _mosaic_offsets(payload):
    """Map offsets using the archived Mosaic fixture's raw CFBF directory and FAT."""
    def uint(offset):
        return unpack_from("<I", payload, offset)[0]

    def sector(sid):
        return (sid + 1) * 512

    fat = sector(uint(76))

    def location(start, offset):
        for _ in range(offset // 512):
            start = uint(fat + 4 * start)
        return sector(start) + offset % 512

    directory_id = uint(48)
    directory = [location(directory_id, i * 128) for i in range(7)]
    word = uint(directory[5] + 116)
    table = uint(directory[3] + 116)
    first, limit = unpack_from("<II", payload, location(word, 24))
    piece = location(table, uint(location(word, 0x1A2)) + 13)
    return directory, location(word, 0), piece, location(word, first), location(word, limit - 2)


def _put_name(data, offset, name):
    encoded = (name + "\0").encode("utf-16-le")
    data[offset:offset+64] = encoded.ljust(64, b"\0")
    pack_into("<H", data, offset+64, len(encoded))


@pytest.mark.parametrize("label", [
    "cbMac-before-text", "cbMac-inside-text", "cbMac-beyond-stream",
    "footnote", "header-footer", "annotation", "endnote", "textbox", "header-textbox",
    "final-mark", "internal-mark", "missing-extended-flag", "dirty-piece", "no-paragraph-piece",
    "swapped-siblings", "deeper-order", "duplicate-name", "invalid-name-length",
    "directory-loop", "directory-out-of-bounds", "stream-clsid", "stream-modified-time",
    "root-creation-time", "invalid-color", "adjacent-red-nodes",
])
def test_public_doc_profile_rejects_rehashed_corruption(corpus, tmp_path, label):
    root = shutil.copytree(corpus[0], tmp_path / "corpus")
    data = bytearray((root / "sources/mosaic-doc.doc").read_bytes())
    directory, word, piece, text_start, last_mark = _mosaic_offsets(data)
    first, limit = unpack_from("<II", data, word+24)
    story_offsets = {"footnote": 80, "header-footer": 84, "annotation": 92, "endnote": 96,
                     "textbox": 100, "header-textbox": 104}
    if label == "cbMac-before-text":
        pack_into("<I", data, word+64, first)
    elif label == "cbMac-inside-text":
        pack_into("<I", data, word+64, limit-1)
    elif label == "cbMac-beyond-stream":
        pack_into("<I", data, word+64, unpack_from("<I", data, directory[5]+120)[0]+1)
    elif label in story_offsets:
        pack_into("<I", data, word+story_offsets[label], 1)
    elif label in {"final-mark", "internal-mark"}:
        offset = last_mark if label == "final-mark" else text_start + 2*len("Nora Mosaic")
        assert unpack_from("<H", data, offset)[0] == 13
        pack_into("<H", data, offset, 7)
    elif label == "missing-extended-flag":
        flags = unpack_from("<H", data, word+10)[0]
        pack_into("<H", data, word+10, flags & ~0x1000)
    elif label in {"dirty-piece", "no-paragraph-piece"}:
        flags = unpack_from("<H", data, piece)[0]
        pack_into("<H", data, piece, flags | (4 if label == "dirty-piece" else 1))
    elif label == "swapped-siblings":
        left, right = unpack_from("<II", data, directory[1]+68)
        pack_into("<II", data, directory[1]+68, right, left)
    elif label == "deeper-order":
        # WordDocument remains greater than its new immediate parent 1Table,
        # but belongs outside the subtree rooted to the left of CompObj.
        pack_into("<I", data, directory[4]+68, 0xffffffff)
        pack_into("<I", data, directory[3]+72, 5)
    elif label == "duplicate-name":
        _put_name(data, directory[2], "1tABLE")
    elif label == "invalid-name-length":
        pack_into("<H", data, directory[3]+64, 13)
    elif label in {"directory-loop", "directory-out-of-bounds"}:
        pack_into("<I", data, directory[2]+68, 1 if label == "directory-loop" else len(data))
    elif label == "adjacent-red-nodes":
        data[directory[1]+67] = 1
    else:
        changed_field = {"stream-clsid": directory[5]+80, "stream-modified-time": directory[5]+108,
                         "root-creation-time": directory[0]+100, "invalid-color": directory[5]+67}
        data[changed_field[label]] = 2
    _rehash_source(root, "mosaic-doc", "doc", bytes(data))
    result = verify_corpus(root)
    assert not result.ok
    assert [(issue.code, issue.fixture_id) for issue in result.issues] == [("source_structure", "mosaic-doc")]


def test_public_doc_profile_accepts_padding_and_alternate_table(corpus, tmp_path):
    root = shutil.copytree(corpus[0], tmp_path / "corpus")
    data = bytearray((root / "sources/mosaic-doc.doc").read_bytes())
    directory, word, _, _, _ = _mosaic_offsets(data)
    limit = unpack_from("<I", data, word+28)[0]
    assert limit < unpack_from("<I", data, directory[5]+120)[0]
    pack_into("<I", data, word+64, limit)
    pack_into("<I", data, word+88, 7)  # Reserved3 is ignored by a reader.
    flags = unpack_from("<H", data, word+10)[0]
    pack_into("<H", data, word+10, flags & ~0x0200)
    _put_name(data, directory[3], "0tAbLe")
    # MS-CFB also accepts a directory with all nodes colored black.
    for offset in directory:
        data[offset+67] = 1
    _rehash_source(root, "mosaic-doc", "doc", bytes(data))
    assert verify_corpus(root).ok


@pytest.mark.parametrize("interruption", [KeyboardInterrupt, RuntimeError])
def test_interrupted_fixture_generation_terminates_only_its_owned_tree(tmp_path, monkeypatch, interruption):
    real_popen = subprocess.Popen
    launch_log = tmp_path / "owned-pids"
    grandchild_code = "import time; time.sleep(30)"
    child_code = (
        "import os, pathlib, subprocess, sys; "
        "child=subprocess.Popen([sys.executable,'-c',sys.argv[2]]); "
        "pathlib.Path(sys.argv[1]).write_text(f'{os.getpid()} {child.pid}'); "
        "child.wait()"
    )
    parent_code = (
        "import subprocess, sys; "
        "subprocess.Popen([sys.executable,'-c',sys.argv[2],sys.argv[1],sys.argv[3]]).wait()"
    )
    unrelated = real_popen([sys.executable, "-c", grandchild_code])
    converters = []
    tracked = []
    cancellation = interruption("audit interruption")

    class InterruptingWait:
        def __init__(self, args, **kwargs):
            assert "--headless" in args
            assert list(tmp_path.glob(".fixture-build-*/legacy-*/profile/user/registrymodifications.xcu"))
            self.process = real_popen([sys.executable, "-c", parent_code, str(launch_log),
                                       child_code, grandchild_code], **kwargs)
            converters.append(self.process)
            self.interrupt = True

        def __getattr__(self, key):
            return getattr(self.process, key)

        def wait(self, timeout):
            if not self.interrupt:
                return self.process.wait(timeout=timeout)
            self.interrupt = False
            deadline = monotonic() + 8
            pids = []
            while not pids or len(pids) != 2:
                assert monotonic() < deadline
                if launch_log.is_file():
                    pids = launch_log.read_text().split()
                sleep(0.02)
            tracked.extend(psutil.Process(int(pid)) for pid in pids)
            raise cancellation

    try:
        monkeypatch.setattr(rendering.subprocess, "Popen", InterruptingWait)
        output = tmp_path / "interrupted"
        with pytest.raises(interruption) as raised:
            generate_corpus(output)
        assert raised.value is cancellation
        assert len(converters) == 1 and converters[0].poll() is not None
        assert len(tracked) == 2
        assert all(not proc.is_running() or proc.status() == psutil.STATUS_ZOMBIE for proc in tracked)
        assert unrelated.poll() is None
        assert not list(tmp_path.glob(".fixture-build-*"))
        assert verify_corpus(output).issues[0].code == "missing_manifest"
    finally:
        for proc in reversed(tracked):
            if proc.is_running():
                try:
                    proc.kill()
                except psutil.NoSuchProcess:
                    pass
        for proc in [*converters, unrelated]:
            if proc.poll() is None:
                proc.kill()
            proc.wait(timeout=5)
