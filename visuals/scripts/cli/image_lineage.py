"""Prompt and manifest records for raster files."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from image_common import tool_report
from image_processing import image_info
from release_version import read_version


def write_manifest(
    output: Path,
    *,
    profile: str,
    prompt: str,
    refs: list[dict[str, str]],
    backend: str,
    source: Path,
    relative_path: bool = False,
    transformations: list[dict[str, Any]] | None = None,
) -> Path:
    manifest_path = output.with_suffix(".manifest.json")
    manifest = {
        "schema_version": 1,
        "skill": {"name": "visuals", "version": read_version()},
        "profile": profile,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "prompt": prompt,
        "references": refs,
        "backend": backend,
        "reproducibility": "auditable",
        "source": image_info(source),
        "output": image_info(output),
        "transformations": transformations or [],
        "tools": {
            item["name"]: item["version"] for item in tool_report() if item["version"]
        },
    }
    if relative_path:
        manifest["source"]["path"] = source.name
        manifest["output"]["path"] = output.name
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest_path


def write_prompt_sidecar(
    path: Path, prompt: str, refs: list[dict[str, str]], label: str | None
) -> Path:
    sidecar = path.with_suffix(".prompt.txt")
    lines = []
    if label:
        lines.append(f"LABEL: {label}")
    if refs:
        lines.append("REFS:  " + ", ".join(item["path"] for item in refs))
    if lines:
        lines.append("")
    lines.extend(
        (
            prompt,
            "",
            "--- generation metadata ---",
            "Tool:      visuals image",
            "Backend:   codex built-in image_gen",
            f"Version:   {read_version()}",
        )
    )
    sidecar.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return sidecar
