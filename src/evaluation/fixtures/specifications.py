"""Fictional content, geometry and reading order authored independently of extraction."""

from dataclasses import dataclass
from typing import Literal

WIDTH, HEIGHT = 720, 920
VERSION = "2"
DEFAULT_SEED = 2718
CREATED = "2026-01-01T00:00:00Z"


@dataclass(frozen=True)
class Line:
    text: str
    x: int = 38
    y: int = 38
    size: int = 23
    style: Literal["regular", "bold", "italic"] = "regular"
    align: Literal["left", "center", "right"] = "left"
    kind: str = "paragraph"
    raster: bool = False


@dataclass(frozen=True)
class Ellipse:
    bounds: tuple[int, int, int, int]
    gray: int


DECORATION = Ellipse((590, 655, 666, 731), 65)


@dataclass(frozen=True)
class Page:
    lines: tuple[Line, ...]
    rules: tuple[tuple[int, int, int, int], ...] = ()
    graphic: Ellipse | None = None


@dataclass(frozen=True)
class Family:
    key: str
    layout: str
    pages: tuple[Page, ...]
    features: tuple[str, ...] = ()


@dataclass(frozen=True)
class Transform:
    name: str = "clean"
    scale: float = 1.0
    rotation: int = 0
    skew: float = 0.
    noise: int = 0
    contrast: float = 1.
    blur: float = 0.
    grayscale: bool = False
    jpeg_quality: int = 90
    font_scale: float = 1.


@dataclass(frozen=True)
class Fixture:
    fixture_id: str
    family: Family
    extension: str
    category: str
    pages: tuple[Page, ...]
    transform: Transform = Transform()
    newline: str = "\n"
    language: str = "en"


def section(title, lines, *, x=38, y=40, size=23):
    return (Line(title, x, y, size+6, "bold", kind="heading"),
            *(Line(text, x, y+55+i*38, size) for i, text in enumerate(lines)))


def family(key, layout, lines, *features, rules=(), graphic=None):
    return Family(key, layout, (Page(lines, rules, graphic),), features)


TABLE_X = (40, 250, 480)
TABLE_Y = (150, 200, 250, 300)
TABLE_RULES = (
    *((x, 150, x, 300) for x in (40, 250, 480, 675)),
    *((40, y, 675, y) for y in TABLE_Y),
)
FAMILIES = (
    family("atlas", "single-column", section("Iris Vector", (
        "iris.vector@example.invalid", "+1 202-555-0142", "https://example.invalid/iris",
        "Summary - fictional systems engineer", "Skills: Python, SQL, Linux",
        "Atlas Lab | 2021-2024 | Sample City", "Reduced fictional costs by 12.5%.",
    )), "contacts", "summary", "skills", "dates", "achievements"),
    family("beacon", "two-column",
           (Line("Milo Beacon", 360, 36, 34, "bold", "center", "heading"),
            *section("Skills", ("Python", "Data modeling"), x=44, y=145),
            *section("Experience", ("Beacon Studio", "Built test dashboards"), x=365, y=148),
            Line("Fictional portfolio - 2025", 665, 845, 21, align="right", kind="footer")),
           "full-width-heading", "full-width-footer", "center-aligned", "right-aligned"),
    family("cobalt", "three-column",
           tuple(line for x, title, detail in ((28, "Tools", "Python"), (263, "Study", "BSc Systems"),
                                               (488, "Work", "Cobalt Lab"))
                 for line in section(title, (detail,), x=x, y=135, size=19)),
           "column-major", "education"),
    family("delta", "sidebar",
           (*section("Ada Delta", ("Coast City", "First aid"), x=30, y=82, size=20),
            *section("Project history", ("Delta Archive", "Index redesign"), x=277, y=73),
            Line("Invented certification", 280, 270, 20, "italic")),
           "italic", "certifications", "projects", rules=((230, 48, 230, 720),), graphic=DECORATION),
    family("ember", "ruled-table",
           (Line("Ember skills matrix", 42, 40, 32, "bold", kind="heading"),
            *(Line(text, TABLE_X[col]+9, TABLE_Y[row]+12, 20, kind="table_cell")
              for row, cells in enumerate((("Skill", "Years", "Project"), ("SQL", "3", "Mint"),
                                           ("Python", "5", "Quartz")))
              for col, text in enumerate(cells))), "row-major-table", rules=TABLE_RULES),
    family("fjord", "borderless-table",
           (Line("Fjord training log", 42, 42, 32, "bold", kind="heading"),
            *(Line(text, TABLE_X[col], TABLE_Y[row], 20, kind="table_cell")
              for row, cells in enumerate((("Course", "Year", "Place"), ("Safety", "2024", "North"),
                                           ("Testing", "2025", "South")))
              for col, text in enumerate(cells))), "row-major-table"),
    family("grove", "lists", section("Grove milestones", (
        "1. Built a fictional catalog", "2. Documented test cases", "- Python and shell",
        "- CI and release review", "Owner: Dana O'Vale",
    )), "numbered", "bulleted", "apostrophe"),
    Family("harbor", "multi-page", (
        Page((Line("Harbor study", kind="header"), *section("Page one", ("Shared header exercise",), y=150))),
        Page(()),
        Page((Line("Harbor study", kind="header"), *section("Page three", ("Invented diploma",), y=150))),
    ), ("blank-page", "repeated-header")),
    family("indigo", "dense",
           section("Indigo work log", tuple(
               f"{2020+i//3} | Activity {i+1:02d} | {item}" for i,item in enumerate((
                   "Designed fictional toolkit", "Created synthetic records", "Reviewed typography",
                   "Mapped sample fields", "Planned test dates", "Compared layout variants",
                   "Wrote build workflow", "Checked portable JSON", "Built demo tables",
                   "Prepared sample report", "Presented results", "Recorded revisions",
                   "Published fictional guide", "Verified example inputs", "Reviewed row order",
               )))), "dense-text"),
    family("juniper", "sparse", (Line("Juniper workshop", 360, 90, 38, "bold", "center", "heading"),
                                   Line("One fictional project", 50, 610, 21)),
           "sparse-text", "mixed-font-size", graphic=DECORATION),
    family("kelp", "two-column",
           (Line("Kelp portfolio", 360, 38, 31, "bold", "center", "heading"),
            Line("Python", 50, 145), Line("Python", 390, 145),
            Line("Left location", 50, 200), Line("Right location", 390, 200)),
           "repeated-legitimate-text", "distinct-spatial-locations"),
    family("linen", "hybrid",
           (Line("Linen work record", 40, 35, 30, "bold", kind="heading"),
            Line("Digital project summary", 40, 130), Line("Raster certificate", 360, 134, raster=True),
            Line("Raster award 2024", 360, 182, raster=True)), "mixed-regions", graphic=DECORATION),
    family("mosaic", "native-document",
           (*section("Nora Mosaic", ("Synthetic professional summary", "Experience: mosaic labs")),
            Line("Skill", kind="table_cell"), Line("Level", kind="table_cell"),
            Line("Python", kind="table_cell"), Line("Advanced", kind="table_cell"),
            Line("\u2022 Built sample index", style="italic")), "native-paragraphs", "native-table", "unicode-bullet"),
    family("nova", "native-document",
           (Line("Nova fictional record", size=29, style="bold", kind="heading"),
            Line("Education: Cafe\u0301 Academy"), Line("Award \u2014 Sample certificate", style="italic"),
            Line("Skills  SQL\tPython"), Line("  Additional training  ")),
           "native-paragraphs", "combining-mark", "accented-latin", "dash"),
)
WHITESPACE = family("spaces", "plain-text",
                   (Line("  Fictional Caf\u00e9  "), Line("Cafe\u0301\tPython  SQL"), Line("repeat repeat"),
                    Line("repeat repeat"), Line("Dates: 2021\u20132024")),
                   "exact-whitespace", "unicode-dash")
