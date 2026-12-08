"""The component catalogue and the declarative adapter (tasks 0015 AC-4, 0017; ADR 0009).

A slide is data: `{id, component, with, builds}`. `with` holds the component's own arguments plus
slide-level keys (`title`, `sources`, `takeaway`, and for charts `rail`, `legend`). Values are
plain YAML/JSON; a few string forms are converted before the call:

- `"@<role>"` → that brand colour role (`@accent`, `@ink`, …);
- `"@date:YYYY-MM-DD"` → a spreadsheet date serial (date axes);
- `"@data:<file>"` → the parsed contents of a CSV/JSON file in the deck's `src/` (task 0017);
- mapping keys `"3"` → 3 and `"0,3"` → (0, 3) (per-point overrides);
- `data: {file, categories, series: [{name, col}]}` (or long format `{file, category, series,
  value}`) on `chart_bar` / `chart_line` → the categories and series, read from a CSV/JSON file
  in the deck's `src/` (`reshape_data`).

Each catalogued component has a generated JSON Schema of its `with` (`schema_for`); a slide is
validated against it before anything renders.
"""

from __future__ import annotations

import csv
import inspect
import json
import re
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any, Callable

from pptx.dml.color import RGBColor

from . import brand
from . import components as cx

# How the adapter calls a component: "chart" through chart_slide's draw(slide, box, stage);
# "panel" on a fresh frame slide per build step; "deck" builds its own slide(s).
KINDS = {
    "chart_xy": "chart",
    "chart_line": "chart",
    "chart_bar": "chart",
    "chain": "panel",
    "compare": "panel",
    "cards": "panel",
    "stat_in_context": "panel",
    "term": "panel",
    "timeline": "panel",
    "agent_grid": "panel",
    "pipeline": "panel",
    "waffle": "panel",
    "score_table": "panel",
    "defense_in_depth": "panel",
    "capability_index": "chart",
    "big_number": "panel",
    "ladder_focus": "panel",
    "race_lanes": "panel",
    "number_line_stat": "panel",
    "quote_pair": "panel",
    "numbered_rows": "panel",
    "grouped_columns": "panel",
    "continuum": "panel",
    "equation": "panel",
    "agenda": "panel",
    "contents": "panel",
    "term_rows": "panel",
    "map_regions": "panel",
    "funnel": "panel",
    "pyramid": "panel",
    "cycle": "panel",
    "progress_ring": "panel",
    "process_flow": "panel",
    "table": "panel",
    "layout_grid": "panel",
    "section_break": "deck",
    "closing_slide": "deck",
    "screenshot": "panel",
    "quote_slide": "deck",
    "title_slide": "deck",
    "one_thing": "deck",
    "section_divider": "deck",
    "walk_slides": "deck",
}
INJECTED = {"slide", "prs", "base", "bx", "box_", "draw", "notes"}
SLIDE_KEYS = {
    "title": {"type": "string", "description": "slide title (sentence case)"},
    "sources": {
        "type": "array",
        "description": "footer sources: strings, or {publisher, title, when, url} "
        "or {publisher, dataset, data_to, url}",
        "items": {
            "oneOf": [
                {"type": "string"},
                {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "publisher": {"type": "string"},
                        "title": {"type": "string"},
                        "when": {"type": "string"},
                        "dataset": {"type": "string"},
                        "data_to": {"type": "string"},
                        "url": {"type": "string"},
                        "text": {"type": "string"},
                        "short": {"type": "string"},
                    },
                },
            ]
        },
    },
    "subtitle": {
        "type": "string",
        "description": "one line under the title (the `subtitle` role). A title that wraps is too long "
        "(`title_wraps` warns): shorten it and put the rest here",
    },
    "takeaway": {
        "description": "the slide's key point: a sentence, or [lead, rest]",
        "oneOf": [
            {"type": "string"},
            {
                "type": "array",
                "items": {"type": "string"},
                "minItems": 2,
                "maxItems": 2,
            },
        ],
    },
}
CHART_KEYS = {
    "rail": {
        "type": "object",
        "description": "kwargs for the side rail (head, hero, unit, context, facts, note)",
    },
    "legend": {
        "type": "array",
        "description": "[[kind, colour, text]] or [[kind, colour, text, logo]] under the chart; `logo` is "
        "a provider logo: an image in src/, or @logo:<slug> from the brand's logo folder",
        "items": {"type": "array", "minItems": 3, "maxItems": 4},
    },

    "rail_side": {"enum": ["right", "left"]},
    "legend_sync": {
        "oneOf": [{"type": "boolean"}, {"type": "array", "items": {"type": "integer"}}],
        "description": "the legend grows with the builds (true: k items at build k); room for the full legend is reserved",
    },
    "takeaway_below": {
        "type": "boolean",
        "description": (
            "rail-less full-width chart (lesson 0008): no side panel or divider; the visual "
            "spans the full content width and the takeaway renders as one line under the "
            "content — omit `takeaway` and the title carries it instead. Cannot be combined "
            "with `rail`."
        ),
    },
    "rail_sync": {
        "oneOf": [{"type": "boolean"}, {"type": "array", "items": {"type": "integer"}}]
    },
    "direction": {
        "enum": ["lower", "higher"],
        "description": "the reading direction, set as 'Lower is better' / 'Higher is better' at "
        "the right end of the legend row",
    },
}
RESHAPES = ("chart_bar", "chart_line")  # components that take `data:` in place of categories/series
STYLE = {
    "color": {"type": "string", "pattern": r"^@([a-z][a-z0-9_]*|model:[A-Za-z0-9_.-]+)$",
              "description": "a colour role, e.g. @ink, or a model's colour, @model:claude"},
    "texture": {"enum": list(cx.TEXTURES)},
    "model": {"type": "string", "description": "a model id (luna, claude, gemini): the series takes that model's colour (tokens roles.models)"},
}
DATA_SCHEMA = {
    "type": "object",
    "description": (
        "the chart's rows from a CSV/JSON file in src/. Wide: {file, categories: <column>, "
        "series: [{name, col, color, texture}]} (one column per series). Long: {file, category: "
        "<column>, series: <column>, value: <column>, styles: {<series>: {color, texture}}} "
        "(pivoted)."
    ),
    "required": ["file"],
    "additionalProperties": False,
    "properties": {
        "file": {"type": "string", "description": "a .csv or .json file in the deck's src/"},
        "categories": {"type": "string", "description": "wide: the category column"},
        "category": {"type": "string", "description": "long: the category column"},
        "value": {"type": "string", "description": "long: the value column"},
        "series": {
            "oneOf": [
                {"type": "string", "description": "long: the series-name column"},
                {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "required": ["name"],
                        "additionalProperties": True,
                        "properties": {
                            "name": {"type": "string"},
                            "col": {"type": "string", "description": "wide: the value column"},
                            **STYLE,
                        },
                    },
                },
            ]
        },
        "styles": {
            "type": "object",
            "description": "long: per-series style, {name: {color, texture}}",
            "additionalProperties": {"type": "object", "properties": STYLE},
        },
        "encoding": {"enum": ["color", "texture", "both"], "default": "color",
                     "description": "how series differ: `color` (default: one colour per series, solid, "
                     "a series named for a model takes that model's colour), `texture` (one colour, "
                     "a texture per series) or `both` (colour and texture, the pre-2.0 default)"},
        "sort": {"type": "string", "description": "sort the rows by this column"},
        "desc": {"type": "boolean"},
    },
}
IMAGE_ARGS = ("png", "org_logo", "portrait_img", "photo", "qr")
FORWARDS = {"walk_slides": "timeline"}
# `build: per_item`: the argument whose length is the build count (+ extra builds after the last item)
ITEM_ARG = {
    "cards": ("items", 0), "numbered_rows": ("rows", 0), "chain": ("steps_", 0), "compare": ("columns", 0),
    "quote_pair": ("quotes", 0), "grouped_columns": ("groups", 0), "equation": ("terms", 0),
    "agenda": ("items", 0), "contents": ("parts", 0), "term_rows": ("rows", 1),
    "process_flow": ("steps", 0), "funnel": ("stages", 0), "pyramid": ("levels", 0),
    "cycle": ("nodes", 0), "table": ("rows", 0),
}
COLOUR_REF = {
    "type": "string",
    "pattern": r"^@([a-z][a-z0-9_]*|model:[A-Za-z0-9_.-]+)$",
    "description": "a colour role, e.g. @accent",
}


