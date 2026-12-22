"""Declared-scope policy for engineering runs: requested paths, authority records and the
checks and fitness functions a set of paths selects.

Split out of ``runs/workflow.py`` (task 0171); the definitions moved unchanged.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from pathlib import Path, PurePosixPath

from ..policy.manifest import Manifest
from ..project.classifier import Change
from ..project.discovery import Project, discover_instructions
from ..verification.fitness import Selection, select_affected, validate_fitness
from ..verification.fitness import from_manifest as fitness_from_manifest
from .lifecycle import AuthorityRecord, FitnessPlan


def _validate_requested_paths(
    paths: Sequence[str], artifact_roots: Sequence[str] = ()
) -> tuple[str, ...]:
    normalized: list[str] = []
    for value in paths:
        path = PurePosixPath(value)
        owner = next(
            (root for root in artifact_roots if value == root or value.startswith(f"{root}/")),
            None,
        )
        inner = PurePosixPath(value[len(owner) :].removeprefix("/") or ".") if owner else path
        if (
            not value
            or inner.is_absolute()
            or ".." in inner.parts
            or "\\" in value
            or "\x00" in value
            or any(character in value for character in "*?[")
        ):
            raise ValueError(f"invalid repository-relative requested path: {value!r}")
        normalized.append(path.as_posix())
    return tuple(dict.fromkeys(normalized))


def _authority(
    project: Project,
    global_agents: str | Path | None,
    *,
    refuse_drift: bool = True,
) -> tuple[AuthorityRecord, ...]:
    project_root = project.root
    manifest_path = project.manifest
    instructions = discover_instructions(project, project_root, global_agents=global_agents)
    if refuse_drift and any(item.drift for item in instructions):
        raise ValueError("instruction drift must be resolved before starting a run")
    authority = [
        AuthorityRecord(
            item.kind,
            (
                item.path.relative_to(project_root).as_posix()
                if item.path.is_relative_to(project_root)
                else str(item.path)
            ),
            item.sha256,
            item.precedence,
            item.drift,
        )
        for item in instructions
    ]
    authority.append(
        AuthorityRecord(
            "manifest",
            manifest_path.relative_to(project_root).as_posix(),
            hashlib.sha256(manifest_path.read_bytes()).hexdigest(),
            len(authority),
        )
    )
    return tuple(authority)


def _selection_plan(
    manifest: Manifest,
    root: Path,
    paths: Sequence[str],
    *,
    full: bool = False,
) -> tuple[dict[str, Selection], tuple[FitnessPlan, ...]]:
    check_selections = {
        item.check: item
        for item in select_affected(
            paths,
            {name: check.applies_to for name, check in manifest.checks.items()},
            full=full,
        )
    }
    issues_by_name: dict[str, list[str]] = {}
    for issue in validate_fitness(root, fitness_from_manifest(manifest)):
        issues_by_name.setdefault(issue.fitness, []).append(issue.code)
    fitness_selections = {
        item.check: item
        for item in select_affected(
            paths,
            {declaration.name: declaration.applies_to for declaration in manifest.fitness},
            full=full,
        )
    }
    fitness_plans: list[FitnessPlan] = []
    for declaration in manifest.fitness:
        selection = fitness_selections[declaration.name]
        fitness_plans.append(
            FitnessPlan(
                declaration.name,
                declaration.check,
                selection.selected,
                selection.reason,
                declaration.references,
                tuple(issues_by_name.get(declaration.name, ())),
            )
        )
        if selection.selected and not check_selections[declaration.check].selected:
            check_selections[declaration.check] = Selection(
                declaration.check,
                True,
                f"required by applicable fitness function {declaration.name!r}",
            )
    return check_selections, tuple(fitness_plans)


def _authority_changes(
    before: Sequence[AuthorityRecord], after: Sequence[AuthorityRecord]
) -> tuple[str, ...]:
    old = {(item.kind, item.path): (item.sha256, item.precedence, item.drift) for item in before}
    new = {(item.kind, item.path): (item.sha256, item.precedence, item.drift) for item in after}
    changes: list[str] = []
    for key in sorted(old.keys() | new.keys()):
        if key not in old:
            changes.append(f"added:{key[0]}:{key[1]}")
        elif key not in new:
            changes.append(f"removed:{key[0]}:{key[1]}")
        elif old[key] != new[key]:
            changes.append(f"changed:{key[0]}:{key[1]}")
    return tuple(changes)


def _within_declared_scope(path: str, requested: Sequence[str]) -> bool:
    return any(path == item or path.startswith(f"{item.rstrip('/')}/") for item in requested)


def _declared_changes(changes: Sequence[Change], requested: Sequence[str]) -> tuple[Change, ...]:
    if not requested:
        return tuple(changes)
    return tuple(
        item
        for item in changes
        if _within_declared_scope(item.path, requested)
        or (item.old_path is not None and _within_declared_scope(item.old_path, requested))
    )
