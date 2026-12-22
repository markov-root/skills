"""Adapter for passive and explicitly selected active repository inspection."""

from __future__ import annotations

import argparse
from pathlib import Path

from ..inspection import (
    inspect_repository,
    render_active_inspection,
    render_hygiene,
    render_inspection,
    run_active_inspection,
    run_hygiene,
)
from ..verification.artifact import artifact_identity, render_artifact
from .contracts import (
    EXIT_CHECK_FAILED,
    EXIT_OK,
    EXIT_UNAVAILABLE,
    CommandResult,
    CommandSpec,
    explanation,
)

ACTIVE_PROFILES = ("security", "privacy", "publication")
# A read-only report, not an active scan: it runs no scanner and never deletes (task 0148).
HYGIENE_PROFILE = "hygiene"


def configure(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "profiles",
        nargs="*",
        choices=(*ACTIVE_PROFILES, HYGIENE_PROFILE),
        help=(
            "explicit active inspection profiles, or `hygiene` for a read-only cleanup report; "
            "omit for passive repository mapping"
        ),
    )
    parser.add_argument(
        "--target",
        choices=("generic", "github", "forgejo"),
        default="generic",
        help="publication target used to evaluate privacy-safe Git identity",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="disable scanner network access and require locally cached vulnerability data",
    )
    parser.add_argument(
        "--dependency-evidence",
        action="append",
        default=[],
        metavar="PATH",
        help=(
            "import a bounded local dependency-evidence-v1 JSON artifact; repeat for independent "
            "production, full, or provider populations"
        ),
    )
    parser.add_argument(
        "--paths",
        nargs="+",
        default=[],
        metavar="PATH",
        help="project-relative paths whose adopted checks and fitness functions to name",
    )
    parser.add_argument(
        "--global-agents",
        metavar="PATH",
        help="explicit global AGENTS.md to report below project instructions",
    )
    parser.add_argument(
        "--scratch-root",
        action="append",
        default=[],
        metavar="PATH",
        help=(
            "hygiene only: also report agent scratch directly under PATH (e.g. /tmp or $HOME); "
            "repeatable"
        ),
    )


def _hygiene(args: argparse.Namespace) -> CommandResult:
    if len(args.profiles) > 1:
        raise ValueError("inspect hygiene is a standalone report; omit the other profiles")
    if args.paths or args.global_agents:
        raise ValueError("--paths and --global-agents apply to passive inspect only")
    if args.target != "generic" or args.offline or args.dependency_evidence:
        raise ValueError(
            "--target, --offline, and --dependency-evidence do not apply to inspect hygiene"
        )
    report = run_hygiene(args.project_root, scratch_roots=args.scratch_root)
    data = {
        key: value
        for key, value in report.items()
        if key not in {"schema_version", "status", "root"}
    }
    code = EXIT_UNAVAILABLE if report["status"] == "unavailable" else EXIT_OK
    return CommandResult(report["status"], Path(report["root"]), data, code, render_hygiene(report))


def handle(args: argparse.Namespace) -> CommandResult:
    if HYGIENE_PROFILE in args.profiles:
        return _hygiene(args)
    if args.scratch_root:
        raise ValueError("--scratch-root requires the hygiene profile")
    if args.profiles:
        if args.paths:
            raise ValueError("--paths applies to passive inspect only; omit the active profiles")
        if "publication" in args.profiles and args.target == "generic":
            raise ValueError("inspect publication requires an explicit --target")
        if args.offline and not {"security", "publication"}.intersection(args.profiles):
            raise ValueError("--offline requires the security or publication profile")
        if args.dependency_evidence and not {
            "security",
            "publication",
        }.intersection(args.profiles):
            raise ValueError("--dependency-evidence requires the security or publication profile")
        report = run_active_inspection(
            args.project_root,
            args.profiles,
            target=args.target,
            offline=args.offline,
            dependency_evidence_paths=args.dependency_evidence,
            exact_root=True,
        )
        root = Path(report["root"])
        data = {
            key: value
            for key, value in report.items()
            if key not in {"schema_version", "status", "root"}
        }
        code = {
            "failed": EXIT_CHECK_FAILED,
            "unavailable": EXIT_UNAVAILABLE,
        }.get(report["status"], EXIT_OK)
        human = render_active_inspection(report)
        unavailable_reasons = tuple(
            layer.get("reason")
            for layer in report.get("layers", ())
            if isinstance(layer, dict)
            and layer.get("status") == "unavailable"
            and layer.get("reason")
        )
        if report["status"] == "unavailable" and unavailable_reasons:
            human += "\n\n## Unavailable reasons\n\n" + "\n".join(
                f"- {reason}" for reason in unavailable_reasons
            )
        return CommandResult(report["status"], root, data, code, human)
    if args.target != "generic" or args.offline or args.dependency_evidence:
        raise ValueError(
            "--target, --offline, and --dependency-evidence require an active inspect profile"
        )
    report = inspect_repository(
        args.project_root,
        global_agents=args.global_agents,
        exact_root=True,
        paths=tuple(args.paths),
    )
    root = Path(report["root"])
    data = {key: value for key, value in report.items() if key not in {"schema_version", "root"}}
    identity = artifact_identity()
    data["artifact"] = identity
    human = "\n".join((render_inspection(report).rstrip(), "", *render_artifact(identity)))
    return CommandResult("passed", root, data, EXIT_OK, human)


SPEC = CommandSpec(
    "inspect",
    "map a repository without requiring adopted policy",
    configure,
    handle,
    explanation(
        "inspect",
        "Repository inspection",
        "Map authority, languages, tooling, risks, and adoption state before acting.",
        (
            "entering an unfamiliar checkout",
            "preflighting security/privacy before publication",
            "listing merged branches, stale worktrees, artifact cruft and scratch to clean up",
        ),
        ("running inferred project commands",),
        prerequisites=("a readable target directory",),
        evidence=("bounded passive facts or explicit active-layer records",),
        limitations=("passive findings are observations, not adopted policy",),
        next_commands=(
            "engineering suggest-manifest --json",
            'engineering start --intent "..." --paths ...',
        ),
        references=("SKILL.md", "docs/context/contract.md"),
    ),
)