@dataclass(frozen=True)
class Component:
    name: str
    kind: str
    fn: Callable[..., Any]

    @property
    def params(self) -> list[inspect.Parameter]:
        own = [
            p
            for p in inspect.signature(self.fn).parameters.values()
            if p.name not in INJECTED
            and p.kind not in (p.VAR_POSITIONAL, p.VAR_KEYWORD)
        ]
        if (
            self.name in FORWARDS
        ):  # **kwargs forwarded to another component (walk_slides → timeline)
            names = {p.name for p in own}
            own += [
                p
                for p in inspect.signature(
                    getattr(cx, FORWARDS[self.name])
                ).parameters.values()
                if p.name not in INJECTED | names | {"events", "upto", "walk"}
                and p.kind not in (p.VAR_POSITIONAL, p.VAR_KEYWORD)
            ]
        return own

    @property
    def builds_param(self) -> str | None:
        names = {p.name for p in self.params}
        return "upto" if "upto" in names else None


CATALOGUE: dict[str, Component] = {
    n: Component(n, k, getattr(cx, n)) for n, k in KINDS.items()
}


# Types of arguments that have no default to infer from (the library carries no annotations).
TYPE_HINTS = {
    "series": "array",
    "categories": "array",
    "steps_": "array",
    "columns": "array",
    "items": "array",
    "bars": "array",
    "events": "array",
    "agents": "array",
    "modules": "array",
    "parts": "array",
    "x_axis": "object",
    "y_axis": "object",
    "colors": "object",
    "reference_line": "object",
    "highlight": "array",
    "data": "object",
    "value": "string",
    "what": "string",
    "word": "string",
    "definition": "string",
    "quote": "string",
    "who": "string",
    "lead": "string",
    "rest": "string",
    "png": "string",
    "org_logo": "string",
    "portrait_img": "string",
    "speakers": "array",  # ["Name · Role"] or [{name, role, photo}]
    "bubbles": "array",
    "legend": "array",
    "points": "array",
    "axis_break": "array",
    "rungs": "array",
    "lanes": "array",
    "ticks": "array",
    "targets": "array",
    "marks": "array",
    "blocks": "array",
    "lines": "array",
    "window": "object",
    "records": "array",
    "quotes": "array",
    "groups": "array",
    "terms": "array",
    "left": "object",
    "right": "object",
    "ops": "array",
    "stages": "array",
    "levels": "array",
    "nodes": "array",
    "rings": "array",
    "steps": "array",
    "pins": "array",
    "widths": "array",
    "align": "array",
    "rows": "array",
    "layers": "array",
    "threats": "array",
    "providers": "array",
    "scale": "array",
    "total": "integer",
    "count": "integer",
    "module_n": "integer",
    "module_on": "integer",
    "part_on": "integer",
}
DATA_REF = {"type": "string", "pattern": "^@data:"}


