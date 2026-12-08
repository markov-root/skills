"""Neighbour skills: where each lives, which version it is, and the oldest this release works with.

The minimums are declared here and nowhere else; `present doctor` reports against them. Raise a
minimum in the same change that starts using a newer neighbour feature.
"""
from __future__ import annotations

import re
from pathlib import Path

# directory name of the skill -> (minimum metadata.version, install hint)
MINIMUMS: dict[str, tuple[str, str]] = {
    "visuals": ("0.10.0", "npx skills add ~/Skills --full-depth --skill visuals --agent '*'"),
    "writing": ("0.11.0", "npx skills add ~/Skills --full-depth --skill writing --agent '*'"),
    "research": ("0.5.0", "npx skills add ~/Skills --full-depth --skill research --agent '*'"),
    "software-engineering": ("0.13.0", "npx skills add ~/Skills --full-depth --skill software-engineering --agent '*'"),
    "skill-feedback": ("0.11.0", "npx skills add ~/Skills --full-depth --skill skill-feedback --agent '*'"),
}

_VERSION = re.compile(r'^\s+version:\s*"?(\d+\.\d+\.\d+)"?\s*$', re.M)


def parse(v: str) -> tuple[int, int, int]:
    a, b, c = (int(x) for x in v.split("."))
    return a, b, c


def find_skill_md(name: str, dirs: list[Path]) -> Path | None:
    for base in dirs:
        for cand in (base / name / "SKILL.md", base / name / "public" / "SKILL.md"):
            if cand.is_file():
                return cand
    return None


def read_version(skill_md: Path) -> str | None:
    m = _VERSION.search(skill_md.read_text(encoding="utf-8"))
    return m.group(1) if m else None


def report(dirs: list[Path]) -> list[dict]:
    """One row per neighbour: name, path, version, minimum, state (`ok` | `outdated` | `unknown` | `missing`)."""
    rows = []
    for name, (minimum, hint) in MINIMUMS.items():
        md = find_skill_md(name, dirs)
        version = read_version(md) if md else None
        state = "missing" if md is None else "unknown" if version is None else \
            "ok" if parse(version) >= parse(minimum) else "outdated"
        rows.append({"name": name, "path": str(md.parent) if md else None, "version": version,
                     "minimum": minimum, "state": state, "install": hint})
    return rows
