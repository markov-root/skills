"""Resolve the one adopted project and role policy a record verb acts on (tasks 0020, 0026)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..policy.document_selection import resolve_document_selection
from ..policy.manifest import ManifestV2
from .validation import expand_markdown_paths


def role_scope(
    project_root: str | None, project: str | None, role: str, verb: str
) -> tuple[Path, Any, Path | None, tuple[str, ...]]:
    """(repository root, role policy, v2 docs root or None, Markdown paths to scan)."""
    selection = resolve_document_selection(
        project_root or ".", action="validate", project_id=project
    )
    manifest = selection.manifest
    if manifest is None:
        raise ValueError(
            f"{verb} needs an adopted engineering.yaml; run `documentation init` to preview one"
        )
    root = selection.repository_root.resolve()
    if isinstance(manifest, ManifestV2):
        projects = [scope for scope in selection.projects if _declares(scope.currency, role)]
        if len(projects) != 1:
            names = ", ".join(scope.id for scope in projects) or "none"
            raise ValueError(
                f"role {role!r} must be adopted by exactly one selected project "
                f"(found: {names}); pass --project ID"
            )
        scope = projects[0]
        docs_root = scope.docs_root.resolve()
        paths = tuple(path.relative_to(root).as_posix() for path in sorted(docs_root.rglob("*.md")))
        return root, scope.currency, docs_root, paths
    if manifest.docs.currency is None or not _declares(manifest.docs.currency, role):
        raise ValueError(f"role {role!r} is not adopted under docs.currency.roles")
    paths = expand_markdown_paths(root, manifest.docs.include or ("**/*.md",))
    return root, manifest.docs.currency, None, paths


def _declares(policy: Any, role: str) -> bool:
    return policy is not None and any(item.name == role and item.contract for item in policy.roles)
