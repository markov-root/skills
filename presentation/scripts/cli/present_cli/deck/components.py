"""The component library (task 0015; ADRs 0007, 0008): native PowerPoint components with one
shared look for every chart, diagram, quote and source line. Every colour, font, size and logo
comes from the active brand token file through `brand.py`; nothing here names a brand.

Import beside the kit:

    from present_cli.deck import components as cx, kit as dk

Rules the components enforce, so a deck cannot drift:

- Native and editable. Charts are python-pptx charts (line, XY scatter, bar, stacked bar) styled by
  `style_chart`; diagrams are native shapes and text. No component places a raster image except a
  logo (`quote_slide`) or a photo/screenshot the caller passes explicitly.
- One source rule. `source_footer` is the ONLY way a source is placed: 9 pt, one line, the same
  position on every slide, `Source: Publisher, Title, Day Month Year` (`src`), datasets as
  `Publisher, Dataset (data to Day Month Year)` (`dataset`), joined with ` · `.
- Density: body 11–14 pt, labels 9–11 pt, rail headline 20–24 pt, hero ≤ 40 pt;
  muted context (the grey token, ink tints), one accent; no outlines, shadows or
  left-border callouts.
- Builds are fresh slides, not animations: a component takes `upto` (how many of its reveal
  items to draw) and `steps` / `chart_slide` draw the same geometry once per build step, so
  every step has identical positions and survives PowerPoint, Google Slides and PDF.

Slide frame: every slide is a copy of a "frame" slide (`base`: logo, left hairline, title band,
footer hairline) with its content removed (`new_slide`); `present_cli.deck.frame` builds one
from the tokens.
"""

from __future__ import annotations

import copy
import math
from datetime import date, datetime, timedelta
from pathlib import Path

from lxml import etree
from pptx.chart.data import CategoryChartData, XyChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import (
    XL_CHART_TYPE,
    XL_LABEL_POSITION,
    XL_MARKER_STYLE,
    XL_TICK_LABEL_POSITION,
    XL_TICK_MARK,
)
from pptx.enum.dml import MSO_LINE_DASH_STYLE
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Emu, Pt

from . import brand
from . import kit as dk

# The component library version (task 0015): receipts record it; any visible change bumps it and
# carries a gallery diff in COMPONENTS-CHANGELOG.md (task 0016).
COMPONENTS_VERSION = "2.0.0"


# ---------------------------------------------------------------- palette (from tokens)
NAVY = brand.color("ink")
NAVY2 = brand.color("ink_2")
ORANGE = brand.color("accent")
GREY = brand.color("context")  # context points, baseline bars
GREY_LINE = brand.color("context_line")  # context lines, connectors
TINT = brand.color("tint")  # ink tint fill (tracks, bands)
TINT_ORANGE = brand.color("accent_tint")  # accent tint fill (highlighted spans)
GREEN = brand.color("accent_2")  # a reserved third category
MUTED = dk.MUTED
LABEL = dk.LABEL
RULE = dk.RULE
WHITE = dk.WHITE
GRID = brand.color("grid")  # dotted grid


def _role(name, fallback):
    """A palette role that older token files may lack (added in components 1.4.0)."""
    try:
        return brand.color(name)
    except Exception:  # noqa: BLE001 - a token file without the role keeps its fallback
        return fallback


# The default palette (maintainer, round 5): black, the brand blue and the brand grey (and their
# shades) carry structure and series; orange (ACCENT) is the one highlight; `sunrise(n)` when a
# slide genuinely needs many colours; textures (hatched, dotted, backhatched) and gradations free.
BLUE = _role("brand", NAVY2)  # the brand blue: a second series ink
BRAND_GREY = _role("brand_grey", MUTED)  # the brand grey: a third series ink
BLACK = _role("black", NAVY)
# Orange marks the one thing a slide wants seen; structural accents (kickers, rules, quote marks)
# use a gradation of the ink instead (maintainer, 2026-11-12).


# ---------------------------------------------------------------- texture vocabulary
def tint(color: RGBColor, pct: float) -> RGBColor:
    """`color` mixed with white: pct 100 = full colour, 14 = a light ground."""
    r, g, b = color
    f = pct / 100
    return RGBColor(*(round(c * f + 255 * (1 - f)) for c in (r, g, b)))


TEXTURES = ("solid", "hatched", "backhatched", "dotted", "faded", "shade")
"""One texture vocabulary for every chart series, bar, segment, legend swatch and shape, so
series read by texture as well as tone (decided 9 Nov 2026):

- solid: full colour, the key series ("April: found by model A").
- hatched: heavy 45° stripes in the colour (at least 85%) over a 14% ground of the same colour.
- backhatched: the opposite diagonal, 135°; differs from hatched by direction, not density.
- dotted: a dense 50% dot field (a cross-hatch in LibreOffice), unmistakably not a stripe, so it
  stays distinct from hatched in every renderer and at lecture distance.
- faded: a plain 18% tint (context, e.g. the 2025 baseline); the last resort.
- shade: the 14% ground alone.
Order of use when a chart needs several: solid, hatched, dotted, backhatched, then faded.
Textured fills (all but solid) take a thin 0.5 pt outline in the colour so the edge reads."""
_PATTERN = {"hatched": "dkUpDiag", "backhatched": "dkDnDiag", "dotted": "pct50"}
PATTERN_INK_MIN = 85  # components 1.9.0: a pattern's ink is never fainter than this, whatever the token
PATTERN_INK, TEXTURE_GROUND, FADED_TINT = (
    int(brand.size("texture_pattern_ink_pct")),
    int(brand.size("texture_ground_pct")),
    int(brand.size("texture_faded_pct")),
)


SOFT = tint(NAVY, 62)  # structural accent: a gradation of the ink, not the highlight


# ---------------------------------------------------------------- the many-colour ramp
def _srgb_to_oklab(c):
    def lin(v):
        v /= 255
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (lin(v) for v in c)
    l_ = (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b) ** (1 / 3)
    m_ = (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b) ** (1 / 3)
    s_ = (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b) ** (1 / 3)
    return (0.2104542553 * l_ + 0.7936177850 * m_ - 0.0040720468 * s_,
            1.9779984951 * l_ - 2.4285922050 * m_ + 0.4505937099 * s_,
            0.0259040371 * l_ + 0.7827717662 * m_ - 0.8086757660 * s_)


def _oklab_to_srgb(L, a, b):
    l_ = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3
    m_ = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3
    s_ = (L - 0.0894841775 * a - 1.2914855480 * b) ** 3
    rgb = (4.0767416621 * l_ - 3.3077115913 * m_ + 0.2309699292 * s_,
           -1.2684380046 * l_ + 2.6097574011 * m_ - 0.3413193965 * s_,
           -0.0041960863 * l_ - 0.7034186147 * m_ + 1.7076147010 * s_)
    def enc(v):
        v = min(1.0, max(0.0, v))
        return v * 12.92 if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055
    return RGBColor(*(round(enc(v) * 255) for v in rgb))


def sunrise(n: int, role: str = "line") -> list:
    """`n` colours from the brand's many-colour ramp (the `score_0` … `score_100` tokens), evenly
    spaced end to end, for a slide that genuinely needs many categories (maintainer, round 5: one
    consistent rainbow, not ad hoc hues). role "fill": the ramp as is (tiles, areas, bars under
    navy text); "line": deepened in OKLab (lightness capped at 0.62, chroma lifted) so lines,
    markers and text read on white. Pair with textures when n > 5. Default palette stays ink /
    context / one accent highlight."""
    stops = [brand.color(f"score_{k}") for k in range(0, 101, 10)]
    out = []
    for i in range(n):
        pos = 0 if n == 1 else i * 10 / (n - 1)
        lo = min(int(pos), 9)
        f = pos - lo
        a, b_ = _srgb_to_oklab(stops[lo]), _srgb_to_oklab(stops[lo + 1])
        L, A, B = (a[j] + (b_[j] - a[j]) * f for j in range(3))
        if role == "line":
            L, A, B = min(L, 0.62), A * 1.6, B * 1.6
        out.append(_oklab_to_srgb(L, A, B))
    return out


def texture(fmt, kind: str, color: RGBColor, outline=True):
    """Apply a texture to anything with python-pptx `.fill` and `.line` (a shape, a chart
    series or point `.format`). kind: one of TEXTURES. Patterned fills are native a:pattFill
    (fg = colour at 62%, bg = 14% ground)."""
    from pptx.enum.dml import MSO_PATTERN

    fill = fmt.fill
    if kind == "solid":
        fill.solid()
        fill.fore_color.rgb = color
    elif kind in ("faded", "shade"):
        fill.solid()
        fill.fore_color.rgb = tint(
            color, FADED_TINT if kind == "faded" else TEXTURE_GROUND
        )
    else:
        fill.patterned()
        fill.pattern = {
            "hatched": MSO_PATTERN.DARK_UPWARD_DIAGONAL,
            "backhatched": MSO_PATTERN.DARK_DOWNWARD_DIAGONAL,
            "dotted": MSO_PATTERN.PERCENT_50,
        }[kind]
        fill.fore_color.rgb = tint(color, max(PATTERN_INK, PATTERN_INK_MIN))
        fill.back_color.rgb = tint(color, TEXTURE_GROUND)
    if kind != "solid" and outline:
        fmt.line.color.rgb = color
        fmt.line.width = Pt(0.5)
    else:
        fmt.line.fill.background()


BODY, DISPLAY = dk.BODY, dk.DISPLAY


# ---------------------------------------------------------------- typography roles (2.0.0, R-5)
class TypeSpec(dict):
    """One typography role at the active scale: `.size` (pt), `.font` (family), `.bold`, `.italic`.
    Components and custom modules read sizes only from here (`cx.type(role)`), never as numbers."""

    def __getattr__(self, k):
        try:
            return self[k]
        except KeyError:
            raise AttributeError(k) from None


def type_role(role: str, scale: str | None = None) -> TypeSpec:
    """The role's size, family, weight at the deck's scale (`deck.yaml scale:`), or at `scale`
    ("standard" | "room") when given. Roles: title, subtitle, heading, head, body, body_small,
    caption, source, quote, kicker, numeral, statement, chart_label."""
    return TypeSpec(brand.type_spec(role, scale if scale in brand.TYPE_SCALES else None))


def __getattr__(name):  # `cx.type(role)` for custom modules, without shadowing the builtin here
    if name == "type":
        return type_role
    raise AttributeError(name)


def _sc(size):
    """A component's `size` argument as a scale: "room" / "standard", or None for the deck's."""
    if size in (None, "standard", "room"):
        return size
    raise ValueError(f'size must be "standard" or "room", not {size!r}')


# ---------------------------------------------------------------- the talk's parts (2.0.0, R-2/R-3)
PARTS: list[dict] = []  # set per build from deck.yaml `parts:`; section breaks and `contents` read it


def normalize_parts(parts) -> list[dict]:
    """Parts as [{id, title, description, weight}]: a part may be a bare string (its title)."""
    out = []
    for i, p_ in enumerate(parts or []):
        d = {"title": p_} if isinstance(p_, str) else dict(p_)
        d.setdefault("id", f"part-{i + 1}")
        d.setdefault("description", None)
        d.setdefault("weight", 1)
        out.append(d)
    return out


def set_parts(parts) -> list[dict]:
    """The deck's part list, once per build (deck.yaml `parts:`)."""
    PARTS[:] = normalize_parts(parts)
    return PARTS


def part_index(part, parts=None) -> int:
    """0-based index of a part given by id, by title, or by 1-based number."""
    parts = normalize_parts(parts) if parts is not None else PARTS
    if isinstance(part, int):
        if not 1 <= part <= len(parts):
            raise ValueError(f"part {part} is outside the deck's {len(parts)} parts")
        return part - 1
    for i, p_ in enumerate(parts):
        if part in (p_["id"], p_["title"]):
            return i
    raise ValueError(f"part {part!r} is not among the deck's parts ({', '.join(p_['id'] for p_ in parts) or 'none declared: add `parts:` to deck.yaml'})")


def _tp(role, size=None):
    """(pt size) of a role under a component's `size` argument."""
    return brand.type_spec(role, _sc(size))["size"]

# ---------------------------------------------------------------- geometry (EMU)
IN = 914400
PT = 12700
X0, X1 = (
    int(1.19 * IN),
    int(13.06 * IN),
)  # content left/right edge (title band, footer rule)
Y0, Y1 = (
    int(1.18 * IN),
    int(6.62 * IN),
)  # content top / bottom: 0.32 in clear above the footer hairline (6.94 in), every slide
RAIL_W = int(3.05 * IN)  # rail text width
RAIL_GAP = int(0.3 * IN)  # rail divider to rail text / to main area
FOOTER = (1085850, 6451600, 10852150, 254000)  # the team footer text slot, every slide

MONTHS = "January February March April May June July August September October November December".split()


# ================================================================ sources
def _day(d) -> str:
    if isinstance(d, str):
        d = date.fromisoformat(d)
    return f"{d.day} {MONTHS[d.month - 1]} {d.year}"


def _month(d) -> str:
    if isinstance(d, str):
        d = date.fromisoformat(d)
    return f"{MONTHS[d.month - 1][:3]} {d.year}"


class Source(str):
    """A source line in the house format that also carries its URL (`.url`, or None), so the
    footer can hyperlink it. Behaves as a plain str everywhere else (joins, f-strings)."""

    url: str | None
    short: str

    def __new__(cls, content: str, url: str | None = None, short: str | None = None):
        o = super().__new__(cls, content)
        o.url = url
        o.short = short or content
        return o


def link(content: str, url: str | None, short: str | None = None) -> Source:
    """A free-form source text with its URL (`cx.link("example.org (checked 8 November 2026)",
    "https://example.org")`)."""
    return Source(content, url, short=short)


def src(
    publisher: str, title: str, when, url: str | None = None, short: str | None = None
) -> Source:
    """One source in the house format: `Publisher, Title, Day Month Year` (when: date or ISO str;
    a plain str that is not ISO, e.g. "September 2026", is used as written). url: the page the
    footer links to (record it for every source: notes / data provenance)."""
    try:
        mon = _month(when)
        when = _day(when)
    except (TypeError, ValueError):
        mon = when
    return Source(f"{publisher}, {title}, {when}", url, short=short or f"{publisher}, {mon}")


def dataset(
    publisher: str, name: str, data_to, url: str | None = None, short: str | None = None
) -> Source:
    """One dataset in the house format: `Publisher, Dataset (data to Day Month Year)`; url: the
    dataset's landing page or data URL."""
    return Source(
        f"{publisher}, {name} (data to {_day(data_to)})",
        url,
        short=short or f"{publisher} data to {_month(data_to)}",
    )


_HLINK_CLR_EXT = "{A12FA001-AC4F-418D-AE19-62706E023703}"
_AHYP = "http://schemas.microsoft.com/office/drawing/2018/hyperlinkcolor"


def hyperlink(run, url: str):
    """Hyperlink a text run to url, keeping the run's own colour (PowerPoint 2019+ `ahyp:hlinkClr
    val="tx"`; older viewers fall back to the theme hyperlink colour)."""
    run.hyperlink.address = url
    hl = run._r.find(qn("a:rPr")).find(qn("a:hlinkClick"))
    ext_lst = etree.SubElement(hl, qn("a:extLst"))
    ext = etree.SubElement(ext_lst, qn("a:ext"))
    ext.set("uri", _HLINK_CLR_EXT)
    clr = etree.SubElement(ext, f"{{{_AHYP}}}hlinkClr", nsmap={"ahyp": _AHYP})
    clr.set("val", "tx")
    return run


SOURCES_LABEL = "Sources"
SOURCE_CELLS = 4  # the footer grid: at least four equidistant cells, so positions repeat slide to slide


NOTES: list[str] = []  # advisories a build collects (the worker reports them as warnings)


def cell_row(slide, x, y, w, h, cells, label=None, min_cells=1, size=9, color=None,
             italic=False, name="cells", label_w=None):
    """One row of equidistant cells (components 1.4.0): the table system shared by the `SOURCES`
    footer and figure legends. cells: [{"t", "url"?, "swatch"?: (kind, color)}]; a caps `label`
    (letter-spaced, bold) heads the row; every cell gets the same width, (w - label) /
    max(len(cells), min_cells), a hairline tick between cells. Text that would not fit a cell
    on one line steps the whole row down (size - 1, - 1.5, - 2), so a row keeps one size. Returns the shapes."""
    color = MUTED if color is None else color
    out = []
    lw = 0
    if label:
        lw = label_w or int((len(label) * size * 0.78 + 14) * PT)
        out.append(text(slide, x, y, lw, h, label, size - 1, color, bold=True, spacing=1.2,
                        caps=True, name=f"{name}-label"))
    n = max(len(cells), min_cells)
    if not cells:
        return out
    cw = (w - lw) // n
    sw_w = int(0.36 * IN) if any(c.get("swatch") for c in cells) else 0

    def fits(f):
        return all(len(c["t"]) * f * 0.56 * PT <= cw - int(0.18 * IN) - sw_w for c in cells)

    fs = next((f for f in (size, size - 1, size - 1.5) if fits(f)), size - 2)  # one size per row
    if not fits(size - 2) and name.startswith("source-footer"):
        NOTES.append(
            "the SOURCES footer wraps: a source label is too long for its cell even at "
            f"{size - 2:g} pt; give it a shorter `short`"
        )
    for i, c in enumerate(cells):
        cx0 = x + lw + i * cw
        if i:
            out.append(line(slide, cx0 - int(0.09 * IN), y + int(0.02 * IN), cx0 - int(0.09 * IN),
                            y + int(size * 1.05 * PT), GREY_LINE, 0.5, name=f"{name}-tick-{i}"))
        tx = cx0
        if c.get("swatch"):
            kind, col = c["swatch"]
            tx = cx0 + _swatch(slide, cx0, y + int(size * 0.65 * PT), kind, col, f"{name}-{i}-m")
        avail = cx0 + cw - int(0.18 * IN) - tx
        out.append(text(slide, tx, y, avail, h, [[{"t": c["t"], "url": c.get("url"),
                                                   "italic": italic}]], fs, color,
                        name=f"{name}-{i}", anchor=MSO_ANCHOR.TOP))
    return out


def source_footer(slide, *sources):
    """THE way a source is placed (one rule, every deck; a table since components 1.4.0): under
    the footer hairline, a `SOURCES` label then one equidistant cell per source (at least
    SOURCE_CELLS, so cells line up from slide to slide), each short label ("Hendrycks et al.,
    Jan 2023") italic and hyperlinked to its exact URL. The full references (publisher, title,
    date, URL) go to the slide's speaker notes. A source is cited once: in the footer, never
    again inline. No sources: no footer. Returns the label shape or None."""
    for sh in list(slide.shapes):
        if sh.top >= dk.FOOTER_TOP and sh.height < int(0.5 * IN) and (
            sh.has_text_frame or sh.name.startswith("source-footer")):
            dk.remove(sh)
    items = []
    for s_ in sources:
        if not s_:
            continue
        if isinstance(s_, tuple):
            s_ = Source(*s_)
        if not isinstance(s_, Source):
            s_ = Source(str(s_))
        items.append(s_)
    dk.set_sources(slide, [(str(s_), getattr(s_, "url", None)) for s_ in items])
    if not items:
        return None
    x, y, w, h = FOOTER
    seen, cells = set(), []
    for s_ in items:  # two pages of one publisher in one month read as one label
        if s_.short in seen:
            continue
        seen.add(s_.short)
        cells.append({"t": s_.short, "url": getattr(s_, "url", None)})
    shapes = cell_row(slide, x, y, w, h, cells, label=SOURCES_LABEL, min_cells=SOURCE_CELLS,
                      size=_tp("source"), italic=True, name="source-footer")
    return shapes[0]


# ================================================================ primitives
def text(
    slide,
    x,
    y,
    w,
    h,
    content,
    size=12,
    color=NAVY,
    bold=False,
    font=BODY,
    align=PP_ALIGN.LEFT,
    anchor=MSO_ANCHOR.TOP,
    name=None,
    spacing=None,
    line=None,
    caps=False,
    fit=False,
    role=None,
    italic=False,
):
    """Native text box (no margins, wrapped). role: a typography role (`cx.type`): its size, family,
    weight and italics replace `size`, `font`, `bold`, `italic`. content: str, or paragraphs = list of lists of runs,
    a run being str or dict(t=, size=, color=, bold=, font=, italic=, url=). spacing: letter spacing in
    pt (caps labels use 1.2). line: line spacing multiple. fit: for a plain-string `content`, shrink
    the size (down to half) until the text fits one line in w, so a long numeral never wraps."""
    if role:
        ts = brand.type_spec(role)
        size, font, bold, italic = ts["size"], ts["font"], ts["bold"], ts["italic"]
    if fit and isinstance(content, str) and content:
        need = text_width(content, size, bold)
        if need > w:
            size = max(size * 0.5, size * w / need)
    tb = slide.shapes.add_textbox(Emu(int(x)), Emu(int(y)), Emu(int(w)), Emu(int(h)))
    if name:
        tb.name = name
    tf = tb.text_frame
    tf.word_wrap = True
    tf.auto_size = None
    tf.margin_left = tf.margin_right = tf.margin_top = tf.margin_bottom = 0
    tf.vertical_anchor = anchor
    paras = content if isinstance(content, list) else [[content]]
    for i, runs in enumerate(paras):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = align
        if line:
            p.line_spacing = line
        for run in runs if isinstance(runs, list) else [runs]:
            spec = {"t": run} if isinstance(run, str) else run
            r = p.add_run()
            r.text = spec["t"].upper() if caps else spec["t"]
            f = r.font
            f.size = Pt(spec.get("size", size))
            f.color.rgb = spec.get("color", color)
            f.bold = spec.get("bold", bold)
            f.italic = spec.get("italic", italic)
            f.name = spec.get("font", font)
            sp = spec.get("spacing", spacing)
            if sp:
                r._r.get_or_add_rPr().set("spc", str(int(sp * 100)))
            if spec.get("url"):
                hyperlink(r, spec["url"])
    return tb


