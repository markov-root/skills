"""cli-engineering: check agent-facing CLIs against the portfolio house style."""

from __future__ import annotations

import re
from pathlib import Path

ARTIFACT_ROOT = Path(__file__).resolve().parent.parent.parent
SCHEMA_DIR = ARTIFACT_ROOT / "assets" / "schemas"
CLI_NAME = "cli-engineering"


def version() -> str:
    """The release identity: SKILL.md metadata.version (hygiene R1)."""
    try:
        text = (ARTIFACT_ROOT / "SKILL.md").read_text(encoding="utf-8")
    except OSError:
        return "unknown"
    match = re.search(r'^\s+version:\s*"?([0-9][^"\s]*)"?\s*$', text, re.MULTILINE)
    return match.group(1) if match else "unknown"