def _param_schema(p: inspect.Parameter) -> dict[str, Any]:
    d = p.default
    if p.name == "size" and d in (None, "standard"):  # the type scale (cx.type, brand `type` roles)
        return {"enum": ["standard", "room"],
                "description": "type scale for this component: standard (screen) or room (lecture "
                "room); omitted = the deck's `scale:`"}
    hint = TYPE_HINTS.get(p.name)
    if hint is not None and (d is inspect.Parameter.empty or d is None):
        return (
            {"anyOf": [{"type": hint}, DATA_REF]}
            if hint in ("array", "object")
            else {"type": hint}
        )
    if d is inspect.Parameter.empty or d is None:
        return {}
    if isinstance(d, Enum):
        return {"type": "string", "enum": sorted(m.name.lower() for m in type(d))}
    if isinstance(d, RGBColor):
        return dict(COLOUR_REF)
    if isinstance(d, bool):
        return {"type": "boolean"}
    if isinstance(d, (int, float)):
        return {"type": "number"}
    if isinstance(d, str):
        return {"type": "string"}
    if isinstance(d, (tuple, list)):
        return {"type": "array"}
    if isinstance(d, dict):
        return {"type": "object"}
    return {}


def schema_for(name: str) -> dict[str, Any]:
    """The JSON Schema of `with` for one component (generated from its signature)."""
    comp = CATALOGUE[name]
    props: dict[str, Any] = {}
    required = []
    for p in comp.params:
        if p.name in ("title", "sources"):
            continue  # slide-level keys below
        if p.name == "upto":
            continue  # set by `builds`
        props[p.name] = _param_schema(p)
        if p.default is inspect.Parameter.empty:
            required.append(p.name)
    props.update(SLIDE_KEYS)
    for (comp_name, arg), sch in ITEM_SCHEMAS.items():
        if comp_name == name and arg in props:
            props[arg] = (
                {"anyOf": [sch, DATA_REF]} if sch.get("type") == "array" else sch
            )
    if comp.kind == "chart":
        props.update(CHART_KEYS)
        props["overlays"] = overlay_schema()
    if name in RESHAPES:
        props["encoding"] = DATA_SCHEMA["properties"]["encoding"]
        props["data"] = DATA_SCHEMA
        props["reference_line"] = REFERENCE_LINE_SCHEMA
    if name == "chart_xy":
        props["reference_line"] = REFERENCE_LINE_SCHEMA
    if name == "chart_bar":
        props["highlight"] = HIGHLIGHT_SCHEMA
    if comp.kind == "panel":
        props["box"] = {
            "type": "array",
            "items": {"type": "number"},
            "minItems": 4,
            "maxItems": 4,
            "description": "the component's box [x, y, w, h] in inches (default: the content area)",
        }
        props["overlays"] = overlay_schema()
        props["reveal"] = {
            "type": "boolean",
            "description": "builds reveal the component item by item (default true); false keeps it whole and builds only the overlays",
        }
    sig = {p.name for p in comp.params}
    if comp.kind != "deck" or "title" in sig:
        required.append("title")
    extra: dict[str, Any] = {}
    if name in RESHAPES:  # `data` stands in for categories + series
        required = [r for r in required if r not in ("categories", "series")]
        extra["anyOf"] = [{"required": ["categories", "series"]}, {"required": ["data"]}]
    return {
        **extra,
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": f"slides.yaml `with` for component {name} ({comp.kind})",
        "type": "object",
        "additionalProperties": False,
        "properties": props,
        "required": sorted(set(required)),
    }


def _obj(required, **props):
    return {"type": "object", "required": required, "additionalProperties": False, "properties": props}


