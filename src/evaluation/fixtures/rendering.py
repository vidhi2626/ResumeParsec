"""Local synthetic rendering. This module does not import production extractors."""

from datetime import datetime, timezone
from functools import lru_cache
from io import BytesIO
from math import ceil, cos, floor, radians, sin
from pathlib import Path
import random
import shutil
import subprocess
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Pt
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from src.converter_process import TERMINATION_NOTE, ProcessCleanupError, temporary_converter_directory, wait_for_owned_converter

from .legacy_word import MAX_DOC_BYTES
from .specifications import HEIGHT, WIDTH, Ellipse, Fixture, Page, Transform

FONT_FILES = {"regular": "arial.ttf", "bold": "arialbd.ttf", "italic": "ariali.ttf"}
ANCHORS = {"left": "lt", "center": "mt", "right": "rt"}
STAMP = datetime(2026, 1, 1, tzinfo=timezone.utc)


class GenerationError(RuntimeError):
    """Categorical generation failure suitable for the CLI."""


@lru_cache(maxsize=64)
def font(style: str, size: int):
    try:
        return ImageFont.truetype(FONT_FILES[style], size)
    except OSError:
        raise GenerationError("fixture_font_unavailable") from None


def font_size(line, transform):
    return max(1, round(line.size * transform.font_scale))


def _base_box(line, transform):
    return font(line.style, font_size(line, transform)).getbbox(line.text, anchor=ANCHORS[line.align])


def _geometry(transform: Transform):
    """Scale then rotate around the center, using Pillow's expanded canvas convention."""
    width, height = round(WIDTH*transform.scale), round(HEIGHT*transform.scale)
    angle = radians(transform.rotation+transform.skew)
    c, s = round(cos(angle), 15), round(sin(angle), 15)
    if transform.skew == 0:
        size = (height, width) if transform.rotation in {90, 270} else (width, height)
    else:
        # Pillow rounds each transformed corner about the old center independently.
        corners = [(c*(x-width/2)+s*(y-height/2)+width/2,
                    -s*(x-width/2)+c*(y-height/2)+height/2)
                   for x in (0, width) for y in (0, height)]
        size = tuple(ceil(max(axis))-floor(min(axis)) for axis in zip(*corners))

    def project(x, y):
        x, y = x*width/WIDTH-width/2, y*height/HEIGHT-height/2
        return c*x+s*y+size[0]/2, -s*x+c*y+size[1]/2

    return size, project


def raster_geometry(page: Page, transform: Transform):
    """Expected ink extents from the authored anchors and deterministic font metrics."""
    size, project = _geometry(transform)
    boxes = []
    for line in page.lines:
        left, top, right, bottom = _base_box(line, transform)
        vertices = [project(line.x+x, line.y+y) for x in (left, right) for y in (top, bottom)]
        xs, ys = zip(*vertices)
        bounds = (max(0., min(xs)), max(0., min(ys)), min(size[0], max(xs)), min(size[1], max(ys)))
        if bounds[2] <= bounds[0] or bounds[3] <= bounds[1]:
            raise GenerationError("fixture_box_outside_rendered_image")
        boxes.append(dict(zip(("x0", "y0", "x1", "y1"), (round(v, 6) for v in bounds), strict=True)))
    return size, boxes


