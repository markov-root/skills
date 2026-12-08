"""Slide patterns rebuilt natively in the brand tokens (task 0039, components 1.10.0).

The maintainer's Minimalist Marketing template (repo task 0009) was studied for its *patterns*, not
its look: where things sit on a slide, an outline with the current item lit, dark and light
section breaks, a map, and the infographic primitives (funnel, pyramid, cycle, progress rings,
process flows, tables). Every shape here is drawn from scratch with the library's own primitives
and palette roles; nothing is copied from the template, and no template font or colour is used.

The functions are re-exported by `components` (the catalogue reads `components.<name>`), so a
slide declares them like any other component. Geometry is in EMU; a panel component fills the box
`bx = (x, y, w, h)` it is given.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Emu, Pt
from pptx.oxml import parse_xml

from . import components as cx
from . import kit as dk

IN, PT = cx.IN, cx.PT
NAVY, ORANGE, TINT, GREY, GREY_LINE = cx.NAVY, cx.ORANGE, cx.TINT, cx.GREY, cx.GREY_LINE
WHITE, LABEL, MUTED, RULE = cx.WHITE, cx.LABEL, cx.MUTED, cx.RULE
DISPLAY = cx.DISPLAY
GEO = Path(__file__).resolve().parents[4] / "assets" / "geo" / "countries-110m.json"


def _ints(bx):
    return tuple(int(v) for v in bx)


def _shown(items, upto):
    return len(items) if upto is None else max(0, min(len(items), upto))


def _norm(items, key="label"):
    return [i if isinstance(i, dict) else {key: i} for i in items]


def _ramp(i, n, lo=62):
    """Navy at the first of n steps, fading to `lo` per cent of it at the last."""
    pct = 100 - (100 - lo) * (i / max(1, n - 1))
    return cx.tint(NAVY, pct)


def _freeform(slide, rings, fill, outline=None, weight=0.5, name=None):
    """One native freeform from several closed rings (points in EMU)."""
    rings = [[(int(a), int(b)) for a, b in r] for r in rings if len(r) >= 3]
    if not rings:
        return None
    r0 = rings[0]
    fb = slide.shapes.build_freeform(r0[0][0], r0[0][1])
    fb.add_line_segments(r0[1:], close=True)
    for r in rings[1:]:
        fb.move_to(r[0][0], r[0][1])
        fb.add_line_segments(r[1:], close=True)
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


def _open_path(slide, pts, color, weight=2.0, arrow=False, name=None):
    """An open polyline (an arc), optionally with an arrowhead at its end."""
    pts = [(int(a), int(b)) for a, b in pts]
    fb = slide.shapes.build_freeform(pts[0][0], pts[0][1])
    fb.add_line_segments(pts[1:], close=False)
    s = fb.convert_to_shape()
    s.fill.background()
    s.line.color.rgb = color
    s.line.width = Pt(weight)
    if arrow:
        ln = s.line._get_or_add_ln()
        tail = parse_xml(
            '<a:tailEnd xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
            'type="triangle" w="med" len="med"/>'
        )
        ln.append(tail)
    s.shadow.inherit = False
    dk._drop_style(s)
    if name:
        s.name = name
    return s


def _sector(cx_, cy_, r_out, r_in, a0, a1, step=3.0):
    """Points of an annular sector (r_in 0: a pie slice); angles in degrees, 0 = 12 o'clock,
    clockwise."""
    n = max(2, int(abs(a1 - a0) / step) + 1)
    angs = [a0 + (a1 - a0) * k / (n - 1) for k in range(n)]

    def pt(r, a):
        t = math.radians(a)
        return (cx_ + r * math.sin(t), cy_ - r * math.cos(t))

    pts = [pt(r_out, a) for a in angs]
    if r_in > 0:
        pts += [pt(r_in, a) for a in reversed(angs)]
    else:
        pts.append((cx_, cy_))
    return pts


# ================================================================ layout grid (the template's positions)
GRID_GAP = int(0.3 * IN)
LAYOUTS = {
    "full": "one content area",
    "title_left": "a title column on the left (30%), the content on the right",
    "split": "two halves: a text block on one, a picture or visual on the other",
    "thirds": "three equal columns",
    "quarters": "a 2 x 2 grid",
    "agenda": "a 3 x 2 grid of numbered cells (an outline)",
    "rail_right": "the main area and the takeaway rail (the chart slide layout)",
    "band": "a header band over the content",
}


def grid_cells(bx, cols, rows=1, gap=GRID_GAP):
    """The cells of a `cols` x `rows` grid inside `bx`, row by row: [(x, y, w, h)] in EMU."""
    x, y, w, h = _ints(bx)
    cw = (w - (cols - 1) * gap) // cols
    ch = (h - (rows - 1) * gap) // rows
    return [
        (x + c * (cw + gap), y + r * (ch + gap), cw, ch)
        for r in range(rows)
        for c in range(cols)
    ]


def zones(layout, bx=None, mirror=False, gap=GRID_GAP):
    """The named rectangles of a layout, in EMU: where each thing sits on the slide. `bx`
    defaults to the content area; mirror flips the layout left to right. See `LAYOUTS`."""
    bx = _ints(bx or (cx.X0, cx.Y0, cx.X1 - cx.X0, cx.Y1 - cx.Y0))
    x, y, w, h = bx
    if layout == "full":
        z = {"content": bx}
    elif layout == "title_left":
        tw = int(w * 0.3)
        z = {"title": (x, y, tw, h), "content": (x + tw + gap, y, w - tw - gap, h)}
    elif layout == "split":
        hw = (w - gap) // 2
        bh = int(h * 0.62)
        z = {
            "block": (x, y + (h - bh) // 2, hw, bh),
            "picture": (x + hw + gap, y, hw, h),
        }
    elif layout == "thirds":
        z = {f"column {i + 1}": c for i, c in enumerate(grid_cells(bx, 3, 1, gap))}
    elif layout == "quarters":
        z = {f"cell {i + 1}": c for i, c in enumerate(grid_cells(bx, 2, 2, gap))}
    elif layout == "agenda":
        z = {f"item {i + 1}": c for i, c in enumerate(grid_cells(bx, 3, 2, gap))}
    elif layout == "rail_right":
        rw = cx.RAIL_W
        z = {"main": (x, y, w - rw - cx.RAIL_GAP, h), "rail": (x + w - rw, y, rw, h)}
    elif layout == "band":
        bh = int(h * 0.2)
        z = {"band": (x, y, w, bh), "content": (x, y + bh + gap, w, h - bh - gap)}
    else:
        raise ValueError(f"layout must be one of {', '.join(LAYOUTS)}, not {layout!r}")
    if mirror:
        z = {
            k: (x + w - (zx - x) - zw, zy, zw, zh) for k, (zx, zy, zw, zh) in z.items()
        }
    return z


def layout_grid(slide, bx, layout="split", mirror=False, columns=False, name="layout"):
    """A diagram of one layout: each zone is a tinted rectangle named in the corner, with its
    size in inches, so a builder reads where things sit before placing them. columns=True also
    draws the 12-column guide (dotted) the content area is cut into. `LAYOUTS` lists the names;
    `zones(layout)` returns the rectangles for code."""
    x, y, w, h = _ints(bx)
    z = zones(layout, (x, y, w, h - int(0.45 * IN)), mirror=mirror)
    for i, (zn, (zx, zy, zw, zh)) in enumerate(z.items()):
        lit = i == 0
        fill = cx.tint(NAVY, 14 if not lit else 22)
        cx.box(
            slide,
            zx,
            zy,
            zw,
            zh,
            fill,
            outline=NAVY,
            weight=0.75,
            name=f"{name}-{zn}-zone",
        )
        cx.label(
            slide,
            zx + int(0.15 * IN),
            zy + int(0.12 * IN),
            zw - int(0.3 * IN),
            zn,
            NAVY,
            size=11,
            name=f"{name}-{zn}-name",
        )
        cx.text(
            slide,
            zx + int(0.15 * IN),
            zy + int(0.4 * IN),
            zw - int(0.3 * IN),
            int(0.3 * IN),
            f"{zw / IN:.2f} x {zh / IN:.2f} in at ({(zx) / IN:.2f}, {zy / IN:.2f})",
            11,
            LABEL,
            name=f"{name}-{zn}-size",
        )
    if columns:
        cw = (w - 11 * int(0.12 * IN)) / 12
        for c in range(12):
            gx = x + int(c * (cw + 0.12 * IN))
            cx.box(slide, gx, y, int(cw), h - int(0.45 * IN), None, outline=GREY_LINE, dash="dot", weight=0.5,
                   name=f"{name}-col-{c + 1}")
    cx.text(
        slide,
        x,
        y + h - int(0.3 * IN),
        w,
        int(0.3 * IN),
        f"{layout}: {LAYOUTS[layout]}",
        12,
        LABEL,
        align=PP_ALIGN.CENTER,
        name=f"{name}-caption",
    )


# ================================================================ agenda
def agenda(
    slide,
    bx,
    items,
    current=None,
    descriptions=None,
    cols=None,
    upto=None,
    name="agenda",
    size=None,
):
    """An outline: numbered cells in a grid, each a bar carrying its numeral over the item's name
    (and an optional one-line description). The `current` item is lit (a navy bar, white numeral,
    navy name); the others sit in the ink tint with grey names; with no `current` every item is
    equal. cols: items per row (default one row up to 4 items, then 3, then 4 per row). upto
    (builds): items drawn. size: "standard" | "room" | None (the deck's scale): numerals are the
    `numeral` role, names `heading`, descriptions `body_small`."""
    x, y, w, h = _ints(bx)
    n_pt, l_pt, d_pt = cx._tp("numeral", size), cx._tp("heading", size), cx._tp("body_small", size)
    n = len(items)
    cols = cols or (n if n <= 4 else 3 if n <= 6 else 4)
    rows = -(-n // cols)
    gap, gy = int(0.3 * IN), int(0.4 * IN)
    cw = (w - (cols - 1) * gap) // cols
    cell_h = min(int(2.2 * IN), (h - (rows - 1) * gy) // rows)
    top = y + (h - (rows * cell_h + (rows - 1) * gy)) // 3
    bar = int(0.62 * IN)
    for i, item in enumerate(items[: _shown(items, upto)]):
        r, c = divmod(i, cols)
        ix, iy = x + c * (cw + gap), top + r * (cell_h + gy)
        lit = i == current
        cx.box(slide, ix, iy, cw, bar, NAVY if lit else TINT, name=f"{name}-{i}-bar")
        cx.text(
            slide,
            ix + int(0.2 * IN),
            iy,
            cw - int(0.4 * IN),
            bar,
            f"{i + 1:02d}",
            n_pt,
            WHITE if lit else (NAVY if current is None else LABEL),
            font=DISPLAY,
            anchor=MSO_ANCHOR.MIDDLE,
            name=f"{name}-{i}-n",
        )
        ink = NAVY if lit or current is None else LABEL
        nl = min(2, cx.text_lines(item, l_pt, cw))
        lh = int(nl * l_pt * 1.18 * PT)
        cx.text(
            slide,
            ix,
            iy + bar + int(0.16 * IN),
            cw,
            lh,
            item,
            l_pt,
            ink,
            font=DISPLAY,
            line=1.05,
            name=f"{name}-{i}-label",
        )
        d = descriptions[i] if descriptions and i < len(descriptions) else None
        if d:
            cx.text(
                slide,
                ix,
                iy + bar + int(0.16 * IN) + lh + int(0.1 * IN),
                cw,
                max(int(0.4 * IN), cell_h - bar - lh - int(0.3 * IN)),
                d,
                d_pt,
                LABEL if not lit else NAVY,
                line=1.15,
                name=f"{name}-{i}-desc",
            )


# ================================================================ section break (the beat shift)
def section_break(
    prs,
    base,
    number=None,
    title=None,
    subtitle=None,
    dark=True,
    mirror=False,
    outline=None,
    outline_on=None,
    notes="",
    name="section-break",
    part=None,
    parts=None,
    progress=None,
):
    """A full-bleed beat shift between sections: the section's numeral large beside its title on a
    bar that bleeds off one edge, with a small echo bar at the opposite edge. dark=True: the brand
    dark ground, orange numeral, white bar; dark=False: a white slide, navy numeral and bar.
    mirror flips the composition. subtitle: one line under the bar. outline: the section names as
    a thin table of contents along the foot, `outline_on` (default number - 1) lit, the rest
    dimmed, so the audience sees where the talk stands. number: an int (shown 01) or a string.
    part: this break's part (an id, a title or a 1-based number) in the deck's `parts:` (deck.yaml;
    or `parts` given here); the numeral defaults to its number. progress: the "how far through the
    talk" strip along the foot (R-2): `equal` (one segment per part) or `proportional` (by each
    part's `weight`, e.g. minutes), `false` for none; the default is `equal` whenever `part` is
    given and no `outline` is. Parts already passed are filled, the current one is in the accent,
    the rest are ghosted. Returns the slide; notes: at most a one-line signpost."""
    plist = cx.normalize_parts(parts) if parts is not None else cx.PARTS
    pidx = None
    if part is not None:
        pidx = cx.part_index(part, plist)
        if number is None:
            number = pidx + 1
    if number is None:
        raise ValueError("section_break needs `number` or a `part`")
    if progress is None:
        progress = "equal" if (part is not None and not outline) else False
    if progress and not plist:
        raise ValueError("section_break progress needs the deck's `parts:` (deck.yaml) or `parts` here")
    s = dk.duplicate(prs, base)
    for sh in list(s.shapes):
        dk.remove(sh)
    W, H = prs.slide_width, prs.slide_height
    ground = cx.BRAND_DARK if dark else None
    if dark:
        cx.box(s, 0, 0, W, H, ground, name=f"{name}-ground")
    ink = WHITE if dark else NAVY
    soft = cx.on_dark(70) if dark else LABEL
    num_c = ORANGE if dark else NAVY
    bar_c = WHITE if dark else NAVY
    bar_ink = cx.BRAND_DARK if dark else WHITE
    num = f"{number:02d}" if isinstance(number, int) else str(number)
    bar_x = int(4.6 * IN)
    pad = int(0.45 * IN)
    edge = int(0.9 * IN)
    tw = W - bar_x - pad - edge
    size = 54
    while size > 38 and cx.text_lines(title, size, tw) > 2:
        size -= 4
    nl = min(3, cx.text_lines(title, size, tw))
    bh = int(nl * size * 1.12 * PT) + int(0.55 * IN)
    cy = int(3.05 * IN) if outline else int(3.3 * IN)
    by = cy - bh // 2
    if not mirror:
        bx0, bw = bar_x, W - bar_x
        tx = bx0 + pad
        nx, nw, nal = edge, bar_x - edge - int(0.3 * IN), PP_ALIGN.RIGHT
        echo_x = 0
    else:
        bx0, bw = 0, W - bar_x
        tx = edge
        nx, nw, nal = (
            W - bar_x + int(0.3 * IN),
            bar_x - edge - int(0.3 * IN),
            PP_ALIGN.LEFT,
        )
        echo_x = W - int(2.6 * IN)
    echo_c = cx.on_dark(14) if dark else TINT
    cx.box(
        s,
        echo_x,
        by - int(0.95 * IN),
        int(2.6 * IN),
        int(0.5 * IN),
        echo_c,
        name=f"{name}-echo",
    )
    cx.box(s, bx0, by, bw, bh, bar_c, name=f"{name}-bar")
    cx.text(
        s,
        nx,
        by - int(0.55 * IN),
        nw,
        bh + int(1.1 * IN),
        num,
        130,
        num_c,
        font=DISPLAY,
        align=nal,
        anchor=MSO_ANCHOR.MIDDLE,
        name=f"{name}-number",
        fit=True,
    )
    cx.text(
        s,
        tx,
        by,
        (bw - pad - edge) if not mirror else bw - edge - pad,
        bh,
        title,
        size,
        bar_ink,
        font=DISPLAY,
        anchor=MSO_ANCHOR.MIDDLE,
        line=1.05,
        name=f"{name}-title",
    )
    if subtitle:
        cx.text(
            s,
            tx,
            by + bh + int(0.3 * IN),
            W - tx - edge if not mirror else bw - edge - pad,
            int(0.8 * IN),
            subtitle,
            cx._tp("heading"),
            soft,
            line=1.2,
            name=f"{name}-subtitle",
        )
    if outline:
        on = (
            (number - 1 if isinstance(number, int) else 0)
            if outline_on is None
            else outline_on
        )
        n = len(outline)
        y = int(6.15 * IN)
        mx = int(0.95 * IN)
        cw = (W - 2 * mx - (n - 1) * int(0.25 * IN)) // n
        for i, lab in enumerate(outline):
            ix = mx + i * (cw + int(0.25 * IN))
            lit = i == on
            col = ink if lit else cx.on_dark(40) if dark else GREY_LINE
            cx.rule(
                s,
                ix,
                y,
                cw,
                num_c if lit else col,
                3.0 if lit else 1.0,
                name=f"{name}-outline-{i}-rule",
            )
            cx.text(
                s,
                ix,
                y + int(0.12 * IN),
                cw,
                int(0.5 * IN),
                [
                    [
                        {
                            "t": f"{i + 1:02d}  ",
                            "color": num_c if lit else col,
                            "font": DISPLAY,
                            "size": cx._tp("body"),
                        },
                        {"t": lab, "color": col, "bold": lit},
                    ]
                ],
                cx._tp("body"),
                col,
                line=1.1,
                name=f"{name}-outline-{i}",
            )
    if progress:
        progress_strip(
            s,
            plist,
            pidx if pidx is not None else (number - 1 if isinstance(number, int) else None),
            mode=progress,
            y=int(6.0 * IN),
            x=int(0.95 * IN),
            w=W - 2 * int(0.95 * IN),
            dark=dark,
            name=f"{name}-progress",
        )
    dk.set_notes(s, notes or "")
    return s


# ================================================================ progress strip (R-2)
def progress_strip(
    slide, parts, current, mode="equal", x=None, y=None, w=None, dark=False, name="progress"
):
    """How far through the talk: one segment per part along a line, parts already passed filled,
    the current part in the accent (taller), the rest ghosted, each with its number and name
    beneath (`body_small`; the current one bold). mode: "equal" (equal segments) or "proportional"
    (segment widths follow each part's `weight`, e.g. minutes). parts: the deck's part list
    (strings or {title, weight}); current: 0-based index, None = none current. Reads `cx.PARTS`
    when `parts` is None. x, y, w: EMU (default the foot of a full-bleed slide)."""
    plist = cx.normalize_parts(parts) if parts is not None else cx.PARTS
    if not plist:
        raise ValueError("progress_strip needs parts (deck.yaml `parts:`)")
    if mode not in ("equal", "proportional"):
        raise ValueError(f'progress mode must be "equal" or "proportional", not {mode!r}')
    W = slide.part.package.presentation_part.presentation.slide_width
    x = int(0.95 * IN) if x is None else int(x)
    w = int(W - 2 * x) if w is None else int(w)
    y = int(6.0 * IN) if y is None else int(y)
    n = len(plist)
    gap = int(0.12 * IN)
    weights = [float(p_["weight"]) if mode == "proportional" else 1.0 for p_ in plist]
    tot = sum(weights)
    usable = w - (n - 1) * gap
    ink = WHITE if dark else NAVY
    done = ink
    ghost = cx.on_dark(25) if dark else cx.GREY
    soft = cx.on_dark(70) if dark else LABEL
    px = x
    for i, p_ in enumerate(plist):
        sw = int(usable * weights[i] / tot)
        is_cur = i == current
        passed = current is not None and i < current
        thick = int((0.12 if is_cur else 0.07) * IN)
        col = ORANGE if is_cur else done if passed else ghost
        cx.box(slide, px, y + (int(0.12 * IN) - thick) // 2, sw, thick, col, name=f"{name}-{i}-seg")
        lab = f"{i + 1:02d}  {p_['title']}"
        cx.text(
            slide,
            px,
            y + int(0.22 * IN),
            sw,
            int(0.7 * IN),
            [[{"t": lab, "bold": is_cur, "color": ink if (is_cur or passed) else soft}]],
            cx._tp("body_small"),
            ink if (is_cur or passed) else soft,
            line=1.05,
            name=f"{name}-{i}-label",
        )
        px += sw + gap


# ================================================================ contents (R-3)
def contents(slide, bx, parts=None, current=None, upto=None, name="contents", size=None):
    """The talk's table of contents, used once after the intro: every part of the talk as a row, its
    number (`numeral`), title (`heading`) and one-line description (`body`, grey), hairlines between.
    parts: omitted = the deck's `parts:` (deck.yaml), the one list the section-break progress strips
    also read, so they cannot drift; or give strings / {title, description, weight}. current: a part
    set in the accent (others stay ink). upto: rows drawn (a build per part). size: "standard" |
    "room" | None (the deck's scale)."""
    plist = cx.normalize_parts(parts) if parts is not None else cx.PARTS
    if not plist:
        raise ValueError("contents needs the deck's `parts:` (deck.yaml) or `parts` here")
    x, y, w, h = _ints(bx)
    n_pt, h_pt, b_pt = cx._tp("numeral", size), cx._tp("heading", size), cx._tp("body", size)
    n = len(plist)
    pitch = min(int(1.1 * IN), h // max(1, n))
    cur = None if current is None else cx.part_index(current, plist)
    for i, p_ in enumerate(plist[: _shown(plist, upto)]):
        yy = y + i * pitch
        lit = cur == i
        if i:
            cx.rule(slide, x, yy - int(0.05 * IN), w, name=f"{name}-{i}-rule")
        cx.text(slide, x, yy + int(0.04 * IN), int(0.9 * IN), int(0.6 * IN), f"{i + 1:02d}", n_pt,
                ORANGE if lit else cx.BLUE, font=DISPLAY, name=f"{name}-{i}-n")
        cx.text(slide, x + int(1.0 * IN), yy + int(0.02 * IN), int(4.3 * IN), pitch - int(0.1 * IN),
                p_["title"], h_pt, NAVY, font=DISPLAY, line=1.0, name=f"{name}-{i}-head")
        if p_.get("description"):
            cx.text(slide, x + int(5.5 * IN), yy + int(0.07 * IN), w - int(5.5 * IN), pitch - int(0.1 * IN),
                    p_["description"], b_pt, LABEL, line=1.08, name=f"{name}-{i}-text")


# ================================================================ term rows: details in and out (R-6)
def term_rows(slide, bx, rows, upto=None, name="term-rows", size=None):
    """Rows of short bullets with the detail one row at a time in a dark square: the audience keeps
    the bullets to read from, the definition comes and goes. rows: [{term, bullets: [str],
    detail: str | {head, text}}]. Build k (1..n) draws rows 1..k and, beside row k, a dark square
    (the brand's dark ground, white text) holding that row's detail; the next build moves the
    square to the next row, the earlier rows keep their bullets only; build n + 1, the last,
    shows all the bullets and no square. Declare n + 1 builds (or `build: per_item`). Rows are
    `heading` + `body` bullets; the square's text is `body`. size: "standard" | "room" | None."""
    x, y, w, h = _ints(bx)
    n = len(rows)
    h_pt, b_pt = cx._tp("heading", size), cx._tp("body", size)
    k = n + 1 if upto is None else upto
    pitch = h // max(1, n)
    col_w = int(w * 0.52)
    for i, r in enumerate(rows[: min(k, n)]):
        yy = y + i * pitch
        if i:
            cx.rule(slide, x, yy - int(0.05 * IN), col_w, name=f"{name}-{i}-rule")
        head_h = int(h_pt * 1.25 * PT)
        cx.text(slide, x, yy, col_w, head_h, r["term"], h_pt, NAVY, font=DISPLAY, name=f"{name}-{i}-term")
        paras = [[{"t": "•  " + b_}] for b_ in r.get("bullets", [])]
        need = head_h + sum(cx.text_lines("•  " + b_, b_pt, col_w) for b_ in r.get("bullets", [])) * int(b_pt * 1.3 * PT)
        if need > pitch:
            cx.NOTES.append(f"term_rows: row {i + 1} ({r['term']!r}) needs {need / IN:.2f} in but its row is {pitch / IN:.2f} in; fewer or shorter bullets")
        cx.text(slide, x, yy + head_h + int(0.04 * IN), col_w, pitch - head_h, paras, b_pt, LABEL,
                line=1.15, name=f"{name}-{i}-bullets")
    if k <= n and k >= 1:
        d = rows[k - 1].get("detail")
        if d:
            head, body = (d.get("head"), d["text"]) if isinstance(d, dict) else (None, d)
            side = min(int(w * 0.4), h - int(0.2 * IN))
            sx = x + w - side
            sy = min(max(y, y + (k - 1) * pitch + pitch // 2 - side // 2), y + h - side)
            cx.box(slide, sx, sy, side, side, cx.BRAND_DARK, name=f"{name}-detail-box")
            pad = int(0.3 * IN)
            paras = ([[{"t": head, "font": DISPLAY, "size": h_pt, "color": WHITE}]] if head else []) + [
                [{"t": body, "color": WHITE}]
            ]
            cx.text(slide, sx + pad, sy + pad, side - 2 * pad, side - 2 * pad, paras, b_pt, WHITE,
                    line=1.15, name=f"{name}-detail-text")


# ================================================================ map
_GEO = {}
EU = (
    "AUT BEL BGR HRV CYP CZE DNK EST FIN FRA DEU GRC HUN IRL ITA LVA LTU LUX MLT NLD POL PRT ROU "
    "SVK SVN ESP SWE"
).split()
G7 = "CAN FRA DEU ITA JPN GBR USA".split()
REGION_SETS = {"EU": EU, "G7": G7}
CONTINENTS = {
    "europe": "Europe",
    "asia": "Asia",
    "africa": "Africa",
    "north america": "North America",
    "south america": "South America",
    "oceania": "Oceania",
}
ISO_ALIASES = {"XKX": "KOS", "UK": "GBR"}
FOCUS = {  # lon0, lat0, lon1, lat1
    "world": (-180, -58, 180, 84),
    "europe": (-25, 34, 45, 72),
    "africa": (-20, -36, 55, 38),
    "asia": (25, -11, 150, 56),
    "north_america": (-170, 5, -50, 75),
    "south_america": (-85, -57, -32, 14),
    "oceania": (110, -48, 180, 0),
    "middle_east": (25, 10, 65, 42),
}


def map_data():
    """Natural Earth 110m countries: {iso: {name, continent, rings}} (public domain)."""
    if not _GEO:
        raw = json.loads(GEO.read_text(encoding="utf-8"))
        _GEO.update({c["iso"]: c for c in raw["countries"]})
    return _GEO


def resolve_countries(tokens):
    """ISO 3166-1 alpha-3 codes, region names (a continent, `EU`, `G7`) -> a set of codes in the data."""
    data = map_data()
    out = set()
    for t in tokens or []:
        k = str(t).strip()
        up = ISO_ALIASES.get(k.upper(), k.upper())
        if k in REGION_SETS or up in REGION_SETS:
            out |= {c for c in REGION_SETS[k if k in REGION_SETS else up] if c in data}
        elif k.lower() in CONTINENTS:
            out |= {
                i for i, c in data.items() if c["continent"] == CONTINENTS[k.lower()]
            }
        elif up in data:
            out.add(up)
        else:
            raise ValueError(
                f"map_regions: {t!r} is not an ISO 3166-1 alpha-3 code in the 110m data, nor a region "
                f"({', '.join(sorted(REGION_SETS))}, {', '.join(CONTINENTS.values())})"
            )
    return out


def _equal_earth(lon, lat):
    """The Equal Earth projection (Savric et al. 2018), lon/lat in degrees -> plane units."""
    A1, A2, A3, A4 = 1.340264, -0.081106, 0.000893, 0.003796
    lam, phi = math.radians(lon), math.radians(lat)
    th = math.asin(math.sqrt(3) / 2 * math.sin(phi))
    t2, t6 = th**2, th**6
    x = 2 * math.sqrt(3) * lam * math.cos(th) / (3 * (9 * A4 * t6 * t2 + 7 * A3 * t6 + 3 * A2 * t2 + A1))
    y = th * (A1 + A2 * t2 + A3 * t6 + A4 * t6 * t2)
    return x, y


def _clip(ring, x0, y0, x1, y1):
    """Sutherland-Hodgman clip of a polygon to a rectangle."""

    def edge(pts, inside, cut):
        out = []
        for i, p in enumerate(pts):
            q = pts[i - 1]
            if inside(p):
                if not inside(q):
                    out.append(cut(q, p))
                out.append(p)
            elif inside(q):
                out.append(cut(q, p))
        return out

    def cut_x(xc):
        return lambda a, b: (xc, a[1] + (b[1] - a[1]) * (xc - a[0]) / (b[0] - a[0]))

    def cut_y(yc):
        return lambda a, b: (a[0] + (b[0] - a[0]) * (yc - a[1]) / (b[1] - a[1]), yc)

    pts = list(ring)
    for inside, cut in (
        (lambda p: p[0] >= x0, cut_x(x0)),
        (lambda p: p[0] <= x1, cut_x(x1)),
        (lambda p: p[1] >= y0, cut_y(y0)),
        (lambda p: p[1] <= y1, cut_y(y1)),
    ):
        if not pts:
            break
        pts = edge(pts, inside, cut)
    return pts


def _scan(rings, y):
    """Sorted x crossings of horizontal line `y` with the rings' edges (even-odd fill spans)."""
    xs = []
    for r in rings:
        for (ax, ay), (bx_, by) in zip(r, r[1:] + r[:1]):
            if (ay > y) != (by > y):
                xs.append(ax + (bx_ - ax) * (y - ay) / (by - ay))
    xs.sort()
    return xs


def map_regions(
    slide,
    bx,
    highlight=None,
    context=None,
    focus="world",
    style="shapes",
    pins=None,
    pitch=None,
    upto=None,
    name="map",
):
    """A world or regional map from Natural Earth 110m (public domain), drawn as native freeform
    shapes (style "shapes": one per country, editable) or as a dotted world (style "dots": a
    dot per `pitch` inches, default 0.12, inside land). highlight: countries in the accent;
    context: countries in the ink; each a list of ISO 3166-1 alpha-3 codes ("FRA") or regions
    (a continent name, "EU", "G7"). focus: a preset (world, europe, africa, asia, north_america,
    south_america, oceania, middle_east), [lon0, lat0, lon1, lat1], or a list of codes to frame.
    pins: [{iso | lon+lat, label, detail, side "right"|"left"}], each a dot on the map with a
    dashed leader to its text in a column beside the map; upto (builds): k >= 2 shows the first
    k - 1 pins. Equal Earth projection."""
    x, y, w, h = _ints(bx)
    data = map_data()
    hi = resolve_countries(highlight)
    ctx = resolve_countries(context) - hi
    pins = [dict(p) for p in (pins or [])]
    shown_pins = pins if upto is None else pins[: max(0, upto - 1)]
    for p in pins:
        if "iso" in p:
            p["iso"] = resolve_countries([p["iso"]]).pop()
    col = int(2.9 * IN)
    left = any(p.get("side") == "left" for p in pins)
    right = any(p.get("side", "right") == "right" for p in pins)
    mx0 = x + (col if left else 0)
    mx1 = x + w - (col if right else 0)
    # the lon/lat window
    if isinstance(focus, str):
        if focus not in FOCUS:
            raise ValueError(
                f"map_regions: focus {focus!r} must be one of {', '.join(FOCUS)}, a bbox or codes"
            )
        bb = FOCUS[focus]
    elif focus and all(isinstance(v, (int, float)) for v in focus) and len(focus) == 4:
        bb = tuple(focus)
    else:
        codes = resolve_countries(focus)
        pts = [pt for c in codes for r in data[c]["rings"] for pt in r]
        lons, lats = [p[0] for p in pts], [p[1] for p in pts]
        mg_lon, mg_lat = (
            (max(lons) - min(lons)) * 0.15 + 2,
            (max(lats) - min(lats)) * 0.15 + 2,
        )
        bb = (
            min(lons) - mg_lon,
            min(lats) - mg_lat,
            max(lons) + mg_lon,
            max(lats) + mg_lat,
        )
    lon0, lat0, lon1, lat1 = bb
    edge = ([(lon0 + (lon1 - lon0) * k / 40, lat0) for k in range(41)]
            + [(lon1, lat0 + (lat1 - lat0) * k / 20) for k in range(21)]
            + [(lon1 - (lon1 - lon0) * k / 40, lat1) for k in range(41)]
            + [(lon0, lat1 - (lat1 - lat0) * k / 20) for k in range(21)])
    pe = [_equal_earth(*q) for q in edge]
    pxmin, pxmax = min(q[0] for q in pe), max(q[0] for q in pe)
    pymin, pymax = min(q[1] for q in pe), max(q[1] for q in pe)
    aw, ah = mx1 - mx0, h
    sc = min(aw / (pxmax - pxmin), ah / (pymax - pymin))
    ox = mx0 + (aw - sc * (pxmax - pxmin)) / 2
    oy = y + (ah - sc * (pymax - pymin)) / 2

    def proj(lon, lat):
        px, py = _equal_earth(lon, lat)
        return ox + (px - pxmin) * sc, oy + (pymax - py) * sc

    rect = (ox, oy, ox + sc * (pxmax - pxmin), oy + sc * (pymax - pymin))
    land = GREY if style == "shapes" else cx.tint(NAVY, 22)
    rings_by = {}
    for iso, c in data.items():
        rs = []
        for ring in c["rings"]:
            pts = _clip([proj(lo, la) for lo, la in ring], *rect)
            if len(pts) >= 3:
                rs.append(pts)
        if rs:
            rings_by[iso] = rs

    def fill_for(iso):
        return ORANGE if iso in hi else NAVY if iso in ctx else land

    if style == "shapes":
        order = ([i for i in rings_by if i not in hi and i not in ctx] + sorted(ctx & rings_by.keys())
                 + sorted(hi & rings_by.keys()))
        for iso in order:
            _freeform(slide, rings_by[iso], fill_for(iso), outline=WHITE, weight=0.5, name=f"{name}-{iso}")
    elif style == "dots":
        p = int(pitch * IN) if pitch and pitch < 1000 else (pitch or int(0.12 * IN))
        d = int(p * 0.62)
        dots = {}
        gy = rect[1] + p / 2
        while gy < rect[3]:
            for iso, rs in rings_by.items():
                xs = _scan(rs, gy)
                for k in range(0, len(xs) - 1, 2):
                    gx = rect[0] + p / 2 + math.ceil((xs[k] - rect[0] - p / 2) / p) * p
                    while gx <= xs[k + 1]:
                        dots.setdefault(iso, []).append((gx, gy))
                        gx += p
            gy += p
        order = sorted(dots, key=lambda i: (i in hi, i in ctx))
        for iso in order:
            for gx, gy in dots[iso]:
                cx.dot(slide, gx, gy, d, fill_for(iso), name=f"{name}-dot-{iso}")
        for iso in sorted((hi | ctx) & rings_by.keys()):  # a small country with no dot still shows
            if iso not in dots:
                a = max(rings_by[iso], key=len)
                cx.dot(slide, sum(q[0] for q in a) / len(a), sum(q[1] for q in a) / len(a), d, fill_for(iso),
                       name=f"{name}-dot-{iso}")
    else:
        raise ValueError('map_regions: style must be "shapes" or "dots"')
    # pins
    placed = {"left": [], "right": []}
    for k, pn in enumerate(shown_pins):
        if "iso" in pn:
            rs = rings_by.get(pn["iso"])
            if not rs:
                continue
            a = max(rs, key=lambda r: abs(_area(r)))
            px_, py_ = sum(q[0] for q in a) / len(a), sum(q[1] for q in a) / len(a)
        else:
            px_, py_ = proj(pn["lon"], pn["lat"])
        side = pn.get("side", "right")
        tx = x + w - col + int(0.25 * IN) if side == "right" else x
        ty = py_ - int(0.3 * IN)
        for prev in sorted(placed[side]):  # keep the labels apart
            if abs(ty - prev) < int(0.85 * IN):
                ty = prev + int(0.85 * IN)
        placed[side].append(ty)
        cx.dot(slide, px_, py_, int(0.16 * IN), NAVY, name=f"{name}-pin-{k}")
        ex_ = (
            tx - int(0.1 * IN)
            if side == "right"
            else tx + col - int(0.25 * IN) + int(0.1 * IN)
        )
        cx.line(
            slide,
            px_,
            py_,
            ex_,
            ty + int(0.15 * IN),
            NAVY,
            0.75,
            dash=True,
            name=f"{name}-pin-{k}-leader",
        )
        runs = [[{"t": pn["label"], "size": 16, "font": DISPLAY, "color": NAVY}]]
        if pn.get("detail"):
            runs.append([{"t": pn["detail"], "size": 12, "color": LABEL}])
        cx.text(
            slide,
            tx,
            ty,
            col - int(0.25 * IN),
            int(0.85 * IN),
            runs,
            14,
            NAVY,
            line=1.1,
            align=PP_ALIGN.LEFT if side == "right" else PP_ALIGN.RIGHT,
            name=f"{name}-pin-{k}-text",
        )


def _area(r):
    return 0.5 * sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(r, r[1:] + r[:1]))


# ================================================================ infographic primitives
def funnel(slide, bx, stages, lit=None, upto=None, name="funnel"):
    """A funnel: stacked trapezoids narrowing from the top, each with its label inside; a stage's
    `detail` (and `value`, set large) sits beside it behind a dashed leader. With `value` on
    every stage the widths follow the values (the first is the full width); otherwise they taper
    evenly. stages: [str | {label, value=None, detail=None}]; lit: the stage in the accent (the
    others fade from navy); upto (builds): stages drawn."""
    x, y, w, h = _ints(bx)
    st = _norm(stages)
    n = len(st)
    side = any(s.get("detail") or s.get("value") for s in st)
    fw = int(w * (0.52 if side else 0.78))
    gap = int(0.07 * IN)
    lh = (h - (n - 1) * gap) // n
    cxm = x + fw // 2 if side else x + w // 2
    vals = [s.get("value") for s in st]
    if all(isinstance(v, (int, float)) for v in vals) and max(vals) > 0:
        tops = [fw * max(0.4, v / max(vals)) for v in vals]
    else:
        tops = [fw * (1 - 0.72 * i / n) for i in range(n)]
    for i, s in enumerate(st[: _shown(st, upto)]):
        top_w = tops[i]
        bot_w = tops[i + 1] if i + 1 < n else top_w * 0.8
        ty = y + i * (lh + gap)
        fill = ORANGE if i == lit else _ramp(i, n)
        pts = [
            (cxm - top_w / 2, ty),
            (cxm + top_w / 2, ty),
            (cxm + bot_w / 2, ty + lh),
            (cxm - bot_w / 2, ty + lh),
        ]
        cx.poly(slide, pts, fill, name=f"{name}-{i}-stage")
        inner = int(min(top_w, bot_w) * 0.9)
        size = 16 if inner > 2.2 * IN else 13
        cx.text(
            slide,
            cxm - inner // 2,
            ty,
            inner,
            lh,
            s["label"],
            size,
            cx.ink_on(fill),
            bold=True,
            align=PP_ALIGN.CENTER,
            anchor=MSO_ANCHOR.MIDDLE,
            line=1.05,
            name=f"{name}-{i}-label",
        )
        if side and (s.get("detail") or s.get("value") is not None):
            lx = cxm + (top_w + bot_w) / 4
            colx = x + fw + int(0.55 * IN)
            cx.line(
                slide,
                lx + int(0.08 * IN),
                ty + lh // 2,
                colx - int(0.12 * IN),
                ty + lh // 2,
                NAVY,
                0.75,
                dash=True,
                name=f"{name}-{i}-leader",
            )
            runs = []
            if s.get("value") is not None:
                runs.append(
                    [
                        {
                            "t": str(s["value"]),
                            "size": 24,
                            "font": DISPLAY,
                            "color": ORANGE if i == lit else NAVY,
                        }
                    ]
                )
            if s.get("detail"):
                runs.append([{"t": s["detail"], "size": 13, "color": LABEL}])
            cx.text(
                slide,
                colx,
                ty,
                x + w - colx,
                lh,
                runs,
                13,
                NAVY,
                anchor=MSO_ANCHOR.MIDDLE,
                line=1.1,
                name=f"{name}-{i}-detail",
            )


def pyramid(slide, bx, levels, lit=None, upto=None, name="pyramid"):
    """A pyramid in tiers, the first level on top: a triangle then trapezoids, each with its number
    inside, its label (and `detail`) beside it behind a dashed leader. levels: [str | {label,
    detail=None}]; lit: the tier in the accent (the others fade from navy); upto (builds): tiers
    drawn."""
    x, y, w, h = _ints(bx)
    lv = _norm(levels)
    n = len(lv)
    pw = min(int(w * 0.46), int(h * 1.5))
    gap = int(0.06 * IN)
    th = (h - (n - 1) * gap) // n
    cxm = x + pw // 2
    colx = x + pw + int(0.6 * IN)

    def half(yy):
        return pw / 2 * (yy - y) / h

    for i, lvl in enumerate(lv[: _shown(lv, upto)]):
        t0, t1 = y + i * (th + gap), y + i * (th + gap) + th
        pts = (
            [(cxm, t0), (cxm + half(t1), t1), (cxm - half(t1), t1)]
            if i == 0
            else [
                (cxm - half(t0), t0),
                (cxm + half(t0), t0),
                (cxm + half(t1), t1),
                (cxm - half(t1), t1),
            ]
        )
        fill = ORANGE if i == lit else _ramp(i, n)
        cx.poly(slide, pts, fill, name=f"{name}-{i}-tier")
        cx.text(
            slide,
            cxm - int(0.3 * IN),
            t0 + (int(0.45 * th) if i == 0 else 0),
            int(0.6 * IN),
            th - (int(0.45 * th) if i == 0 else 0),
            str(i + 1),
            20,
            cx.ink_on(fill),
            font=DISPLAY,
            align=PP_ALIGN.CENTER,
            anchor=MSO_ANCHOR.MIDDLE,
            name=f"{name}-{i}-n",
        )
        ym = (t0 + t1) // 2
        cx.line(
            slide,
            cxm + half(ym) + int(0.1 * IN),
            ym,
            colx - int(0.12 * IN),
            ym,
            NAVY,
            0.75,
            dash=True,
            name=f"{name}-{i}-leader",
        )
        runs = [
            [
                {
                    "t": lvl["label"],
                    "size": 18,
                    "font": DISPLAY,
                    "color": ORANGE if i == lit else NAVY,
                }
            ]
        ]
        if lvl.get("detail"):
            runs.append([{"t": lvl["detail"], "size": 13, "color": LABEL}])
        cx.text(
            slide,
            colx,
            t0,
            x + w - colx,
            th,
            runs,
            13,
            NAVY,
            anchor=MSO_ANCHOR.MIDDLE,
            line=1.1,
            name=f"{name}-{i}-text",
        )


def cycle(slide, bx, nodes, lit=None, center=None, upto=None, name="cycle"):
    """A cycle: numbered nodes round a ring, joined by arrows that run clockwise from the top,
    each node's label (and `detail`) set outside it. nodes: [str | {label, detail=None}]; lit: the
    node in the accent; center: a short line (display) inside the ring; upto (builds): nodes
    drawn, the closing arrow with the last."""
    x, y, w, h = _ints(bx)
    nd = _norm(nodes)
    n = len(nd)
    d = int(0.78 * IN)
    R = min(h // 2 - int(0.75 * IN), w // 2 - int(2.7 * IN))
    ccx, ccy = x + w // 2, y + h // 2
    shown = _shown(nd, upto)

    def at(a, r=R):
        t = math.radians(a)
        return ccx + r * math.sin(t), ccy - r * math.cos(t)

    if center:
        cx.text(
            slide,
            ccx - int(R * 0.7),
            ccy - int(0.5 * IN),
            int(R * 1.4),
            int(1.0 * IN),
            center,
            22,
            NAVY,
            font=DISPLAY,
            align=PP_ALIGN.CENTER,
            anchor=MSO_ANCHOR.MIDDLE,
            line=1.05,
            name=f"{name}-center",
        )
    delta = math.degrees(math.asin(min(0.9, (d / 2 + 0.09 * IN) / R)))
    for i in range(shown if shown < n else n):
        j = (i + 1) % n
        if j >= shown and shown < n:
            break
        a0, a1 = i * 360 / n + delta, (i + 1) * 360 / n - delta
        pts = [at(a0 + (a1 - a0) * k / 14) for k in range(15)]
        _open_path(slide, pts, GREY_LINE, 2.25, arrow=True, name=f"{name}-{i}-arrow")
    for i, nd_ in enumerate(nd[:shown]):
        a = i * 360 / n
        px, py = at(a)
        fill = ORANGE if i == lit else NAVY
        cx.box(
            slide,
            px - d / 2,
            py - d / 2,
            d,
            d,
            fill,
            shape=MSO_SHAPE.OVAL,
            name=f"{name}-{i}-node",
        )
        cx.text(
            slide,
            px - d / 2,
            py - d / 2,
            d,
            d,
            str(i + 1),
            24,
            cx.ink_on(fill),
            font=DISPLAY,
            align=PP_ALIGN.CENTER,
            anchor=MSO_ANCHOR.MIDDLE,
            name=f"{name}-{i}-n",
        )
        lw = int(2.4 * IN)
        s_ = math.sin(math.radians(a))
        c_ = math.cos(math.radians(a))
        runs = [
            [
                {
                    "t": nd_["label"],
                    "size": 17,
                    "font": DISPLAY,
                    "color": ORANGE if i == lit else NAVY,
                }
            ]
        ]
        if nd_.get("detail"):
            runs.append([{"t": nd_["detail"], "size": 12.5, "color": LABEL}])
        if s_ > 0.3:
            lx, al, ly, anc = (
                px + d / 2 + int(0.18 * IN),
                PP_ALIGN.LEFT,
                py - int(0.4 * IN),
                MSO_ANCHOR.MIDDLE,
            )
        elif s_ < -0.3:
            lx, al, ly, anc = (
                px - d / 2 - int(0.18 * IN) - lw,
                PP_ALIGN.RIGHT,
                py - int(0.4 * IN),
                MSO_ANCHOR.MIDDLE,
            )
        elif c_ > 0:
            lx, al, ly, anc = (
                px - lw / 2,
                PP_ALIGN.CENTER,
                py - d / 2 - int(0.78 * IN),
                MSO_ANCHOR.BOTTOM,
            )
        else:
            lx, al, ly, anc = (
                px - lw / 2,
                PP_ALIGN.CENTER,
                py + d / 2 + int(0.1 * IN),
                MSO_ANCHOR.TOP,
            )
        cx.text(
            slide,
            lx,
            ly,
            lw,
            int(0.8 * IN),
            runs,
            13,
            NAVY,
            align=al,
            anchor=anc,
            line=1.08,
            name=f"{name}-{i}-label",
        )


def progress_ring(slide, bx, rings, style="ring", unit="%", upto=None, name="rings"):
    """One to four progress rings (or pies) in a row: a tinted track, the value's arc from 12 o'clock
    clockwise, the value set large in the middle (ring) with its label and `detail` underneath.
    rings: [number | {value 0-100, label=None, detail=None, color=None (a role), lit=False}];
    style: "ring" (a donut) or "pie" (a filled sector); unit: appended to the value; upto
    (builds): rings drawn."""
    if style not in ("ring", "pie"):
        raise ValueError('progress_ring: style must be "ring" or "pie"')
    x, y, w, h = _ints(bx)
    rs = [r if isinstance(r, dict) else {"value": r} for r in rings]
    n = len(rs)
    cw = w // n
    D = min(int(cw * 0.8), int(h * 0.66), int(2.9 * IN))
    top = y + int(0.1 * IN) + max(0, (h - D - int(1.4 * IN)) // 3)
    for i, r in enumerate(rs[: _shown(rs, upto)]):
        v = max(0.0, min(100.0, float(r["value"])))
        ccx = x + i * cw + cw // 2
        ccy = top + D // 2
        col = r.get("color") or (ORANGE if r.get("lit") else NAVY)
        ro = D / 2
        ri = 0 if style == "pie" else D * 0.36
        if style == "pie":
            cx.box(
                slide,
                ccx - ro,
                ccy - ro,
                D,
                D,
                TINT,
                shape=MSO_SHAPE.OVAL,
                name=f"{name}-{i}-track",
            )
        else:
            _freeform(
                slide,
                [_sector(ccx, ccy, ro, ri, 0, 359.9)],
                TINT,
                name=f"{name}-{i}-track",
            )
        if v >= 99.95:
            if style == "pie":
                cx.box(
                    slide,
                    ccx - ro,
                    ccy - ro,
                    D,
                    D,
                    col,
                    shape=MSO_SHAPE.OVAL,
                    name=f"{name}-{i}-arc",
                )
            else:
                _freeform(
                    slide,
                    [_sector(ccx, ccy, ro, ri, 0, 359.9)],
                    col,
                    name=f"{name}-{i}-arc",
                )
        elif v > 0:
            _freeform(
                slide,
                [_sector(ccx, ccy, ro, ri, 0, 360 * v / 100)],
                col,
                name=f"{name}-{i}-arc",
            )
        vs = f"{v:g}{unit}"
        if style == "ring":
            cx.text(
                slide,
                ccx - int(ri * 0.95),
                ccy - int(0.4 * IN),
                int(ri * 1.9),
                int(0.8 * IN),
                vs,
                int(D / PT * 0.2),
                NAVY,
                font=DISPLAY,
                align=PP_ALIGN.CENTER,
                anchor=MSO_ANCHOR.MIDDLE,
                name=f"{name}-{i}-value",
                fit=True,
            )
        ly = top + D + int(0.22 * IN)
        runs = []
        if style == "pie":
            runs.append([{"t": vs, "size": 28, "font": DISPLAY, "color": col}])
        if r.get("label"):
            runs.append([{"t": r["label"], "size": 17, "font": DISPLAY, "color": NAVY}])
        if r.get("detail"):
            runs.append([{"t": r["detail"], "size": 13, "color": LABEL}])
        if runs:
            cx.text(
                slide,
                ccx - int(cw * 0.45),
                ly,
                int(cw * 0.9),
                y + h - ly,
                runs,
                13,
                NAVY,
                align=PP_ALIGN.CENTER,
                line=1.1,
                name=f"{name}-{i}-label",
            )


def process_flow(slide, bx, steps, style="chevron", lit=None, upto=None, name="flow"):
    """A process in order. style "chevron": arrow-shaped steps across the box, each with its
    `detail` underneath; "line": numbered nodes on a line, text beneath; "vertical": numbered rows
    down the box, text beside each. steps: [str | {title, detail=None}]; lit: the step in the
    accent, the others pale (without it every step is navy); upto (builds): steps drawn."""
    if style not in ("chevron", "line", "vertical"):
        raise ValueError('process_flow: style must be "chevron", "line" or "vertical"')
    x, y, w, h = _ints(bx)
    st = _norm(steps, "title")
    n = len(st)
    shown = _shown(st, upto)

    def colors(i):
        if lit is None:
            return NAVY, WHITE, NAVY
        if i == lit:
            return ORANGE, WHITE, NAVY
        return cx.tint(NAVY, 14), LABEL, LABEL

    if style == "chevron":
        depth, gp = int(0.32 * IN), int(0.06 * IN)
        sw_ = (w + (n - 1) * (depth - gp)) // n
        bh = int(0.95 * IN)
        for i, s in enumerate(st[:shown]):
            fill, ink, dtxt = colors(i)
            sx = x + i * (sw_ - depth + gp)
            shp = MSO_SHAPE.PENTAGON if i == 0 else MSO_SHAPE.CHEVRON
            b = cx.box(slide, sx, y, sw_, bh, fill, shape=shp, name=f"{name}-{i}-step")
            b.adjustments[0] = depth / bh
            tw = sw_ - int(0.95 * IN)
            size = 15
            while size > 11 and cx.text_lines(s["title"], size, tw) > 2:
                size -= 1
            cx.text(
                slide,
                sx + (int(0.42 * IN) if i else int(0.25 * IN)),
                y,
                tw,
                bh,
                [
                    [
                        {"t": f"{i + 1}  ", "size": size - 3, "color": ink},
                        {"t": s["title"], "bold": True},
                    ]
                ],
                size,
                ink,
                anchor=MSO_ANCHOR.MIDDLE,
                line=1.05,
                name=f"{name}-{i}-title",
            )
            if s.get("detail"):
                cx.text(
                    slide,
                    sx + int(0.2 * IN),
                    y + bh + int(0.2 * IN),
                    sw_ - int(0.5 * IN),
                    y + h - (y + bh + int(0.2 * IN)),
                    s["detail"],
                    13,
                    dtxt,
                    line=1.15,
                    name=f"{name}-{i}-detail",
                )
    elif style == "line":
        d = int(0.62 * IN)
        ly = y + d // 2 + int(0.1 * IN)
        colw = w // n
        cx.line(
            slide,
            x + colw // 2,
            ly,
            x + colw * (n - 1) + colw // 2,
            ly,
            GREY_LINE,
            2.0,
            name=f"{name}-line",
        )
        for i, s in enumerate(st[:shown]):
            fill, ink, dtxt = colors(i)
            px = x + i * colw + colw // 2
            cx.box(
                slide,
                px - d / 2,
                ly - d / 2,
                d,
                d,
                fill,
                shape=MSO_SHAPE.OVAL,
                name=f"{name}-{i}-node",
            )
            cx.text(
                slide,
                px - d / 2,
                ly - d / 2,
                d,
                d,
                str(i + 1),
                22,
                ink,
                font=DISPLAY,
                align=PP_ALIGN.CENTER,
                anchor=MSO_ANCHOR.MIDDLE,
                name=f"{name}-{i}-n",
            )
            runs = [
                [
                    {
                        "t": s["title"],
                        "size": 17,
                        "font": DISPLAY,
                        "color": NAVY if lit in (None, i) else LABEL,
                    }
                ]
            ]
            if s.get("detail"):
                runs.append(
                    [
                        {
                            "t": s["detail"],
                            "size": 13,
                            "color": dtxt if lit is not None else LABEL,
                        }
                    ]
                )
            cx.text(
                slide,
                px - int(colw * 0.46),
                ly + d // 2 + int(0.25 * IN),
                int(colw * 0.92),
                y + h - (ly + d // 2 + int(0.25 * IN)),
                runs,
                13,
                NAVY,
                align=PP_ALIGN.CENTER,
                line=1.1,
                name=f"{name}-{i}-text",
            )
    else:
        d = int(0.6 * IN)
        rh = min(int(1.1 * IN), h // n)
        lx = x + d // 2
        cx.line(
            slide,
            lx,
            y + d // 2,
            lx,
            y + (n - 1) * rh + d // 2,
            GREY_LINE,
            2.0,
            name=f"{name}-line",
        )
        for i, s in enumerate(st[:shown]):
            fill, ink, dtxt = colors(i)
            ry = y + i * rh
            cx.box(
                slide,
                lx - d // 2,
                ry,
                d,
                d,
                fill,
                shape=MSO_SHAPE.OVAL,
                name=f"{name}-{i}-node",
            )
            cx.text(
                slide,
                lx - d // 2,
                ry,
                d,
                d,
                str(i + 1),
                20,
                ink,
                font=DISPLAY,
                align=PP_ALIGN.CENTER,
                anchor=MSO_ANCHOR.MIDDLE,
                name=f"{name}-{i}-n",
            )
            runs = [
                [
                    {
                        "t": s["title"],
                        "size": 18,
                        "font": DISPLAY,
                        "color": NAVY if lit in (None, i) else LABEL,
                    }
                ]
            ]
            if s.get("detail"):
                runs.append(
                    [
                        {
                            "t": s["detail"],
                            "size": 13.5,
                            "color": dtxt if lit is not None else LABEL,
                        }
                    ]
                )
            cx.text(
                slide,
                lx + d // 2 + int(0.3 * IN),
                ry,
                w - d - int(0.3 * IN),
                rh - int(0.05 * IN),
                runs,
                14,
                NAVY,
                line=1.1,
                name=f"{name}-{i}-text",
            )


# ================================================================ table
def _border(cell, side, color, pt):
    tcPr = cell._tc.get_or_add_tcPr()
    tag = {"b": "a:lnB", "t": "a:lnT", "l": "a:lnL", "r": "a:lnR"}[side]
    for old in tcPr.findall(qn(tag)):
        tcPr.remove(old)
    if color is None:
        xml = f'<{tag} xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" w="0"><a:noFill/></{tag}>'
    else:
        xml = (
            f'<{tag} xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" w="{int(pt * 12700)}" '
            f'cap="flat" cmpd="sng" algn="ctr"><a:solidFill><a:srgbClr val="{color}"/></a:solidFill>'
            f'<a:prstDash val="solid"/></{tag}>'
        )
    el = parse_xml(xml)
    # borders come before the fill in a:tcPr
    tcPr.insert(0, el)


def table(
    slide,
    bx,
    columns,
    rows,
    lit=None,
    widths=None,
    align=None,
    size=None,
    first_bold=True,
    upto=None,
    name="table",
):
    """A native table (editable `a:tbl`): a navy header row with white bold column names, body rows
    ruled by hairlines, the first column bold. columns: [str]; rows: [[cell, ...]] (cells are
    text; numbers are shown as given); lit: row indexes (a list or one int) set on the accent tint;
    widths: relative column widths; align: "left" | "right" | "center" per column (numbers read
    best right); size: "standard" (14 pt) or "room" (17 pt); upto (builds): body rows drawn."""
    scale = cx.room_scale(size)
    pt_ = cx._tp("kicker", size)  # 14 pt / 18 pt: a table row reads one size up from `body`
    x, y, w, h = _ints(bx)
    body = rows[: _shown(rows, upto)]
    nrow = len(body) + 1
    nc = len(columns)
    rh = min(int((0.62 if scale else 0.55) * IN), h // max(1, len(rows) + 1))
    gs = slide.shapes.add_table(nrow, nc, Emu(x), Emu(y), Emu(w), Emu(rh * nrow))
    gs.name = name
    tbl = gs.table
    pr = tbl._tbl.tblPr
    for a in ("firstRow", "bandRow"):
        pr.set(a, "0")
    sid = pr.find(qn("a:tableStyleId"))
    if sid is not None:
        sid.text = "{2D5ABB26-0587-4C30-8999-92F81FD0307C}"  # "No Style, No Grid"
    ws = widths or [1] * nc
    tot = float(sum(ws))
    for i, cw in enumerate(ws):
        tbl.columns[i].width = Emu(int(w * cw / tot))
    for r in range(nrow):
        tbl.rows[r].height = Emu(rh)
    lit_rows = {lit} if isinstance(lit, int) else set(lit or [])
    hexc = lambda c: "%02X%02X%02X" % tuple(c)  # noqa: E731
    for r in range(nrow):
        for c in range(nc):
            cell = tbl.cell(r, c)
            head = r == 0
            val = columns[c] if head else body[r - 1][c]
            tf = cell.text_frame
            tf.word_wrap = True
            cell.margin_left = cell.margin_right = int(0.14 * IN)
            cell.margin_top = cell.margin_bottom = int(0.05 * IN)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            p = tf.paragraphs[0]
            al = align[c] if align and c < len(align) else "left"
            p.alignment = {
                "left": PP_ALIGN.LEFT,
                "right": PP_ALIGN.RIGHT,
                "center": PP_ALIGN.CENTER,
            }[al]
            run = p.add_run()
            run.text = str(val)
            f = run.font
            f.size = Pt(pt_)
            f.name = cx.BODY
            f.bold = bool(head or (first_bold and c == 0))
            f.color.rgb = WHITE if head else NAVY
            lit_row = (r - 1) in lit_rows and not head
            cell.fill.solid()
            cell.fill.fore_color.rgb = (
                NAVY if head else cx.TINT_ORANGE if lit_row else WHITE
            )
            for side in ("l", "r", "t"):
                _border(cell, side, None, 0)
            _border(cell, "b", None if head else hexc(RULE), 0.75)
    return gs


# ================================================================ gallery / catalogue helpers
PATTERNS = (
    "agenda",
    "contents",
    "term_rows",
    "section_break",
    "map_regions",
    "funnel",
    "pyramid",
    "cycle",
    "progress_ring",
    "process_flow",
    "table",
    "layout_grid",
)