def label(
    slide, x, y, w, content, color=LABEL, size=9.5, name=None, align=PP_ALIGN.LEFT, h=None
):
    """Small bold caps label with letter spacing ("APRIL 2026", "TASK LENGTH, 50% SUCCESS").
    h: box height (default one line)."""
    return text(
        slide,
        x,
        y,
        w,
        int(h if h is not None else size * 1.6 * PT),
        content,
        size,
        color,
        bold=True,
        spacing=1.2,
        caps=True,
        name=name,
        align=align,
    )


def box(slide, x, y, w, h, fill=TINT, name=None, shape=MSO_SHAPE.RECTANGLE, tex=None,
        outline=None, dash=None, radius=None, weight=1.0):
    """Filled shape, never a shadow; no outline unless textured (`tex`, see TEXTURES: the
    thin same-colour edge of a hatched/dotted/faded mark). outline: an outline colour (weight pt),
    dash: a named dash style (see `line`) for it; fill=None draws an outline-only box. radius:
    corner radius in inches (a rounded rectangle)."""
    if radius:
        shape = MSO_SHAPE.ROUNDED_RECTANGLE
    s = slide.shapes.add_shape(
        shape, Emu(int(x)), Emu(int(y)), Emu(int(w)), Emu(int(h))
    )
    if fill is None:
        s.fill.background()
    else:
        texture(s, tex or "solid", fill, outline=False)
    if radius:
        s.adjustments[0] = min(0.5, radius * IN / max(1, min(w, h)))
    if outline is not None:
        s.line.color.rgb = outline
        s.line.width = Pt(weight)
        if dash:
            s.line.dash_style = DASHES[dash]
    s.shadow.inherit = False
    dk._drop_style(s)
    if name:
        s.name = name
    return s


def rule(slide, x, y, w, color=RULE, weight=0.75, name=None):
    """Horizontal hairline."""
    return line(slide, x, y, x + w, y, color, weight, name=name)


def vrule(slide, x, y, h, color=RULE, weight=0.75, name=None):
    """Vertical hairline (rail divider)."""
    return line(slide, x, y, x, y + h, color, weight, name=name)


DASHES = {
    "solid": MSO_LINE_DASH_STYLE.SOLID,
    "dash": MSO_LINE_DASH_STYLE.DASH,
    "dot": MSO_LINE_DASH_STYLE.ROUND_DOT,
    "square_dot": MSO_LINE_DASH_STYLE.SQUARE_DOT,
    "long_dash": MSO_LINE_DASH_STYLE.LONG_DASH,
    "dash_dot": MSO_LINE_DASH_STYLE.DASH_DOT,
}


def line(
    slide,
    x1,
    y1,
    x2,
    y2,
    color=GREY_LINE,
    weight=1.0,
    dash=False,
    arrow=False,
    name=None,
):
    """Straight connector; arrow=True puts an arrowhead at (x2, y2). dash: True (dashed) or a
    name from DASHES ("dot", "long_dash", "dash_dot", ...)."""
    c = slide.shapes.add_connector(
        MSO_CONNECTOR.STRAIGHT, Emu(int(x1)), Emu(int(y1)), Emu(int(x2)), Emu(int(y2))
    )
    c.line.color.rgb = color
    c.line.width = Pt(weight)
    if dash:
        c.line.dash_style = DASHES["dash" if dash is True else dash]
    if arrow:
        ln = c.line._get_or_add_ln()
        tail = etree.SubElement(ln, qn("a:tailEnd"))
        tail.set("type", "triangle")
        tail.set("w", "med")
        tail.set("len", "med")
    dk._drop_style(c)
    if name:
        c.name = name
    return c


def poly(slide, points, fill=TINT, outline=None, weight=1.0, name=None):
    """A filled polygon through points [(x, y)] in EMU, without the theme shadow or style."""
    pts = [(int(a), int(b)) for a, b in points]
    fb = slide.shapes.build_freeform(pts[0][0], pts[0][1])
    fb.add_line_segments(pts[1:], close=True)
    s = fb.convert_to_shape()
    if fill is None:
        s.fill.background()
    else:
        s.fill.solid()
        s.fill.fore_color.rgb = fill
    if outline is None:
        s.line.fill.background()
    else:
        s.line.color.rgb = outline
        s.line.width = Pt(weight)
    s.shadow.inherit = False
    dk._drop_style(s)
    if name:
        s.name = name
    return s


def picture(slide, png, x, y, h=None, w=None, name="picture"):
    """An image file placed at a given height (or width), aspect kept, in its own colours."""
    kw = {"height": Emu(int(h))} if h else {"width": Emu(int(w))}
    pic = slide.shapes.add_picture(str(png), Emu(int(x)), Emu(int(y)), **kw)
    pic.name = name
    dk.USED.add(Path(png))
    return pic


def dot(slide, cx, cy, d, fill=NAVY, name=None):
    """Filled circle centred on (cx, cy), diameter d."""
    return box(
        slide, cx - d / 2, cy - d / 2, d, d, fill, name=name, shape=MSO_SHAPE.OVAL
    )


LOGO_NAVY = brand.rgb("ink")