_S = {"type": "string"}
# Item shapes for list arguments (the signature carries only "array"); applied by schema_for.
ITEM_SCHEMAS: dict[tuple[str, str], dict[str, Any]] = {
    ("quote_pair", "quotes"): {"type": "array", "minItems": 2, "maxItems": 2,
                               "items": _obj(["head", "text", "who"], head=_S, text=_S, who=_S)},
    ("quote_pair", "contrast"): {"oneOf": [_S, {"type": "array", "items": _S, "minItems": 2, "maxItems": 2}],
                                 "description": "the line above the quotes: text, or [plain, accent part]"},
    ("numbered_rows", "rows"): {"type": "array", "items": {"oneOf": [
        _obj(["head", "text"], head=_S, text=_S),
        {"type": "array", "items": _S, "minItems": 2, "maxItems": 2}]}},
    ("numbered_rows", "foot"): {"type": "array", "items": {"type": "array", "items": _S, "minItems": 2, "maxItems": 2},
                                "description": "[[head, body], …] under a navy rule"},
    ("grouped_columns", "groups"): {"type": "array", "items": _obj(
        ["head", "items"], head=_S, items={"type": "array", "items": _S})},
    ("continuum", "marks"): {"type": "array", "items": {
        "type": "array", "minItems": 2, "maxItems": 2,
        "prefixItems": [{"type": "number", "minimum": 0, "maximum": 1}, _S]},
        "description": "[[position 0..1, label], …]"},
    ("continuum", "left"): _obj(["head"], head=_S, sub=_S),
    ("continuum", "right"): _obj(["head"], head=_S, sub=_S),
    ("equation", "terms"): {"type": "array", "minItems": 1, "items": {"oneOf": [
        _S, _obj(["head"], head=_S, sub=_S)]}},
    ("equation", "result"): {"oneOf": [_S, _obj(["head"], head=_S, sub=_S)]},
    ("equation", "hot"): {"type": "integer", "minimum": 0,
                          "description": "index of the one box in the accent (the result is len(terms))"},
    ("equation", "ops"): {"type": "array", "items": _S},
    ("contents", "parts"): {"type": "array", "minItems": 1, "items": {"oneOf": [
        _S, _obj(["title"], title=_S, id=_S, description=_S, weight={"type": "number", "exclusiveMinimum": 0})]},
        "description": "omit to use the deck's `parts:` (deck.yaml), the one list the section breaks also read"},
    ("contents", "current"): {"oneOf": [_S, {"type": "integer", "minimum": 1}],
                              "description": "a part (id, title or 1-based number) set in the accent"},
    ("term_rows", "rows"): {"type": "array", "minItems": 1, "items": _obj(
        ["term", "bullets"], term=_S, bullets={"type": "array", "items": _S},
        detail={"oneOf": [_S, _obj(["text"], head=_S, text=_S)]})},
    ("section_break", "parts"): {"type": "array", "minItems": 1, "items": {"oneOf": [
        _S, _obj(["title"], title=_S, id=_S, description=_S, weight={"type": "number", "exclusiveMinimum": 0})]},
        "description": "omit to use the deck's `parts:` (deck.yaml)"},
    ("section_break", "part"): {"oneOf": [_S, {"type": "integer", "minimum": 1}],
                                "description": "this break's part: an id, a title or a 1-based number in `parts:`"},
    ("section_break", "progress"): {"enum": ["equal", "proportional", False],
                                    "description": "the progress strip along the foot; default `equal` when `part` is given"},
    ("agenda", "items"): {"type": "array", "minItems": 1, "items": _S},
    ("agenda", "descriptions"): {"type": "array", "items": _S},
    ("section_break", "number"): {"oneOf": [{"type": "integer"}, _S],
                                  "description": "the section number (an integer is shown 01) or a short string"},
    ("section_break", "outline"): {"type": "array", "items": _S,
                                   "description": "section names for the table of contents along the foot"},
    ("map_regions", "highlight"): {"type": "array", "items": _S, "description":
                                   "ISO 3166-1 alpha-3 codes or regions (a continent, EU, G7) in the accent"},
    ("map_regions", "context"): {"type": "array", "items": _S, "description":
                                 "codes or regions in the ink (the second group)"},
    ("map_regions", "focus"): {"oneOf": [
        {"enum": ["world", "europe", "africa", "asia", "north_america", "south_america", "oceania", "middle_east"]},
        {"type": "array", "items": {"type": "number"}, "minItems": 4, "maxItems": 4},
        {"type": "array", "items": _S, "minItems": 1}],
        "description": "a preset, a [lon0, lat0, lon1, lat1] window, or codes to frame"},
    ("map_regions", "style"): {"enum": ["shapes", "dots"]},
    ("map_regions", "pitch"): {"type": "number", "description": "dots style: dot spacing in inches (default 0.12)"},
    ("map_regions", "pins"): {"type": "array", "items": {
        "type": "object", "required": ["label"], "additionalProperties": False, "properties": {
            "iso": _S, "lon": {"type": "number"}, "lat": {"type": "number"}, "label": _S, "detail": _S,
            "side": {"enum": ["left", "right"]}}},
        "description": "[{iso | lon + lat, label, detail, side}]"},
    ("funnel", "stages"): {"type": "array", "minItems": 2, "items": {"oneOf": [
        _S, _obj(["label"], label=_S, value={"type": ["number", "string"]}, detail=_S)]}},
    ("pyramid", "levels"): {"type": "array", "minItems": 2, "items": {"oneOf": [
        _S, _obj(["label"], label=_S, detail=_S)]}},
    ("cycle", "nodes"): {"type": "array", "minItems": 3, "items": {"oneOf": [
        _S, _obj(["label"], label=_S, detail=_S)]}},
    ("progress_ring", "rings"): {"type": "array", "minItems": 1, "maxItems": 4, "items": {"oneOf": [
        {"type": "number", "minimum": 0, "maximum": 100},
        _obj(["value"], value={"type": "number", "minimum": 0, "maximum": 100}, label=_S, detail=_S,
             color=COLOUR_REF, lit={"type": "boolean"})]}},
    ("progress_ring", "style"): {"enum": ["ring", "pie"]},
    ("process_flow", "steps"): {"type": "array", "minItems": 2, "items": {"oneOf": [
        _S, _obj(["title"], title=_S, detail=_S)]}},
    ("process_flow", "style"): {"enum": ["chevron", "line", "vertical"]},
    ("table", "columns"): {"type": "array", "minItems": 1, "items": _S},
    ("table", "rows"): {"type": "array", "items": {"type": "array", "items": {"type": ["string", "number"]}}},
    ("table", "lit"): {"oneOf": [{"type": "integer", "minimum": 0},
                                 {"type": "array", "items": {"type": "integer", "minimum": 0}}],
                       "description": "body row index(es) on the accent tint"},
    ("table", "widths"): {"type": "array", "items": {"type": "number", "exclusiveMinimum": 0}},
    ("table", "align"): {"type": "array", "items": {"enum": ["left", "right", "center"]}},
    ("layout_grid", "layout"): {"enum": ["full", "title_left", "split", "thirds", "quarters", "agenda",
                                         "rail_right", "band"]},
    ("chart_bar", "series"): {"type": "array", "items": {
        "type": "array", "minItems": 3, "maxItems": 4,
        "description": "[name, values, colour, texture?]"}},
    ("chain", "steps_"): {"type": "array", "items": _obj(
        ["title"], title=_S, detail=_S, date=_S, key={"type": "boolean"}, muted={"type": "boolean"})},
}

