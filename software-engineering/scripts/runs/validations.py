"""Finish-time validations: documentation through the ``documentation`` CLI (ADR 0008 D6) and
declared generated artifacts.

Split out of ``runs/workflow.py`` (task 0171); the definitions moved unchanged.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from ..policy.manifest import Manifest
from ..verification.documentation import (
    INSTALL_HINT,
    SKIPPED_NOT_INSTALLED,
    docs_configured,
    run_documentation_check,
)
from ..verification.fitness import select_affected
from ..verification.generated import from_manifest as generated_from_manifest
from ..verification.generated import run_generator, verify_generated
from .lifecycle import ValidationFact
from .scope import _within_declared_scope

_DOCS_PATTERNS = ("**/*.md",)


def _finish_validations(
    root: Path,
    manifest: Manifest,
    actual_paths: Sequence[str],
    *,
    full: bool,
) -> tuple[ValidationFact, ...]:
    facts: list[ValidationFact] = []
    docs_selection = select_affected(actual_paths, {"docs": _DOCS_PATTERNS}, full=full)[0]
    if docs_selection.selected and docs_configured(manifest.raw):
        _finish_documentation_facts(facts, root, actual_paths)
    generated = generated_from_manifest(manifest)
    generated_selections = {
        item.check: item
        for item in select_affected(
            actual_paths,
            {item.name: (*item.sources, *item.outputs) for item in generated},
            full=full,
        )
    }
    for item in generated:
        if not generated_selections[item.name].selected:
            continue
        for finding in verify_generated(root, item, run_generator):
            facts.append(
                ValidationFact(
                    f"generated:{item.name}",
                    finding.code,
                    finding.path or "",
                    finding.message,
                )
            )
    return tuple(facts)


def _finish_documentation_facts(
    facts: list[ValidationFact],
    root: Path,
    actual_paths: Sequence[str],
) -> None:
    """Validate documentation through `documentation check --json` (ADR 0008 D6).

    The manifest declares docs, so an absent or failing CLI blocks finish: it is reported as a
    `docs` validation fact, never as a pass.
    """
    run = run_documentation_check(root)
    if run.state == "skipped":
        facts.append(
            ValidationFact(
                "docs",
                "documentation-not-installed",
                "",
                f"{SKIPPED_NOT_INSTALLED}; {INSTALL_HINT}",
            )
        )
        return
    if run.state != "ran":
        facts.append(ValidationFact("docs", "documentation-failed", "", run.reason))
        return
    normalized_actual_paths = tuple(
        item for path in actual_paths if (item := _normalized_project_path(root, path)) is not None
    )
    for item in run.findings:
        finding_path = _normalized_project_path(root, item.path) if item.path else None
        # The per-finding filter keeps finish scoped to the declared change.
        if actual_paths and not (
            finding_path is not None
            and _within_declared_scope(finding_path, normalized_actual_paths)
        ):
            continue
        location = f"{item.path}:{item.line}" if item.line is not None else item.path
        source = "docs" if item.project is None else f"docs:{item.project}"
        facts.append(ValidationFact(source, item.code, location, item.message))


def _normalized_project_path(root: Path, value: str) -> str | None:
    candidate = Path(value)
    resolved = candidate.resolve() if candidate.is_absolute() else (root / candidate).resolve()
    try:
        return resolved.relative_to(root.resolve()).as_posix()
    except ValueError:
        return None