def navy_logo(png) -> Path:
    """The monochrome ink (`navy` token) version of a logo PNG (every logo, every deck): ink pixels become navy, white and near-white pixels become transparent (so white
    detail inside a filled mark knocks out to the slide), alpha is kept. Cached once in
    `brand.cache_dir()` as <name>-<hash8>-t.png; a file already named *-navy.png is returned as is."""
    import hashlib

    png = Path(png)
    if png.stem.endswith("-navy"):
        return png
    digest = hashlib.sha256(png.read_bytes()).hexdigest()[:8]
    out = (
        brand.cache_dir() / f"{png.stem}-{digest}-t.png"
    )  # -t: trimmed to ink (logo sizing v2)
    if out.exists():
        return out
    from PIL import Image

    im = Image.open(png).convert("RGBA")
    px = im.load()
    for yy in range(im.height):
        for xx in range(im.width):
            r, g, b, a_ = px[xx, yy]
            if not a_:
                continue
            lum = (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255
            sat = (max(r, g, b) - min(r, g, b)) / 255
            k = min(1.0, max((1 - lum) / 0.25, sat / 0.3))
            px[xx, yy] = (*LOGO_NAVY, int(a_ * k))
    box = im.getchannel("A").point(lambda v: 255 if v > 8 else 0).getbbox()
    if box:  # trim empty margins so every logo's box is its ink (equal sizing needs it)
        im = im.crop(box)
    out.parent.mkdir(parents=True, exist_ok=True)
    import os

    tmp = out.with_suffix(f".{os.getpid()}.tmp.png")
    im.save(tmp)
    os.replace(tmp, out)  # atomic: parallel deck builds never read a half-written file
    return out


# One size per placement type, identical in every deck ("all logos the same size"). Logos are sized by AREA (optical sizing), so a long wordmark and a square mark read as the
# same size; then clamped to the role's height and width. (area in², h_max in, w_max in)
LOGO_ROLES = {
    "quote": (0.6, 0.95, 3.4),  # quote slides, top left, above the quote glyph
    "row": (
        0.22,
        0.47,
        1.5,
    ),  # a logo beside or above text: partner rows, signers, doers, headers
    "label": (0.036, 0.19, 0.21),  # provider mark beside a model label on a chart
    "head": (0.07, 0.3, 0.8),  # provider mark above a table column header
}


def logo_size(png, role):
    """(w, h) in EMU for a trimmed logo in a LOGO_ROLES placement: equal area, clamped."""
    from PIL import Image

    area, h_max, w_max = LOGO_ROLES[role]
    with Image.open(png) as im:
        a = im.width / im.height
    # optical sizing: between equal area (a**-0.5) and equal height (a**0), so wide multi-line
    # wordmarks stay readable next to square marks (same size, but legible)
    h = area**0.5 * a**-0.35
    h = min(h, h_max, w_max / a)
    return int(a * h * IN), int(h * IN)


def logo(slide, png, x, y, h=None, name="logo", max_w=None, navy=True, role=None):
    """A logo PNG in monochrome navy (`navy_logo`, trimmed to its ink; navy=False only for a brand
    that must keep its colours, by explicit decision). role ("quote", "row", "label"): the one size
    for that placement type in every deck, area-normalised and centred vertically in the role's
    height band starting at y; h/max_w are then ignored. Without a role (title lockups only): height
    h, width capped at max_w. Logos are the only raster a component places; PNGs live in the
    consumer's logo folder (`brand.logo_dir()`)."""
    if navy:
        png = navy_logo(png)
    if role:
        w_, h_ = logo_size(png, role)
        y = int(y) + (int(LOGO_ROLES[role][1] * IN) - h_) // 2
        pic = slide.shapes.add_picture(
            str(png), Emu(int(x)), Emu(int(y)), Emu(w_), Emu(h_)
        )
    else:
        pic = slide.shapes.add_picture(
            str(png), Emu(int(x)), Emu(int(y)), height=Emu(int(h))
        )
        if max_w and pic.width > max_w:
            ratio = max_w / pic.width
            pic.width, pic.height = int(max_w), int(pic.height * ratio)
    pic.name = name
    dk.USED.add(Path(png))
    return pic


LOGOS = brand.logo_dir()  # the consumer's logo folder (beside its `mark` logo), or None


def logo_path(slug: str) -> Path:
    """<logo folder>/<slug>.png (e.g. "anthropic", "openai")."""
    if LOGOS is None:
        raise FileNotFoundError(f"{slug}: the active tokens name no logo folder")
    for p in (LOGOS / f"{slug}.png", LOGOS / "partners" / f"{slug}.png"):
        if p.exists():
            return p
    raise FileNotFoundError(slug)


# ================================================================ slides and builds
SUBTITLE: list = [None]  # the declared slide's `subtitle:` while it renders (set by declare.render_slide)


def new_slide(prs, base, title, sources=(), subtitle=None):
    """A fresh slide on the deck frame: copy of `base` (team frame slide) with every content and
    footer shape removed, the title set (display-font, sentence case, the `title` role) and the
    source footer written. subtitle: one line under the title (the `subtitle` role): a title that
    wraps is too long (R-7); the slide declares `subtitle:` instead."""
    s = dk.duplicate(prs, base)
    for sh in dk.content_shapes(s):
        dk.remove(sh)
    dk.style(s, title=title, footer=None, title_size=_tp("title"))
    subtitle = subtitle or SUBTITLE[0]
    if subtitle:
        text(s, X0, int(0.78 * IN), X1 - X0, int(0.3 * IN), subtitle, _tp("subtitle"), LABEL,
             name="frame-subtitle")
    source_footer(s, *sources)
    return s


def steps(prs, base, title, sources, n, draw, notes=None, takeaway_text=None):
    """Progressive disclosure: n slides; slide k (1..n) is a fresh frame on which draw(slide, k)
    draws everything revealed up to step k. Same geometry on every step by construction."""
    out = []
    for k in range(1, n + 1):
        s = new_slide(prs, base, title, sources)
        if takeaway_text:
            takeaway(s, takeaway_text)
        draw(s, k)
        if notes is not None:
            dk.set_notes(s, notes)
        out.append(s)
    return out


def takeaway(slide, content, x=X0, y=Y0, w=None, size=None, name="takeaway", h=None):
    """The slide's core point in one line above the visual: the `subtitle` role, navy, an optional bold lead.
    content: str, or (lead, rest) to set the lead in bold. h: the text box's height (default 0.5 in,
    room for two lines; the one-line takeaway under a full-width chart passes 0.3 in)."""
    w = w or (X1 - x)
    size = size or _tp("subtitle")
    runs = (
        [{"t": content[0].rstrip(), "bold": True}, {"t": " " + content[1].lstrip()}]
        if isinstance(content, tuple)
        else [content]
    )
    return text(slide, x, y, w, h or int(0.5 * IN), [runs], size, NAVY, name=name)


PANEL_LEAD_SIZE = brand.size("panel_lead_pt")  # kept for old imports; panel_lead reads the `kicker` role

_FONTS = {}


def _font(bold):
    """body-font at 100 px for measuring (None when PIL or the font files are missing)."""
    if bold not in _FONTS:
        try:
            from PIL import ImageFont

            f = brand.font_file("body_bold" if bold else "body")
            _FONTS[bold] = ImageFont.truetype(str(f), 100) if f else None
        except Exception:  # noqa: BLE001  (fallback: average glyph width)
            _FONTS[bold] = None
    return _FONTS[bold]


def text_width(t, size, bold=False):
    """Width in EMU of one line of body-font text at `size` pt, from the real glyph advances (PIL
    and the token font file); without them, 0.58 em (bold) or 0.53 em per character."""
    f = _font(bold)
    if f is None:
        return len(t) * size * (0.58 if bold else 0.53) * PT
    return f.getlength(t) / 100 * size * PT


def text_lines(runs, size, w):
    """Lines a body-font paragraph wraps to in width w (EMU) at `size` pt: greedy word wrap with the
    real glyph advances (PIL + the body font file from the tokens), so panels and rails reserve the height
    the text really takes. runs: str or [(text, bold)]. Falls back to 0.55 em per character."""
    runs = [(runs, False)] if isinstance(runs, str) else runs
    words = []
    for t, b in runs:
        for i, wd in enumerate(t.split(" ")):
            if wd:
                words.append((wd, b))
    limit = w / PT  # points

    def width(wd, b):
        f = _font(b)
        if f is None:
            return len(wd) * size * 0.55
        return f.getlength(wd) / 100 * size

    space = width(" ", False) if _font(False) else size * 0.28
    n, cur = 1, 0.0
    for wd, b in words:
        ww = width(wd, b)
        if cur and cur + space + ww > limit:
            n, cur = n + 1, ww
        else:
            cur = cur + space + ww if cur else ww
    return n


def panel_lead(slide, x, y, w, content, size=None, name="takeaway"):
    """The takeaway as the side panel's lead sentence (library v2): body-font 15 pt navy, the
    lead in bold, wrapped to the panel width, an orange 1.5 pt rule under it. Returns the y
    below it (where the rail starts)."""
    lead, rest = content if isinstance(content, tuple) else ("", content)
    lead, rest = lead.rstrip(), rest.lstrip()
    size = size or _tp("kicker")  # the token `size.panel_lead_pt` is superseded by the `kicker` role (2.0.0)
    n = text_lines([(lead, True), (rest, False)], size, w)
    h = int(n * size * 1.3 * PT)
    runs = ([{"t": lead, "bold": True}] if lead else []) + [
        {"t": (" " if lead else "") + rest}
    ]
    text(slide, x, y, w, h, [runs], size, NAVY, name=name, line=1.05)
    y += h + int(0.12 * IN)
    rule(slide, x, y, int(0.45 * IN), SOFT, 1.5, name=f"{name}-rule")
    return y + int(0.26 * IN)


def rail(
    slide,
    x,
    y,
    w,
    head,
    hero=None,
    unit=None,
    context=None,
    facts=(),
    upto=None,
    hero_color=NAVY,
    bottom=Y1,
    note=None,
    blocks=(),
    numbered=False,
    size=None,
):
    """The rail: a small caps label, one hero value with its context, then 2–4 small ordered facts.

    head: label ("PUBLISHED FRONTIER RATE"). hero: display-font figure (str, ≤ 40 pt; a list of
    (text, size) runs for "6 → 14"); unit: smaller text after it; context: 12 pt line under it.
    facts: [(value, text)] or [(value, text, color)] in reading order; value is set bold 15 pt
    beside a 11 pt explanation. blocks: alternative to hero+facts for a rail of 2–3 equal stats
    (the ECI rail: frontier rate, then open-weight lag, then consumer hardware): [(label, figure,
    note)] each a caps label, a display-font 30 pt figure (str, or (number, unit)) and an 11 pt note,
    hairlines between. upto: how many facts/blocks to draw (builds; None = all). note: method or
    scope line at the bottom (9.5 pt grey; its height follows its text and the blocks stop above
    it). numbered: the facts are a numbered list (the value column shows 1, 2, 3 and a fact may be
    just its explanation, a str). A block may carry a 4th item, its figure colour. Block gaps shrink (to 0.12 in) so the
    blocks end above `bottom`; `head` wraps to as many lines as it needs. Returns the y below
    the last element."""
    cap, bs, bd = _tp("caption", size), _tp("body_small", size), _tp("body", size)
    fig, st, kk = _tp("figure", size), _tp("statement", size), _tp("kicker", size)
    note_h = (
        max(int(0.2 * IN), int(text_lines(note, cap, w) * cap * 1.32 * PT)) if note else 0
    )
    if blocks:
        shown_blocks = list(blocks if upto is None else blocks[:upto])
        hs = [int(text_lines(b[2], bs, w) * bs * 1.32 * PT) for b in blocks]
        gap = int(0.32 * IN)
        if len(blocks) > 1:  # room for ALL blocks, so a build never moves the geometry
            room = bottom - (note_h + int(0.1 * IN) if note else 0) - y
            need = sum(int(0.84 * IN) + h_ for h_ in hs)
            gap = int(min(gap, max(int(0.12 * IN), (room - need) / (len(blocks) - 1))))
            if need + (len(blocks) - 1) * gap > room + int(0.02 * IN):
                raise ValueError(
                    f"rail: {len(blocks)} blocks need {(need + (len(blocks) - 1) * gap) / IN:.2f} in "
                    f"but only {room / IN:.2f} in remain above the footer"
                    f"{' note' if note else ''}; shorten the notes or drop a block"
                )
        for i, blk in enumerate(shown_blocks):
            lab, fig, nt = blk[:3]
            col = blk[3] if len(blk) > 3 else hero_color
            if i:
                rule(slide, x, y - gap // 2 - int(0.02 * IN), w, name=f"rail-block-{i}-r")
            label(slide, x, y, w, lab, size=cap, name=f"rail-block-{i}-l")
            big, unit = (fig, "") if isinstance(fig, str) else fig
            runs = [{"t": big, "size": st}] + (
                [{"t": " " + unit, "size": bd, "font": BODY, "bold": True}]
                if unit
                else []
            )
            text(
                slide,
                x,
                y + int(0.24 * IN),
                w,
                int(0.55 * IN),
                [runs],
                st,
                col,
                font=DISPLAY,
                name=f"rail-block-{i}-f",
                anchor=MSO_ANCHOR.BOTTOM,
            )
            h = hs[i]
            text(
                slide,
                x,
                y + int(0.84 * IN),
                w,
                h,
                nt,
                bs,
                LABEL,
                name=f"rail-block-{i}-n",
            )
            y += int(0.84 * IN) + h + gap
        if note:
            text(
                slide,
                x,
                bottom - note_h,
                w,
                note_h,
                note,
                cap,
                MUTED,
                name="rail-note",
                anchor=MSO_ANCHOR.BOTTOM,
            )
        return y
    head_lines = max(
        1,
        math.ceil(
            (text_width(head.upper(), cap, True) + len(head) * 1.2 * PT) / max(w, 1)
        ),
    )
    head_h = int(head_lines * cap * 1.6 * PT)
    label(slide, x, y, w, head, size=cap, name="rail-head", h=head_h)
    y += max(int(0.32 * IN), head_h + int(0.1 * IN))
    if hero is not None:
        runs = (
            [{"t": t, "size": s} for t, s in hero]
            if isinstance(hero, list)
            else [{"t": hero, "size": fig}]
        )
        if unit:
            runs.append({"t": "  " + unit, "size": kk, "font": BODY, "bold": True})
        text(
            slide,
            x,
            y,
            w,
            int(0.7 * IN),
            [runs],
            fig,
            hero_color,
            font=DISPLAY,
            name="rail-hero",
            anchor=MSO_ANCHOR.BOTTOM,
        )
        y += int(0.78 * IN)
    if context:
        n = text_lines(context, bd, w)
        h = int(n * bd * 1.3 * PT)
        text(slide, x, y, w, h, context, bd, LABEL, name="rail-context")
        y += h + int(0.14 * IN)
    shown = facts if upto is None else facts[:upto]
    if shown:
        rule(slide, x, y, w, name="rail-rule")
        y += int(0.16 * IN)
    vw = int((1.5 if (_sc(size) or brand.SCALE) == "room" else 1.12) * IN)
    for i, f in enumerate(shown):
        if isinstance(f, str):
            f = (f,)
        if numbered:
            f = (str(i + 1), f[-1] if len(f) == 1 else f[1], *f[2:])
        value, expl = f[0], f[1]
        col = f[2] if len(f) > 2 else NAVY
        n = text_lines(expl, bs, w - vw)
        h = max(int(0.3 * IN), int(n * bs * 1.32 * PT))
        text(
            slide,
            x,
            y - int(0.02 * IN),
            vw - int(0.08 * IN),
            int(0.3 * IN),
            value,
            kk,
            col,
            bold=True,
            name=f"rail-fact-{i}-v",
        )
        text(
            slide,
            x + vw,
            y + int(0.02 * IN),
            w - vw,
            h,
            expl,
            bs,
            LABEL,
            name=f"rail-fact-{i}-t",
        )
        y += h + int(0.16 * IN)
    if note:
        text(
            slide,
            x,
            bottom - note_h,
            w,
            note_h,
            note,
            cap,
            MUTED,
            name="rail-note",
            anchor=MSO_ANCHOR.BOTTOM,
        )
    return y


RAIL_W_ROOM = int(4.2 * IN)  # the rail's text width on the lecture-room scale (R-8)


def rail_w(size=None):
    """The rail's text width: 3.05 in on the standard scale, 4.2 in on the room scale."""
    return RAIL_W_ROOM if (_sc(size) or brand.SCALE) == "room" else RAIL_W


def rail_area(side="right", size=None):
    """(main_box, rail_x, divider_x) for a slide with a rail on `side` ("right" or "left")."""
    rw = rail_w(size)
    if side == "right":
        rx = X1 - rw
        div = rx - RAIL_GAP
        return (X0, Y0, div - RAIL_GAP - X0, Y1 - Y0), rx, div
    div = X0 + rw + RAIL_GAP
    return (div + RAIL_GAP, Y0, X1 - div - RAIL_GAP, Y1 - Y0), X0, div


def _stage_items(sync, k):
    """Items shown at build stage k: sync True = k, a list = sync[k-1], False/None = all."""
    if sync is True:
        return k
    if sync:
        return sync[k - 1]
    return None


DIRECTIONS = {"lower": "Lower is better", "higher": "Higher is better"}
DIRECTION_W = int(1.9 * IN)


def _legend_and_direction(s, x, y, w, h, legend, legend_sync, k, direction):
    """Draw the legend (bottom of the visual, library v2) and the reading-direction note at the
    right end of the same row; returns the height left for the visual."""
    if direction is not None and direction not in DIRECTIONS:
        raise ValueError(f"direction must be one of {sorted(DIRECTIONS)}, not {direction!r}")
    if not legend and direction is None:
        return h
    lw = w - (DIRECTION_W if direction else 0)
    nr = legend_rows(legend, None, lw) if legend else 1
    lh = int(0.3 * IN) + (nr - 1) * int(10 * LEGEND_ROW * PT)
    top = y + h - lh + int(0.04 * IN)
    if legend:
        legend_line(s, x, top, legend, max_w=lw, upto=_stage_items(legend_sync, k))
    if direction:
        text(s, x + w - DIRECTION_W, top, DIRECTION_W, int(0.25 * IN), DIRECTIONS[direction], 12,
             LABEL, bold=True, align=PP_ALIGN.RIGHT, name="reading-direction")
    return h - (lh + int(0.08 * IN))


def chart_slide(
    prs,
    base,
    title,
    sources,
    draw,
    rail_spec=None,
    takeaway_text=None,
    stages=1,
    rail_side="right",
    rail_sync=False,
    notes=None,
    rail_from=1,
    legend=None,
    takeaway_below=False,
    legend_sync=False,
    direction=None,
):
    """One chart (or native visual) per slide. The rail is a per-slide choice (lesson 0008):
    the side panel exists only when the slide has one; by default the panel (right or left)
    leads with the takeaway sentence, then the rail, and the visual gets the full plot area
    (library v2, 9 Nov 2026).

    Slides are the presenter's memory triggers: takeaway_text (required) is the key point as a
    short sentence (the panel's lead, from stage 1); rail facts are phrased as the sentences he
    will say, in order. Without rail_spec the panel holds the takeaway alone.

    takeaway_below=True: the rail-less full-width variant (library v1.5, lesson 0008) — no panel,
    no divider; the visual spans the full content width and the takeaway renders as one line
    under the content. Requires rail_spec to be absent (the rail and the full-width chart are
    mutually exclusive). takeaway_text stays required — unless it is None, in which case the
    title carries the takeaway and nothing is drawn under the content.

    legend: [(kind, color, text)] drawn by `legend_line` at the same place on every chart (the
    BOTTOM of the visual, boxless); the box passed to draw ends above it.
    draw(slide, box, stage): draws the visual into box (x, y, w, h) for build stage 1..stages
    (a native chart from chart_xy / chart_line / chart_bar, plus overlays). rail_spec: kwargs for
    `rail` (head, hero, unit, context, facts, note, hero_color). rail_side: "right" (default) or
    "left". rail_sync: rail items (facts or blocks) appear with the builds — True: stage k shows
    k items (the ECI pattern: rate, then lag, then consumer hardware); a list: stage k shows
    rail_sync[k-1] items; False: all items from stage 1. rail_from: first stage that shows the
    rail (its space is reserved from stage 1, so the chart never moves). takeaway_text: str or (lead, rest).
    legend_sync: the legend grows with the builds (True: stage k shows k items; a list: stage k shows
    legend_sync[k-1]); room for the FULL legend is reserved from stage 1.
    direction: "lower" or "higher": the chart's reading direction, set as "Lower is better" /
    "Higher is better" at the right end of the legend row (a row is reserved for it when the
    chart has no legend).
    Returns the build slides."""

    if takeaway_below and rail_spec:
        raise ValueError(
            f"chart_slide {title!r}: takeaway_below is the rail-less full-width variant — "
            "it cannot be combined with rail_spec"
        )
    if not takeaway_text and not (takeaway_below and rail_spec is None):
        raise ValueError(
            f"chart_slide {title!r}: a takeaway line is required (the presenter's memory trigger; "
            "on a takeaway_below slide the title may carry it instead)"
        )

    def one(s, k):
        if takeaway_below:  # no rail: the visual spans the full content width
            x, y, w, h = X0, Y0, X1 - X0, Y1 - Y0 - int(0.36 * IN)
            h = _legend_and_direction(s, x, y, w, h, legend, legend_sync, k, direction)
            draw(s, (x, y, w, h), k)
            if takeaway_text:  # None = the title carries the takeaway
                # one line, 0.3 in high: it ends on the content bottom, inside the footer clearance
                takeaway(s, takeaway_text, y=Y1 - int(0.3 * IN), h=int(0.3 * IN))
            return
        rsz = (rail_spec or {}).get("size")
        rw = rail_w(rsz)
        main, rx, div = rail_area(
            rail_side, rsz
        )  # the side panel always exists (takeaway lives there)
        x, y, w, h = main
        h = _legend_and_direction(s, x, y, w, h, legend, legend_sync, k, direction)
        draw(s, (x, y, w, h), k)
        vrule(s, div, Y0, Y1 - Y0, name="rail-divider")
        ry = panel_lead(s, rx, Y0 + int(0.02 * IN), rw, takeaway_text, size=None if rsz is None else _tp("kicker", rsz))
        if rail_spec and k >= rail_from:
            spec = dict(rail_spec)
            if rail_sync is True:
                spec["upto"] = k
            elif rail_sync:
                spec["upto"] = rail_sync[k - 1]
            rail(s, rx, ry, rw, **spec)

    return steps(prs, base, title, sources, stages, one, notes)


# ================================================================ charts
def serial(d) -> float:
    """Excel date serial for a date / ISO string (date axes on XY charts)."""
    if isinstance(d, str):
        d = date.fromisoformat(d[:10])
    if isinstance(d, datetime):
        d = d.date()
    return float((d - date(1899, 12, 30)).days)


def _el(tag, **attrs):
    e = etree.Element(qn(tag))
    for k, v in attrs.items():
        e.set(k, str(v))
    return e


def _sppr_noline_nofill():
    sp = _el("c:spPr")
    sp.append(_el("a:noFill"))
    ln = _el("a:ln")
    ln.append(_el("a:noFill"))
    sp.append(ln)
    return sp


def _set_line(sppr_owner, color, width_pt, dash=None):
    ln = sppr_owner.format.line
    ln.color.rgb = color
    ln.width = Pt(width_pt)
    if dash:
        ln.dash_style = dash


class Plot:
    """Data → slide coordinates for a chart whose inner plot area is placed manually, so native
    overlays (bands, annotations, limit labels) sit exactly on the data. Returned by chart_*."""

    def __init__(self, chart_frame, layout, xr, yr, xlog=False, ylog=False):
        self.gf, self.layout, self.xr, self.yr, self.xlog, self.ylog = (
            chart_frame,
            layout,
            xr,
            yr,
            xlog,
            ylog,
        )
        bx, by, bw, bh = (
            chart_frame.left,
            chart_frame.top,
            chart_frame.width,
            chart_frame.height,
        )
        lx, ly, lw, lh = layout
        self.left, self.top = bx + lx * bw, by + ly * bh
        self.width, self.height = lw * bw, lh * bh
        self.chart = chart_frame.chart

    @staticmethod
    def _f(v, r, log):
        lo, hi = r
        if log:
            return (math.log(v) - math.log(lo)) / (math.log(hi) - math.log(lo))
        return (v - lo) / (hi - lo)

    def x(self, v):
        return int(self.left + self._f(v, self.xr, self.xlog) * self.width)

    def y(self, v):
        return int(self.top + (1 - self._f(v, self.yr, self.ylog)) * self.height)

    def pt(self, xv, yv):
        return self.x(xv), self.y(yv)


def style_chart(chart, layout=(0.07, 0.04, 0.9, 0.84), font_size=None):
    """The one chart style: body-font, transparent background without border, no title, no legend
    (`legend_line` draws it natively), light grid, grey axis text, square corners, and the inner
    plot area at a fixed manual layout (fractions x, y, w, h of the chart frame) so overlays can
    be placed with `Plot`. font_size: default the `chart_label` role."""
    font_size = font_size or _tp("chart_label")
    cs = chart._chartSpace
    rc = cs.find(qn("c:roundedCorners"))
    if rc is None:
        rc = _el("c:roundedCorners", val=0)
        cs.insert(0, rc)
    rc.set("val", "0")
    chart.has_title = False
    chart.has_legend = False
    chart.font.name = BODY
    chart.font.size = Pt(font_size)
    chart.font.color.rgb = LABEL
    c_chart = cs.find(qn("c:chart"))
    atd = c_chart.find(qn("c:autoTitleDeleted"))
    if atd is None:
        atd = _el("c:autoTitleDeleted", val=1)
        c_chart.insert(0, atd)
    atd.set("val", "1")
    old = cs.find(qn("c:spPr"))
    if old is not None:
        cs.remove(old)
    c_chart.addnext(_sppr_noline_nofill())
    pa = c_chart.find(qn("c:plotArea"))
    lay = pa.find(qn("c:layout"))
    if lay is not None:
        pa.remove(lay)
    lay = _el("c:layout")
    ml = _el("c:manualLayout")
    ml.append(_el("c:layoutTarget", val="inner"))
    ml.append(_el("c:xMode", val="edge"))
    ml.append(_el("c:yMode", val="edge"))
    for k, v in zip("xywh", layout):
        ml.append(_el(f"c:{k}", val=f"{v:.4f}"))
    lay.append(ml)
    pa.insert(0, lay)
    ps = pa.find(qn("c:spPr"))
    if ps is not None:
        pa.remove(ps)
    pa.append(_sppr_noline_nofill())


def _axis(
    ax,
    lo=None,
    hi=None,
    major=None,
    fmt=None,
    grid=True,
    log=None,
    line=True,
    labels=True,
    size=None,
    color=LABEL,
):
    size = size or _tp("chart_label")
    if lo is not None:
        ax.minimum_scale = lo
    if hi is not None:
        ax.maximum_scale = hi
    if major is not None:
        ax.major_unit = major
    ax.has_major_gridlines = grid
    ax.has_minor_gridlines = False
    if grid:  # light dotted grid
        _set_line(ax.major_gridlines, GRID, 0.75, MSO_LINE_DASH_STYLE.ROUND_DOT)
    ax.major_tick_mark = XL_TICK_MARK.NONE
    ax.minor_tick_mark = XL_TICK_MARK.NONE
    if line:
        _set_line(ax, GREY_LINE, 0.75)
    else:
        ax.format.line.fill.background()
    if fmt:
        ax.tick_labels.number_format = fmt
        ax.tick_labels.number_format_is_linked = False
    ax.tick_labels.font.size = Pt(size)
    ax.tick_labels.font.color.rgb = color
    ax.tick_labels.font.name = BODY
    if not labels:
        ax.tick_label_position = XL_TICK_LABEL_POSITION.NONE
    if log:
        sc = ax._element.find(qn("c:scaling"))
        lb = sc.find(qn("c:logBase"))
        if lb is None:
            lb = _el("c:logBase")
            sc.insert(0, lb)
        lb.set("val", str(log))


def _label_point(point, content, pos, size=None, color=NAVY):
    """Per-point data label with rich text: content str or list of (text, size, color, bold)."""
    size = size or _tp("chart_label")
    dl = point.data_label
    tf = dl.text_frame
    runs = content if isinstance(content, list) else [(content, size, color, True)]
    p = tf.paragraphs[0]
    first = True
    for t, sz, col, b in runs:
        if t.startswith("\n"):
            p = tf.add_paragraph()
            t = t[1:]
        r = p.add_run()
        r.text = t
        r.font.size = Pt(sz)
        r.font.color.rgb = col
        r.font.bold = b
        r.font.name = BODY
        first = False
    dl.position = pos
    return dl


def snap_year_axis(ax: dict) -> dict:
    """A date axis labelled by year (`fmt` "yyyy") with `major` of about 365.25 days drifts: the
    leap day pulls a later tick back to 31 December, so one year is labelled twice (task 0023).
    When `lo` is within a few days of 1 January, move it to 2 January (every tick then falls
    inside its own year: 1 January + 0.25 .. 1.25 days). Returns a new dict; other axes as is."""
    lo, major = ax.get("lo"), ax.get("major")
    if "yyyy" not in str(ax.get("fmt") or "") or lo is None or major is None:
        return ax
    if not 364 <= float(major) <= 366:
        return ax
    d = date(1899, 12, 30) + timedelta(days=int(lo))
    jan1 = date(d.year + 1 if d.month == 12 else d.year, 1, 1)
    if abs((d - jan1).days) > 3:
        return ax
    return {**ax, "lo": serial(date(jan1.year, 1, 2)), "major": 365.25}


def _stairs(points, extend_to=None):
    """A step line through points: hold each value until the next x, then rise. Returns
    (expanded points, index map original -> expanded)."""
    out, idx = [tuple(points[0])], {0: 0}
    for i in range(1, len(points)):
        (x0, y0), (x1, y1) = points[i - 1], points[i]
        out.append((x1, y0))
        out.append((x1, y1))
        idx[i] = len(out) - 1
    if extend_to is not None and extend_to > points[-1][0]:
        out.append((extend_to, points[-1][1]))
    return out, idx


def _num_lit(vals):
    nl = _el("c:numLit")
    fc = _el("c:formatCode")
    fc.text = "General"
    nl.append(fc)
    nl.append(_el("c:ptCount", val=len(vals)))
    for i, v in enumerate(vals):
        pt = _el("c:pt", idx=i)
        ve = _el("c:v")
        ve.text = repr(float(v))
        pt.append(ve)
        nl.append(pt)
    return nl


def _error_bars(ser, plus, minus, color, width_pt=1.25):
    """Custom vertical error bars on an XY series (c:errBars before c:xVal)."""
    eb = _el("c:errBars")
    eb.append(_el("c:errDir", val="y"))
    eb.append(_el("c:errBarType", val="both"))
    eb.append(_el("c:errValType", val="cust"))
    eb.append(_el("c:noEndCap", val=0))
    for tag, vals in (("c:plus", plus), ("c:minus", minus)):
        el = _el(tag)
        el.append(_num_lit(vals))
        eb.append(el)
    sp = _el("c:spPr")
    ln = etree.SubElement(sp, qn("a:ln"), w=str(int(width_pt * PT)))
    sf = etree.SubElement(ln, qn("a:solidFill"))
    etree.SubElement(sf, qn("a:srgbClr"), val=str(color))
    eb.append(sp)
    ser._element.find(qn("c:xVal")).addprevious(eb)


def gutter_labels(slide, plot, items, size=None, gap=0.04, min_dy=0.2, name="gutter"):
    """Labels in the margin right of the plot, one per line end, nudged apart so they never
    overlap. items: [(y_value, text, color)]; the margin is the chart frame's width beyond the
    plot (give chart_xy a `layout` that leaves one). Returns the text shapes."""
    size = size or _tp("chart_label") + 0.5
    x = plot.left + plot.width + int(gap * IN)
    w = plot.gf.left + plot.gf.width - x
    h = int(0.34 * IN)
    ordered = sorted(((plot.y(v), t, c) for v, t, c in items), key=lambda r: r[0])
    out, last = [], None
    for k, (yy, t, c) in enumerate(ordered):
        if last is not None and yy - last < int(min_dy * IN):
            yy = last + int(min_dy * IN)
        last = yy
        out.append(
            text(slide, x, yy - h // 2, w, h, t, size, c, bold=True,
                 anchor=MSO_ANCHOR.MIDDLE, name=f"{name}-{k}")
        )
    return out


def chart_xy(
    slide, bx, series, x_axis, y_axis, layout=(0.075, 0.03, 0.905, 0.86), name="chart",
    reference_line=None,
):
    """XY scatter (date or numeric x), any mix of point clouds and lines, with per-point labels.

    series: list of dicts, drawn back to front:
      name, points [(x, y)], color, line (bool, default False), width (pt), dash (bool),
      marker ("circle", "diamond", "square", None), size (marker pt), marker_fill (default color),
      labels {index: str | [(text, size, color, bold)]} and label_pos {index: "above"|"below"|
      "left"|"right"} (per-point data labels; text with a leading "\\n" starts a new line).
      band: [(x, lo, hi)] instead of points draws a filled uncertainty band (no line, no markers)
      behind the chart's lines: `color` at `opacity` (default 0.18). Stack ±2σ under ±1σ by
      listing the wider band first.
      step: True draws the line as a staircase (hold, then rise: a record that stays until beaten),
      held on to `extend_to` (an x value); label indices refer to the points as given.
      yerr: [plus, or [minus, plus], per point] draws vertical error bars (None = no bar).
      hollow: True draws each marker as a native ring (white inside, the series colour round it)
      instead of a chart marker, because LibreOffice drops the outline of a white chart marker.
      context: True puts the series (point clouds) in a chart BEHIND the others, so its markers
      never cover their lines (LibreOffice paints every marker over every line).
      end_label: text set in the margin right of the line's last point, nudged clear of other end
      labels: give a `layout` that leaves room (width below 0.905).
    reference_line: {value, label, axis="y", dash, color, weight}: a line across the plot at an
      axis value (`reference_line_at`).
    x_axis / y_axis: dicts lo, hi, major, fmt (number format, e.g. "yyyy" for dates given as
      `serial`), log (base, e.g. 10 or 60: native logarithmic axis via c:logBase), grid, labels.
    Returns a Plot for native overlays."""
    behind = [s for s in series if s.get("context")]
    if behind and len(behind) < len(series):
        # LibreOffice paints every series' markers over every series' lines, so context points
        # cover the lines; a second chart in the same plot area keeps them behind (task 0023)
        chart_xy(slide, bx, [{k: v for k, v in s.items() if k != "context"} for s in behind],
                 x_axis, y_axis, layout=layout, name=f"{name}-context")
        hidden = {"grid": False, "line": False, "labels": False}
        return chart_xy(slide, bx, [s for s in series if not s.get("context")],
                        {**x_axis, **hidden}, {**y_axis, **hidden}, layout=layout, name=name,
                        reference_line=reference_line)
    bands = [s for s in series if "band" in s]
    series = [s for s in series if "band" not in s]
    x_axis = snap_year_axis(x_axis)
    prepared = []
    for s in series:
        s = dict(s)
        if s.get("model") and "color" not in s:  # a model id's colour (tokens roles.models)
            s["color"] = brand.model_color(s["model"])
        if s.get("step"):
            original = len(s["points"])
            s["points"], idx = _stairs(list(s["points"]), s.get("extend_to"))
            keep = set(idx.values())
            s["_corners"] = [i for i in range(len(s["points"])) if i not in keep]
            if s.get("yerr"):
                ye = [None] * len(s["points"])
                for i, e in enumerate(s["yerr"][:original]):
                    ye[idx[i]] = e
                s["yerr"] = ye
            s["labels"] = {idx[int(i)]: v for i, v in (s.get("labels") or {}).items()}
            s["label_pos"] = {idx[int(i)]: v for i, v in (s.get("label_pos") or {}).items()}
            s["line"] = True
        prepared.append(s)
    series = prepared
    cd = XyChartData()
    longest = max(len(s["points"]) for s in series)
    for s in series:
        ser = cd.add_series(s["name"])
        pts = list(s["points"])
        # LibreOffice (24.2) drops an XY series that has fewer points than a later one; pad
        # every series to the same length by repeating its last point (drawn on top of itself)
        pts += [pts[-1]] * (longest - len(pts))
        for xv, yv in pts:
            ser.add_data_point(xv, yv)
    x, y, w, h = bx
    gf = slide.shapes.add_chart(
        XL_CHART_TYPE.XY_SCATTER, Emu(int(x)), Emu(int(y)), Emu(int(w)), Emu(int(h)), cd
    )
    gf.name = name
    ch = gf.chart
    style_chart(ch, layout)
    _axis(ch.category_axis, **{"grid": False, **x_axis})
    _axis(ch.value_axis, **{"grid": True, "line": False, **y_axis})
    markers = {
        "circle": XL_MARKER_STYLE.CIRCLE,
        "diamond": XL_MARKER_STYLE.DIAMOND,
        "square": XL_MARKER_STYLE.SQUARE,
        None: XL_MARKER_STYLE.NONE,
    }
    pos = {
        "above": XL_LABEL_POSITION.ABOVE,
        "below": XL_LABEL_POSITION.BELOW,
        "left": XL_LABEL_POSITION.LEFT,
        "right": XL_LABEL_POSITION.RIGHT,
        "center": XL_LABEL_POSITION.CENTER,
    }
    for s, ser in zip(series, ch.plots[0].series):
        col = s.get("color", NAVY)
        ser.smooth = False
        if s.get("line"):
            _set_line(
                ser,
                col,
                s.get("width", 2.0),
                MSO_LINE_DASH_STYLE.DASH if s.get("dash") else None,
            )
        else:
            ser.format.line.fill.background()
        m = s.get("marker", "circle" if not s.get("line") else None)
        if s.get("hollow"):
            m = None
        ser.marker.style = markers[m]
        if m:
            ser.marker.size = int(s.get("size", 6))
            ser.marker.format.fill.solid()
            ser.marker.format.fill.fore_color.rgb = s.get("marker_fill", col)
            mline = s.get("marker_line")
            if mline:
                _set_line(ser.marker, mline, 1.5)
            else:
                ser.marker.format.line.fill.background()
        for i in s.get("_corners", []):  # a step's corners and its hold are not data points
            ser.points[i].marker.style = XL_MARKER_STYLE.NONE
        if s.get("yerr"):
            errs = []
            for e in s["yerr"]:
                e = 0 if e is None else e
                errs.append(tuple(e) if isinstance(e, (list, tuple)) else (e, e))
            errs += [(0, 0)] * (longest - len(errs))
            _error_bars(ser, [p for _, p in errs], [m for m, _ in errs], col)
        for i, content in (s.get("labels") or {}).items():
            _label_point(
                ser.points[i], content, pos[(s.get("label_pos") or {}).get(i, "above")]
            )
    xr = (x_axis.get("lo"), x_axis.get("hi"))
    yr = (y_axis.get("lo"), y_axis.get("hi"))
    plot = Plot(gf, layout, xr, yr, bool(x_axis.get("log")), bool(y_axis.get("log")))
    for si, s_ in enumerate(series):  # hollow markers: native rings (see `hollow` above)
        if s_.get("hollow"):
            d = int(s_.get("size", 7) * PT)
            for i, (px, py) in enumerate(s_["points"]):
                if i in set(s_.get("_corners", [])):
                    continue
                cxp, cyp = plot.pt(px, py)
                box(slide, cxp - d // 2, cyp - d // 2, d, d, BG, shape=MSO_SHAPE.OVAL,
                    outline=s_.get("color", NAVY), weight=s_.get("ring", 1.75),
                    name=f"{name}-ring-{si}-{i}")
    for j, b in enumerate(bands):
        band_shape(slide, plot, b["band"], b.get("color", NAVY), b.get("opacity", 0.18),
                   name=f"{name}-band-{j}")
    ends = [(s["points"][-1][1], s["end_label"], s.get("color", NAVY))
            for s in series if s.get("end_label")]
    if ends:
        gutter_labels(slide, plot, ends, name=f"{name}-end")
    if reference_line:  # the x-axis ticks are under the plot: a vertical line's label goes inside
        reference_line_at(slide, plot, **{"label_pos": "top", **reference_line})
    return plot


def band_shape(slide, plot, band, color, opacity=0.18, name="band"):
    """A filled polygon between the lo and hi edges of [(x, lo, hi)] in data units, placed
    behind the chart frame so the chart's lines draw over it."""
    upper = [plot.pt(x_, hi) for x_, _, hi in band]
    lower = [plot.pt(x_, lo) for x_, lo, _ in reversed(band)]
    pts = upper + lower
    fb = slide.shapes.build_freeform(pts[0][0], pts[0][1], scale=1.0)
    fb.add_line_segments(pts[1:], close=True)
    sh = fb.convert_to_shape()
    sh.fill.solid()
    sh.fill.fore_color.rgb = color
    clr = sh.fill._xPr.find(qn("a:solidFill"))[0]
    a = etree.SubElement(clr, qn("a:alpha"))
    a.set("val", str(int(opacity * 100000)))
    sh.line.fill.background()
    sh.shadow.inherit = False
    dk._drop_style(sh)
    sh.name = name
    el = sh._element
    el.getparent().remove(el)
    plot.gf._element.addprevious(el)
    return sh


def chart_line(
    slide,
    bx,
    categories,
    series,
    y_axis,
    layout=(0.075, 0.03, 0.905, 0.86),
    name="chart",
    reference_line=None,
):
    """Category line chart (evenly spaced periods). series: dicts name, values (None = gap),
    color, width, dash, marker, labels {index: str}, label_pos. y_axis as in chart_xy.
    reference_line: a line at a y value, as for chart_xy."""
    cd = CategoryChartData()
    cd.categories = categories
    for s in series:
        cd.add_series(s["name"], s["values"])
    x, y, w, h = bx
    gf = slide.shapes.add_chart(
        XL_CHART_TYPE.LINE_MARKERS,
        Emu(int(x)),
        Emu(int(y)),
        Emu(int(w)),
        Emu(int(h)),
        cd,
    )
    gf.name = name
    ch = gf.chart
    style_chart(ch, layout)
    _axis(ch.category_axis, grid=False)
    _axis(ch.value_axis, **{"line": False, **y_axis})
    for s, ser in zip(series, ch.plots[0].series):
        col = s.get("color", NAVY)
        ser.smooth = False
        _set_line(
            ser,
            col,
            s.get("width", 2.0),
            MSO_LINE_DASH_STYLE.DASH if s.get("dash") else None,
        )
        ser.marker.style = (
            XL_MARKER_STYLE.CIRCLE if s.get("marker", True) else XL_MARKER_STYLE.NONE
        )
        ser.marker.size = 6
        ser.marker.format.fill.solid()
        ser.marker.format.fill.fore_color.rgb = col
        ser.marker.format.line.fill.background()
        if s.get("yerr"):
            errs = []
            for e in s["yerr"]:
                e = 0 if e is None else e
                errs.append(tuple(e) if isinstance(e, (list, tuple)) else (e, e))
            errs += [(0, 0)] * (longest - len(errs))
            _error_bars(ser, [p for _, p in errs], [m for m, _ in errs], col)
        for i, content in (s.get("labels") or {}).items():
            _label_point(ser.points[i], content, XL_LABEL_POSITION.ABOVE)
    result = Plot(gf, layout, (0, len(categories)), (y_axis.get("lo"), y_axis.get("hi")))
    if reference_line:
        reference_line_at(slide, result, **{"axis": "y", **reference_line})
    return result


def chart_bar(
    slide,
    bx,
    categories,
    series,
    horizontal=True,
    stacked=False,
    value_axis=None,
    colors=None,
    labels=True,
    label_fmt="0",
    label_text=None,
    gap=60,
    overlap=None,
    layout=(0.2, 0.02, 0.72, 0.94),
    name="chart",
    cat_size=None,
    label_size=None,
    show_cat=True,
    highlight=None,
    reference_line=None,
):
    """Clustered or stacked bar/column chart with value labels.

    series: [(name, values, color)] or [(name, values, color, texture)] (TEXTURES; default
    solid), one colour and texture per series; colors: per-point overrides, either {index:
    RGBColor or (RGBColor, texture)} for the first series (e.g. the one solid orange bar among
    faded ones) or {series name or index: {point index or category: RGBColor or (RGBColor,
    texture)}} for any series. highlight: [{series, category, color=ORANGE, texture="solid"}]
    recolours single bars by name (series: name or index; category: name or index), so "orange
    the worst model" is one line. reference_line: {value, label, dash, color, weight, axis}, a
    line across the plot at a value of the value axis (see `reference_line`).
    label_fmt: number format of value labels;
    label_text: {(series_index, point_index): str or (str, RGBColor)} custom label text
    ("~1,200", "3–6", ("0", ORANGE)).
    overlap 100 with a grey first series draws a "track" behind the values (0–100% rows).
    value_axis: dict lo, hi, major, fmt, grid, labels. Horizontal charts list categories top-down.
    cat_size / label_size: the `chart_label` role unless given.
    Returns a Plot (category index 0..n along the category axis)."""
    cat_size = cat_size or _tp("chart_label")
    label_size = label_size or _tp("chart_label")
    if reference_line and reference_line.get("label") and horizontal:
        lx, ly, lw, lh = layout  # room under the plot for the line's label
        layout = (lx, ly, lw, min(lh, 0.91))
    cd = CategoryChartData()
    cd.categories = categories
    series = [tuple(sr) + ("solid",) * (4 - len(sr)) for sr in series]
    if len({tuple(sr[2]) for sr in series}) > 1 and len({sr[3] for sr in series} - {"solid"}) >= 1:
        NOTES.append(
            "encoding_mixed: the series differ by colour and by texture; pick one (`encoding: color` "
            "is the default, textures only when asked)"
        )
    for nm, vals, _, _t in series:
        cd.add_series(nm, vals)
    kind = {
        (True, False): XL_CHART_TYPE.BAR_CLUSTERED,
        (True, True): XL_CHART_TYPE.BAR_STACKED,
        (False, False): XL_CHART_TYPE.COLUMN_CLUSTERED,
        (False, True): XL_CHART_TYPE.COLUMN_STACKED,
    }[(horizontal, stacked)]
    x, y, w, h = bx
    gf = slide.shapes.add_chart(
        kind, Emu(int(x)), Emu(int(y)), Emu(int(w)), Emu(int(h)), cd
    )
    gf.name = name
    ch = gf.chart
    style_chart(ch, layout)
    plot = ch.plots[0]
    plot.gap_width = gap
    if overlap is not None:
        plot.overlap = overlap
    elif stacked:
        plot.overlap = 100
    va = {"grid": False, "labels": False, "line": False, **(value_axis or {})}
    _axis(ch.value_axis, **va)
    _axis(
        ch.category_axis,
        grid=False,
        line=not horizontal,
        size=cat_size,
        color=NAVY,
        labels=show_cat,
    )
    if horizontal:
        ch.category_axis.reverse_order = True
        # with reversed categories the value axis must cross at the maximum to stay at the bottom
        crosses = ch.value_axis._element  # noqa: F841  (labels are hidden by default)
    per_point = _bar_point_colors(categories, series, colors, highlight)
    for si, ((nm, vals, col, tex), ser) in enumerate(zip(series, plot.series)):
        texture(ser.format, tex, col)
        ser.invert_if_negative = False
        for i, c in per_point.get(si, {}).items():
            # RGBColor is itself a tuple subclass: test for it first (library v2 fix)
            c, t = (c, "solid") if isinstance(c, RGBColor) else c
            texture(ser.points[i].format, t, c)
        on_dark = stacked and tex == "solid"
        if labels and (labels is True or si in labels):
            dls = ser.data_labels
            dls.show_value = True
            dls.number_format = label_fmt
            dls.number_format_is_linked = False
            dls.font.size = Pt(label_size)
            dls.font.bold = True
            dls.font.name = BODY
            dls.font.color.rgb = WHITE if on_dark else NAVY
            dls.position = (
                XL_LABEL_POSITION.OUTSIDE_END
                if not stacked
                else XL_LABEL_POSITION.CENTER
            )
        for (s_i, p_i), t in (label_text or {}).items():
            if s_i == si:
                t, tcol = t if isinstance(t, tuple) else (t, WHITE if on_dark else NAVY)
                _label_point(
                    ser.points[p_i],
                    [(t, label_size, tcol, True)],
                    XL_LABEL_POSITION.OUTSIDE_END
                    if not stacked
                    else XL_LABEL_POSITION.CENTER,
                )
    vr = (va.get("lo", 0), va.get("hi", 1))
    result = Plot(
        gf,
        layout,
        vr if horizontal else (0, len(categories)),
        (0, len(categories)) if horizontal else vr,
    )
    if reference_line:
        reference_line_at(slide, result, **{"axis": "x" if horizontal else "y", **reference_line})
    return result


def _bar_point_colors(categories, series, colors, highlight):
    """{series index: {point index: colour or (colour, texture)}} from `colors` and `highlight`."""
    names = [s[0] for s in series]

    def sidx(ref):
        if isinstance(ref, int) and not isinstance(ref, bool) and 0 <= ref < len(names):
            return ref
        if ref in names:
            return names.index(ref)
        raise ValueError(f"chart_bar: no series {ref!r} (series: {names})")

    def pidx(ref):
        if isinstance(ref, int) and not isinstance(ref, bool) and 0 <= ref < len(categories):
            return ref
        if ref in list(categories):
            return list(categories).index(ref)
        raise ValueError(f"chart_bar: no category {ref!r} (categories: {list(categories)})")

    out: dict[int, dict[int, object]] = {}
    for k, v in (colors or {}).items():
        if isinstance(v, dict):  # {series: {point: colour}}
            for p_, c in v.items():
                out.setdefault(sidx(k), {})[pidx(p_)] = c
        else:  # {point: colour}: the first series (kept from 1.x)
            out.setdefault(0, {})[pidx(k)] = v
    for h in highlight or []:
        out.setdefault(sidx(h["series"]), {})[pidx(h["category"])] = (
            h.get("color", ORANGE), h.get("texture", "solid"))
    return out


def reference_line_at(slide, plot, value, label=None, axis="y", dash=True, color=None,
                      weight=2.0, label_size=13, label_pos=None, name="reference-line"):
    """A reference line across a chart's plot area at `value` of one axis ("y": a horizontal line
    at a y value; "x": a vertical line at an x value), with an optional label, on a halo so a bar
    never hides it. A vertical line's label sits "bottom" (centred under the plot, where a
    horizontal bar chart has no tick labels; the default) or "top" (inside the plot, right of the
    line); a horizontal line's label sits above its right end. The line is drawn from the chart's
    own Plot geometry, so it stays on the value when the axis changes."""
    color = color or NAVY
    if axis not in ("x", "y"):
        raise ValueError(f"reference_line axis must be 'x' or 'y', not {axis!r}")
    if axis == "x":
        px = plot.x(value)
        line(slide, px, plot.top, px, plot.top + plot.height, color, weight, dash=dash, name=name)
        if label and (label_pos or "bottom") == "bottom":
            w = int(2.4 * IN)
            tb = text(slide, px - w // 2, plot.top + plot.height + int(0.03 * IN), w,
                      int(0.28 * IN), label, label_size, color, bold=True, align=PP_ALIGN.CENTER,
                      name=f"{name}-label")
            halo(tb)
        elif label:
            tb = text(slide, px + int(0.08 * IN), plot.top, int(2.4 * IN), int(0.3 * IN), label,
                      label_size, color, bold=True, name=f"{name}-label")
            halo(tb)
    else:
        py = plot.y(value)
        line(slide, plot.left, py, plot.left + plot.width, py, color, weight, dash=dash, name=name)
        if label:
            tb = text(slide, plot.left + plot.width - int(2.4 * IN), py - int(0.3 * IN),
                      int(2.4 * IN), int(0.28 * IN), label, label_size, color, bold=True,
                      align=PP_ALIGN.RIGHT, name=f"{name}-label")
            halo(tb)
    return plot


def _legend_item_w(kind, t, size):
    mw = {"dot": 0.16, "line": 0.36, "dash": 0.36}.get(kind, 0.28)
    return int(mw * IN), int(len(t) * size * 0.52 * PT) + int(0.1 * IN)


def legend_rows(items, size=None, max_w=None):
    """How many rows `legend_line` needs for items within max_w (1 when max_w is None)."""
    size = size or _tp("chart_label")
    if not max_w or not items:
        return 1
    per = max(1, max_w // _legend_cell(items, size))
    return -(-len(items) // per)


def _legend_cell(items, size):
    """The one cell width every item of a legend gets (components 1.4.0: legends are a table of
    equidistant cells, the same system as the `SOURCES` footer): the widest item plus a gap."""
    return max(sum(_legend_item_w(it[0], it[2], size)) + (LEGEND_LOGO_W if len(it) > 3 and it[3] else 0)
               for it in items) + int(0.22 * IN)


LEGEND_LOGO_W = int(0.26 * IN)  # room a legend item's provider logo takes between swatch and text

LEGEND_ROW = brand.size(
    "legend_row_pitch"
)  # legend row pitch, in multiples of the legend type size


def _swatch(slide, x, cy, kind, col, name):
    """A legend swatch at x, centred on cy; returns its advance (swatch + gap), in EMU."""
    if kind == "dot":
        dot(slide, x + int(0.05 * IN), cy, int(0.09 * IN), col, name=name)
        return int(0.16 * IN)
    if kind == "bar" or kind in TEXTURES:
        box(slide, x, cy - int(0.05 * IN), int(0.2 * IN), int(0.14 * IN), col, name=name,
            tex=None if kind == "bar" else kind)
        if kind in TEXTURES and kind != "solid":
            texture(slide.shapes[-1], kind, col, outline=True)
        return int(0.28 * IN)
    line(slide, x, cy, x + int(0.28 * IN), cy, col, 2.0, dash=kind == "dash", name=name)
    return int(0.36 * IN)


def legend_line(slide, x, y, items, size=None, name="legend", max_w=None, upto=None):
    """Native boxless legend, at the bottom of a chart (chart_slide places it): [(kind, color, text)]
    (or [(kind, color, text, logo)]: a provider logo path, drawn left of the text) with kind "dot", "region" (swatch of a `region`),
    "line", "dash", "bar" (solid swatch) or a texture name ("hatched", "faded"…) for a textured
    swatch matching the bars. Items sit in equidistant cells (one width, the widest item's), left
    to right, wrapping to a new row past max_w (EMU), so a legend reads as a table. upto: draw
    only the first n items, in the cells the full legend gives them (a legend that grows with the
    builds never moves an item or its room)."""
    size = size or _tp("chart_label")
    cell = _legend_cell(items, size) if items else 0
    per = max(1, max_w // cell) if max_w and cell else len(items) or 1
    x0, cx = x, x
    for i, (kind, col, t, *extra) in enumerate(items):
        if upto is not None and i >= upto:
            break
        lg = extra[0] if extra else None  # 4th item: a provider logo (path), drawn left of the text
        if i and i % per == 0:
            cx, y = x0, y + int(size * LEGEND_ROW * PT)
        cell_x = cx
        cy = y + int(size * 0.65 * PT)
        if kind == "dot":
            dot(
                slide,
                cx + int(0.05 * IN),
                cy,
                int(0.09 * IN),
                col,
                name=f"{name}-{i}-m",
            )
            mw = int(0.16 * IN)
        elif kind == "region":  # swatch of a `region` (tint + fine 45° hatch, no edge)
            from pptx.enum.dml import MSO_PATTERN

            sw = box(
                slide,
                cx,
                cy - int(0.05 * IN),
                int(0.2 * IN),
                int(0.14 * IN),
                col,
                name=f"{name}-{i}-m",
            )
            sw.fill.patterned()
            sw.fill.pattern = MSO_PATTERN.LIGHT_UPWARD_DIAGONAL
            sw.fill.fore_color.rgb = tint(col, REGION_INK)
            sw.fill.back_color.rgb = tint(col, REGION_GROUND)
            mw = int(0.28 * IN)
        elif kind == "bar" or kind in TEXTURES:
            box(
                slide,
                cx,
                cy - int(0.05 * IN),
                int(0.2 * IN),
                int(0.14 * IN),
                col,
                name=f"{name}-{i}-m",
                tex=None if kind == "bar" else kind,
            )
            if (
                kind in TEXTURES and kind != "solid"
            ):  # swatch keyed like its bars: textured, thin edge
                sw = slide.shapes[-1]
                texture(sw, kind, col, outline=True)
            mw = int(0.28 * IN)
        else:
            line(
                slide,
                cx,
                cy,
                cx + int(0.28 * IN),
                cy,
                col,
                2.0,
                dash=kind == "dash",
                name=f"{name}-{i}-m",
            )
            mw = int(0.36 * IN)
        if lg:
            logo(slide, lg, cx + mw, y - int(0.01 * IN), h=int(size * 1.35 * PT),
                 name=f"{name}-{i}-logo", role="label")
            mw += LEGEND_LOGO_W
        tw = int(len(t) * size * 0.52 * PT) + int(0.1 * IN)
        text(
            slide,
            cx + mw,
            y,
            tw,
            int(size * 1.5 * PT),
            t,
            size,
            LABEL,
            name=f"{name}-{i}-t",
        )
        cx = cell_x + cell
    return cx


def annotate(
    slide,
    x,
    y,
    head,
    sub=None,
    w=int(1.8 * IN),
    align=PP_ALIGN.LEFT,
    color=NAVY,
    size=10.5,
    name=None,
    anchor=MSO_ANCHOR.TOP,
):
    """A chart annotation: bold head (10.5 pt) and an optional grey second line, placed with its
    top-left at (x, y) (align right: top-right; center: top-centre)."""
    if align == PP_ALIGN.RIGHT:
        x -= w
    elif align == PP_ALIGN.CENTER:
        x -= w // 2
    paras = [[{"t": head, "bold": True, "color": color}]]
    if sub:
        paras.append([{"t": sub, "size": size - 1, "color": LABEL}])
    return text(
        slide,
        x,
        y,
        w,
        int((2.6 if sub else 1.4) * size * PT),
        paras,
        size,
        color,
        align=align,
        name=name,
        anchor=anchor,
    )


BG = brand.color("surface")  # label grounds: the slide's own colour, so a ground never shows


def halo(shape, color=WHITE, radius_pt=3):
    """A halo behind every run of a text shape (a:glow), so a number drawn over a hatched or
    dotted fill stays readable without a pill box."""
    for p in shape.text_frame.paragraphs:
        for r in p.runs:
            rpr = r._r.get_or_add_rPr()
            eff = rpr.find(qn("a:effectLst"))
            if eff is None:
                eff = etree.SubElement(rpr, qn("a:effectLst"))
                # schema order: ln, fill, effectLst, … latin — move before latin/ea/cs if present
                for tag in ("a:latin", "a:ea", "a:cs", "a:sym"):
                    el = rpr.find(qn(tag))
                    if el is not None:
                        el.addprevious(eff)
                        break
            glow = etree.SubElement(eff, qn("a:glow"))
            glow.set("rad", str(int(radius_pt * PT)))
            clr = etree.SubElement(glow, qn("a:srgbClr"))
            clr.set("val", str(color))
            a = etree.SubElement(clr, qn("a:alpha"))
            a.set("val", "90000")
    return shape


REGION_INK, REGION_GROUND = 45, 7


def region(
    slide,
    x,
    y,
    w,
    h,
    color=None,
    label_text=None,
    sub=None,
    at="top-left",
    size=10.5,
    edge=None,
    name="region",
):
    """A shaded region of a chart (e.g. "beyond METR's reliable range", a forecast window), in the
    EU-report language: a light tint of `color` with a fine 45° hatch over it, never an opaque
    box, no outline. label_text/sub: set INSIDE the region with a halo (no box behind the
    letters); at: "top-left", "top-right", "bottom-left" or "bottom-right". edge: optional
    side ("top", "bottom", "left", "right") that takes a dashed hairline in the colour, marking
    the boundary the region starts from (e.g. the 16-hour limit). Returns the region shape."""
    from pptx.enum.dml import MSO_PATTERN

    color = color or GREY_LINE
    s = slide.shapes.add_shape(
        MSO_SHAPE.RECTANGLE, Emu(int(x)), Emu(int(y)), Emu(int(w)), Emu(int(h))
    )
    s.fill.patterned()
    s.fill.pattern = MSO_PATTERN.LIGHT_UPWARD_DIAGONAL
    s.fill.fore_color.rgb = tint(color, REGION_INK)
    s.fill.back_color.rgb = tint(color, REGION_GROUND)
    s.line.fill.background()
    s.shadow.inherit = False
    dk._drop_style(s)
    s.name = name
    if edge:
        x1, y1, x2, y2 = {
            "top": (x, y, x + w, y),
            "bottom": (x, y + h, x + w, y + h),
            "left": (x, y, x, y + h),
            "right": (x + w, y, x + w, y + h),
        }[edge]
        line(slide, x1, y1, x2, y2, color, 1.0, dash=True, name=f"{name}-edge")
    if label_text:
        pad = int(0.1 * IN)
        lw = min(
            w - 2 * pad, int(max(len(label_text), len(sub or "")) * size * 0.56 * PT)
        )
        lh = int((2.6 if sub else 1.4) * size * PT)
        right, bottom = at.endswith("right"), at.startswith("bottom")
        lx = x + w - pad - lw if right else x + pad
        ly = y + h - pad - lh if bottom else y + pad
        paras = [[{"t": label_text, "bold": True}]]
        if sub:
            paras.append([{"t": sub, "size": size - 1, "color": LABEL, "bold": False}])
        tb = text(
            slide,
            lx,
            ly,
            lw,
            lh,
            paras,
            size,
            NAVY,
            align=PP_ALIGN.RIGHT if right else PP_ALIGN.LEFT,
            name=f"{name}-label",
        )
        halo(tb, BG)
    return s


def value_label(
    slide,
    at,
    value,
    label_at=None,
    size=11,
    color=NAVY,
    with_halo=True,
    align="left",
    name=None,
):
    """A number on a chart mark. at: (x, y) EMU of the mark (from Plot). When the number fits in
    its bar/segment, label_at is None and it is centred on `at` with a halo; when it does not, it
    sits outside at label_at with a thin CURVED leader back to the mark (the EU-report stacked-
    bar convention)."""
    w = int(len(value) * size * 0.6 * PT) + int(0.06 * IN)
    h = int(size * 1.4 * PT)
    if label_at is None:
        x, y = at[0] - w // 2, at[1] - h // 2
        tb = text(
            slide,
            x,
            y,
            w,
            h,
            value,
            size,
            color,
            bold=True,
            align=PP_ALIGN.CENTER,
            name=name,
            anchor=MSO_ANCHOR.MIDDLE,
        )
    else:
        x, y = label_at
        if align == "right":
            x -= w
        ex = x if at[0] < x else x + w
        c = slide.shapes.add_connector(
            MSO_CONNECTOR.CURVE,
            Emu(int(at[0])),
            Emu(int(at[1])),
            Emu(int(ex)),
            Emu(int(y + h // 2)),
        )
        c.line.color.rgb = GREY_LINE
        c.line.width = Pt(0.75)
        dk._drop_style(c)
        tb = text(
            slide,
            x,
            y,
            w,
            h,
            value,
            size,
            color,
            bold=True,
            name=name,
            anchor=MSO_ANCHOR.MIDDLE,
            align=PP_ALIGN.RIGHT if align == "right" else PP_ALIGN.LEFT,
        )
    if with_halo:
        halo(tb)
    return tb


PROVIDERS = {
    "openai": "openai",
    "anthropic": "anthropic",
    "google": "google-gemini",
    "deepmind": "deepmind",
    "meta": "meta",
    "deepseek": "deepseek",
    "qwen": "qwen",
    "alibaba": "qwen",
    "moonshot": "kimi",
    "kimi": "kimi",
    "z.ai": "z-ai",
    "zhipu": "z-ai",
    "glm": "glm",
    "xai": "xai",
    "mistral": "mistral",
}
"""Model provider → logo slug in the consumer's logo folder."""


def provider_logo(provider: str):
    """Logo path for a model provider name ("OpenAI", "Google DeepMind"…), or None."""
    key = provider.lower()
    for k, slug in PROVIDERS.items():
        if k in key:
            try:
                return logo_path(slug)
            except FileNotFoundError:
                return None
    return None


def callout(
    slide,
    at,
    label_at,
    head,
    sub=None,
    color=NAVY,
    align="left",
    size=10.5,
    name=None,
    leader=True,
    provider=None,
    ground="halo",
):
    """A labelled point (a milestone label): a bold head and optional grey second line
    at label_at (EMU; top-left corner, or top-right when align="right"), on a ground of the slide
    background so it reads over context points, with a thin leader from the data point `at`
    (EMU, from Plot.pt) to the nearest edge of the label. Use instead of a data label when the
    label must sit away from crowded data. provider: the model's developer ("OpenAI",
    "Anthropic"…): its logo sits left of the label (charts that label models always pass it).
    ground: "halo" (default since 1.8.0: no box, a glow behind the letters, which suits labels on
    charts and inside a hatched `region`) or "fill" (a slide-background box, over context points)."""
    w = int(
        max(text_width(head, size, True), text_width(sub or "", size - 1, False))
    ) + int(0.08 * IN)
    h = int((2.5 if sub else 1.3) * size * PT)
    x, y = label_at
    lg = provider_logo(provider) if provider else None
    lw = int(0.24 * IN) if lg else 0
    if align == "right":
        x -= w
    if lg:
        logo(
            slide,
            lg,
            x - lw,
            y + int(0.02 * IN),
            name=f"{name or 'callout'}-logo",
            role="label",
        )
    if leader and at:
        px, py = at
        ex = min(max(px, x - lw), x + w)
        ey = min(max(py, y), y + h)
        line(slide, px, py, ex, ey, GREY_LINE, 0.75, name=f"{name or 'callout'}-leader")
    paras = [[{"t": head, "bold": True, "color": color}]]
    if sub:
        paras.append([{"t": sub, "size": size - 1, "color": LABEL}])
    tb = text(
        slide, x, y, w, h, paras, size, color, name=name
    )  # text always reads from the logo
    if ground == "halo":
        halo(tb, BG)
    else:
        tb.fill.solid()
        tb.fill.fore_color.rgb = BG
    return tb


# ================================================================ quote
def portrait(slide, img, x, y, d=int(0.95 * IN), name="portrait"):
    """A person's photograph as a circle of diameter d (centre-cropped to a square), full
    colour. The only raster besides logos and screenshots a component places."""
    from PIL import Image

    with Image.open(img) as im:
        w_, h_ = im.size
    pic = slide.shapes.add_picture(str(img), Emu(int(x)), Emu(int(y)), Emu(d), Emu(d))
    if w_ > h_:
        c = (w_ - h_) / w_ / 2
        pic.crop_left = pic.crop_right = c
    elif h_ > w_:
        c = (h_ - w_) / h_  # keep the top: faces sit high in a portrait
        pic.crop_top, pic.crop_bottom = c * 0.15, c * 0.85
    pic.auto_shape_type = MSO_SHAPE.OVAL
    pic.name = name
    dk.USED.add(Path(img))
    return pic


def quote_slide(
    prs,
    base,
    title,
    quote,
    who,
    sources,
    org_logo=None,
    portrait_img=None,
    original=None,
    context=None,
    notes=None,
    logo_h=int(0.55 * IN),
):
    """Quote page, identical everywhere: the quoter's logo (monochrome navy), a large orange
    quote-mark glyph, the quote (display-font 26 pt, navy, italic), the attribution (name · role ·
    organisation · date, 11 pt). No context cards (v2): `context` is ignored. A person's quote
    passes `portrait_img` (their photograph, drawn as a circle) instead of `org_logo`.

    original: the quote in its original language when it is not English; the English translation
    is then the main text and the original sits underneath, smaller and grey, both in quotation
    marks. org_logo: slug in the logo folder or a Path. context: optional [(head, sub)] row
    of 2–4 small numbered facts under the quote (what happened before/after). Returns [slide]."""
    s = new_slide(prs, base, title, sources)
    x, w = X0 + int(0.35 * IN), int(9.6 * IN)
    if portrait_img is not None:  # a person: their photograph; an organisation: its logo
        portrait(s, portrait_img, x, Y0 + int(0.05 * IN), int(1.45 * IN))
        top = Y0 + int(1.75 * IN)
    else:
        if org_logo is None:
            raise ValueError("quote_slide needs org_logo or portrait_img")
        png = org_logo if isinstance(org_logo, Path) else logo_path(org_logo)
        logo(
            s, png, x, Y0 + int(0.1 * IN), role="quote"
        )  # logo_h is ignored: one size everywhere
        top = Y0 + int(1.35 * IN)
    text(
        s,
        x - int(0.08 * IN),
        top - int(0.2 * IN),
        int(1.0 * IN),
        int(1.3 * IN),
        "“",
        110,
        SOFT,
        font=DISPLAY,
        name="quote-glyph",
    )
    qx = x + int(0.95 * IN)
    qn_ = len(quote)
    qsize = 26 if qn_ < 170 else 22 if qn_ < 300 else 18
    lines = math.ceil(qn_ * qsize * 0.5 * PT / (w - int(0.95 * IN)))
    qh = int(lines * qsize * 1.35 * PT)
    text(
        s,
        qx,
        top,
        w - int(0.95 * IN),
        qh,
        [[{"t": f"“{quote}”", "italic": True}]],
        qsize,
        NAVY,
        font=DISPLAY,
        line=1.12,
        name="quote",
    )
    y = top + qh + int(0.18 * IN)
    if original:
        on = math.ceil(len(original) * 13 * 0.5 * PT / (w - int(0.95 * IN)))
        oh = int(on * 13 * 1.35 * PT)
        text(
            s,
            qx,
            y,
            w - int(0.95 * IN),
            oh,
            [[{"t": f"“{original}”", "italic": True}]],
            13,
            MUTED,
            name="quote-original",
            line=1.1,
        )
        y += oh + int(0.14 * IN)
    rule(s, qx, y, int(0.6 * IN), SOFT, 1.5, name="quote-rule")
    text(
        s,
        qx,
        y + int(0.12 * IN),
        w - int(0.95 * IN),
        int(0.3 * IN),
        who,
        11.5,
        LABEL,
        name="quote-who",
    )
    # context: accepted for compatibility, no longer drawn (decided 9 Nov 2026: no numbered
    # 01/02/03 cards on quote slides; what happened before/after goes in the notes)
    if notes is not None:
        dk.set_notes(s, notes)
    return [s]


# ================================================================ diagrams
def room_scale(size):
    """True for a lecture-room scale ("room"), False for "standard"; None follows the deck's scale
    (`deck.yaml scale:`). Anything else is an error. (Sizes come from `cx.type(role)`.)"""
    return (_sc(size) or brand.SCALE) == "room"


def chain(
    slide,
    bx,
    steps_,
    upto=None,
    key_color=ORANGE,
    box_h=int(0.62 * IN),
    name="chain",
    numbered=True,
    size=None,
):
    """Step boxes left to right, joined by arrows: navy filled boxes with white text, the key
    step(s) orange; each box carries a one-line description (and optional date) beneath it.

    steps_: [dict(title, detail=None, date=None, key=False, muted=False)]; upto: steps drawn
    (builds). muted: a context step (navy 14% ground, navy text), e.g. "how it used to work".
    bx: (x, y, w, h) — boxes at the top of the box, descriptions under them.
    size: "standard" or "room" (taller boxes), None = the deck's scale; titles are the `head` role,
    details `body_small`."""
    x, y, w, h = bx
    rm = room_scale(size)
    t_pt, d_pt, c_pt = _tp("head", size), _tp("body_small", size), _tp("caption", size)
    if rm:
        box_h = max(box_h, int(0.95 * IN))
    n = len(steps_)
    gap = int(0.38 * IN)
    bw = (w - (n - 1) * gap) // n
    for i, st in enumerate(steps_[: upto or n]):
        muted = st.get("muted") and not st.get("key")
        sx = x + i * (bw + gap)
        yy = y
        if st.get("date"):
            label(
                slide,
                sx,
                yy,
                bw,
                st["date"],
                key_color if st.get("key") else LABEL,
                size=c_pt,
                name=f"{name}-{i}-date",
            )
            yy += int(0.28 * IN)
        fill = key_color if st.get("key") else NAVY
        box(
            slide,
            sx,
            yy,
            bw,
            box_h,
            fill,
            name=f"{name}-{i}-box",
            tex="shade" if muted else None,
        )
        head = (f"{i + 1:02d}  " if numbered else "") + st["title"]
        text(
            slide,
            sx + int(0.12 * IN),
            yy,
            bw - int(0.2 * IN),
            box_h,
            head,
            t_pt,
            NAVY if muted else WHITE,
            bold=True,
            anchor=MSO_ANCHOR.MIDDLE,
            name=f"{name}-{i}-title",
            line=0.95,
        )
        if st.get("detail"):
            text(
                slide,
                sx,
                yy + box_h + int(0.12 * IN),
                bw,
                h - (yy - y) - box_h - int(0.12 * IN),
                st["detail"],
                d_pt,
                LABEL,
                name=f"{name}-{i}-detail",
            )
        if i < n - 1 and (upto is None or i + 1 < upto):
            ay = yy + box_h // 2
            line(
                slide,
                sx + bw + int(0.05 * IN),
                ay,
                sx + bw + gap - int(0.05 * IN),
                ay,
                GREY_LINE,
                1.25,
                arrow=True,
                name=f"{name}-{i}-arrow",
            )


def compare(
    slide, bx, columns, upto=None, name="compare", value_w=int(1.35 * IN), value_size=None,
    size=None,
):
    """Two or three columns side by side. columns: [dict(head, sub=None, accent=NAVY, items=
    [(value, text, source_label)])]; each column: a coloured caps head with a 2 pt rule, then
    rows of a bold value (display-font 20 pt) and its explanation, separated by hairlines. source_label
    is a short grey tag ("Publisher, Sep 2026"); the full source still goes in the footer.
    upto: columns drawn (builds). value_w / value_size: width and size of the value column.
    size: "standard" or "room", None = the deck's scale (explanations `body`, values `numeral`, heads
    and tags `caption`, sub lines `body_small`)."""
    x, y, w, h = bx
    rm = room_scale(size)
    t_pt, h_pt, s_pt, tag_pt = _tp("body", size), _tp("caption", size), _tp("body_small", size), _tp("caption", size)
    value_size = value_size or _tp("numeral", size)
    if rm:
        value_w = max(value_w, int(1.75 * IN))
    n = len(columns)
    gap = int(0.45 * IN)
    cw = (w - (n - 1) * gap) // n
    for c, col in enumerate(columns[: upto or n]):
        cx = x + c * (cw + gap)
        acc = col.get("accent", NAVY)
        label(slide, cx, y, cw, col["head"], acc, size=h_pt, name=f"{name}-{c}-head")
        rule(slide, cx, y + int(0.3 * IN), cw, acc, 2.0, name=f"{name}-{c}-rule")
        yy = y + int(0.42 * IN)
        if col.get("sub"):
            text(
                slide,
                cx,
                yy,
                cw,
                int(0.3 * IN),
                col["sub"],
                s_pt,
                LABEL,
                name=f"{name}-{c}-sub",
            )
            yy += int(0.36 * IN)
        items = col["items"]
        rh = (y + h - yy) // max(1, len(items))
        vw = value_w
        for i, it in enumerate(items):
            value, expl = it[0], it[1]
            tag = it[2] if len(it) > 2 else None
            text(
                slide,
                cx,
                yy + int(0.06 * IN),
                vw,
                int(0.5 * IN) if rm else int(0.45 * IN),
                value,
                value_size,
                acc,
                font=DISPLAY,
                name=f"{name}-{c}-{i}-v",
            )
            text(
                slide,
                cx + vw,
                yy + int(0.06 * IN),
                cw - vw,
                rh - int(0.36 * IN),
                expl,
                t_pt,
                NAVY,
                name=f"{name}-{c}-{i}-t",
            )
            if tag:
                tl = math.ceil(len(expl) * t_pt * 0.5 * PT / (cw - vw))
                text(
                    slide,
                    cx + vw,
                    yy + int(0.1 * IN) + int(tl * t_pt * 1.3 * PT),
                    cw - vw,
                    int(0.24 * IN),
                    tag,
                    tag_pt,
                    MUTED,
                    name=f"{name}-{c}-{i}-s",
                )
            if i < len(items) - 1:
                rule(slide, cx, yy + rh - int(0.04 * IN), cw, name=f"{name}-{c}-{i}-r")
            yy += rh


def cards(slide, bx, items, upto=None, name="cards", accent=None, size=None):
    """Numbered cards in a row: 01, 02… in display-font, a hairline, a bold head (12 pt) and a short
    text (11 pt). items: [(head, text)] or [(head, text, key)] — key cards take the orange number
    and rule. accent: index of the card to highlight (alternative to key). upto: cards drawn.
    size: "standard" or "room", None = the deck's scale (numbers `numeral`, heads `head`, text
    `body_small`)."""
    x, y, w, h = bx
    rm = room_scale(size)
    n_pt, h_pt, b_pt = _tp("numeral", size), _tp("head", size), _tp("body_small", size)
    off = (0.5, 0.62) if rm else (0.36, 0.46)
    n = len(items)
    gap = int(0.3 * IN)
    cw = (w - (n - 1) * gap) // n
    for i, it in enumerate(items[: upto or n]):
        head, body = it[0], it[1]
        key = (len(it) > 2 and it[2]) or accent == i
        cx = x + i * (cw + gap)
        col = ORANGE if key else NAVY
        text(
            slide,
            cx,
            y,
            cw,
            int(0.32 * IN),
            f"{i + 1:02d}",
            n_pt,
            col,
            font=DISPLAY,
            name=f"{name}-{i}-n",
        )
        rule(
            slide,
            cx,
            y + int(off[0] * IN),
            cw,
            col if key else RULE,
            1.5 if key else 0.75,
            name=f"{name}-{i}-r",
        )
        text(
            slide,
            cx,
            y + int(off[1] * IN),
            cw,
            h - int(off[1] * IN),
            [
                [{"t": head, "bold": True, "size": h_pt}],
                [{"t": body, "size": b_pt, "color": LABEL}],
            ],
            h_pt,
            NAVY,
            name=f"{name}-{i}-t",
        )


def stat_in_context(
    slide, bx, value, what, bars, note=None, name="stat", value_color=ORANGE,
    disp_w=int(0.8 * IN), pitch=int(0.42 * IN), lab_w=int(1.4 * IN),
):
    """A number never stands alone: the value (display-font 40 pt) and what it measures, then the
    comparison it lives in as proportional native bars — e.g. 26% now against ~1% in March.
    bars: [(label, number, display, highlight)] drawn top-down on a common scale (max = largest
    number); the highlighted bar is orange, the rest grey. note: scope line beneath.
    disp_w: width reserved for the number after each bar; pitch: bar spacing; lab_w: label column
    (inches in slides.yaml)."""
    x, y, w, h = bx
    text(
        slide,
        x,
        y,
        w,
        int(0.7 * IN),
        value,
        40,
        value_color,
        font=DISPLAY,
        name=f"{name}-v",
        anchor=MSO_ANCHOR.BOTTOM,
    )
    text(
        slide,
        x,
        y + int(0.75 * IN),
        w,
        int(0.5 * IN),
        what,
        12,
        NAVY,
        name=f"{name}-what",
    )
    top = y + int(1.35 * IN)
    mx = max(b[1] for b in bars) or 1
    lw = lab_w
    bw = w - lw - disp_w + int(0.05 * IN)  # 0.75 in left of the bars at the default disp_w
    for i, (lab, num, disp, hi) in enumerate(bars):
        by = top + i * pitch
        text(
            slide,
            x,
            by,
            lw - int(0.1 * IN),
            int(0.3 * IN),
            lab,
            11,
            NAVY if hi else LABEL,
            anchor=MSO_ANCHOR.MIDDLE,
            name=f"{name}-{i}-l",
        )
        ww = max(int(0.03 * IN), int(bw * num / mx))
        box(
            slide,
            x + lw,
            by + int(0.04 * IN),
            ww,
            int(0.22 * IN),
            ORANGE if hi else GREY,
            name=f"{name}-{i}-b",
        )
        text(
            slide,
            x + lw + ww + int(0.08 * IN),
            by,
            disp_w,
            int(0.3 * IN),
            disp,
            11,
            NAVY,
            bold=True,
            anchor=MSO_ANCHOR.MIDDLE,
            name=f"{name}-{i}-d",
        )
    if note:
        text(
            slide,
            x,
            top + len(bars) * pitch + int(0.1 * IN),
            w,
            int(0.4 * IN),
            note,
            9.5,
            MUTED,
            name=f"{name}-note",
        )


def term(slide, bx, word, definition, example=None, kicker=None, name="term"):
    """A defined word: small caps kicker ("WORD 1 OF 4"), the word (display-font 30 pt), the definition
    (14 pt) and an example line (11 pt grey). Returns the y below it."""
    x, y, w, h = bx
    if kicker:
        label(slide, x, y, w, kicker, SOFT, name=f"{name}-k")
        y += int(0.3 * IN)
    text(slide, x, y, w, int(0.6 * IN), word, 30, NAVY, font=DISPLAY, name=f"{name}-w")
    y += int(0.62 * IN)
    n = math.ceil(len(definition) * 14 * 0.5 * PT / w)
    dh = int(n * 14 * 1.35 * PT)
    text(slide, x, y, w, dh, definition, 14, NAVY, name=f"{name}-d")
    y += dh + int(0.12 * IN)
    if example:
        text(slide, x, y, w, int(0.5 * IN), example, 11, LABEL, name=f"{name}-e")
        y += int(0.5 * IN)
    return y


# ================================================================ timeline
def timeline(
    slide,
    bx,
    events,
    start=None,
    end=None,
    scale="linear",
    ticks=None,
    span=None,
    upto=None,
    axis_y=None,
    name="tl",
    tick_fmt=None,
    desc_w=int(2.1 * IN),
    walk=None,
    axis_break=None,
):
    """Events on one horizontal axis, revealed in order (fixed geometry across builds).

    events: [dict(at, label, detail=None, date=None, key=False, side="above"|"below", dx=0)]
      at: a position on the scale — date / ISO string (scale "linear" over dates), a number
      (hours, days, years… with scale "linear" or "log"), or ignored with scale "ordinal"
      (events evenly spaced in list order). side: text above or below the axis. dx: horizontal
      nudge of the text (EMU) when two events crowd. key: orange marker and head.
    start, end: axis range (same unit as `at`; dates allowed). ticks: [(at, text)] axis labels.
    span: optional highlighted window dict(a, b, label, sub=None, color=ORANGE, show_from=1) — an
      orange band on the axis between two positions with its own label (e.g. the N-day window);
      shown from build step show_from (1-based event count) onwards.
    upto: events drawn (builds). Each event's text is a detail callout (date, label, 1–2 line
      description) joined to its marker by a leader; lift (EMU, per event) lengthens the leader to
      stagger crowded callouts. walk: index of the current event for walk mode — earlier events
      stay small and grey (marker + label only), the current one is orange with its full callout,
      later ones are not drawn; `walk_slides` makes one slide per event this way.
    Per event, also: w (EMU: widen one event's text), planned: True (a hollow dashed marker and
    stem, muted text: not yet happened), date_side "above" (with side "below": the date sits above
    the axis at the marker and the details below). axis_break: [at, ...] positions where the axis
    is broken (a gap with two slashes: a to-scale section beside a compressed one). span may carry
    intensity 0..1 (the band's tint; default 1). axis_y: inches in slides.yaml.
    Returns the position function at → x (EMU)."""
    x, y, w, h = bx
    ay = axis_y if axis_y is not None else y + h // 2
    n = len(events)

    def num(v):
        if isinstance(v, (str, date)):
            return serial(v)
        return float(v)

    if scale == "ordinal":

        def pos(
            v,
        ):  # markers near the left of equal slots, so each callout fits its slot
            return int(x + w * (v + 0.08) / n)

        ats = list(range(n))
    else:
        lo, hi = num(start), num(end)
        if scale == "log":

            def pos(v):
                return int(
                    x
                    + w
                    * (math.log(num(v)) - math.log(lo))
                    / (math.log(hi) - math.log(lo))
                )
        else:

            def pos(v):
                return int(x + w * (num(v) - lo) / (hi - lo))

        ats = [e["at"] for e in events]
    line(slide, x, ay, x + w, ay, NAVY, 2.0, name=f"{name}-axis")
    for k, bv in enumerate(axis_break or []):
        bxp = pos(bv)
        g = int(0.14 * IN)
        box(slide, bxp - g, ay - int(0.1 * IN), 2 * g, int(0.2 * IN), BG, name=f"{name}-break-{k}")
        for sgn, off in ((0, -g // 2), (1, g // 2)):
            line(slide, bxp + off - int(0.04 * IN), ay + int(0.1 * IN), bxp + off + int(0.04 * IN),
                 ay - int(0.1 * IN), NAVY, 1.25, name=f"{name}-break-{k}-{sgn}")
    for i, (tv, tt) in enumerate(ticks or []):
        tx = pos(tv)
        line(
            slide,
            tx,
            ay - int(0.06 * IN),
            tx,
            ay + int(0.06 * IN),
            NAVY,
            1.25,
            name=f"{name}-tick-{i}",
        )
        text(
            slide,
            tx - int(0.6 * IN),
            ay + int(0.1 * IN),
            int(1.2 * IN),
            int(0.25 * IN),
            tt,
            10,
            LABEL,
            align=PP_ALIGN.CENTER,
            name=f"{name}-tickl-{i}",
        )
    shown = n if upto is None else upto
    if walk is not None:
        shown = walk + 1
    if span and shown >= span.get("show_from", 1):
        a, b = pos(span["a"]), pos(span["b"])
        col = span.get("color", ORANGE)
        fillc = tint(col, 100 * span.get("intensity", 1.0))
        box(
            slide,
            a,
            ay - int(0.07 * IN),
            b - a,
            int(0.14 * IN),
            fillc,
            name=f"{name}-span",
        )
        sy = (
            ay + int(0.42 * IN)
            if span.get("side", "below") == "below"
            else ay - int(0.95 * IN)
        )
        text(
            slide,
            a,
            sy,
            max(b - a - int(0.15 * IN), int(1.6 * IN)),
            int(0.5 * IN),
            [[{"t": span["label"], "bold": True, "color": col}]]
            + (
                [[{"t": span["sub"], "size": 10.5, "color": LABEL}]]
                if span.get("sub")
                else []
            ),
            12,
            col,
            name=f"{name}-span-l",
        )
    for i, ev in enumerate(events[:shown]):
        ex = pos(ats[i])
        past = walk is not None and i < walk
        if walk is not None:
            col = GREY_LINE if past else ORANGE
        else:
            col = ORANGE if ev.get("key") else NAVY
        above = ev.get("side", "above") == "above"
        planned = bool(ev.get("planned")) and walk is None
        if planned:
            col = MUTED
            d_ = int(0.16 * IN)
            box(slide, ex - d_ // 2, ay - d_ // 2, d_, d_, BG, shape=MSO_SHAPE.OVAL, outline=col,
                dash="dash", weight=1.5, name=f"{name}-{i}-dot")
        else:
            dot(
                slide,
                ex,
                ay,
                int((0.12 if past else 0.16) * IN),
                col,
                name=f"{name}-{i}-dot",
            )
        lift = ev.get("lift", 0)
        stem = int(0.32 * IN) + lift
        tx = ex - int(0.05 * IN) + ev.get("dx", 0)
        tw = ev.get("w", desc_w)
        paras = []
        if past:
            ev = {"label": ev["label"], "date": ev.get("date")}
        if ev.get("date") and ev.get("date_side") == "above" and not above:
            text(slide, ex - int(0.05 * IN) + ev.get("dx", 0), ay - int(0.4 * IN), tw, int(0.25 * IN),
                 ev["date"].upper(), 9.5, col if col != NAVY else LABEL, bold=True, spacing=1.0,
                 anchor=MSO_ANCHOR.BOTTOM, name=f"{name}-{i}-date")
        elif ev.get("date"):
            paras.append(
                [
                    {
                        "t": ev["date"].upper(),
                        "size": 9.5,
                        "bold": True,
                        "spacing": 1.0,
                        "color": col if col != NAVY else LABEL,
                    }
                ]
            )
        paras.append(
            [
                {
                    "t": ev["label"],
                    "size": 10.5 if past else 12.5,
                    "bold": True,
                    "color": col,
                }
            ]
        )
        if ev.get("detail"):
            paras.append([{"t": ev["detail"], "size": 11, "color": LABEL}])
        th = int(1.25 * IN)
        if above:
            line(
                slide,
                ex,
                ay - stem,
                ex,
                ay - int(0.1 * IN),
                GREY_LINE,
                0.75,
                dash=planned,
                name=f"{name}-{i}-stem",
            )
            text(
                slide,
                tx,
                ay - stem - th - int(0.04 * IN),
                tw,
                th,
                paras,
                12,
                col,
                anchor=MSO_ANCHOR.BOTTOM,
                name=f"{name}-{i}-t",
            )
        else:
            line(
                slide,
                ex,
                ay + int(0.1 * IN),
                ex,
                ay + stem,
                GREY_LINE,
                0.75,
                dash=planned,
                name=f"{name}-{i}-stem",
            )
            text(
                slide,
                tx,
                ay + stem + int(0.04 * IN),
                tw,
                th,
                paras,
                12,
                col,
                name=f"{name}-{i}-t",
            )
    return pos


def walk_slides(prs, base, title, sources, events, bx=None, notes=None, **timeline_kw):
    """Walk mode: one slide per event on the same axis — the current event orange with its
    callout, the earlier ones small and grey — so the presenter walks event by event. Each
    event may carry `say`: the short sentence shown as that slide's takeaway (the presenter's
    memory trigger). bx defaults to the content area under the takeaway. Returns the slides."""
    box_ = bx or (X0, Y0 + int(0.6 * IN), X1 - X0, Y1 - Y0 - int(0.6 * IN))

    def draw(s, k):
        ev = events[k - 1]
        if ev.get("say"):
            takeaway(s, ev["say"])
        timeline(s, box_, events, walk=k - 1, **timeline_kw)

    return steps(prs, base, title, sources, len(events), draw, notes)


LIFECYCLE = [
    dict(
        label="Vulnerability exists",
        detail="A flaw in the code. Nobody may know about it yet.",
        side="above",
    ),
    dict(
        label="Exploit built",
        detail="Code that uses the flaw to break in.",
        side="below",
        key=True,
    ),
    dict(
        label="Patch published",
        detail="The vendor releases a fix. The flaw is now public.",
        side="above",
    ),
    dict(
        label="Patch installed",
        detail="The fix reaches your systems. Until then you are exposed.",
        side="below",
    ),
]


# ================================================================ source screenshot
def screenshot(
    slide,
    png,
    bx,
    crop=None,
    highlights=(),
    mat=True,
    name="screenshot",
    align="center",
):
    """A real captured source page (the only non-logo raster a deck may show), cropped to the
    relevant passage and fitted in bx (x, y, w, h), on a light tint mat (no outline), with the
    key phrase(s) marked by translucent orange highlight boxes. No caption and no source text:
    the source goes in the footer like on every slide.

    crop: (left, top, right, bottom) in image pixels (None = whole image). highlights: [(left,
    top, right, bottom)] in image pixels of the ORIGINAL image. align: "center" or "left".
    Returns (picture, to_slide) where to_slide(px, py) maps image pixels to slide EMU."""
    import struct

    with open(png, "rb") as f:
        iw, ih = struct.unpack(">II", f.read(24)[16:24])
    l, t, r, b = crop or (0, 0, iw, ih)
    x, y, w, h = bx
    pad = int(0.1 * IN) if mat else 0
    aw, ah = w - 2 * pad, h - 2 * pad
    scale = min(aw / (r - l), ah / (b - t))
    pw, ph = int((r - l) * scale), int((b - t) * scale)
    px = x + pad + (0 if align == "left" else (aw - pw) // 2)
    py = y + pad + (ah - ph) // 2
    if mat:
        box(
            slide,
            px - pad,
            py - pad,
            pw + 2 * pad,
            ph + 2 * pad,
            TINT,
            name=f"{name}-mat",
        )
    pic = slide.shapes.add_picture(str(png), Emu(px), Emu(py), Emu(pw), Emu(ph))
    pic.crop_left, pic.crop_right = l / iw, 1 - r / iw
    pic.crop_top, pic.crop_bottom = t / ih, 1 - b / ih
    pic.name = name
    dk.USED.add(Path(png))

    def to_slide(qx, qy):
        return int(px + (qx - l) * scale), int(py + (qy - t) * scale)

    for i, (hl, ht, hr, hb) in enumerate(highlights):
        x1, y1 = to_slide(hl, ht)
        x2, y2 = to_slide(hr, hb)
        s = box(slide, x1, y1, x2 - x1, y2 - y1, ORANGE, name=f"{name}-hl-{i}")
        clr = s.fill._xPr.find(qn("a:solidFill")).find(qn("a:srgbClr"))
        a = etree.SubElement(clr, qn("a:alpha"))
        a.set("val", "32000")
    return pic, to_slide


# ================================================================ section transitions
def section_divider(
    prs,
    base,
    modules,
    module_on,
    parts=None,
    part_on=None,
    descriptions=None,
    notes="",
    title="Today",
):
    """The two-level contents slide re-inserted before every sub-section (decided 9 Nov 2026): the
    day's modules big, this module's parts small, the CURRENT module and part navy with white
    text, everything else grey; a callback to where we are. Built on `dk.contents_slide` (no
    "Module NN, in N parts" caption). notes: at most a one-line signpost from the script.
    Returns the slide (caller adds it to the deck order).

    A single-level talk (one module, one agenda) passes its agenda as `modules` and omits
    `parts`: one row of large items, the current one lit. descriptions: one very short line per
    item (what the section covers), set under its name inside the box.

    In a deck, every slide after a contents slide carries that section as a small kicker above
    its title ("02 · Cybersecurity"; added by the deck build)."""
    s = dk.contents_slide(
        prs, base, modules, parts, module_on, part_on, title=title, descriptions=descriptions
    )
    dk.set_notes(s, notes or "")
    return s


# ================================================================ agent grid
def agent_grid_geometry(bx, n, cols=None, legend=False):
    """(cols, rows, cell) an `agent_grid` of n squares takes in bx, without drawing: the layout a
    caller needs to place bubbles or labels first."""
    x, y, w, h = bx
    if legend:
        h = h - int(0.4 * IN)
    if cols is None:
        best = (0, 1)
        for c in range(1, n + 1):
            cell_ = min(w / c, h / math.ceil(n / c))
            if cell_ > best[0]:
                best = (cell_, c)
        cols = best[1]
    rows = math.ceil(n / cols)
    return dict(cols=cols, rows=rows, cell=min(w / cols, h / rows))


def agent_grid(
    slide,
    bx,
    agents,
    colors,
    t=None,
    default="idle",
    cols=None,
    gap=0.2,
    min_size=0.45,
    legend=None,
    bubbles=None,
    name="grid",
    blocks=None,
    total=None,
):
    """Many small native squares, one per agent (the huggingface.wtf grid): each square sized by
    activity, coloured by its state at time step `t`, all in a fixed grid so every build step
    has identical geometry.

    agents: [dict(state=str) or dict(timeline=[(time, state), …] sorted by time), optional
      size (0..1: activity; the square's side scales from min_size to 1 of the cell)]. With
      timeline, the state at t is the last entry with time ≤ t (`default` before the first; t
      None = the final state).
    colors: {state: RGBColor or (RGBColor, texture)}; a state not in colors (e.g. default
      "idle") is drawn GREY. gap: fraction of the cell left empty. cols: fixed column count
      (None = the count that makes the largest square in bx).
    legend: [(kind, colour, text)] drawn under the grid (as `legend_line`; kind "bar" for a
      square swatch); the grid shrinks to leave it room.
    bubbles: [dict(agent=index, text=…, who=optional caption, side="auto"|"left"|"right")]: a
      speech bubble whose tail points at that agent's square, which is ringed in the accent. The
      bubble sits on the side with more room, clamped inside the slide.
    blocks: [(state, share)] instead of `agents`: `total` squares (default 100) split by share, in
    order (a population drawn as shares: 60% one state, 40% another).
    Returns dict(cols, rows, cell, x0, y0, counts={state: n}, center=f(i) → (x, y) EMU).
    `agent_grid_geometry` gives cols/rows/cell before anything is drawn."""
    x, y, w, h = bx
    if blocks:
        tot = total or 100
        agents = [{"state": st} for st, share in blocks for _ in range(round(share * tot))]
    if legend:
        h = h - int(0.4 * IN)
    n = len(agents)
    g = agent_grid_geometry((x, y, w, h), n, cols)
    cols, rows, cell = g["cols"], g["rows"], g["cell"]
    x0 = x + (w - cols * cell) / 2
    y0 = y + (h - rows * cell) / 2
    counts = {}

    def state_of(a):
        if "timeline" not in a:
            return a.get("state", default)
        st = default
        for tt, s_ in a["timeline"]:
            if t is None or tt <= t:
                st = s_
            else:
                break
        return st

    def center(i):
        r, c = divmod(i, cols)
        return int(x0 + (c + 0.5) * cell), int(y0 + (r + 0.5) * cell)

    full = cell * (1 - gap)
    for i, a in enumerate(agents):
        st = state_of(a)
        counts[st] = counts.get(st, 0) + 1
        spec = colors.get(st, GREY)
        col, tex = (spec, None) if isinstance(spec, RGBColor) else spec
        side = full * (
            min_size + (1 - min_size) * max(0.0, min(1.0, a.get("size", 1.0)))
        )
        cx_, cy_ = center(i)
        box(
            slide,
            cx_ - side / 2,
            cy_ - side / 2,
            side,
            side,
            col,
            name=f"{name}-{i}",
            tex=tex,
        )
    if legend:
        legend_line(
            slide,
            x,
            y + h + int(0.15 * IN),
            [tuple(it) for it in legend],
            size=10,
            name=f"{name}-legend",
            max_w=w,
        )
    for j, b in enumerate(bubbles or []):
        speech_bubble(
            slide,
            center(int(b["agent"])),
            b["text"],
            who=b.get("who"),
            ring=cell * (1 - gap),
            side=b.get("side", "auto"),
            name=f"{name}-bubble-{j}",
        )
    return dict(
        cols=cols, rows=rows, cell=cell, x0=x0, y0=y0, counts=counts, center=center
    )


def speech_bubble(
    slide, at, content, who=None, ring=None, side="auto", w=int(3.3 * IN), name="bubble",
    size=None, within=None, translated=False,
):
    """A speech bubble (white, ink outline, rounded) whose tail points at `at` (x, y EMU): what
    one agent or person said, quoted. who: a small caps caption above the words. ring: draw an
    accent ring of this side around the speaker's mark. side: "auto" picks the side of `at` with
    more room. size: type size (default 13, 11.5 for long quotes). within: (x, y, w, h) EMU the
    bubble stays inside (default the content area). translated: a non-verbatim line (a translation
    or paraphrase): shown without quotation marks, in a regular (not italic) face, with a muted
    tag "(translation)" after the speaker caption."""
    ax, ay = at
    wx, wy, ww, wh = within or (X0, Y0, X1 - X0, Y1 - Y0)
    size = size or (13 if len(content) < 90 else 11.5)
    n = text_lines(content, size, w - int(0.36 * IN))
    n = text_lines(content, size, w - int(0.5 * IN))
    h = int((n * size * 1.3 + (14 if who else 0)) * PT) + int(0.42 * IN)
    if side == "auto":
        side = "left" if ax > (X0 + X1) / 2 else "right"
    off = int(0.45 * IN)
    bx_ = ax - off - w if side == "left" else ax + off
    bx_ = max(wx, min(bx_, wx + ww - w))
    by_ = max(wy, min(ay - h - int(0.35 * IN), wy + wh - h))
    if by_ + h > ay - int(0.1 * IN) and ay - h - int(0.35 * IN) < wy:
        by_ = min(ay + int(0.35 * IN), wy + wh - h)
    sh = slide.shapes.add_shape(
        MSO_SHAPE.ROUNDED_RECTANGULAR_CALLOUT,
        Emu(int(bx_)),
        Emu(int(by_)),
        Emu(int(w)),
        Emu(int(h)),
    )
    sh.adjustments[0] = (ax - (bx_ + w / 2)) / w
    sh.adjustments[1] = (ay - (by_ + h / 2)) / h
    sh.fill.solid()
    sh.fill.fore_color.rgb = WHITE
    sh.line.color.rgb = NAVY
    sh.line.width = Pt(1)
    sh.shadow.inherit = False
    dk._drop_style(sh)
    sh.name = name
    pad = int(0.24 * IN)
    ty = by_ + pad
    if who:
        label(slide, bx_ + pad, ty, w - 2 * pad,
              who + ("  (translation)" if translated else ""), SOFT, size=8.5, name=f"{name}-who")
        ty += int(14 * PT)
    text(
        slide,
        bx_ + pad,
        ty,
        w - 2 * pad,
        h - (ty - by_) - pad // 2,
        [[{"t": content if translated else f"“{content}”", "italic": not translated}]],
        size,
        NAVY,
        line=1.12,
        name=f"{name}-text",
    )
    if ring:
        r = int(ring * 1.9)
        o = slide.shapes.add_shape(
            MSO_SHAPE.OVAL, Emu(int(ax - r / 2)), Emu(int(ay - r / 2)), Emu(r), Emu(r)
        )
        o.fill.background()
        o.line.color.rgb = ORANGE
        o.line.width = Pt(2)
        o.shadow.inherit = False
        dk._drop_style(o)
        o.name = f"{name}-ring"
    return sh


# ================================================================ title page
BRAND_DARK = brand.color("dark_ground")  # dark full-bleed grounds
# Speaker, date and event are talk content (talk.yaml), never library defaults.


def _on_dark(pct):
    """White at pct% opacity over the brand Dark (brand: white text at varying opacities)."""
    return RGBColor(*(round(255 * pct / 100 + c * (1 - pct / 100)) for c in BRAND_DARK))


on_dark = _on_dark  # public: white at pct% over the brand dark, for text on dark grounds


def title_slide(
    prs,
    base,
    title,
    module_n=None,
    of=5,
    subtitle=None,
    speaker="",
    when="",
    event="",
    speakers=None,
    kicker=None,
    name="title",
):
    """The module's title page, identical in every deck and styled by the tokens: the
    `brand_dark` full bleed, the official white lockup (unaltered), "MODULE N OF 5", the title
    (display-font), an optional subtitle (body-font), and under a hairline the speaker line and the date
    and event line in white at brand opacities. Sharp corners, no shadows. base: any deck slide
    (its shapes are removed). Returns the slide; the caller sets its notes.

    A single-module talk omits `module_n`; `kicker` then replaces the "Module N of M" label (or
    nothing is drawn). speakers: ["Name · Role", …] for several presenters, set side by side
    under the hairline (name white, role dimmed); it replaces `speaker`."""
    s = dk.duplicate(prs, base)
    for sh in list(s.shapes):
        dk.remove(sh)
    W, H = prs.slide_width, prs.slide_height
    box(s, 0, 0, W, H, BRAND_DARK, name=f"{name}-ground")
    mx = int(0.95 * IN)
    lockup = brand.logo("lockup_white")
    if lockup is not None:
        logo(
            s,
            lockup,
            mx,
            int(0.7 * IN),
            int(0.8 * IN),
            name=f"{name}-lockup",
            navy=False,
        )
    tw = W - 2 * mx
    y = int(2.45 * IN)
    head = f"Module {module_n} of {of}" if module_n is not None else kicker
    if head:
        label(s, mx, y, tw, head, _on_dark(70), size=11, name=f"{name}-module")
    y += int(0.42 * IN)
    n = (
        text_lines(title, 54, tw) + 0
    )  # body-font metrics approximate display-font closely enough
    th = int(n * 54 * 1.18 * PT)
    text(
        s,
        mx,
        y,
        tw,
        th,
        title,
        54,
        WHITE,
        font=DISPLAY,
        line=1.05,
        name=f"{name}-title",
    )
    y += th + int(0.18 * IN)
    # No subtitle on title pages (decided 9 Nov 2026): `subtitle` is accepted and ignored.
    by = int(5.55 * IN)
    rule(s, mx, by, tw, _on_dark(30), 0.75, name=f"{name}-rule")
    occasion = " · ".join(p for p in (when, event) if p)
    if speakers:
        cw = min(int(4.2 * IN), tw // len(speakers))
        for i, sp in enumerate(speakers):
            photo = sp.get("photo") if isinstance(sp, dict) else None
            label_ = (
                f"{sp['name']} · {sp.get('role', '')}" if isinstance(sp, dict) else str(sp)
            )
            who, _, role = label_.partition(" · ")
            lines = [[{"t": who, "size": 14, "color": WHITE}]]
            if role:
                lines.append([{"t": role, "size": 12, "color": _on_dark(70)}])
            tx = mx + i * cw
            if photo:
                portrait(s, photo, tx, by + int(0.16 * IN), int(0.62 * IN), name=f"{name}-face-{i}")
                tx += int(0.78 * IN)
            text(
                s,
                tx,
                by + int(0.2 * IN),
                cw - int(0.2 * IN) - (int(0.78 * IN) if photo else 0),
                int(0.6 * IN),
                lines,
                14,
                WHITE,
                line=1.3,
                name=f"{name}-speaker-{i}",
            )
        if occasion:
            text(
                s,
                mx,
                by + int(0.9 * IN),
                tw,
                int(0.3 * IN),
                occasion,
                12,
                _on_dark(70),
                name=f"{name}-occasion",
            )
        return s
    text(
        s,
        mx,
        by + int(0.2 * IN),
        tw,
        int(0.9 * IN),
        [
            [{"t": speaker, "size": 14, "color": WHITE}],
            [{"t": occasion, "size": 12, "color": _on_dark(70)}],
        ],
        14,
        WHITE,
        line=1.3,
        name=f"{name}-byline",
    )
    return s


def one_thing(
    prs,
    base,
    lead,
    rest,
    kicker="The one thing to remember from this module",
    name="one-thing",
):
    """The module's one-thing statement (and, with another kicker, its closing payoff), identical
    in every deck: brand Dark full bleed, a small kicker, the statement in display-font, white lead +
    orange rest. Returns the slide; the caller sets its notes."""
    s = dk.duplicate(prs, base)
    for sh in list(s.shapes):
        dk.remove(sh)
    W, H = prs.slide_width, prs.slide_height
    box(s, 0, 0, W, H, BRAND_DARK, name=f"{name}-ground")
    mx = int(1.2 * IN)
    tw = W - 2 * mx
    label(
        s, mx, int(2.0 * IN), tw, kicker, _on_dark(70), size=11, name=f"{name}-kicker"
    )
    text(
        s,
        mx,
        int(2.45 * IN),
        tw,
        int(3.0 * IN),
        [[{"t": lead + " ", "color": WHITE}, {"t": rest, "color": ORANGE}]],
        30,
        WHITE,
        font=DISPLAY,
        line=1.12,
        name=f"{name}-statement",
    )
    return s


# ---------------------------------------------------------------- the operation pipeline (9 Nov 2026)
def pipeline(
    slide, box_, steps_, on=None, upto=None, mini=False, tag=None, name="pipeline"
):
    """An operation's steps left to right (e.g. Target, Produce, Disguise, Spread, Persuade) as
    native boxes joined by arrows; the one diagram reused across a module. Muting as `ladder`: with
    `on` set, that step is orange and the others are a pale navy ground with grey text; without
    `on`, every step is navy. mini=True: a thin strip (for the top of a step slide), smaller type.
    steps_: [str] or [dict(title, tag=None)]. tag: optional [str] per step (overrides a dict's tag),
    a small line under each box. upto: steps drawn (builds; None = all). Returns the list of
    (x, w) column positions so a caller can align a grid under the steps."""
    x, y, w, h = (int(v) for v in box_)
    n = len(steps_)
    shown = n if upto is None else upto
    gap = int((0.26 if mini else 0.42) * IN)
    bw = (w - (n - 1) * gap) // n
    bh = int((0.36 if mini else 0.72) * IN)
    size = 10.5 if mini else 14
    cols = []
    for i, st in enumerate(steps_):
        st = st if isinstance(st, dict) else {"title": st}
        sx = x + i * (bw + gap)
        cols.append((sx, bw))
        if i >= shown:
            continue
        lit = on is None or on == i
        if on == i:
            fill, ink, tex = ORANGE, WHITE, None
        elif lit:
            fill, ink, tex = NAVY, WHITE, None
        else:
            fill, ink, tex = NAVY, LABEL, "shade"
        box(slide, sx, y, bw, bh, fill, name=f"{name}-{i}-box", tex=tex)
        runs = [
            {
                "t": f"{i + 1}  ",
                "size": size - 2,
                "color": ink if on == i or on is None else GREY_LINE,
            },
            {"t": st["title"], "bold": True},
        ]
        text(
            slide,
            sx,
            y,
            bw,
            bh,
            [runs],
            size,
            ink,
            align=PP_ALIGN.CENTER,
            anchor=MSO_ANCHOR.MIDDLE,
            name=f"{name}-{i}-title",
        )
        t = (tag[i] if tag and i < len(tag) else None) or st.get("tag")
        if t:
            th = max(0, h - bh - int(0.08 * IN))
            text(
                slide,
                sx,
                y + bh + int(0.08 * IN),
                bw,
                th,
                t,
                9.5 if mini else 12,
                (ORANGE if on == i else NAVY) if lit else GREY_LINE,
                align=PP_ALIGN.CENTER,
                name=f"{name}-{i}-tag",
                line=1.05,
            )
        if i < n - 1 and i + 1 < shown:
            ay = y + bh // 2
            line(
                slide,
                sx + bw + int(0.04 * IN),
                ay,
                sx + bw + gap - int(0.04 * IN),
                ay,
                GREY_LINE,
                1.0 if mini else 1.25,
                arrow=True,
                name=f"{name}-{i}-arrow",
            )
    return cols


# ================================================================ promoted from the Japan pilot (1.6.0)
def _mix(a: RGBColor, b: RGBColor, t: float) -> RGBColor:
    """Linear blend of two colours: t=0 is a, t=1 is b."""
    return RGBColor(*(round(x + (y - x) * t) for x, y in zip(a, b)))


def _luminance(c: RGBColor) -> float:
    def lin(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4

    r, g, b = c
    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)


def ink_on(fill: RGBColor) -> RGBColor:
    """Navy or white, whichever reads better on `fill` (WCAG contrast)."""
    def contrast(a, b):
        la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
        return (la + 0.05) / (lb + 0.05)

    return NAVY if contrast(fill, NAVY) >= contrast(fill, WHITE) else WHITE


def capability_index(
    slide,
    bx,
    points,
    records,
    x_axis,
    y_axis,
    gutter=1.9,
    layout=None,
    name="capability-index",
):
    """A capability-index chart (ECI, bio, cyber in the Japan pilot): every measured system as a
    grey dot, and over them one record step line per class (frontier, open-weight, consumer GPU),
    each labelled in a right-hand gutter.

    points: [(x, y)] all systems (greyed context). records: [dict(name, points=[(x, y)] the
    record-setters in x order, color (default ink), label (default name), extend_to (x value the
    record is held to; default the axis hi))]. x_axis / y_axis as `chart_xy`. gutter: inches
    reserved right of the plot for the labels. Two native charts share one plot area (context
    behind, records in front) because LibreOffice paints every series' markers over every
    series' lines. Returns the front chart's Plot."""
    x, y, w, h = bx
    lay = layout or (0.075, 0.03, 0.905 - gutter * IN / w, 0.86)
    ctx = [dict(name="context", points=[tuple(p) for p in points], color=GREY, size=7)]
    chart_xy(slide, bx, ctx, x_axis, y_axis, layout=lay, name=f"{name}-context")
    hidden = {"grid": False, "line": False, "labels": False}
    ser = []
    default_inks = [NAVY, BLUE, BRAND_GREY]
    for i, r in enumerate(records):
        col = r.get("color") or default_inks[i % len(default_inks)]
        pts = [tuple(p) for p in r["points"]]
        ser.append(dict(name=r["name"], points=pts, color=col, step=True, width=2.5,
                        extend_to=r.get("extend_to", x_axis.get("hi")), marker=None))
        ser.append(dict(name=r["name"] + " records", points=pts, color=col, marker="circle", size=8))
    plot = chart_xy(
        slide, bx, ser, {**x_axis, **hidden}, {**y_axis, **hidden}, layout=lay, name=name
    )
    ends = [
        (r["points"][-1][1], r.get("label", r["name"]),
         r.get("color") or default_inks[i % len(default_inks)])
        for i, r in enumerate(records)
    ]
    gutter_labels(slide, plot, ends, name=f"{name}-label")
    return plot


def waffle(
    slide,
    bx,
    total,
    count,
    cols=None,
    headline=None,
    caption=None,
    gap=0.2,
    upto=None,
    name="waffle",
):
    """A unit grid ("16 of 285"): `total` equal squares, the first `count` in the accent, the
    rest in the context grey, in a fixed grid so every build has the same geometry. cols: fixed
    column count (None = the count that makes the largest square). headline / caption: a display
    figure ("16 of 285") and a line under it, in a column right of the grid. upto: builds: 1 draws
    the grey grid only, 2 and later add the accent squares and the headline."""
    x, y, w, h = (int(v) for v in bx)
    side = int(3.4 * IN) if (headline or caption) else 0
    gw = w - side - (int(0.4 * IN) if side else 0)
    best = None
    for c in ([cols] if cols else range(1, total + 1)):
        r = -(-total // c)
        cell = min(gw / c, h / r)
        if best is None or cell > best[0]:
            best = (cell, c, r)
    cell, c, r = best
    sq = cell * (1 - gap)
    gx = x + (gw - cell * c) / 2
    gy = y + (h - cell * r) / 2
    shown = upto is None or upto >= 2
    for i in range(total):
        col = ORANGE if shown and i < count else GREY
        box(
            slide,
            gx + (i % c) * cell + (cell - sq) / 2,
            gy + (i // c) * cell + (cell - sq) / 2,
            sq,
            sq,
            col,
            name=f"{name}-{i}",
        )
    if side and shown:
        tx = x + w - side
        if headline:
            text(slide, tx, y + int(h * 0.3), side, int(0.9 * IN), headline, 44, NAVY,
                 font=DISPLAY, anchor=MSO_ANCHOR.BOTTOM, name=f"{name}-headline")
        if caption:
            n = text_lines(caption, 14, side)
            text(slide, tx, y + int(h * 0.3) + int(1.0 * IN), side,
                 int(n * 14 * 1.3 * PT), caption, 14, LABEL, name=f"{name}-caption")
    return dict(cols=c, rows=r, cell=int(cell))


def score_table(
    slide,
    bx,
    columns,
    rows,
    scale=None,
    mid=None,
    fmt="{:g}",
    providers=None,
    label_w=2.6,
    upto=None,
    name="score-table",
    ramp="smooth",
    bands=4,
    color=None,
):
    """A heat / score table (the Code of Practice tracker): one row per item, one column per
    party, each cell filled on a ramp by its value with the text colour chosen for contrast.

    columns: [str] headers. providers: optional [provider name | None] per column; the provider's
    logo then stands above the header. rows: [[label, value, value, ...]]; a value is a number, or
    None for an empty cell ("-"). scale: [lo, hi] of the ramp (default the data range). mid: a
    value that is the ramp's neutral centre: cells below it blend toward the accent, above it
    toward the brand blue (a diverging table); without it the ramp runs from the pale tint to the
    brand blue. ramp: "smooth" (default) or "bands": the value is quantised into `bands` equal
    steps of intensity, so a reader can match a cell to a legend step. color: the ramp's strong end
    (default the brand blue). fmt: format of a number. label_w: inches for the row labels. upto: rows drawn."""
    x, y, w, h = (int(v) for v in bx)
    vals = [v for r in rows for v in r[1:] if v is not None]
    lo, hi = scale if scale else (min(vals), max(vals))
    lo, hi = float(lo), float(hi)
    ncol = len(columns)
    lw = int(label_w * IN)
    cw = (w - lw) // ncol
    head_h = int((0.85 if providers else 0.5) * IN)
    row_h = min(int(0.5 * IN), (h - head_h) // max(len(rows), 1))
    strong = color or BLUE
    pale = tint(strong, 12)

    def level(t):
        t = max(0.0, min(1.0, t))
        if ramp == "bands":
            k = max(1, int(bands))
            return min(k - 1, int(t * k)) / (k - 1) if k > 1 else 1.0
        return t

    def fill(v):
        if mid is None:
            t = 0 if hi == lo else (v - lo) / (hi - lo)
            return _mix(pale, strong, level(t))
        if v < mid:
            return _mix(WHITE, ORANGE, level((mid - v) / max(mid - lo, 1e-9)))
        return _mix(WHITE, strong, level((v - mid) / max(hi - mid, 1e-9)))

    for j, col in enumerate(columns):
        cx_ = x + lw + j * cw
        prov = providers[j] if providers and j < len(providers) else None
        lg = provider_logo(prov) if prov else None
        if lg:
            logo(slide, lg, cx_ + (cw - int(0.3 * IN)) // 2, y + int(0.04 * IN),
                 name=f"{name}-head-{j}-logo", role="label")
        text(slide, cx_, y + head_h - int(0.4 * IN), cw, int(0.36 * IN), col, 10.5, NAVY,
             bold=True, align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.BOTTOM, name=f"{name}-head-{j}")
    rule(slide, x, y + head_h, w, GREY_LINE, name=f"{name}-head-rule")
    shown = rows if upto is None else rows[:upto]
    pad = int(0.03 * IN)
    for i, r in enumerate(shown):
        ry = y + head_h + i * row_h
        text(slide, x, ry, lw - int(0.1 * IN), row_h, r[0], 12, NAVY,
             anchor=MSO_ANCHOR.MIDDLE, name=f"{name}-row-{i}")
        for j, v in enumerate(r[1:1 + ncol]):
            cx_ = x + lw + j * cw
            if v is None:
                text(slide, cx_, ry, cw, row_h, "-", 12, MUTED, align=PP_ALIGN.CENTER,
                     anchor=MSO_ANCHOR.MIDDLE, name=f"{name}-{i}-{j}")
                continue
            f_ = fill(float(v))
            box(slide, cx_ + pad, ry + pad, cw - 2 * pad, row_h - 2 * pad, f_,
                name=f"{name}-{i}-{j}-cell")
            text(slide, cx_, ry, cw, row_h, fmt.format(v), 12, ink_on(f_), bold=True,
                 align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE, name=f"{name}-{i}-{j}")
    return dict(col_w=cw, row_h=row_h)


def defense_in_depth(slide, bx, layers, threats, upto=None, name="defense"):
    """Swiss-cheese defence in depth: slices (layers of protection) across the slide and one
    arrow per threat type running through them. Each layer blocks the threats it names (its
    arrows stop at it with a bar); every other arrow passes through a hole; an arrow that clears
    every layer drawn so far ends in the accent (it got through).

    layers: [dict(name, blocks=[threat index | threat name])]. threats: [str]. upto: layers
    drawn (builds: each build adds a layer and the arrows react)."""
    x, y, w, h = (int(v) for v in bx)
    n, m = len(layers), len(threats)
    shown = n if upto is None else upto
    tw = int(2.0 * IN)
    cap_h = int(0.7 * IN)
    top = y
    sh = h - cap_h
    sw = int(0.55 * IN)
    lead, tail = int(0.9 * IN), int(1.3 * IN)  # run-up before the first layer, exit after the last
    area = w - tw - lead - tail
    step = (area - sw) / max(n - 1, 1) if n > 1 else 0
    lx = [x + tw + lead + int(i * step) for i in range(n)]
    ys = [top + int((j + 0.5) * sh / m) for j in range(m)]
    names = [str(t) for t in threats]

    def blocked(layer, j):
        return any(b == j or b == names[j] for b in layer.get("blocks", []))

    for j, t in enumerate(threats):
        text(slide, x, ys[j] - int(0.2 * IN), tw - int(0.15 * IN), int(0.4 * IN), t, 12.5, NAVY,
             bold=True, anchor=MSO_ANCHOR.MIDDLE, name=f"{name}-threat-{j}")
    for i, ly in enumerate(layers[:shown]):
        box(slide, lx[i], top, sw, sh, tint(NAVY, 22), name=f"{name}-layer-{i}",
            shape=MSO_SHAPE.ROUNDED_RECTANGLE)
        for j in range(m):
            if not blocked(ly, j):
                d = int(0.3 * IN)
                box(slide, lx[i] + (sw - d) // 2, ys[j] - d // 2, d, d, BG,
                    name=f"{name}-hole-{i}-{j}", shape=MSO_SHAPE.OVAL)
        nl = text_lines(ly["name"], 11, int(1.5 * IN))
        text(slide, lx[i] + sw // 2 - int(0.75 * IN), top + sh + int(0.1 * IN), int(1.5 * IN),
             int(nl * 11 * 1.3 * PT), ly["name"], 11, LABEL, align=PP_ALIGN.CENTER,
             name=f"{name}-layer-{i}-name")
    start = x + tw
    for j in range(m):
        stop = None
        for i, ly in enumerate(layers[:shown]):
            if blocked(ly, j):
                stop = i
                break
        if stop is not None:
            ex = lx[stop] - int(0.04 * IN)
            line(slide, start, ys[j], ex, ys[j], NAVY, 2.0, name=f"{name}-arrow-{j}")
            line(slide, ex, ys[j] - int(0.14 * IN), ex, ys[j] + int(0.14 * IN), NAVY, 3.0,
                 name=f"{name}-stop-{j}")
        else:
            line(slide, start, ys[j], x + w, ys[j], ORANGE, 2.0, arrow=True,
                 name=f"{name}-arrow-{j}")
    return dict(layer_x=lx, threat_y=ys)


# ================================================================ promoted from the Japan pilot (1.7.0)
def big_number(slide, bx, number, statement, detail=None, dark=True, name="big-number"):
    """A big-number block: a numeral (display font, shrunk to fit one line) and the statement it
    carries, on a dark ground (or the ink tint when dark=False). detail: one muted line under the
    statement. Fills bx."""
    x, y, w, h = (int(v) for v in bx)
    ground = BRAND_DARK if dark else TINT
    ink, soft = (WHITE, on_dark(70)) if dark else (NAVY, LABEL)
    box(slide, x, y, w, h, ground, name=f"{name}-ground")
    pad = int(0.5 * IN)
    nh = int(h * 0.45)
    text(slide, x + pad, y + int(h * 0.12), w - 2 * pad, nh, number, 96, ORANGE if dark else NAVY,
         font=DISPLAY, anchor=MSO_ANCHOR.BOTTOM, name=f"{name}-number", fit=True)
    ty = y + int(h * 0.12) + nh + int(0.2 * IN)
    n = text_lines(statement, 24, w - 2 * pad)
    sh_ = int(n * 24 * 1.25 * PT)
    text(slide, x + pad, ty, w - 2 * pad, sh_, statement, 24, ink, name=f"{name}-statement")
    if detail:
        text(slide, x + pad, ty + sh_ + int(0.15 * IN), w - 2 * pad, int(0.5 * IN), detail, 13, soft,
             name=f"{name}-detail")


def ladder_focus(slide, bx, rungs, lit=None, upto=None, name="ladder"):
    """A staircase / ladder with one rung in focus: rungs rise left to right (each a step block
    with its label); the lit rung is orange, the others pale; the lit rung's `detail` is set large
    beside the stairs. rungs: [str | dict(label, detail=None, head=None)]. lit: index of the lit
    rung; upto (builds): build k lights rung k-1. Geometry is the same at every build."""
    x, y, w, h = (int(v) for v in bx)
    rs = [r if isinstance(r, dict) else {"label": r} for r in rungs]
    n = len(rs)
    if upto is not None:
        lit = upto - 1
    sw = int(w * 0.52)
    gap = int(0.08 * IN)
    cw = (sw - (n - 1) * gap) // n
    for i, r in enumerate(rs):
        rh = int(h * (0.25 + 0.75 * (i + 1) / n))
        on = i == lit
        bxx = x + i * (cw + gap)
        box(slide, bxx, y + h - rh, cw, rh, ORANGE if on else tint(NAVY, 14),
            name=f"{name}-{i}-step")
        text(slide, bxx + int(0.08 * IN), y + h - rh + int(0.08 * IN), cw - int(0.16 * IN),
             int(0.9 * IN), r["label"], 12, WHITE if on else LABEL, bold=True,
             name=f"{name}-{i}-label")
    if lit is not None and 0 <= lit < n:
        r = rs[lit]
        tx = x + sw + int(0.5 * IN)
        tw = w - sw - int(0.5 * IN)
        yy = y + int(0.1 * IN)
        if r.get("head"):
            label(slide, tx, yy, tw, r["head"], ORANGE, name=f"{name}-head")
            yy += int(0.4 * IN)
        if r.get("detail"):
            nl = text_lines(r["detail"], 24, tw)
            text(slide, tx, yy, tw, int(nl * 24 * 1.3 * PT), r["detail"], 24, NAVY,
                 name=f"{name}-detail")
    return dict(step_w=cw)


def race_lanes(slide, bx, lanes, ticks, lo, hi, targets=None, window=None, upto=None,
               label_w=2.0, name="race"):
    """Race lanes on a log-time axis (attacker and defender rows): each lane is a bar from
    `start` to `end` (times in one unit, on a log scale lo..hi) with its label at the left.
    lanes: [dict(name, start, end, color=None, text=None)]; ticks: [(value, label)] on the axis;
    targets: [(value, label)] dashed vertical markers; window: dict(from, to, label=None) a shaded
    region over the lanes (e.g. the time the defender has). upto: lanes drawn (builds)."""
    x, y, w, h = (int(v) for v in bx)
    lw = int(label_w * IN)
    px, pw = x + lw, w - lw - int(0.2 * IN)
    axis_h = int(0.55 * IN)
    ph = h - axis_h

    def fx(v):
        return int(px + pw * (math.log(v) - math.log(lo)) / (math.log(hi) - math.log(lo)))

    if window:
        a, b = fx(window["from"]), fx(window["to"])
        box(slide, a, y, b - a, ph, TINT_ORANGE, name=f"{name}-window", tex="shade")
        if window.get("label"):
            label(slide, a, y + ph - int(0.3 * IN), b - a, window["label"], ORANGE,
                  name=f"{name}-window-label")
    for k, (v, lab) in enumerate(ticks):
        line(slide, fx(v), y, fx(v), y + ph, GRID, 0.75, dash="dot", name=f"{name}-tick-{k}")
        text(slide, fx(v) - int(0.6 * IN), y + ph + int(0.08 * IN), int(1.2 * IN), int(0.3 * IN),
             lab, 10, LABEL, align=PP_ALIGN.CENTER, name=f"{name}-tick-{k}-l")
    rule(slide, px, y + ph, pw, GREY_LINE, name=f"{name}-axis")
    shown = lanes if upto is None else lanes[:upto]
    lh = ph // max(len(lanes), 1)
    for i, ln in enumerate(shown):
        cy = y + i * lh
        text(slide, x, cy, lw - int(0.15 * IN), lh, ln["name"], 13, NAVY, bold=True,
             anchor=MSO_ANCHOR.MIDDLE, name=f"{name}-{i}-name")
        a, b = fx(ln["start"]), fx(ln["end"])
        bh = int(lh * 0.42)
        box(slide, a, cy + (lh - bh) // 2, max(b - a, int(0.04 * IN)), bh, ln.get("color") or NAVY,
            name=f"{name}-{i}-bar")
        if ln.get("text"):
            text(slide, b + int(0.1 * IN), cy, int(2.0 * IN), lh, ln["text"], 11, LABEL,
                 anchor=MSO_ANCHOR.MIDDLE, name=f"{name}-{i}-text")
    for k, (v, lab) in enumerate(targets or []):
        line(slide, fx(v), y, fx(v), y + ph, ORANGE, 1.5, dash="dash", name=f"{name}-target-{k}")
        label(slide, fx(v) + int(0.06 * IN), y, int(1.6 * IN), lab, ORANGE, name=f"{name}-target-{k}-l")
    return dict(x=fx)


def number_line_stat(slide, bx, lo, hi, at, caption=None, marks=None, display=None,
                     name="numberline"):
    """A number-line stat: one value (`at`) as a dot on a line from lo to hi, its figure large above,
    optional marks [(value, label)] under the line for reference points. display: the figure's
    text (default `at`)."""
    x, y, w, h = (int(v) for v in bx)
    fig = display if display is not None else f"{at:g}"
    text(slide, x, y, w, int(1.0 * IN), fig, 54, ORANGE, font=DISPLAY, anchor=MSO_ANCHOR.BOTTOM,
         name=f"{name}-figure", fit=True)
    ly = y + int(1.6 * IN)

    def fx(v):
        return int(x + (w * (v - lo) / (hi - lo)))

    rule(slide, x, ly, w, GREY_LINE, 2.0, name=f"{name}-line")
    for k, v in enumerate((lo, hi)):
        line(slide, fx(v), ly - int(0.1 * IN), fx(v), ly + int(0.1 * IN), GREY_LINE, 1.5,
             name=f"{name}-end-{k}")
    text(slide, x, ly + int(0.16 * IN), int(1.2 * IN), int(0.3 * IN), f"{lo:g}", 11, LABEL,
         name=f"{name}-lo")
    text(slide, x + w - int(1.2 * IN), ly + int(0.16 * IN), int(1.2 * IN), int(0.3 * IN), f"{hi:g}",
         11, LABEL, align=PP_ALIGN.RIGHT, name=f"{name}-hi")
    for k, (v, lab) in enumerate(marks or []):
        line(slide, fx(v), ly - int(0.08 * IN), fx(v), ly + int(0.08 * IN), NAVY, 1.5,
             name=f"{name}-mark-{k}")
        text(slide, fx(v) - int(0.8 * IN), ly + int(0.5 * IN), int(1.6 * IN), int(0.5 * IN), lab, 11,
             NAVY, align=PP_ALIGN.CENTER, name=f"{name}-mark-{k}-l")
    dot(slide, fx(at), ly, int(0.3 * IN), ORANGE, name=f"{name}-dot")
    if caption:
        n = text_lines(caption, 14, w)
        text(slide, x, y + h - int(n * 14 * 1.3 * PT), w, int(n * 14 * 1.3 * PT), caption, 14,
             LABEL, name=f"{name}-caption")


def icon_dot(slide, cx, cy, d, kind="check", color=NAVY, name="icon-dot"):
    """A round icon mark centred on (cx, cy), diameter d: kind "check" (a tick) or "question"
    (a question mark), white glyph on `color`. For tables and lists where a cell is yes / unknown."""
    dot(slide, cx, cy, d, color, name=name)
    glyph = {"check": "✓", "question": "?"}[kind]
    text(slide, cx - d, cy - d // 2, 2 * d, d, glyph, max(8, d / PT * 0.62), WHITE, bold=True,
         align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE, name=f"{name}-glyph")


def closing_slide(prs, base, headline, lines=None, contact=None, photo=None, qr=None,
                  qr_caption=None, name="closing"):
    """The closing / call-to-action page: the brand dark full bleed, a display headline, a few
    lines (what to do next), a contact line under a hairline, an optional photograph (right, full
    height) and an optional QR code with a caption. photo / qr: image files in src/. Returns
    the slide; the caller sets its notes."""
    s = dk.duplicate(prs, base)
    for sh in list(s.shapes):
        dk.remove(sh)
    W, H = prs.slide_width, prs.slide_height
    box(s, 0, 0, W, H, BRAND_DARK, name=f"{name}-ground")
    mx = int(0.95 * IN)
    right = W - (int(4.4 * IN) if photo else 0)
    if photo:
        pic = picture(s, photo, W - int(4.4 * IN), 0, h=H, name=f"{name}-photo")
        if pic.width > int(4.4 * IN):  # crop to the column rather than overflow
            over = (pic.width - int(4.4 * IN)) / pic.width
            pic.crop_left = pic.crop_right = over / 2
            pic.width = int(4.4 * IN)
    tw = right - mx - int(0.5 * IN)
    lockup = brand.logo("lockup_white")
    if lockup is not None:
        logo(s, lockup, mx, int(0.7 * IN), int(0.8 * IN), name=f"{name}-lockup", navy=False)
    y = int(2.0 * IN)
    n = text_lines(headline, 48, tw)
    th = int(n * 48 * 1.18 * PT)
    text(s, mx, y, tw, th, headline, 48, WHITE, font=DISPLAY, line=1.05, name=f"{name}-headline")
    y += th + int(0.3 * IN)
    for i, ln in enumerate(lines or []):
        k = text_lines(ln, 18, tw)
        lh = int(k * 18 * 1.3 * PT)
        text(s, mx, y, tw, lh, ln, 18, on_dark(85), name=f"{name}-line-{i}")
        y += lh + int(0.12 * IN)
    by = int(5.55 * IN)
    rule(s, mx, by, tw, on_dark(30), 0.75, name=f"{name}-rule")
    if contact:
        text(s, mx, by + int(0.2 * IN), tw - int(1.6 * IN), int(0.6 * IN), contact, 14, WHITE,
             name=f"{name}-contact")
    if qr:
        q = int(1.25 * IN)
        box(s, right - q - int(0.5 * IN), by - q - int(0.2 * IN), q, q, WHITE, name=f"{name}-qr-ground")
        picture(s, qr, right - q - int(0.5 * IN) + int(0.06 * IN), by - q - int(0.2 * IN) + int(0.06 * IN),
                w=q - int(0.12 * IN), name=f"{name}-qr")
        if qr_caption:
            text(s, right - q - int(0.5 * IN), by + int(0.2 * IN) - int(0.12 * IN), q, int(0.4 * IN),
                 qr_caption, 10, on_dark(70), align=PP_ALIGN.CENTER, name=f"{name}-qr-caption")
    return s


# ================================================================ lecture-room components (1.9.0)
# New in 1.9.0, drawn at the ROOM type scale (16 pt and up) from the first release: the diagrams a
# framing talk needs and the builders of the INALCO talk had to hand-draw.
def quote_pair(slide, bx, quotes, contrast=None, kicker=None, upto=None, name="quote-pair", size=None):
    """Two quotes side by side in the quote-slide treatment: a ruled caps head, a large glyph, the
    quote (the `quote` role: display italics), one attribution line. quotes: [{head, text, who}]
    (two). contrast: an optional contrast line above them, [plain, accent] (`statement` role; the
    accent part orange); kicker: a small grey line under the lead ("Where European rules draw the
    line"). upto: quotes drawn (builds). size: "standard" | "room" | None (the deck's scale)."""
    x, y, w, h = bx
    if len(quotes) != 2:
        raise ValueError(f"quote_pair takes exactly two quotes, not {len(quotes)}")
    q_pt, st_pt, k_pt = _tp("quote", size), _tp("statement", size), _tp("kicker", size)
    c_pt, w_pt = _tp("caption", size), _tp("body_small", size)
    gap = int(0.6 * IN)
    cw = (w - gap) // 2
    if contrast:
        plain, accent = (contrast, "") if isinstance(contrast, str) else contrast
        text(slide, x, y, w, int(0.9 * IN), [[{"t": plain.rstrip() + " ", "color": NAVY},
                                              {"t": accent, "color": ORANGE}]], st_pt, NAVY,
             font=DISPLAY, line=1.05, name=f"{name}-contrast")
        y += int(1.1 * IN)
    if kicker:
        text(slide, x, y, w, int(0.35 * IN), kicker, k_pt, LABEL, name=f"{name}-kicker")
        y += int(0.5 * IN)
    tw = cw - int(0.6 * IN)
    lines = max(text_lines(q["text"], q_pt, tw) for q in quotes)
    body_h = int(lines * q_pt * 1.25 * PT)  # both quotes get the taller one's room, so the
    who_y = y + int(0.5 * IN) + body_h + int(0.25 * IN)  # attributions line up
    for i, q in enumerate(quotes[: upto or 2]):
        qx = x + i * (cw + gap)
        rule(slide, qx, y, cw, NAVY, 2.0, name=f"{name}-{i}-rule")
        label(slide, qx, y + int(0.1 * IN), cw, q["head"], NAVY, size=c_pt, name=f"{name}-{i}-head")
        text(slide, qx - int(0.05 * IN), y + int(0.25 * IN), int(0.8 * IN), int(1.0 * IN), "“",
             q_pt * 4, SOFT, font=DISPLAY, name=f"{name}-{i}-glyph")
        text(slide, qx + int(0.6 * IN), y + int(0.5 * IN), cw - int(0.6 * IN), body_h,
             [[{"t": q["text"], "italic": True}]], q_pt, NAVY, font=DISPLAY, line=1.1,
             name=f"{name}-{i}-text")
        text(slide, qx + int(0.6 * IN), who_y, cw - int(0.6 * IN),
             int(0.55 * IN), q["who"], w_pt, LABEL, line=1.05, name=f"{name}-{i}-who")


def numbered_rows(slide, bx, rows, foot=None, upto=None, name="rows", size=None):
    """Numbered rows, each a head and a line: 01, 02… in the brand blue (`numeral`), a `heading`
    head, a grey `body` line, hairlines between. rows: [{head, text}] or [(head, text)]. foot:
    optional [[head, body], …] set in columns under a navy rule (reach, trust…). upto: rows drawn
    (a build per row). size: "standard" | "room" | None (the deck's scale)."""
    x, y, w, h = bx
    n_pt, h_pt, b_pt = _tp("numeral", size), _tp("heading", size), _tp("body", size)
    n = len(rows)
    foot_h = int(1.3 * IN) if foot else 0
    pitch = min(int(0.95 * IN), (h - foot_h) // max(1, n))
    for i, r in enumerate(rows[: upto or n]):
        head, body = (r["head"], r["text"]) if isinstance(r, dict) else (r[0], r[1])
        yy = y + i * pitch
        if i:
            rule(slide, x, yy - int(0.06 * IN), w, name=f"{name}-{i}-rule")
        text(slide, x, yy + int(0.06 * IN), int(0.6 * IN), int(0.5 * IN), f"{i + 1:02d}", n_pt, BLUE,
             font=DISPLAY, name=f"{name}-{i}-n")
        text(slide, x + int(0.8 * IN), yy + int(0.04 * IN), int(3.7 * IN), int(0.6 * IN), head, h_pt,
             NAVY, font=DISPLAY, name=f"{name}-{i}-head")
        text(slide, x + int(4.7 * IN), yy + int(0.08 * IN), w - int(4.7 * IN), pitch - int(0.12 * IN),
             body, b_pt, LABEL, line=1.08, name=f"{name}-{i}-text")
    if foot and (upto is None or upto >= n):
        yb = y + n * pitch + int(0.2 * IN)
        rule(slide, x, yb, w, NAVY, 2.0, name=f"{name}-foot-rule")
        gap = int(0.5 * IN)
        cw = (w - (len(foot) - 1) * gap) // len(foot)
        for j, (head, body) in enumerate(foot):
            text(slide, x + j * (cw + gap), yb + int(0.15 * IN), cw, int(1.0 * IN),
                 [[{"t": head + "  ", "bold": True, "color": NAVY}, {"t": body}]], b_pt, NAVY,
                 line=1.1, name=f"{name}-foot-{j}")


def grouped_columns(slide, bx, groups, upto=None, foot=None, name="groups", size=None):
    """N titled columns of numbered items; the numbers run on across the columns (1-10 over four
    groups). groups: [{head, items: [str]}]; one column per build step (`upto` = columns drawn).
    Heads are `caption` caps over a 3 pt navy rule, items `body` with a `numeral` blue number. foot:
    an optional line under the columns (`kicker`, grey). size: "standard" | "room" | None."""
    x, y, w, h = bx
    c_pt, n_pt, b_pt, f_pt = _tp("caption", size), _tp("numeral", size), _tp("body", size), _tp("kicker", size)
    n = len(groups)
    gap = int(0.4 * IN)
    cw = (w - (n - 1) * gap) // n
    most = max(len(g["items"]) for g in groups)
    foot_h = int(0.45 * IN) if foot else 0
    pitch = min(int(1.1 * IN), (h - int(0.6 * IN) - foot_h) // max(1, most))
    count = 0
    for g, grp in enumerate(groups):
        first = count
        count += len(grp["items"])
        if g >= (upto or n):
            continue
        gx = x + g * (cw + gap)
        label(slide, gx, y, cw, grp["head"], NAVY, size=c_pt, name=f"{name}-{g}-head")
        rule(slide, gx, y + int(0.35 * IN), cw, NAVY, 3.0, name=f"{name}-{g}-rule")
        yy = y + int(0.6 * IN)
        for j, it in enumerate(grp["items"]):
            text(slide, gx, yy, int(0.55 * IN), int(0.5 * IN), f"{first + j + 1}", n_pt, BLUE,
                 font=DISPLAY, name=f"{name}-{g}-{j}-n")
            text(slide, gx + int(0.55 * IN), yy + int(0.03 * IN), cw - int(0.55 * IN),
                 pitch - int(0.05 * IN), it, b_pt, NAVY, line=1.08, name=f"{name}-{g}-{j}-t")
            yy += pitch
    if foot:
        text(slide, x, y + h - foot_h, w, int(0.4 * IN), foot, f_pt, LABEL, name=f"{name}-foot")


def continuum(slide, bx, left, right, marks=None, middle=None, upto=None, name="continuum", size=None):
    """A line with two labelled ends and marks between: an arrow, a dot at each end, the ends'
    head (`heading`) and sub line (`body`) under them, small ringed marks along the line.
    left / right: {head, sub}; marks: [[position 0..1, label]] (labels above the line, `body_small`);
    middle: a centred orange line above the line (`body`, bold). upto: 1 = the line and its ends,
    k >= 2 = also the first k-1 marks and the middle line. size: "standard" | "room" | None."""
    x, y, w, h = bx
    h_pt, b_pt, m_pt = _tp("heading", size), _tp("body", size), _tp("body_small", size)
    ly = y + int(h * 0.45)
    xa, xb = x + int(0.2 * IN), x + w - int(0.2 * IN)
    line(slide, xa, ly, xb, ly, GREY_LINE, 2.5, arrow=True, name=f"{name}-line")
    dot(slide, xa, ly, int(0.22 * IN), NAVY, name=f"{name}-dot-left")
    dot(slide, xb - int(0.15 * IN), ly, int(0.22 * IN), NAVY, name=f"{name}-dot-right")
    half = int(4.6 * IN)
    for side, (ex, al, spec) in enumerate(((x, PP_ALIGN.LEFT, left), (x + w - half, PP_ALIGN.RIGHT, right))):
        text(slide, ex, ly + int(0.3 * IN), half, int(0.45 * IN), spec["head"], h_pt, NAVY,
             font=DISPLAY, align=al, name=f"{name}-end-{side}-head")
        if spec.get("sub"):
            text(slide, ex, ly + int(0.8 * IN), half, int(0.7 * IN), spec["sub"], b_pt, LABEL,
                 align=al, line=1.1, name=f"{name}-end-{side}-sub")
    if upto is not None and upto < 2:
        return
    shown = marks or []
    if upto is not None:
        shown = shown[: upto - 1]
    for i, (pos, lab) in enumerate(shown):
        mx = int(xa + (xb - xa) * pos)
        box(slide, mx - int(0.09 * IN), ly - int(0.09 * IN), int(0.18 * IN), int(0.18 * IN), BG,
            shape=MSO_SHAPE.OVAL, outline=NAVY, weight=2.0, name=f"{name}-mark-{i}")
        text(slide, mx - int(1.2 * IN), ly - int(0.5 * IN), int(2.4 * IN), int(0.32 * IN), lab, m_pt,
             NAVY, align=PP_ALIGN.CENTER, name=f"{name}-mark-{i}-label")
    if middle:
        text(slide, x + (w - int(4.0 * IN)) // 2, ly - int(0.95 * IN), int(4.0 * IN), int(0.4 * IN),
             middle, b_pt, ORANGE, bold=True, align=PP_ALIGN.CENTER, name=f"{name}-middle")


def equation(slide, bx, terms, result=None, ops=None, hot=None, upto=None, name="equation", size=None):
    """An equation as boxes: A × B → C, each a tinted box with a `heading` head and an optional
    `body` sub line, joined by operator glyphs (twice the `numeral` size). size: "standard" | "room". terms: [str | {head, sub}];
    result: the last box (same shapes). ops: one glyph per gap (default × between terms and → before
    the result). hot: the index of the one box set in the accent colour (the result is
    len(terms)). upto: boxes drawn, each with the operator before it."""
    x, y, w, h = bx
    h_pt, b_pt, op_pt = _tp("heading", size), _tp("body", size), _tp("numeral", size) * 1.8
    items = list(terms) + ([result] if result is not None else [])
    n = len(items)
    if n < 2:
        raise ValueError("equation needs at least two boxes (terms, plus an optional result)")
    ops = list(ops) if ops is not None else ["×"] * (len(terms) - 1) + (["→"] if result is not None else [])
    if len(ops) != n - 1:
        raise ValueError(f"equation: {n} boxes need {n - 1} operators, got {len(ops)}")
    opw = int(0.8 * IN)
    bw = (w - (n - 1) * opw) // n
    bh = min(h, int(2.2 * IN))
    y += (h - bh) // 3  # a little above the middle of its box
    for i, it in enumerate(items[: upto or n]):
        head, sub = (it, None) if isinstance(it, str) else (it["head"], it.get("sub"))
        bx_ = x + i * (bw + opw)
        lit = hot == i
        fill = ORANGE if lit else TINT
        ink = ink_on(ORANGE) if lit else NAVY
        box(slide, bx_, y, bw, bh, fill, name=f"{name}-{i}-box")
        paras = [[{"t": head, "size": h_pt, "font": DISPLAY, "color": ink}]]
        if sub:
            paras.append([{"t": sub, "size": b_pt, "color": ink if lit else LABEL}])
        text(slide, bx_ + int(0.2 * IN), y, bw - int(0.4 * IN), bh, paras, h_pt, ink,
             anchor=MSO_ANCHOR.MIDDLE, align=PP_ALIGN.CENTER, line=1.1, name=f"{name}-{i}-text")
        if i:
            text(slide, bx_ - opw, y, opw, bh, ops[i - 1], op_pt, MUTED, font=DISPLAY,
                 align=PP_ALIGN.CENTER, anchor=MSO_ANCHOR.MIDDLE, name=f"{name}-{i}-op")


# ================================================================ slide patterns (1.10.0, task 0039)
from .patterns import (  # noqa: E402,F401  (re-exported: the catalogue reads components.<name>)
    LAYOUTS,
    agenda,
    contents,
    cycle,
    funnel,
    grid_cells,
    layout_grid,
    map_regions,
    process_flow,
    progress_ring,
    progress_strip,
    pyramid,
    section_break,
    table,
    term_rows,
    zones,
)
