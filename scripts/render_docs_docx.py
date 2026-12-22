"""Convert ResumeParsec phase Markdown documentation into styled DOCX companions.

Uses only already-installed `python-docx` and Python stdlib.
"""

from __future__ import annotations

import re
import sys
from datetime import date
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DOCS_ROOT = PROJECT_ROOT / "docs" / "phase_documentation"

PHASE_DOCS = [
    DOCS_ROOT / "Phase_01_Project_Setup" / "Technical_Documentation.md",
    DOCS_ROOT / "Phase_02_Dataset_Preparation" / "Phase_2A_Dataset_Organization.md",
    DOCS_ROOT / "Phase_02_Dataset_Preparation" / "Phase_2B_Dataset_Validation.md",
    DOCS_ROOT / "Phase_02_Dataset_Preparation" / "Phase_2C_Pilot_Selection.md",
    DOCS_ROOT / "Phase_03_Text_Extraction" / "Phase_3A_Dependencies.md",
    DOCS_ROOT / "Phase_03_Text_Extraction" / "Phase_3B_Digital_Extraction.md",
]


def _set_shading(element, fill_hex: str) -> None:
    shd = OxmlElement("w:shd")
    shd.set(qn("w:fill"), fill_hex)
    element.get_or_add_pPr().append(shd)


def _add_page_number_footer(section) -> None:
    footer = section.footer
    p = footer.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    run_pre = p.add_run("ResumeParsec Technical Documentation  |  Page ")
    run_pre.font.size = Pt(8.5)
    run_pre.font.color.rgb = RGBColor(0x66, 0x66, 0x66)

    fld = OxmlElement("w:fldSimple")
    fld.set(qn("w:instr"), "PAGE")
    p._p.append(fld)


def _clean_inline_md(text: str) -> str:
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = text.replace("**", "").replace("`", "").replace("$", "")
    return text


def render_markdown_to_docx(md_path: Path) -> Path:
    lines = md_path.read_text(encoding="utf-8").splitlines()
    title = md_path.stem.replace("_", " ")
    for line in lines:
        if line.startswith("# "):
            title = line[2:].strip()
            break

    toc_entries = [line[3:].strip() for line in lines if line.startswith("## ")]

    doc = Document()
    for section in doc.sections:
        section.top_margin = Inches(0.8)
        section.bottom_margin = Inches(0.8)
        section.left_margin = Inches(0.85)
        section.right_margin = Inches(0.85)
        _add_page_number_footer(section)

    # Cover Page
    spacer = doc.add_paragraph()
    spacer.paragraph_format.space_before = Pt(90)
    proj = doc.add_paragraph()
    proj.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r_proj = proj.add_run("RESUMEPARSEC")
    r_proj.bold = True
    r_proj.font.size = Pt(16)
    r_proj.font.color.rgb = RGBColor(0x1F, 0x4E, 0x79)

    p_title = doc.add_paragraph()
    p_title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_title.paragraph_format.space_before = Pt(24)
    r_t = p_title.add_run(title)
    r_t.bold = True
    r_t.font.size = Pt(24)

    p_meta = doc.add_paragraph()
    p_meta.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p_meta.paragraph_format.space_before = Pt(30)
    r_m = p_meta.add_run(f"Version 1.0  |  Last Updated: {date.today().isoformat()}\nMarkdown Primary Source: {md_path.name}")
    r_m.font.size = Pt(10.5)
    r_m.font.color.rgb = RGBColor(0x55, 0x55, 0x55)
    doc.add_page_break()

    # Table of Contents (numbered outline)
    doc.add_heading("Table of Contents", level=1)
    for entry in toc_entries:
        p = doc.add_paragraph(entry)
        p.paragraph_format.space_after = Pt(2)
        p.paragraph_format.left_indent = Inches(0.25)
    doc.add_page_break()

    in_code = False
    code_lang = ""
    code_buf: list[str] = []
    table_buf: list[list[str]] = []

    def flush_table() -> None:
        nonlocal table_buf
        if not table_buf:
            return
        cols = max(len(r) for r in table_buf)
        tbl = doc.add_table(rows=len(table_buf), cols=cols)
        tbl.style = "Table Grid"
        for r_idx, row in enumerate(table_buf):
            for c_idx in range(cols):
                val = row[c_idx] if c_idx < len(row) else ""
                cell = tbl.cell(r_idx, c_idx)
                p = cell.paragraphs[0]
                run = p.add_run(_clean_inline_md(val))
                run.font.size = Pt(8.5)
                if r_idx == 0:
                    run.bold = True
        doc.add_paragraph().paragraph_format.space_after = Pt(4)
        table_buf = []

    def flush_code() -> None:
        nonlocal code_buf, code_lang
        if not code_buf:
            return
        if code_lang == "mermaid":
            lbl = doc.add_paragraph()
            rl = lbl.add_run("[Mermaid Architecture Diagram Source]")
            rl.italic = True
            rl.font.size = Pt(8.5)
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(3)
        p.paragraph_format.space_after = Pt(6)
        _set_shading(p._p, "F2F4F8")
        r = p.add_run("\n".join(code_buf))
        r.font.name = "Consolas"
        r.font.size = Pt(8.0)
        code_buf = []
        code_lang = ""

    for raw in lines:
        stripped = raw.strip()
        if stripped.startswith("```"):
            flush_table()
            if in_code:
                flush_code()
                in_code = False
            else:
                in_code = True
                code_lang = stripped[3:].strip().lower()
            continue

        if in_code:
            code_buf.append(raw)
            continue

        if stripped.startswith("|") and stripped.endswith("|"):
            inner = [c.strip() for c in stripped.strip("|").split("|")]
            if all(re.fullmatch(r":?-{2,}:?", c) for c in inner if c):
                continue
            table_buf.append(inner)
            continue
        flush_table()

        if not stripped or stripped == "---":
            continue
        if stripped.startswith("# "):
            continue  # Already on cover page
        if stripped.startswith("## "):
            doc.add_heading(_clean_inline_md(stripped[3:].strip()), level=1)
        elif stripped.startswith("### "):
            doc.add_heading(_clean_inline_md(stripped[4:].strip()), level=2)
        elif stripped.startswith("> "):
            p = doc.add_paragraph()
            _set_shading(p._p, "EEF3F8")
            r = p.add_run(_clean_inline_md(stripped[2:]))
            r.italic = True
            r.font.size = Pt(9.5)
        elif re.match(r"^[-*]\s+", stripped):
            p = doc.add_paragraph(_clean_inline_md(re.sub(r"^[-*]\s+", "", stripped)), style="List Bullet")
            p.paragraph_format.space_after = Pt(2)
        elif re.match(r"^\d+\.\s+", stripped):
            p = doc.add_paragraph(_clean_inline_md(re.sub(r"^\d+\.\s+", "", stripped)), style="List Number")
            p.paragraph_format.space_after = Pt(2)
        else:
            p = doc.add_paragraph(_clean_inline_md(stripped))
            p.paragraph_format.space_after = Pt(4)

    flush_table()
    flush_code()

    out_path = md_path.with_suffix(".docx")
    doc.save(out_path)
    return out_path


def main() -> int:
    for md in PHASE_DOCS:
        out = render_markdown_to_docx(md)
        print(f"Generated: {out} ({out.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
