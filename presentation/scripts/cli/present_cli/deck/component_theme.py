"""Theme roles, palette, geometry and the active deck parts."""

from __future__ import annotations

from pptx.dml.color import RGBColor
from pptx.util import Pt

from . import brand, kit as dk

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

BG = brand.color("surface")  # label grounds: the slide's own colour, so a ground never shows

REGION_INK, REGION_GROUND = 45, 7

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
