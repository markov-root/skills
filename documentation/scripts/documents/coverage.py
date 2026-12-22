"""Role coverage of the Markdown a manifest's docs.include adopts (task 0028).

Narrowed roles must not let a gate pass silently while most of the adopted Markdown is
untyped, so validate and reconcile report how many files each declared role types and which
files under docs.include no role types.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ..policy.manifest import DocsPolicy
from .frontmatter import closing_index, load_mapping
from .validation import expand_markdown_paths

UNTYPED_CODE = "document.coverage.untyped"
UNTYPED_HUMAN_LIMIT = 10


def role_coverage(
    root: Path, policy: DocsPolicy, markdown_paths: Sequence[str] | None = None
) -> dict[str, Any]:
    """Count records per declared role and list docs.include Markdown that no role types.

    A role's index file counts as governed by that role, not as untyped.
    """
    paths = (
        tuple(markdown_paths)
        if markdown_paths is not None
        else expand_markdown_paths(root, policy.include or ("**/*.md",))
    )
    roles = () if policy.currency is None else policy.currency.roles
    by_role: dict[str, int] = {}
    typed: set[str] = set()
    examined: set[str] = set()
    adopted = {role.name for role in roles if role.contract is not None}
    for role in roles:
        matched = set(expand_markdown_paths(root, role.include))
        by_role[role.name] = by_role.get(role.name, 0) + len(matched)
        typed.update(matched)
        if role.contract is not None:
            examined.update(matched)
        if role.index is not None:
            typed.add(role.index.removeprefix("./"))
    untyped = sorted(path for path in paths if path not in typed)
    return {
        "markdown_files": len(paths),
        "records_by_role": by_role,
        "untyped_count": len(untyped),
        "untyped": untyped,
        "unexamined_duplicate_ids": _unexamined_duplicate_ids(
            root, sorted(path for path in paths if path not in examined), adopted
        ),
    }


def _unexamined_duplicate_ids(
    root: Path, paths: Sequence[str], adopted: set[str]
) -> dict[str, list[str]]:
    """Frontmatter `role:id` pairs shared by Markdown that no contract role validates (task 0024).

    Typed validation reports `document.duplicate-id` only among adopted records, so two hand-made
    index files with one id pass unseen while the index role is not adopted. This advisory names
    them without adding findings. Files whose role this manifest adopts elsewhere (a nested
    project's records) are left to that role's own validation.
    """
    owners: dict[str, list[str]] = {}
    nested: dict[Path, bool] = {}
    for path in paths:
        if _inside_nested_project(root, Path(path).parent, nested):
            continue
        try:
            text = (root / path).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        lines = text.splitlines()
        closing = closing_index(lines)
        if closing is None:
            continue
        try:
            loaded = load_mapping("\n".join(lines[1:closing]))
        except ValueError:
            continue
        if not isinstance(loaded.get("id"), (str, int)):
            continue
        role = loaded.get("role")
        role = role if isinstance(role, str) and role else "unknown"
        if role in adopted:
            continue
        owners.setdefault(f"{role}:{loaded['id']}", []).append(path)
    return {identifier: found for identifier, found in sorted(owners.items()) if len(found) > 1}


def untyped_findings(coverage: dict[str, Any]) -> list[dict[str, Any]]:
    """Public findings for --strict-coverage: one blocking error per untyped file."""
    return [
        {
            "id": UNTYPED_CODE,
            "severity": "error",
            "message": "Markdown under docs.include matches no declared document role",
            "provenance": {"path": path, "line": 1},
            "rationale": "a narrowed role set must not let untyped Markdown pass unseen",
            "repair": (
                "declare a role whose include types this file, or narrow docs.include to "
                "the Markdown the project governs"
            ),
            "ci_blocking": True,
        }
        for path in coverage["untyped"]
    ]


def _inside_nested_project(root: Path, directory: Path, cache: dict[Path, bool]) -> bool:
    """True when a directory below the root holds its own engineering.yaml (a nested project)."""
    if directory in (Path(""), Path(".")):
        return False
    if directory not in cache:
        cache[directory] = (root / directory / "engineering.yaml").is_file() or (
            _inside_nested_project(root, directory.parent, cache)
        )
    return cache[directory]


def render_coverage(coverage: dict[str, Any] | None) -> str:
    """Human summary block; advisory unless --strict-coverage turns it into findings."""
    if coverage is None:
        return ""
    per_role = ", ".join(f"{name} {count}" for name, count in coverage["records_by_role"].items())
    untyped = f"{coverage['untyped_count']} of {coverage['markdown_files']}"
    lines = [
        "",
        "## Coverage",
        "",
        f"- Records per role: {per_role or 'no roles declared'}",
        f"- Untyped Markdown under docs.include: {untyped}",
    ]
    shown = coverage["untyped"][:UNTYPED_HUMAN_LIMIT]
    lines.extend(f"  - {path}" for path in shown)
    hidden = coverage["untyped_count"] - len(shown)
    if hidden > 0:
        lines.append(f"  - ... {hidden} more (--json lists all)")
    for identifier, paths in coverage.get("unexamined_duplicate_ids", {}).items():
        lines.append(
            f"- Not examined by any adopted role, yet sharing frontmatter id {identifier!r}: "
            + ", ".join(paths)
        )
    return "\n".join((*lines, "", ""))
