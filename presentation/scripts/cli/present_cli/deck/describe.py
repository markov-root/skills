"""`present components show` content (beta-test friction F2): one component's YAML shape.

Runs in the deck worker (it binds the brand and imports the library). It reads the component's
generated schema, its docstring (where item shapes such as `[(head, text, key)]` are documented),
the gallery's sample slide(s) for it, the texture names a legend takes, and the colour roles the
bound tokens accept. It reads only; the schemas on disk are not touched.
"""

from __future__ import annotations

import inspect
from typing import Any

import yaml

from . import brand, declare, gallery
from . import components as cx


def sample_yaml(entry: dict[str, Any]) -> str:
    """One gallery slide as the YAML a deck author would write."""
    return yaml.safe_dump([entry], sort_keys=False, allow_unicode=True, width=100)


def shape_of(value: Any) -> str:
    """A compact shape of a sample value: `[str, str, bool]`, `{head, text}`, `number`."""
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "str"
    if isinstance(value, dict):
        return "{" + ", ".join(f"{k}: {shape_of(v)}" for k, v in value.items()) + "}"
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(shape_of(v) for v in value[:4]) + (", …" if len(value) > 4 else "") + "]"
    return type(value).__name__


def item_shapes(samples: list[dict[str, Any]], prop: str, kind: str) -> list[str]:
    """Distinct shapes of one list argument's items across the component's samples."""
    seen: list[str] = []
    for s in samples:
        v = (s.get("with") or {}).get(prop)
        if isinstance(v, list) and v:
            for item in v:
                sh = shape_of(item)
                if sh not in seen:
                    seen.append(sh)
    return seen[:6]


def type_label(schema: dict[str, Any]) -> str:
    if "enum" in schema:
        return "one of " + "|".join(map(str, schema["enum"]))
    if "type" in schema:
        return str(schema["type"])
    for key in ("anyOf", "oneOf"):
        if key in schema:
            parts = [type_label(s) for s in schema[key]]
            return " | ".join(dict.fromkeys(p for p in parts if p))
    return "any"


def describe(name: str) -> dict[str, Any]:
    comp = declare.CATALOGUE[name]
    schema = declare.schema_for(name)
    samples = [s for s in gallery.SLIDES if s["component"] == name]
    required = set(schema.get("required", []))
    args = []
    for prop, spec in schema["properties"].items():
        if prop == "overlays":
            continue
        row = {
            "name": prop,
            "type": type_label(spec),
            "required": prop in required,
            "description": spec.get("description") or "",
        }
        params = {p.name: p for p in comp.params}
        p = params.get(prop)
        if p is not None and p.default is not inspect.Parameter.empty and p.default is not None:
            row["default"] = repr(p.default) if not hasattr(p.default, "name") else getattr(p.default, "name").lower()
        shapes = item_shapes(samples, prop, comp.kind)
        if shapes:
            row["item_shapes"] = shapes
        args.append(row)
    tokens = brand.TOKENS
    roles = sorted(
        {k for k, v in tokens.get("roles", {}).items() if k != "series" and isinstance(v, str)} | set(tokens.get("color", {}))
    )
    return {
        "component": name,
        "kind": comp.kind,
        "doc": inspect.getdoc(comp.fn) or "",
        "arguments": args,
        "required": sorted(required),
        "samples": [{"id": s["id"], "yaml": sample_yaml(s)} for s in samples],
        "legend_kinds": list(cx.TEXTURES),
        "colour_roles": roles,
        "tokens": brand.TOKENS_NAME,
        "accepts_overlays": "overlays" in schema["properties"],
        "builds": comp.builds_param is not None,
    }
