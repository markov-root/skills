"""Native chart construction, styling, axes, and legends."""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta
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
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Emu, Pt

from . import brand, kit as dk
from .component_primitives import NOTES, box, dot, halo, line, logo, text
from .component_theme import (
    BG,
    BODY,
    GREY_LINE,
    GRID,
    IN,
    LABEL,
    NAVY,
    ORANGE,
    PT,
    REGION_GROUND,
    REGION_INK,
    TEXTURES,
    WHITE,
    _tp,
    texture,
    tint,
)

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
            # Known category-line error-bar defect (dev task 0049); preserve behavior in the split.
            errs += [(0, 0)] * (longest - len(errs))  # noqa: F821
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
