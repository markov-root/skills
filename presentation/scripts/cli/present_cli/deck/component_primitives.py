"""Native shape and text primitives, including shared drawing state."""

from __future__ import annotations

from lxml import etree
from pathlib import Path
from pptx.enum.dml import MSO_LINE_DASH_STYLE
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Emu, Pt

from . import brand, kit as dk
from .component_theme import (
    BODY,
    GREY_LINE,
    IN,
    LABEL,
    NAVY,
    PT,
    RULE,
    TEXTURES,
    TINT,
    WHITE,
    X0,
    X1,
    Y0,
    _tp,
    texture,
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

NOTES: list[str] = []  # advisories a build collects (the worker reports them as warnings)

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