UNICODE = family("scripts", "schema-compatibility",
                 (Line("Schema example: \u6771\u4eac \u2022 \u0628\u062d\u062b"),),
                 "unicode-compatibility-only")
BLANK = family("quiet", "blank", (), "intentionally-empty")
GRAPHIC = family("mark", "graphics-only", (), "non-text-graphic", graphic=DECORATION)


def specifications() -> tuple[Fixture, ...]:
    output = []
    def add(v, suffix, extension, category, *, pages=None, transform=Transform(), newline="\n", language="en"):
        output.append(Fixture(f"{v.key}-{suffix}", v, extension, category,
                              pages if pages is not None else v.pages, transform, newline, language))

    variants = (
        Transform("low-resolution", scale=.62), Transform("rotate-90", rotation=90),
        Transform("rotate-180", rotation=180), Transform("rotate-270", rotation=270),
        Transform("skew-positive", skew=4), Transform("skew-negative", skew=-4),
        Transform("noise", noise=12), Transform("reduced-contrast", contrast=.55),
        Transform("small-text", font_scale=.68), Transform("blur", blur=.85),
        Transform("jpeg-compression", jpeg_quality=39), Transform("grayscale", grayscale=True),
    )
    for i, (v, transform) in enumerate(zip(FAMILIES[:12], variants, strict=True)):
        add(v, "digital", "pdf", "digital")
        add(v, "scanned", "pdf", "scanned")
        add(v, "raster", "png", "image", pages=v.pages[:1])
        add(v, transform.name, "jpg" if i % 2 == 0 else "jpeg", "image",
            pages=v.pages[:1], transform=transform)
    add(FAMILIES[7], "mixed", "pdf", "mixed")
    add(FAMILIES[11], "hybrid", "pdf", "hybrid")
    for v in FAMILIES[-2:]:
        for extension in ("docx", "doc", "rtf"):
            add(v, extension, extension, "native")
    add(WHITESPACE, "lf", "txt", "plain")
    add(WHITESPACE, "crlf", "txt", "plain", newline="\r\n")
    add(UNICODE, "utf8", "txt", "unicode_compatibility", language="und")
    add(BLANK, "png", "png", "image", transform=Transform("blank"))
    add(GRAPHIC, "png", "png", "image", transform=Transform("graphics-only"))
    return tuple(output)
