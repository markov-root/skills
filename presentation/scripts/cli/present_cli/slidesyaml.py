"""Pre-validation of `src/slides.yaml` before any worker starts (beta-test friction F1).

A bad YAML scalar used to surface as `deck worker failed (exit 1)` with a bare PyYAML traceback
naming `<unicode string>`. This reports the file, the line and the slide id instead.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

_ID_LINE = re.compile(r"""^\s*-\s+id:\s*['"]?([A-Za-z0-9][A-Za-z0-9._-]*)""")


class SlidesYamlError(Exception):
    def __init__(self, message: str, line: int | None, slide: str | None):
        super().__init__(message)
        self.message, self.line, self.slide = message, line, slide


def slide_at(text: str, line: int) -> str | None:
    """The id of the slide entry holding 1-based `line` (the nearest `- id:` at or above it)."""
    lines = text.splitlines()
    for i in range(min(line, len(lines)) - 1, -1, -1):
        m = _ID_LINE.match(lines[i])
        if m:
            return m.group(1)
    return None


def load(path: Path, label: str | None = None) -> list[Any]:
    """The slides as a list, or SlidesYamlError whose message names `label` (default the path),
    the line and the slide id."""
    label = label or str(path)
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise SlidesYamlError(f"{label}: cannot read ({exc.strerror or exc})", None, None) from exc
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        line = mark.line + 1 if mark is not None else None
        problem = getattr(exc, "problem", None) or str(exc).splitlines()[0]
        ctx = getattr(exc, "context", None)
        slide = slide_at(text, line) if line else None
        where = f"{label}:{line}" if line else label
        msg = f"{where}: {problem}" + (f" ({ctx})" if ctx else "")
        if slide:
            msg += f" [slide {slide!r}]"
        raise SlidesYamlError(msg, line, slide) from exc
    if data is None:
        return []
    if not isinstance(data, list):
        raise SlidesYamlError(f"{label}: slides.yaml must be a list of slides, found {type(data).__name__}", None, None)
    return data
