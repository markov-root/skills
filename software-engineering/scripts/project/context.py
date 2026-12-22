"""Narrow adopted-project context used by command adapters and run workflows."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from ..policy.manifest import Manifest, load_manifest
from ..policy.project_root import (
    git_root_boundary,
    load_explicit_manifest,
    resolve_explicit_project_root,
)
from .discovery import Project, discover_project


@dataclass(frozen=True)
class AdoptedProject:
    """A discovered project paired with its parsed, validated manifest."""

    discovery: Project
    root: Path
    manifest: Manifest


def load_adopted_project(start: str | Path = ".", *, explicit: bool = False) -> AdoptedProject:
    """Discover and validate the adopted project containing *start*.

    With ``explicit`` (an operator-supplied ``--project-root``), use only the manifest at that
    exact directory and never substitute the enclosing Git root's manifest (task 0146).
    """

    if explicit:
        resolution = resolve_explicit_project_root(start)
        manifest = load_explicit_manifest(resolution, required=True)
        assert manifest is not None
        git_root = git_root_boundary(resolution.root)
        project = Project(resolution.root, resolution.root / "engineering.yaml", git_root)
        return AdoptedProject(project, resolution.root, manifest)
    project = discover_project(start)
    return AdoptedProject(project, project.root, load_manifest(project.manifest))
