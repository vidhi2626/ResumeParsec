"""Generate fictional files for unified extraction integration checks."""

import ctypes
import json
import shutil
import subprocess
from contextlib import closing
from pathlib import Path

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_raw
from docx import Document
from PIL import Image, ImageDraw, ImageFont

from src.extraction.doc_extractor import convert_via_libreoffice, find_soffice
from src.pipeline import Source

TEXT = "Synthetic Engineer"
FORMAT_IDS = ("digital", "scanned", "mixed", "docx", "doc", "rtf", "txt", "png", "jpg", "jpeg")


def digital_pdf(path: Path) -> None:
    with pdfium.PdfDocument.new() as document, closing(document.new_page(612, 792)) as page:
        text = pdfium_raw.FPDFPageObj_NewTextObj(document.raw, b"Helvetica", 16)
        units = (ctypes.c_ushort * (len(TEXT) + 1))(*map(ord, TEXT), 0)
        if not pdfium_raw.FPDFText_SetText(text, units):
            pdfium_raw.FPDFPageObj_Destroy(text)
            raise RuntimeError("Could not create synthetic PDF text.")
        pdfium_raw.FPDFPageObj_Transform(text, 1, 0, 0, 1, 40, 740)
        pdfium_raw.FPDFPage_InsertObject(page.raw, text)
        page.gen_content()
        document.save(path)


def raster() -> Image.Image:
    image = Image.new("RGB", (720, 900), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype("arial.ttf", 30)
    for index, line in enumerate((TEXT, "Python and SQL", "Project work")):
        draw.text((55, 60 + 50 * index), line, font=font, fill="black")
    return image


def mixed_pdf(path: Path, digital: Path, scanned: Path) -> None:
    with pdfium.PdfDocument(digital) as document, pdfium.PdfDocument(scanned) as scan:
        document.import_pages(scan)
        document.save(path)


def fixtures(root: Path) -> list[Source]:
    root.mkdir(parents=True, exist_ok=True)
    digital, scanned, mixed = (root / f"{name}.pdf" for name in FORMAT_IDS[:3])
    digital_pdf(digital)
    image = raster()
    image.save(scanned, resolution=144)
    mixed_pdf(mixed, digital, scanned)

    docx = root / "synthetic.docx"
    document = Document()
    document.add_paragraph(TEXT)
    document.save(docx)
    doc = root / "synthetic.doc"
    converted, temporary, error = convert_via_libreoffice(docx, target_format="doc")
    try:
        if converted is None:
            raise RuntimeError(f"Synthetic DOC fixture conversion failed: {error}")
        shutil.copyfile(converted, doc)
    finally:
        if temporary:
            shutil.rmtree(temporary)

    rtf = root / "synthetic.rtf"
    rtf.write_text(r"{\rtf1\ansi Synthetic Engineer\par Python and SQL}", encoding="ascii")
    txt = root / "synthetic.txt"
    txt.write_text("Synthetic Engineer\nResume note: Caf\u00e9", encoding="utf-8")
    images = [root / f"scan.{suffix}" for suffix in FORMAT_IDS[-3:]]
    for path in images:
        image.save(path)
    return [Source(path, name) for name, path in zip(
        FORMAT_IDS, (digital, scanned, mixed, docx, doc, rtf, txt, *images), strict=True
    )]


def encrypted_pdf(root: Path) -> Path:
    """Export a genuinely password-protected synthetic PDF outside the measured run."""
    source = root / "locked.docx"
    document = Document()
    document.add_paragraph(TEXT)
    document.save(source)
    soffice = find_soffice()
    assert soffice is not None
    settings = {"EncryptFile": {"type": "boolean", "value": "true"},
                "DocumentOpenPassword": {"type": "string", "value": "fictional-test-password"}}
    profile = (root / "export-profile").as_uri()
    with subprocess.Popen(
        [soffice, f"-env:UserInstallation={profile}", "--headless", "--convert-to",
         "pdf:writer_pdf_Export:" + json.dumps(settings, separators=(",", ":")),
         "--outdir", str(root), str(source)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    ) as process:
        try:
            _, stderr = process.communicate(timeout=30)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
            raise
    target = root / "locked.pdf"
    assert process.returncode == 0 and target.is_file(), stderr
    # Verify the fixture's password works, then exercise the passwordless pipeline.
    with pdfium.PdfDocument(target, password="fictional-test-password") as locked:
        assert len(locked) == 1
    return target

