"""Raster brief compilation and reference resolution."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

from image_common import InputError, sha256


PROFILES = ("auto", "one-off", "explore", "wallpaper", "prototype", "identity", "asset")


def load_spec(path: Path | None) -> dict[str, Any]:
    if path is None:
        return {}
    if not path.is_file():
        raise InputError(f"specification not found: {path}")
    with path.open("rb") as handle:
        data = tomllib.load(handle)
    version = data.get("version", 1)
    if version != 1:
        raise InputError(f"unsupported specification version: {version!r}")
    return data


def list_value(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    return [str(value).strip()] if str(value).strip() else []


def compile_prompt(
    spec: dict[str, Any], prompt_override: str | None, profile: str
) -> str:
    brief = spec.get("brief", {})
    visual = spec.get("visual", {})
    constraints = spec.get("constraints", {})
    identity = spec.get("identity", {})

    raw_prompt = prompt_override or brief.get("prompt") or spec.get("prompt")
    sections: list[str] = []
    intended_use = brief.get("use") or brief.get("intent")
    if intended_use:
        sections.append(f"Intended use: {intended_use}.")
    if raw_prompt:
        sections.append(str(raw_prompt).strip())
    for label, key in (
        ("Scene", "scene"),
        ("Subject and action", "subject"),
        ("Visual treatment", "treatment"),
        ("Composition", "composition"),
        ("Lighting and color", "lighting"),
        ("Exact text", "text"),
    ):
        value = visual.get(key) or brief.get(key)
        if value:
            sections.append(f"{label}: {value}.")

    identity_parts: list[str] = []
    for key in (
        "intent",
        "palette",
        "shape_language",
        "line_quality",
        "texture",
        "lighting",
        "composition",
    ):
        values = list_value(identity.get(key))
        if values:
            identity_parts.append(f"{key.replace('_', ' ')}: {', '.join(values)}")
    if identity_parts:
        sections.append("Visual identity: " + "; ".join(identity_parts) + ".")

    required = list_value(constraints.get("required"))
    preserve = list_value(constraints.get("preserve"))
    avoid = list_value(constraints.get("avoid")) + list_value(identity.get("avoid"))
    if required:
        sections.append("Required: " + "; ".join(required) + ".")
    if preserve:
        sections.append("Preserve unchanged: " + "; ".join(preserve) + ".")
    if avoid:
        sections.append("Exclude: " + "; ".join(avoid) + ".")

    if profile == "wallpaper":
        sections.append(
            "Compose as a wallpaper with intentional focal placement and usable negative space."
        )
    elif profile == "prototype":
        sections.append(
            "Maintain credible geometry, scale, perspective, and physical clearances."
        )
    elif profile == "identity":
        sections.append(
            "Make the result a coherent application of the stated visual identity, not an isolated style sample."
        )
    elif profile == "asset":
        sections.append(
            "Compose for clean downstream cropping and production delivery."
        )

    compiled = "\n\n".join(section.strip() for section in sections if section.strip())
    if not compiled:
        raise InputError("no prompt content supplied")
    return compiled


def resolve_refs(
    cli_refs: list[str], spec: dict[str, Any], base: Path
) -> list[dict[str, str]]:
    refs: list[dict[str, str]] = []
    for raw in spec.get("references", []):
        if isinstance(raw, str):
            entry = {"path": raw, "role": "reference"}
        else:
            entry = {
                "path": str(raw.get("path", "")),
                "role": str(raw.get("role", "reference")),
            }
        if entry["path"]:
            path = Path(entry["path"])
            path = path if path.is_absolute() else base / path
            refs.append({"path": str(path.resolve()), "role": entry["role"]})
    refs.extend(
        {"path": str(Path(item).resolve()), "role": "reference"} for item in cli_refs
    )
    for ref in refs:
        path = Path(ref["path"])
        if not path.is_file():
            raise InputError(f"reference not found: {path}")
        ref["sha256"] = sha256(path)
    return refs
