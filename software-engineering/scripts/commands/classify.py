"""Adapter for explainable Git path classification."""

from __future__ import annotations

import argparse
from dataclasses import asdict

from ..project.classifier import classify_changes, git_changes
from ..project.context import load_adopted_project
from ..runs.git_state import scope_changes
from .contracts import (
    EXIT_APPROVAL_REQUIRED,
    EXIT_OK,
    EXIT_UNAVAILABLE,
    CommandResult,
    CommandSpec,
    explanation,
)


def configure(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--base-ref")


def handle(args: argparse.Namespace) -> CommandResult:
    adopted = load_adopted_project(
        args.project_root, explicit=getattr(args, "project_root_explicit", False)
    )
    git_root = adopted.discovery.git_root
    if git_root is None:
        return CommandResult(
            "unavailable",
            adopted.root,
            {"reason": "Git repository required"},
            EXIT_UNAVAILABLE,
        )
    if adopted.root.resolve() == git_root.resolve():
        changes = git_changes(adopted.root, args.base_ref)
    else:
        # An explicit nested root (task 0146) classifies its own changes, including those under
        # its declared artifact roots (task 0174), in project-relative coordinates. Discovery
        # runs from the Git root so untracked files beside the project root are seen.
        changes = scope_changes(
            git_changes(git_root, args.base_ref),
            adopted.root,
            git_root,
            adopted.manifest.artifact_roots,
        )
    rows = classify_changes(
        changes,
        adopted.manifest.classifiers,
        adopted.manifest.approval_required,
    )
    approval = any(item.approval_required for item in rows)
    return CommandResult(
        "approval_required" if approval else "passed",
        adopted.root,
        {"classifications": [asdict(item) for item in rows]},
        EXIT_APPROVAL_REQUIRED if approval else EXIT_OK,
    )


SPEC = CommandSpec(
    "classify",
    "classify Git changes",
    configure,
    handle,
    explanation(
        "classify",
        "Change classification",
        "Explain configured and conservative built-in path classifications and approval requirements.",
        ("a Git change needs risk/category routing",),
        ("granting approval", "classifying non-Git changes"),
        prerequisites=("an adopted engineering.yaml in a Git repository",),
        evidence=("classification, matching rule/pattern, and approval flag per path",),
        limitations=("path signals are conservative routing evidence, not semantic truth",),
    ),
)
