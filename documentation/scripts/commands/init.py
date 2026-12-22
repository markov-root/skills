"""Adapter for preview-first adoption of the ``docs:`` section (`documentation init`)."""

from __future__ import annotations

import argparse
from pathlib import Path

from ..documents.adoption import AdoptionError, AdoptionPlan, plan_adoption
from ..policy.profiles import DEFAULT_PROFILE, ProfileError, available_profiles
from .contracts import (
    EXIT_INVALID_POLICY,
    CommandResult,
    CommandSpec,
    Effects,
    explanation,
)

_EFFECTS = Effects(
    "reads engineering.yaml and, only with --apply, writes its docs section",
    "none",
    "with --apply, creates engineering.yaml or adds the docs section or docs.profile, and with "
    "--roles the role folders and index READMEs; never rewrites other sections, an existing "
    "profile or an existing file",
    "none",
)


def configure(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--profile",
        default=DEFAULT_PROFILE,
        metavar="NAME",
        help=f"documentation profile to declare (default {DEFAULT_PROFILE})",
    )
    parser.add_argument(
        "--roles",
        default="",
        metavar="ROLE[,ROLE...]",
        help="also declare these record roles in docs.currency and create their folder and index",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="write the change; without it the command only previews the manifest",
    )


def handle(args: argparse.Namespace) -> CommandResult:
    root = Path(args.project_root).resolve()
    try:
        roles = tuple(item.strip() for item in args.roles.split(",") if item.strip())
        plan = plan_adoption(root, args.profile, apply=args.apply, roles=roles)
    except (AdoptionError, ProfileError) as exc:
        return CommandResult(
            "invalid",
            root,
            {
                "errors": [str(exc)],
                "available_profiles": list(available_profiles()),
                "next_commands": ["documentation explain command.init"],
            },
            EXIT_INVALID_POLICY,
        )
    return CommandResult("passed", root, plan.to_dict(), human=_render(plan))


def _render(plan: AdoptionPlan) -> str:
    mode = "APPLIED" if plan.apply else "dry-run (re-run with --apply to write)"
    lines = [
        f"Adopt docs section (profile {plan.profile}) → {plan.target}  [{plan.action}; {mode}]",
        "",
        plan.manifest_text.rstrip("\n"),
    ]
    if plan.scaffold:
        verb = "Created" if plan.changed else "Would create"
        lines += ["", f"{verb} role indexes:", *(f"- {path}" for path in plan.scaffold)]
    return "\n".join(lines)


SPEC = CommandSpec(
    "init",
    "preview or write the docs: section of engineering.yaml, including docs.profile",
    configure,
    handle,
    explanation(
        "init",
        "Documentation section adoption",
        "Create engineering.yaml or add its docs section and docs.profile, preview-first.",
        (
            "a project starts using typed records",
            "a project declares its documentation profile",
        ),
        (
            "rewriting another skill's manifest sections",
            "changing an already declared profile",
        ),
        prerequisites=("a readable project directory",),
        effects=_EFFECTS,
        evidence=("the proposed manifest text, the action, and whether it was written",),
        limitations=(
            (
                "without --roles the starter declares include globs only; --roles covers record "
                "roles with a profile folder, and only while docs is not yet declared"
            ),
            "a version 2 manifest without docs needs a hand-written docs.currency.projects",
        ),
        next_commands=("documentation roles --json", "documentation init --apply"),
        references=("docs/adr/0008-decompose-software-engineering-into-three-skills.md",),
    ),
)
