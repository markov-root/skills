"""Source formatting and native source footers."""

from __future__ import annotations

from datetime import date
from pptx.enum.text import MSO_ANCHOR

from . import kit as dk
from .component_primitives import NOTES, _swatch, line, text
from .component_theme import FOOTER, GREY_LINE, IN, MUTED, PT, _tp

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

SOURCES_LABEL = "Sources"
SOURCE_CELLS = 4  # the footer grid: at least four equidistant cells, so positions repeat slide to slide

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
