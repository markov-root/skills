"""Static source of truth for the documentation CLI commands and their explanations."""

from __future__ import annotations

import argparse
import os
from collections.abc import Sequence

from ..commands import docs, document, init, lifecycle, reconcile, record, renumber, task
from ..commands.contracts import CommandSpec, Explanation

# CLI identity. Everything else in cli/ is a byte-identical copy of software-engineering's
# cli/ (ADR 0008 D5, declared under hygiene rule C4), so per-CLI names live only here.
PROG = "documentation"
DESCRIPTION = "Typed records, task graphs and documentation validation for any project."
CATALOG_TITLE = "Documentation capability catalog"
CATALOG_INTRO = (
    "Records, tasks and docs checks for any project type. Policy comes from the docs, "
    "task_inventory and projects sections of engineering.yaml."
)
PROJECT_ROOT_HELP = (
    "the project directory; commands discover the nearest ancestor holding engineering.yaml"
)


def release_version() -> str:
    # Lazy to keep importing the parser independent from the executable entry point.
    from ..documentation import _skill_version

    return _skill_version()


def configure_command(name: str, command: argparse.ArgumentParser) -> None:
    """Add per-CLI options after the shared common options."""
    if name in document.DOCUMENT_VERBS:
        command.add_argument(
            "--project",
            metavar="ID",
            help="select one manifest-v2 document project",
        )
        # Task 0106 (software-engineering): the record-verb default is None (explicit) so the
        # manifestless --docs-root mode can prove an explicit --project-root; omitted roots are
        # normalized back to "." inside document.handle for every verb.
        command.set_defaults(project_root=None)


# ADR 0008 D3: `engineering document|docs|task|record ...` forwards here and sets this variable to
# the old command name, so the JSON envelope keeps the `command` value that old callers parse.
# Only the pairs below are honoured; any other value is ignored.
LEGACY_COMMAND_ENV = "DOCUMENTATION_LEGACY_COMMAND"
_LEGACY_COMMANDS: dict[str, frozenset[str]] = {
    "document": frozenset(document.DOCUMENT_VERBS),
    "docs": frozenset({"check"}),
    "task": frozenset({"task"}),
    "record": frozenset({"lint"}),
}


def forward_command(argv: Sequence[str] | None) -> int | None:
    """The documentation CLI forwards nothing; every argument vector is parsed here."""
    return None


def envelope_command(name: str) -> str:
    """The envelope `command` value: the verb, or the legacy name when run through the alias."""
    legacy = os.environ.get(LEGACY_COMMAND_ENV)
    if legacy is not None and name in _LEGACY_COMMANDS.get(legacy, frozenset()):
        return legacy
    return name


MAX_EXPLANATIONS = 100

COMMAND_SPECS: tuple[CommandSpec, ...] = (
    *document.SPECS,
    docs.SPEC,
    task.SPEC,
    record.SPEC,
    init.SPEC,
    reconcile.SPEC,
    renumber.SPEC,
    lifecycle.TRANSITION_SPEC,
    lifecycle.SUPERSEDE_SPEC,
)
COMMANDS = tuple(spec.name for spec in COMMAND_SPECS)
COMMAND_BY_NAME = {spec.name: spec for spec in COMMAND_SPECS}

CATALOG: tuple[Explanation, ...] = tuple(spec.explanation for spec in COMMAND_SPECS)
CATALOG_BY_ID = {item.id: item for item in CATALOG}


def validate_registry(
    command_specs: tuple[CommandSpec, ...],
    catalog: tuple[Explanation, ...],
) -> None:
    """Reject duplicate, missing, or mismatched command registrations."""

    command_names = tuple(spec.name for spec in command_specs)
    explanation_ids = tuple(item.id for item in catalog)
    if len(command_names) != len(set(command_names)):
        raise ValueError("command registry contains duplicate names")
    if len(explanation_ids) != len(set(explanation_ids)) or len(catalog) > MAX_EXPLANATIONS:
        raise ValueError("capability explanation registry is duplicate or unbounded")
    registered = {f"command.{name}" for name in command_names}
    explained = {item.id for item in catalog if item.kind == "command"}
    if registered != explained:
        raise ValueError("command explanations drifted from the command registry")
    for spec in command_specs:
        if spec.explanation.id != f"command.{spec.name}" or spec.explanation.kind != "command":
            raise ValueError(f"command specification metadata drifted: {spec.name}")
    for item in catalog:
        for field in (
            "use_when",
            "do_not_use_when",
            "prerequisites",
            "evidence",
            "limitations",
            "next_commands",
            "references",
        ):
            value = getattr(item, field)
            if (
                not isinstance(value, tuple)
                or not value
                or not all(isinstance(entry, str) and entry for entry in value)
            ):
                raise ValueError(f"explanation {item.id} has an invalid {field} contract")


validate_registry(COMMAND_SPECS, CATALOG)


def select_explanations(
    identifiers: tuple[str, ...] = (), *, kind: str | None = None
) -> tuple[Explanation, ...]:
    unknown = tuple(identifier for identifier in identifiers if identifier not in CATALOG_BY_ID)
    if unknown:
        raise ValueError(f"unknown explanation identifiers: {list(unknown)}")
    selected = (
        tuple(CATALOG_BY_ID[identifier] for identifier in dict.fromkeys(identifiers))
        if identifiers
        else CATALOG
    )
    return tuple(item for item in selected if kind is None or item.kind == kind)