def raster_image(page: Page, transform: Transform, seed: int):
    image = Image.new("L", (WIDTH, HEIGHT), 255)
    draw = ImageDraw.Draw(image)
    for rule in page.rules:
        draw.line(rule, fill=45, width=2)
    if page.graphic:
        x0, y0, x1, y1 = page.graphic.bounds
        draw.ellipse((x0, y0, x1-1, y1-1), fill=page.graphic.gray)
    for line in page.lines:
        draw.text((line.x, line.y), line.text, font=font(line.style, font_size(line, transform)),
                  anchor=ANCHORS[line.align], fill=0)
    if transform.scale != 1:
        image = image.resize((round(WIDTH*transform.scale), round(HEIGHT*transform.scale)),
                             Image.Resampling.LANCZOS)
    if transform.rotation or transform.skew:
        image = image.rotate(transform.rotation+transform.skew, expand=True, fillcolor=255,
                             resample=Image.Resampling.BICUBIC)
    if transform.contrast != 1:
        image = ImageEnhance.Contrast(image).enhance(transform.contrast)
    if transform.blur:
        image = image.filter(ImageFilter.GaussianBlur(transform.blur))
    if transform.noise:
        rng = random.Random(seed)
        image = Image.frombytes("L", image.size, bytes(
            min(255, max(0, value + rng.randint(-transform.noise, transform.noise)))
            for value in image.tobytes()
        ))
    if image.size != _geometry(transform)[0]:
        raise GenerationError("unexpected_raster_geometry")
    return image if transform.grayscale else image.convert("RGB")


def _image_bytes(image, *, png=False, quality=90):
    output = BytesIO()
    if png:
        image.save(output, "PNG", compress_level=6)
    else:
        if image.mode not in {"L", "RGB"}:
            image = image.convert("RGB")
        image.save(output, "JPEG", quality=quality, subsampling=0, optimize=False)
    return output.getvalue()


def _pdf_ellipse(shape: Ellipse) -> str:
    """Draw the authored top-left bounds as a bottom-left PDF path."""
    left, top, right, bottom = shape.bounds
    low, high = HEIGHT - bottom, HEIGHT - top
    x, y = (left + right) / 2, (low + high) / 2
    factor = 0.5522847498  # Cubic approximation of each quarter ellipse.
    dx, dy = (right - x)*factor, (high - y)*factor
    curves = (
        (right, y+dy, x+dx, high, x, high),
        (x-dx, high, left, y+dy, left, y),
        (left, y-dy, x-dx, low, x, low),
        (x+dx, low, right, y-dy, right, y),
    )
    path = " ".join(" ".join(f"{coord:.4f}" for coord in curve) + " c" for curve in curves)
    return f"q {shape.gray/255:.8f} g {right} {y} m {path} h f Q"


