"""Declared sibling artifact roots (task 0174).

A skill keeps its manifest at ``<skill>/dev/engineering.yaml`` while most of what its checks
protect sits in the sibling ``../public/``. ``artifact_roots`` names such a directory explicitly
(``["../public"]``); a glob may then start with ``<artifact_root>/`` and changes under it reach
change selection, classification and fitness as ``<artifact_root>/<rest>``.

Containment: an artifact root is a normalized relative path that starts with ``..`` and names a
directory inside the enclosing Git repository that neither contains nor sits inside the project
root. Every other ``..`` path stays rejected.
"""

from __future__ import annotations

import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path, PurePosixPath

from .manifest_core import _is_within, _valid_relative_path

INVALID_ARTIFACT_ROOT = (
    "invalid artifact root (a normalized '../' path to a directory inside the enclosing Git "
    "repository that does not overlap the project root)"
)


def enclosing_git_root(start: Path) -> Path | None:
    """The enclosing Git repository root, or ``None`` when Git does not answer.

    The same bounded, argument-vector probe as ``policy.project_root.git_root_boundary``; kept
    here because ``project_root`` imports the manifest loader, which needs this answer.
    """

    try:
        result = subprocess.run(
            ("git", "-C", str(start), "rev-parse", "--show-toplevel"),
            check=False,
            capture_output=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0 or len(result.stdout) > 16_384:
        return None
    value = result.stdout.decode(errors="replace").strip()
    return Path(value).resolve() if value else None


def artifact_root_issue(value: object, project_root: Path, git_root: Path | None) -> str | None:
    """Why *value* cannot be an artifact root of *project_root*, or ``None`` when it can."""

    if not isinstance(value, str) or not value or "\\" in value or "\x00" in value:
        return INVALID_ARTIFACT_ROOT
    if any(character in value for character in "*?[!"):
        return INVALID_ARTIFACT_ROOT
    path = PurePosixPath(value)
    if path.is_absolute() or path.as_posix() != value:
        return INVALID_ARTIFACT_ROOT
    parts = path.parts
    leading = 0
    while leading < len(parts) and parts[leading] == "..":
        leading += 1
    rest = parts[leading:]
    if leading == 0 or not rest or any(part in {"..", "."} for part in rest):
        return INVALID_ARTIFACT_ROOT
    if git_root is None:
        return f"{INVALID_ARTIFACT_ROOT}: no enclosing Git repository"
    project = project_root.resolve()
    resolved = (project / value).resolve()
    if not _is_within(resolved, git_root.resolve()):
        return f"{INVALID_ARTIFACT_ROOT}: outside the enclosing Git repository"
    if _is_within(resolved, project) or _is_within(project, resolved):
        return f"{INVALID_ARTIFACT_ROOT}: overlaps the project root"
    return None


def valid_scoped_glob(pattern: object, artifact_roots: Sequence[str]) -> bool:
    """A project-relative glob, or one under a declared artifact root (``../public/**``)."""

    if _valid_relative_path(pattern, glob=True):
        return True
    if not isinstance(pattern, str):
        return False
    body = pattern.removeprefix("!")
    for root in artifact_roots:
        marker = f"{root}/"
        if body.startswith(marker):
            rest = body[len(marker) :]
            return not rest.startswith("/") and _valid_relative_path(rest, glob=True)
    return False


def artifact_prefixes(
    project_root: Path, git_root: Path, artifact_roots: Sequence[str]
) -> dict[str, str]:
    """Declared artifact root -> its repository-relative prefix (roots outside Git are skipped)."""

    prefixes: dict[str, str] = {}
    for root in artifact_roots:
        resolved = (project_root.resolve() / root).resolve()
        try:
            prefixes[root] = resolved.relative_to(git_root.resolve()).as_posix()
        except ValueError:
            continue
    return prefixes


def scope_repository_path(
    path: str | None, project_prefix: str, prefixes: Mapping[str, str]
) -> str | None:
    """Map a repository-relative *path* into project coordinates, or ``None`` when outside.

    Paths under the project root become project-relative; paths under a declared artifact root
    become ``<artifact_root>/<rest>``.
    """

    if path is None:
        return None
    if project_prefix in {"", "."}:
        return path
    if path == project_prefix:
        return "."
    if path.startswith(f"{project_prefix}/"):
        return path[len(project_prefix) + 1 :]
    for root, prefix in prefixes.items():
        if path == prefix:
            return root
        if path.startswith(f"{prefix}/"):
            return f"{root}/{path[len(prefix) + 1 :]}"
    return None
