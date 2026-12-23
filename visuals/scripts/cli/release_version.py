"""Read the release version from the installed artifact metadata."""

import re
from pathlib import Path

SKILL_MD = Path(__file__).resolve().parents[2] / "SKILL.md"


class VersionError(ValueError):
    """The installed artifact metadata is unreadable or has no version."""


def load_version() -> str:
    """Read the version from SKILL.md metadata.version — the one place it lives."""
    try:
        text = SKILL_MD.read_text(encoding="utf-8")
    except OSError as exc:
        raise VersionError(f"cannot read {SKILL_MD}: {exc}") from None
    fm = re.match(r"^---\n(.*?)\n---", text, re.S)
    if fm:
        lines = fm.group(1).splitlines()
        in_metadata = False
        for line in lines:
            if re.match(r"^metadata:\s*$", line):
                in_metadata = True
                continue
            if in_metadata:
                if re.match(r"^\S", line):  # left the metadata block
                    break
                vm = re.match(r'^\s+version:\s*["\']?([0-9]+\.[0-9]+\.[0-9]+)', line)
                if vm:
                    return vm.group(1)
    raise VersionError(f"no metadata.version found in {SKILL_MD}")


def read_version() -> str:
    """CLI-facing version with an actionable diagnostic on broken metadata."""
    try:
        return load_version()
    except VersionError as exc:
        raise SystemExit(f"error: {exc}") from None
