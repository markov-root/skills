"""Adapter for non-authoritative manifest suggestions."""

from __future__ import annotations

import argparse
from pathlib import Path

from ..inspection import inspect_repository
from ..project.adoption import render_adoption, suggest_ignores, suggest_workflow
from ..project.suggestions import render_markdown, suggest_manifest
from .contracts import CommandResult, CommandSpec, explanation


def configure(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--markdown", action="store_true", help="render reviewable Markdown")
    parser.add_argument(
        "--ignores",
        action="store_true",
        help="also list language-default ignore entries the repository is missing, with reasons",
    )
    parser.add_argument(
        "--workflow",
        action="store_true",
        help=(
            "also emit a Forgejo or GitHub Actions workflow, chosen from the origin remote, that "
            "runs the adopted checks and documentation validate against the default branch"
        ),
    )


def handle(args: argparse.Namespace) -> CommandResult:
    if args.json and args.markdown:
        raise ValueError("--json and --markdown are mutually exclusive")
    explicit = getattr(args, "project_root_explicit", False)
    inspection = inspect_repository(args.project_root, exact_root=explicit)
    report = suggest_manifest(args.project_root, inspection=inspection)
    root = Path(report["root"])
    data = {
        key: value
        for key, value in report.items()
        if key not in {"schema_version", "status", "root"}
    }
    manifest = root / "engineering.yaml"
    data["manifest"] = str(manifest) if manifest.is_file() else None
    ignores = suggest_ignores(root, inspection) if args.ignores else None
    workflow = suggest_workflow(root, inspection) if args.workflow else None
    if ignores is not None:
        data["ignores"] = ignores
    if workflow is not None:
        data["workflow"] = workflow
    human = render_markdown(report) + render_adoption(ignores, workflow)
    return CommandResult(report["status"], root, data, human=human)


SPEC = CommandSpec(
    "suggest-manifest",
    "emit provenance-labelled review candidates without writing or enforcing policy",
    configure,
    handle,
    explanation(
        "suggest-manifest",
        "Manifest suggestions",
        "Turn observed project signals into provenance-labelled review candidates without adoption.",
        (
            "a repository has no reviewed engineering manifest",
            "proposing missing default ignores (--ignores) or a CI workflow (--workflow)",
        ),
        ("automatically enforcing discovered commands", "writing ignore or workflow files"),
        prerequisites=("a readable target directory; engineering.yaml is optional",),
        evidence=("non-authoritative candidates with source, confidence, and rationale",),
        limitations=("suggestions are not policy or a stable manifest migration",),
        next_commands=("engineering explain command.start",),
    ),
)