def _pdf(fixture: Fixture, seed: int) -> bytes:
    # Each object is emitted in stable order with no creation date or random trailer ID.
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b""]
    pages = []
    fonts = " ".join(f"/F{i} << /Type /Font /Subtype /Type1 /BaseFont /Helvetica{suffix} /Encoding /WinAnsiEncoding >>"
                     for i, suffix in enumerate(("", "-Bold", "-Oblique")))
    for index, page in enumerate(fixture.pages):
        objects_on_page = ""
        operations = []
        raster_page = fixture.category == "scanned" or (fixture.category == "mixed" and index == 2)

        if raster_page or fixture.category == "hybrid":
            if raster_page:
                image = raster_image(page, Transform(), seed)
                offset, width = 0, WIDTH
            else:
                right_lines = tuple(line for line in page.lines if line.raster)
                image = raster_image(Page(right_lines, graphic=page.graphic), Transform(), seed)
                image = image.crop((350, 0, WIDTH, HEIGHT))
                offset, width = 350, WIDTH-350
            jpeg = _image_bytes(image)
            objects.append(
                (f"<< /Type /XObject /Subtype /Image /Width {image.width} /Height {image.height} "
                 f"/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length {len(jpeg)} >>\n"
                 "stream\n").encode("ascii") + jpeg + b"\nendstream"
            )
            objects_on_page = f"/XObject << /Im0 {len(objects)} 0 R >>"
            operations.append(f"q {width} 0 0 {HEIGHT} {offset} 0 cm /Im0 Do Q")

        if not raster_page:
            for x0, y0, x1, y1 in page.rules:
                operations.append(f"{x0} {HEIGHT-y0} m {x1} {HEIGHT-y1} l S")
            if page.graphic and fixture.category != "hybrid":
                operations.append(_pdf_ellipse(page.graphic))
            for line in page.lines:
                if fixture.category == "hybrid" and line.raster:
                    continue
                x = line.x
                if line.align != "left":
                    width = font(line.style, line.size).getlength(line.text)
                    x -= width / (2 if line.align == "center" else 1)
                style = ("regular", "bold", "italic").index(line.style)
                encoded = line.text.encode("cp1252").hex()
                operations.append(f"BT /F{style} {line.size} Tf {x:.3f} {HEIGHT-line.y-line.size} Td <{encoded}> Tj ET")
        stream = "\n".join(operations).encode("ascii")
        objects.append(f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream")
        objects.append(
            (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {WIDTH} {HEIGHT}] "
             f"/Resources << /Font << {fonts} >> {objects_on_page} >> /Contents {len(objects)} 0 R >>").encode()
        )
        pages.append(len(objects))
    objects[1] = (f"<< /Type /Pages /Count {len(pages)} /Kids ["
                  + " ".join(f"{number} 0 R" for number in pages) + "] >>").encode()
    output = BytesIO()
    output.write(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for index, item in enumerate(objects, 1):
        offsets.append(output.tell())
        output.write(f"{index} 0 obj\n".encode() + item + b"\nendobj\n")
    xref = output.tell()
    output.write(f"xref\n0 {len(objects)+1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        output.write(f"{offset:010d} 00000 n \n".encode())
    output.write(f"trailer\n<< /Size {len(objects)+1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return output.getvalue()


def native_elements(fixture: Fixture):
    """Word XML/RTF order, including consecutive pairs of table cells as rows."""
    pending = []
    for line in fixture.pages[0].lines:
        if line.kind == "table_cell":
            pending.append(line.text)
            continue
        if pending:
            yield ("table", tuple(pending))
            pending.clear()
        yield ("line", line)
    if pending:
        yield ("table", tuple(pending))


def _docx(fixture: Fixture) -> bytes:
    document = Document()
    document.core_properties.author = "ResumeParsec Synthetic Fixtures"
    document.core_properties.created = STAMP
    document.core_properties.modified = STAMP
    for kind, value in native_elements(fixture):
        if kind == "table":
            table = document.add_table(rows=len(value)//2, cols=2)
            table.style = "Table Grid"
            for i, text in enumerate(value):
                table.cell(i//2, i%2).text = text
        else:
            paragraph = document.add_paragraph(style="Heading 1" if value.kind == "heading" else None)
            paragraph.alignment = getattr(WD_ALIGN_PARAGRAPH, value.align.upper())
            run = paragraph.add_run(value.text)
            run.font.name = "Arial"
            run.font.size = Pt(value.size)
            run.bold = value.style == "bold"
            run.italic = value.style == "italic"
    original = BytesIO()
    document.save(original)
    result = BytesIO()
    with ZipFile(original) as source, ZipFile(result, "w") as destination:
        for name in sorted(source.namelist()):
            entry = ZipInfo(name, (2026, 1, 1, 0, 0, 0))
            destination.writestr(entry, source.read(name), compress_type=ZIP_DEFLATED, compresslevel=6)
    return result.getvalue()


def _escape_rtf(text: str) -> str:
    output = []
    for char in text:
        if char == "\t":
            output.append(r"\tab ")
        elif char in r"\{}":
            output.append("\\"+char)
        elif ord(char) < 128:
            output.append(char)
        else:
            for i in range(0, len(char.encode("utf-16-le")), 2):
                units = char.encode("utf-16-le")
                output.append(f"\\u{int.from_bytes(units[i:i+2], 'little', signed=True)}?")
    return "".join(output)


def _rtf(fixture: Fixture) -> bytes:
    out = [r"{\rtf1\ansi\uc1{\fonttbl{\f0 Arial;}}\f0 "]
    for kind, value in native_elements(fixture):
        if kind == "table":
            for a, b in zip(value[::2], value[1::2], strict=True):
                out.append(r"\trowd\cellx3500\cellx7000\intbl "+_escape_rtf(a)+r"\cell "
                           +_escape_rtf(b)+r"\cell\row ")
        else:
            emphasis = {"regular": "", "bold": r"\b", "italic": r"\i"}[value.style]
            out.append(f"\\pard{emphasis}\\fs{2*value.size} "+_escape_rtf(value.text)+r"\b0\i0\par ")
    return ("".join(out)+"}").encode("ascii")


_LO_PROFILE = """<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry">
  <item oor:path="/org.openoffice.Office.Common/Security/Scripting">
    <prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop>
    <prop oor:name="DisableMacrosExecution" oor:op="fuse"><value>true</value></prop>
    <prop oor:name="DisableActiveContent" oor:op="fuse"><value>true</value></prop>
  </item>
  <item oor:path="/org.openoffice.Office.Writer/Content/Update">
    <prop oor:name="Link" oor:op="fuse"><value>0</value></prop>
  </item>
</oor:items>
"""


def _soffice() -> str:
    executable = shutil.which("soffice.com") or shutil.which("soffice")
    if executable is None:
        program = Path("C:/Program Files/LibreOffice/program")
        executable = next((str(program / name) for name in ("soffice.com", "soffice.exe")
                           if (program / name).is_file()), None)
    if executable is None:
        raise GenerationError("libreoffice_unavailable")
    return executable


def _run_conversion(args: list[str], timeout: float) -> None:
    try:
        status = wait_for_owned_converter(args, timeout, stderr=subprocess.DEVNULL)
    except ProcessCleanupError:
        raise GenerationError("legacy_doc_termination_failed") from None
    except (subprocess.TimeoutExpired, OSError) as exc:
        code = ("legacy_doc_conversion_timed_out" if isinstance(exc, subprocess.TimeoutExpired)
                else "legacy_doc_conversion_failed")
        failure = GenerationError(code)
        if TERMINATION_NOTE in getattr(exc, "__notes__", ()):
            failure.add_note(TERMINATION_NOTE)
        raise failure from exc
    if status:
        raise GenerationError("legacy_doc_conversion_failed")


def _convert_local(source: Path, target_filter: str, profile: Path, *, timeout: float = 45) -> Path:
    user = profile / "user"
    user.mkdir(parents=True)
    (user / "registrymodifications.xcu").write_text(_LO_PROFILE, encoding="utf-8")
    # --nofirststartwizard is accepted for compatibility by the installed LibreOffice.
    args = [_soffice(), "--headless", "--nologo", "--nofirststartwizard", "--norestore", "--invisible",
            f"-env:UserInstallation={profile.as_uri()}", "--convert-to", target_filter,
            "--outdir", str(source.parent), str(source)]
    _run_conversion(args, timeout)
    target = source.with_suffix("." + target_filter.partition(":")[0])
    if not target.is_file():
        raise GenerationError("legacy_doc_conversion_failed")
    return target


def _legacy_doc(fixture: Fixture, work: Path) -> bytes:
    with temporary_converter_directory(prefix="legacy-", parent=work) as root:
        source = root / "reference.docx"
        source.write_bytes(_docx(fixture))
        target = _convert_local(source, "doc:MS Word 97", root / "profile")
        with target.open("rb") as stream:
            data = stream.read(MAX_DOC_BYTES+1)
        if len(data) > MAX_DOC_BYTES:
            raise GenerationError("legacy_doc_too_large")
        return data


def source_bytes(fixture: Fixture, seed: int, work: Path | None = None) -> bytes:
    """Render one authored fixture. Binary legacy conversion requires a private work directory."""
    extension = fixture.extension
    if extension == "pdf":
        return _pdf(fixture, seed)
    if extension == "docx":
        return _docx(fixture)
    if extension == "rtf":
        return _rtf(fixture)
    if extension == "doc":
        if work is None:
            raise GenerationError("legacy_doc_requires_work_directory")
        return _legacy_doc(fixture, work)
    if extension == "txt":
        return fixture.newline.join(line.text for line in fixture.pages[0].lines).encode("utf-8")
    return _image_bytes(raster_image(fixture.pages[0], fixture.transform, seed),
                        png=extension == "png", quality=fixture.transform.jpeg_quality)