REFERENCE_LINE_SCHEMA = {
    "type": "object",
    "description": "a line across the plot at an axis value, e.g. {value: 50, label: 'Chance "
    "level', dash: true}; axis: 'x' or 'y' (default: the value axis)",
    "required": ["value"],
    "additionalProperties": False,
    "properties": {
        "value": {"type": "number"},
        "label": {"type": "string"},
        "axis": {"enum": ["x", "y"]},
        "dash": {"oneOf": [{"type": "boolean"}, {"type": "string"}]},
        "color": STYLE["color"],
        "weight": {"type": "number"},
        "label_size": {"type": "number"},
        "label_pos": {"enum": ["top", "bottom"], "description": "vertical line: label under the plot (default) or inside its top"},
    },
}
HIGHLIGHT_SCHEMA = {
    "type": "array",
    "description": "single bars to recolour: [{series, category, color (default @accent), texture "
    "(default solid)}]; series and category by name or index",
    "items": {
        "type": "object",
        "required": ["series", "category"],
        "additionalProperties": False,
        "properties": {
            "series": {"type": ["string", "integer"]},
            "category": {"type": ["string", "integer"]},
            "color": STYLE["color"],
            "texture": STYLE["texture"],
        },
    },
}

# Primitives a panel slide may layer over its component, from a given build step. Geometry is in
# inches from the slide's top-left; colours are roles; fonts are "@font:<role>".
PRIMITIVES = ("text", "label", "box", "rule", "vrule", "line", "dot", "annotate", "icon_dot")
INCH_KEYS = {"x", "y", "w", "h", "x1", "y1", "x2", "y2", "cx", "cy", "d"}


def _primitive_schema(name: str) -> dict[str, Any]:
    props, required = {}, []
    for p in inspect.signature(getattr(cx, name)).parameters.values():
        if p.name == "slide" or p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD):
            continue
        props[p.name] = {"type": "number"} if p.name in INCH_KEYS else _param_schema(p)
        if p.name == "dash":  # a flag, or a named dash style (cx.DASHES)
            props["dash"] = {"oneOf": [{"type": "boolean"}, {"enum": sorted(cx.DASHES)}]}
        if p.default is inspect.Parameter.empty:
            required.append(p.name)
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": props,
        "required": required,
    }


def overlay_schema() -> dict[str, Any]:
    return {
        "type": "array",
        "description": "primitives drawn over the component: [{primitive, from, with}]",
        "items": {
            "type": "object",
            "required": ["primitive", "with"],
            "additionalProperties": False,
            "properties": {
                "primitive": {"enum": list(PRIMITIVES)},
                "from": {"type": "integer", "minimum": 1},
                "with": {"type": "object"},
            },
            "allOf": [
                {
                    "if": {"properties": {"primitive": {"const": n}}},
                    "then": {"properties": {"with": _primitive_schema(n)}},
                }
                for n in PRIMITIVES
            ],
        },
    }


# Component length arguments that the library takes in EMU; slides.yaml gives them in inches.
LENGTH_PARAMS = {"box_h", "value_w", "desc_w", "logo_h", "disp_w", "pitch", "lab_w", "axis_y"}


def coerce(fn, kw: dict[str, Any], lengths: set[str]) -> dict[str, Any]:
    """Inches → EMU for length arguments; enum names ("right") → the enum a default is drawn from."""
    sig = inspect.signature(fn).parameters
    out = {}
    for k, v in kw.items():
        default = sig[k].default if k in sig else None
        if k in lengths and isinstance(v, (int, float)) and not isinstance(v, bool):
            v = int(v * cx.IN)
        elif isinstance(v, str) and isinstance(default, Enum):
            v = type(default)[v.upper()]
        out[k] = v
    return out


def draw_overlay(slide, ov: dict[str, Any]) -> None:
    fn = getattr(cx, ov["primitive"])
    fn(slide, **coerce(fn, ov["with"], INCH_KEYS))


def all_schemas() -> dict[str, dict[str, Any]]:
    return {n: schema_for(n) for n in sorted(CATALOGUE)}


# --------------------------------------------------------------------------- value conversion


def _load_data(src: Path, rel: str) -> Any:
    p = (src / rel).resolve()
    if src.resolve() not in p.parents:
        raise ValueError(f"@data:{rel} is outside the deck's src/")
    if p.suffix == ".json":
        return json.loads(p.read_text(encoding="utf-8"))
    if p.suffix == ".csv":
        with p.open(encoding="utf-8", newline="") as fh:
            rows = list(csv.DictReader(fh))
        return [{k: _num(v) for k, v in r.items()} for r in rows]
    raise ValueError(f"@data:{rel}: only .csv and .json are supported")


def _num(v: str) -> Any:
    try:
        return int(v)
    except ValueError:
        try:
            return float(v)
        except ValueError:
            return v


VISUALS: dict[str, Path] = {}  # visual key → resolved version folder, set per build (task 0009)


def visual_frame(slide_id: str, arg: str, ref: str) -> Path:
    """`<key>` → the version's first PNG frame; `<key>/<frame>` → that frame (with or without .png)."""
    key, _, frame = _split_key(ref)
    vdir = VISUALS.get(key)
    if vdir is None:
        raise ValueError(f"{slide_id}: {arg} @visual:{key} is not pinned in deck.yaml `visuals:`")
    if frame:
        cand = [vdir / frame, vdir / f"{frame}.png"]
        hit = next((c for c in cand if c.is_file()), None)
        if hit is None:
            raise ValueError(f"{slide_id}: {arg} @visual:{ref}: no frame {frame!r} in {vdir.name}")
        return hit
    frames = sorted(vdir.glob("*.png"))
    if not frames:
        raise ValueError(f"{slide_id}: {arg} @visual:{key}: {vdir.name} holds no PNG frame")
    return frames[0]


def _split_key(ref: str) -> tuple[str, str, str]:
    """Keys may themselves contain '/' (cross-talk paths): the longest pinned key wins."""
    for key in sorted(VISUALS, key=len, reverse=True):
        if ref == key:
            return key, "", ""
        if ref.startswith(key + "/"):
            return key, "/", ref[len(key) + 1:]
    key, _, frame = ref.partition("/")
    return key, "/", frame


def convert(
    value: Any, src: Path | None = None, data_used: set[str] | None = None
) -> Any:
    if isinstance(value, str) and value.startswith("@"):
        if value.startswith("@visual:"):  # resolved by the image-argument step (task 0009)
            return value
        if value.startswith("@date:"):
            return cx.serial(value[6:])
        if value.startswith("@font:"):
            return brand.font(value[6:])
        if value.startswith("@model:"):  # a model id's colour (tokens roles.models)
            return brand.model_color(value[7:])
        if value.startswith("@logo:"):  # a provider logo in the consumer's logo folder
            return str(cx.logo_path(value[6:]))
        if value.startswith("@data:"):
            if src is None:
                raise ValueError("@data: needs a deck src/ folder")
            if data_used is not None:
                data_used.add(value[6:])
            return _load_data(src, value[6:])
        return brand.color(value[1:])
    if isinstance(value, list):
        return [convert(v, src, data_used) for v in value]
    if isinstance(value, dict):
        out = {}
        for k, v in value.items():
            if isinstance(k, str) and re.fullmatch(r"\d+", k):
                k = int(k)
            elif isinstance(k, str) and re.fullmatch(r"\d+,\d+", k):
                k = tuple(int(x) for x in k.split(","))
            out[k] = convert(v, src, data_used)
        return out
    return value


def sources(items: list[Any] | None) -> list[Any]:
    out = []
    for s in items or []:
        if isinstance(s, str):
            out.append(s)
        elif "dataset" in s:
            out.append(
                cx.dataset(
                    s["publisher"], s["dataset"], s["data_to"], url=s.get("url"), short=s.get("short")
                )
            )
        elif "text" in s:
            out.append(cx.link(s["text"], s.get("url"), short=s.get("short")))
        else:
            out.append(
                cx.src(s["publisher"], s["title"], s["when"], url=s.get("url"), short=s.get("short"))
            )
    return out


DEFAULT_COLORS = (cx.NAVY, cx.BLUE, cx.GREY)  # series colours when a data series names none
DEFAULT_TEXTURES = ("solid", "hatched", "dotted", "backhatched")


def _col(rows: list[dict[str, Any]], col: str, what: str, ref: str) -> None:
    if rows and col not in rows[0]:
        raise ValueError(f"data {ref}: no column {col!r} for {what} (columns: {sorted(rows[0])})")


def reshape_data(component: str, w: dict[str, Any], src: Path | None,
                 data_used: set[str] | None = None) -> dict[str, Any]:
    """Replace `data: {...}` by the `categories` and `series` a chart component takes (see the
    module docstring); the file is a CSV/JSON in src/ that stays one source of truth. `w` has been
    through `convert`, so colours are already colours."""
    spec = w.pop("data", None)
    if spec is None:
        return w
    if "categories" in w or "series" in w:
        raise ValueError("data: cannot be combined with categories/series; give one or the other")
    if src is None:
        raise ValueError("data: needs a deck src/ folder")
    ref = spec["file"]
    rows = _load_data(src, ref)
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise ValueError(f"data {ref}: expected a table (a list of rows)")
    if data_used is not None:
        data_used.add(ref)
    if spec.get("sort"):
        _col(rows, spec["sort"], "sort", ref)
        rows = sorted(rows, key=lambda r: r[spec["sort"]], reverse=bool(spec.get("desc")))
    long = "category" in spec
    if long == ("categories" in spec):
        raise ValueError(f"data {ref}: give `categories` (wide) or `category`+`series`+`value` (long)")
    if long:
        for key in ("category", "value"):
            _col(rows, spec[key], key, ref)
        if not isinstance(spec.get("series"), str):
            raise ValueError(f"data {ref}: long format needs `series: <column>`")
        _col(rows, spec["series"], "series", ref)
        cats = list(dict.fromkeys(r[spec["category"]] for r in rows))
        names = list(dict.fromkeys(r[spec["series"]] for r in rows))
        cells = {(r[spec["series"]], r[spec["category"]]): r[spec["value"]] for r in rows}
        specs = [{"name": n, "values": [cells.get((n, c)) for c in cats]} for n in names]
    else:
        _col(rows, spec["categories"], "categories", ref)
        cats = [r[spec["categories"]] for r in rows]
        specs = []
        for sp in spec.get("series") or []:
            if "col" not in sp:
                raise ValueError(f"data {ref}: wide series {sp.get('name')!r} needs `col`")
            _col(rows, sp["col"], f"series {sp['name']!r}", ref)
            specs.append({**{k: v for k, v in sp.items() if k != "col"},
                          "values": [r[sp["col"]] for r in rows]})
        if not specs:
            raise ValueError(f"data {ref}: wide format needs `series: [{{name, col}}]`")
    styled = spec.get("styles") or {}
    enc = spec.get("encoding", "color")
    if enc not in ("color", "texture", "both"):
        raise ValueError(f"data {ref}: encoding must be color, texture or both, not {enc!r}")
    known = brand.models()
    palette = list(brand.series()) or list(DEFAULT_COLORS)
    out = []
    for i, s in enumerate(specs):
        s = {**styled.get(s["name"], {}), **s}  # long format: `styles: {name: {color, texture}}`
        mid = s.get("model") or (s["name"] if str(s["name"]).lower() in known else None)
        if enc == "texture":  # one colour, the series differ by texture
            color = s.get("color") or palette[0]
            tex = s.get("texture") or DEFAULT_TEXTURES[i % len(DEFAULT_TEXTURES)]
        else:  # colour encoding: textures off unless a series asks for one
            color = s.get("color") or (brand.model_color(mid) if mid else palette[i % len(palette)])
            tex = s.get("texture") or (DEFAULT_TEXTURES[i % len(DEFAULT_TEXTURES)] if enc == "both" else "solid")
        if component == "chart_bar":
            out.append([s["name"], s["values"], color, tex])
        else:
            out.append({k: v for k, v in s.items() if k not in ("texture", "color", "model")}
                       | {"color": color})
    w["categories"], w["series"] = cats, out
    return w


# --------------------------------------------------------------------------- the adapter

PANEL_BOX = (
    cx.X0,
    cx.Y0 + int(0.65 * cx.IN),
    cx.X1 - cx.X0,
    cx.Y1 - cx.Y0 - int(0.65 * cx.IN),
)
FULL_BOX = (cx.X0, cx.Y0, cx.X1 - cx.X0, cx.Y1 - cx.Y0)


def render_slide(prs, base, slide: dict[str, Any], *, src: Path | None = None,
                 data_used: set[str] | None = None) -> list[Any]:
    """Draw one declared slide; returns its build slides (one per `builds` stage)."""
    cx.SUBTITLE[0] = None
    try:
        return _render_slide(prs, base, slide, src=src, data_used=data_used)
    finally:
        cx.SUBTITLE[0] = None


def _render_slide(
    prs,
    base,
    slide: dict[str, Any],
    *,
    src: Path | None = None,
    data_used: set[str] | None = None,
) -> list[Any]:
    comp = CATALOGUE[slide["component"]]
    try:
        w = convert(dict(slide.get("with", {})), src, data_used)
    except brand.TokenError as exc:
        raise ValueError(f"unknown colour role: {exc}") from exc
    for key in IMAGE_ARGS:  # image files are named relative to the deck's src/
        v = w.get(key)
        if isinstance(v, str) and v.startswith("@visual:"):  # a pinned visual's frame (task 0009)
            w[key] = visual_frame(slide["id"], key, v[len("@visual:"):])
            continue
        if isinstance(v, str) and Path(v).suffix.lower() in (".png", ".jpg", ".jpeg"):
            if src is None or not (src / v).is_file():
                raise ValueError(f"{slide['id']}: {key} {v!r} not found in src/")
            w[key] = (src / v).resolve()
            if data_used is not None:
                data_used.add(v)
    for sp in w.get("speakers") or []:  # title_slide speaker photos live in src/ too
        if isinstance(sp, dict) and isinstance(sp.get("photo"), str):
            if src is None or not (src / sp["photo"]).is_file():
                raise ValueError(f"{slide['id']}: speaker photo {sp['photo']!r} not found in src/")
            sp["photo"] = (src / sp["photo"]).resolve()
            if data_used is not None:
                data_used.add(str(sp["photo"].relative_to(src.resolve())))
    if comp.name in RESHAPES:
        enc = w.pop("encoding", None)
        if enc and isinstance(w.get("data"), dict):
            w["data"] = {"encoding": enc, **w["data"]}
        w = reshape_data(comp.name, w, src, data_used)
    title = w.pop("title", None)
    subtitle = w.pop("subtitle", None) if "subtitle" not in inspect.signature(comp.fn).parameters else None
    if subtitle and comp.kind == "deck":
        raise ValueError(f"{slide['id']}: {comp.name} has no subtitle line under a title")
    per_item = slide.get("build") == "per_item"
    if title and comp.kind != "deck":  # R-7: a title that wraps is too long
        n_lines = cx.text_lines(title, cx._tp("title"), cx.X1 - cx.X0)
        if n_lines > 1:
            cx.NOTES.append(
                f"title wraps to {n_lines} lines ({title!r}): shorten it and move the rest into `subtitle:`"
            )
    srcs = sources(w.pop("sources", None))
    takeaway = w.pop("takeaway", None)
    if isinstance(takeaway, list):
        takeaway = tuple(takeaway)
    cx.SUBTITLE[0] = subtitle
    stages = len(slide.get("builds", [])) or 1
    if per_item:
        if comp.name not in ITEM_ARG:
            raise ValueError(f"{slide['id']}: build: per_item is not defined for {comp.name}")
        arg, extra = ITEM_ARG[comp.name]
        items = w.get(arg)
        if not isinstance(items, list):
            if comp.name == "contents":
                items = cx.PARTS
            else:
                raise ValueError(f"{slide['id']}: build: per_item needs `{arg}`")
        stages = max(1, len(items) + extra + (1 if comp.name == "equation" and w.get("result") is not None else 0))
    w = coerce(comp.fn, w, LENGTH_PARAMS)
    if comp.kind == "chart":
        rail = w.pop("rail", None)
        legend = w.pop("legend", None)
        for row in legend or []:  # a 4th item is a provider logo: a file in src/, or @logo:<slug> (converted)
            if len(row) > 3 and isinstance(row[3], str) and not Path(row[3]).is_absolute():
                if src is None or not (src / row[3]).is_file():
                    raise ValueError(f"{slide['id']}: legend logo {row[3]!r} not found in src/")
                row[3] = str((src / row[3]).resolve())
                if data_used is not None:
                    data_used.add(str(Path(row[3]).relative_to(src.resolve())))
        legend_sync = w.pop("legend_sync", False)
        side = w.pop("rail_side", "right")
        sync = w.pop("rail_sync", False)
        below = w.pop("takeaway_below", False)
        direction = w.pop("direction", None)
        overlays = w.pop("overlays", [])
        args = w

        def draw(s, box, stage):
            plot = comp.fn(s, box, **args)
            for ov in overlays:  # primitives over the chart, from a given build step
                if stage >= ov.get("from", 1):
                    draw_overlay(s, ov)
            return plot

        return list(
            cx.chart_slide(
                prs,
                base,
                title,
                srcs,
                draw,
                rail_spec=rail,
                takeaway_text=takeaway or (None if below else title),
                stages=stages,
                rail_side=side,
                rail_sync=sync,
                legend=[tuple(x) for x in legend] if legend else None,
                legend_sync=legend_sync,
                takeaway_below=below,
                direction=direction,
            )
        )
    if comp.kind == "panel":
        box = PANEL_BOX if takeaway else FULL_BOX

        overlays = w.pop("overlays", [])
        reveal = w.pop("reveal", True)
        if "box" in w:  # an explicit component box, in inches
            box = tuple(int(v * cx.IN) for v in w.pop("box"))

        def draw_panel(s, k):
            kw = dict(w)
            if comp.builds_param and stages > 1 and reveal:
                kw["upto"] = k
            if comp.name == "screenshot":
                comp.fn(s, kw.pop("png"), box, **kw)
            else:
                comp.fn(s, box, **kw)
            for ov in overlays:
                if k >= ov.get("from", 1):
                    draw_overlay(s, ov)

        return list(
            cx.steps(prs, base, title, srcs, stages, draw_panel, takeaway_text=takeaway)
        )
    sig = inspect.signature(comp.fn).parameters
    kw = dict(w)
    if "title" in sig:
        kw["title"] = title
    if "sources" in sig:
        kw["sources"] = srcs
    out = comp.fn(prs, base, **kw)
    return list(out) if isinstance(out, (list, tuple)) else [out]
