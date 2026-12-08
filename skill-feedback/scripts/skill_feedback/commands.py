#!/usr/bin/env python3
"""Command-line orchestration for skill-feedback.

Record outcomes and improvement observations across skills and other capabilities.
Qualitative notes land in the target skill's own ``docs/feedback/YYYY-MM-DD.md``;
privacy-safe invocation and lifecycle events land in a shared append-only JSONL ledger
outside source repositories.

The ``COMMANDS`` table at the end of this module is the single source for dispatch,
``--help``, ``help``, and ``explain``; run ``skill-feedback explain --json`` for the
machine-readable contract. Stdlib only (Python 3.11+ for ``tomllib``).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .cmd_admin import (
    ACK_REASONS,
    ACKNOWLEDGEABLE_CODES,
    cmd_delete,
    cmd_doctor,
    cmd_export,
    cmd_retention,
)
from .cmd_metrics import (
    cmd_digest,
    cmd_lesson,
    cmd_lessons,
)
from .read_metrics import EFFECT_MINIMUM_RATINGS
from .cmd_cluster import (
    cmd_cluster,
)
from .cmd_hooks import (
    build_hook_parser,
    cmd_hook,
    hook_main,
)
from .cmd_eval import (
    cmd_decision,
    cmd_evaluate,
    cmd_pilot,
    cmd_readiness,
)
from .cmd_lifecycle import (
    cmd_closeout,
    cmd_gate,
    cmd_reopen,
    cmd_triage,
    cmd_verify,
)
from .cmd_notes import (
    cmd_deliver,
    cmd_list,
    cmd_privacy_check,
    cmd_record,
    cmd_review,
    cmd_where,
    _resolve_evidence_reference as _resolve_evidence_reference,
)
from .cmd_usage import (
    cmd_collection,
    cmd_coverage,
    cmd_events,
    cmd_features,
    cmd_finish,
    cmd_onboard,
    cmd_run,
    cmd_start,
    cmd_stats,
    cmd_wrapper,
    build_run_parser,
    parse_run_arguments,
)
from .inventory import (
    known_skills,
)
from .model import (
    ACTOR_TYPES,
    EVENT_TYPES,
    IMPACTS,
    KINDS,
    OUTCOMES,
    SIGNALS,
    SOURCES,
    canonical_source,
    STATUSES,
    FeedbackError,
    UsageError,
    _positive_int,
)
from .observation import (
    scale,
    scale_text,
)
from .cluster import (
    DEFAULT_THRESHOLD,
)
from .read_model import (
    GROUP_DIMENSIONS,
    DEFAULT_TARGET_POLICY,
    ESTIMATORS,
    TARGET_POLICIES,
)


def _identity_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--by", help="actor identifier")
    parser.add_argument("--session", help="harness session id")
    parser.add_argument("--harness", help="harness name")
    parser.add_argument("--actor", choices=ACTOR_TYPES, default="agent")
    parser.add_argument(
        "--source",
        choices=SOURCES,
        type=canonical_source,
        default="agent_judgment",
        help="evidence source tier (alias: agent = agent_judgment)",
    )
    parser.add_argument("--skill-version", help="skill commit or release")
    parser.add_argument("--task-class", help="privacy-safe workload class")
    parser.add_argument("--tag", action="append", help="freeform tag (repeatable)")


def _backend_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--router")
    parser.add_argument("--provider")
    parser.add_argument("--model")
    parser.add_argument("--effort")


def _event_selector_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--event-id", action="append")
    parser.add_argument("--skill", action="append")
    parser.add_argument("--invocation", action="append")
    parser.add_argument("--session", action="append")
    parser.add_argument("--event-type", action="append", choices=EVENT_TYPES)
    parser.add_argument(
        "--feature",
        action="append",
        help="feature (capability) name; finish and lifecycle events inherit it "
        "from their invocation or observation (repeatable)",
    )
    parser.add_argument("--before", help="exclusive RFC 3339 upper bound")
    parser.add_argument("--after", help="inclusive RFC 3339 lower bound")


def record_parser(
    *, prog: str = "skill-feedback", include_kind: bool = True
) -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog=prog,
        description="Record a per-skill improvement note.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Kinds: wish, friction, bug, idea, preserve, rating (praise is legacy).\n"
        "friction = existing behaviour made real use slower, harder, unsafe or incomplete;\n"
        "wish = a wanted outcome is missing (state the need, not a solution);\n"
        "idea = a proposed mechanism or experiment (a hypothesis, not evidence).\n"
        "A problem plus its fix is one friction note, not a friction and an idea.\n"
        "Every command: `skill-feedback help`; contract: `skill-feedback explain --json`;\n"
        "utility levels: `skill-feedback scale`.",
    )
    if include_kind:
        p.add_argument(
            "skill",
            nargs="?",
            help="skill name (as in the installer registry); with --from, the "
            "default for items that name none",
        )
    else:
        p.add_argument("skill", help="skill name (as in the installer registry)")
    p.add_argument("note", nargs="?", help="the note text, or '-' for stdin")
    if include_kind:
        p.add_argument("--kind", choices=KINDS, default="wish")
        p.add_argument(
            "--from",
            dest="from_file",
            metavar="FILE",
            help="batch: a JSON array of note objects ({skill, kind, note, feature, "
            "...}; '-' = stdin); every item is validated before any is written",
        )
        p.add_argument(
            "--dry-run",
            action="store_true",
            help="with --from: validate and report the plan, write nothing",
        )
    p.add_argument("--feature", help="exact capability or command responsible")
    p.add_argument(
        "--invocation",
        help="invocation id to join, or `last` for this skill's newest `run` call "
        "(within $SKILL_FEEDBACK_LINK_WINDOW_MINUTES, default 30)",
    )
    p.add_argument("--signal", choices=SIGNALS)
    p.add_argument("--impact", choices=IMPACTS, default="unknown")
    p.add_argument("--outcome", choices=OUTCOMES, default="unknown")
    p.add_argument(
        "--evidence", action="append", help="evidence reference (repeatable)"
    )
    p.add_argument(
        "--privacy-reviewed",
        action="store_true",
        help="acknowledge likely-sensitive note content after review",
    )
    structured = p.add_argument_group(
        "structured observation (ADR 0023; required for preserve and rating, "
        "and whenever any of these is given)"
    )
    structured.add_argument(
        "--what-happened",
        dest="evidence_text",
        metavar="TEXT",
        help="observable evidence: what happened (required for structured notes)",
    )
    structured.add_argument(
        "--level",
        help="utility level: one of the nine named levels or unknown (see `scale`)",
    )
    structured.add_argument("--property", help="preserve: the property that must survive")
    structured.add_argument("--guard", help="preserve: candidate guard (test, check, example)")
    structured.add_argument("--fix", help="friction/bug: the smallest useful fix")
    structured.add_argument(
        "--outcome-wanted", dest="outcome_wanted", help="wish/idea: the outcome wanted"
    )
    structured.add_argument("--beneficiary", help="wish/idea: who benefits")
    structured.add_argument(
        "--features", help="rating: comma-separated features used this session"
    )
    structured.add_argument(
        "--supersede",
        action="store_true",
        help="rating: replace this session's earlier rating of the same capability",
    )
    _identity_options(p)
    p.add_argument("--dir", help="write under PATH/docs/feedback instead of resolving")
    p.add_argument("--json", action="store_true")
    return p


# ---------------------------------------------------------------------------
# CLI contract: exit codes, JSON envelope, and the command registry.
# One table drives dispatch, --help, explain, and close-match candidates
# (tasks 0042, 0043, 0051, 0054). Add a command by adding a Command entry.
# ---------------------------------------------------------------------------

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_NOT_FOUND = 3
EXIT_PRIVACY_REVIEW = 4
EXIT_INTEGRITY = 5
EXIT_UNKNOWN_COMMAND = 6

EXIT_TABLE = {
    EXIT_OK: "ok: the command did what was asked",
    EXIT_ERROR: "error: the command failed for a reason not listed below",
    EXIT_USAGE: "usage: arguments were missing, malformed, or contradictory",
    EXIT_NOT_FOUND: "not_found: unknown skill, feedback id, invocation id, decision or pilot",
    EXIT_PRIVACY_REVIEW: "privacy_review_required: content held by the privacy screen; "
    "nothing written",
    EXIT_INTEGRITY: "integrity_failure: ledger authority conflict, doctor found problems, "
    "or gate found open notes",
    EXIT_UNKNOWN_COMMAND: "unknown_command: the first word is neither a command nor a "
    "known skill; close-match candidates are printed",
    126: "run only: the target exists but is not executable",
    127: "run only: the target was not found",
}

ENVELOPE_VERSION = 1


def _skill_version() -> str:
    skill_md = Path(__file__).resolve().parents[2] / "SKILL.md"
    try:
        for line in skill_md.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped.startswith("version:"):
                return stripped.split(":", 1)[1].strip().strip("\"'")
    except OSError:
        pass
    return "unknown"


class Command:
    """One CLI command: how to parse it, how to run it, and how to describe it."""

    def __init__(
        self,
        name: str,
        summary: str,
        build,
        handler,
        *,
        use_when: str,
        not_for: str = "",
        next_steps: tuple[str, ...] = (),
        writes: str = "nothing",
        exits: tuple[int, ...] = (EXIT_OK, EXIT_ERROR, EXIT_USAGE),
        group: str = "notes",
        invoke=None,
        json_output: bool = True,
    ) -> None:
        self.name = name
        self.summary = summary
        self.build = build
        self.handler = handler
        self.use_when = use_when
        self.not_for = not_for
        self.next_steps = next_steps
        self.writes = writes
        self.exits = exits
        self.group = group
        self.invoke = invoke
        self.json_output = json_output

    def parser(self) -> argparse.ArgumentParser:
        return self.build(f"skill-feedback {self.name}")

    def run(self, rest: list[str]) -> int:
        if self.invoke is not None:
            return self.invoke(self, rest)
        return self.handler(self.parser().parse_args(rest))

    def describe(self) -> dict:
        parser = self.parser()
        flags = []
        for action in parser._actions:
            if isinstance(action, argparse._HelpAction):
                continue
            flags.append(
                {
                    "name": "/".join(action.option_strings) or action.dest,
                    "positional": not action.option_strings,
                    "required": bool(
                        action.required
                        or (not action.option_strings and action.nargs is None)
                    ),
                    "repeatable": isinstance(action, argparse._AppendAction),
                    "choices": list(action.choices) if action.choices else None,
                    "help": action.help or "",
                }
            )
        return {
            "name": self.name,
            "group": self.group,
            "summary": self.summary,
            "usage": parser.format_usage().strip().removeprefix("usage: "),
            "use_when": self.use_when,
            "not_for": self.not_for,
            "writes": self.writes,
            "flags": flags,
            "exit_codes": {str(code): EXIT_TABLE[code] for code in self.exits},
            "json": self.json_output,
            "next": list(self.next_steps),
        }


def _parser(prog: str, description: str | None = None) -> argparse.ArgumentParser:
    return argparse.ArgumentParser(prog=prog, description=description)


def _invoke_intermixed(command: Command, rest: list[str]) -> int:
    """Record-family commands accept options before, between, or after the note (task 0031)."""
    args = command.parser().parse_intermixed_args(rest)
    return command.handler(args)


def _shortcut(kind: str):
    def invoke(command: Command, rest: list[str]) -> int:
        args = command.parser().parse_intermixed_args(rest)
        args.kind = kind
        return cmd_record(args)

    return invoke


def _build_record(prog: str) -> argparse.ArgumentParser:
    return record_parser(prog=prog)


def _build_shortcut(prog: str) -> argparse.ArgumentParser:
    return record_parser(prog=prog, include_kind=False)


def _build_rate(prog: str) -> argparse.ArgumentParser:
    p = record_parser(prog=prog, include_kind=False)
    p.description = (
        "Rate one capability's utility this session against the counterfactual of doing "
        "the task without it. Requires --level, --what-happened and --features."
    )
    return p


def _build_scale(prog: str) -> argparse.ArgumentParser:
    p = _parser(prog, "Print the nine utility levels, anchors, and rating procedure.")
    p.add_argument("--json", action="store_true")
    return p


def cmd_scale(args: argparse.Namespace) -> int:
    if args.json:
        print(json.dumps(scale(), indent=2))
    else:
        print(scale_text())
    return EXIT_OK


def _build_list(prog: str) -> argparse.ArgumentParser:
    p = _parser(prog, "List one skill's recorded notes (metadata; bodies by handle).")
    p.add_argument("skill")
    p.add_argument("--dir")
    p.add_argument("--status", action="append", choices=STATUSES)
    p.add_argument("--kind", action="append", choices=KINDS)
    body_group = p.add_mutually_exclusive_group()
    body_group.add_argument("--body", dest="body_id", metavar="ID")
    body_group.add_argument("--text", dest="body_id", metavar="ID")
    p.add_argument("--json", action="store_true")
    return p


def _build_review(prog: str) -> argparse.ArgumentParser:
    p = _parser(
        prog,
        "Aggregate notes across every skill, or review one skill's open notes grouped.",
    )
    p.add_argument("skill", nargs="?", help="review only this skill")
    p.add_argument("--since", help="only files on/after YYYY-MM-DD")
    p.add_argument("--status", action="append", choices=STATUSES)
    p.add_argument("--kind", action="append", choices=KINDS)
    p.add_argument("--all", action="store_true")
    p.add_argument(
        "--open",
        action="store_true",
        help="open/planned friction, bug, wish and idea notes; with SKILL, grouped as in cluster",
    )
    p.add_argument(
        "--limit", type=_positive_int, help="show at most N notes (grouped view default 20)"
    )
    p.add_argument(
        "--text",
        action="store_true",
        help="with SKILL --open: show privacy-screened note text rendered by the isolated "
        "inspector (ADR 0017 R7; unavailable without bubblewrap)",
    )
    _fields_option(p, "each entry")
    p.add_argument("--json", action="store_true")
    return p


def _build_cluster(prog: str) -> argparse.ArgumentParser:
    p = _parser(
        prog,
        "Group a skill's open friction/bug/wish/idea notes by feature and word overlap; "
        "optionally draft one proposed task per group.",
    )
    p.add_argument("skill", nargs="?", help="skill to cluster")
    p.add_argument("--all", action="store_true", help="every skill: one portfolio line each")
    p.add_argument(
        "--include-tasked",
        action="store_true",
        help="also cluster notes already linked to a task",
    )
    p.add_argument(
        "--threshold",
        type=float,
        default=DEFAULT_THRESHOLD,
        help=f"cosine similarity joining two notes (default {DEFAULT_THRESHOLD})",
    )
    p.add_argument(
        "--min-size",
        type=int,
        default=2,
        help="smallest group reported or drafted (default 2)",
    )
    p.add_argument(
        "--terms",
        action="store_true",
        help="show each group's shared terms (body-derived; opt-in per ADR 0017)",
    )
    p.add_argument(
        "--draft-tasks",
        action="store_true",
        help="draft one proposed task per group (dry run unless --apply)",
    )
    p.add_argument(
        "--apply",
        action="store_true",
        help="with --draft-tasks: write the drafts (never overwrites, never triages)",
    )
    p.add_argument("--json", action="store_true")
    return p


def _build_privacy_check(prog: str) -> argparse.ArgumentParser:
    p = _parser(prog, "Audit stored qualitative content with the privacy screen.")
    p.add_argument("skill", nargs="?")
    p.add_argument("--acknowledge", metavar="ID")
    p.add_argument("--note")
    p.add_argument("--by")
    p.add_argument("--actor", choices=ACTOR_TYPES, default="agent")
    p.add_argument("--apply", action="store_true")
    p.add_argument("--json", action="store_true")
    return p


def _build_where(prog: str) -> argparse.ArgumentParser:
    p = _parser(prog, "Print the feedback directory a skill's notes would use.")
    p.add_argument("skill")
    p.add_argument("--dir")
    p.add_argument("--json", action="store_true")
    return p


def _build_deliver(prog: str) -> argparse.ArgumentParser:
    p = _parser(prog, "Preview or apply delivery of pending (outboxed) notes.")
    p.add_argument("skill", nargs="?")
    p.add_argument("--apply", action="store_true")
    p.add_argument("--json", action="store_true")
    return p


def _build_triage(prog: str) -> argparse.ArgumentParser:
    p = _parser(
        prog, "Record a disposition for one note, or a batch with --from (C2 verified closure)."
    )
    p.add_argument("skill")
    p.add_argument("id", nargs="?", help="feedback id (omit with --from)")
    p.add_argument("--status", choices=STATUSES, help="required without --from")
    p.add_argument("--note", help="disposition rationale; required without --from")
    p.add_argument(
        "--from",
        dest="from_file",
        metavar="FILE",
        help="batch: a JSON array of {id, status, note, task, duplicate_of, receipt_id, "
        "...} ('-' = stdin); every item is validated before any is written",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="with --from: validate and report the plan, write nothing",
    )
    p.add_argument("--task")
    p.add_argument("--issue")
    p.add_argument("--commit")
    p.add_argument("--test")
    p.add_argument("--duplicate-of")
    p.add_argument(
        "--receipt-id",
        help="passing verification receipt id required to reach resolved/preserve",
    )
    p.add_argument(
        "--idempotency-key",
        help="dedupe a keyed transition to a single ledger event",
    )
    p.add_argument(
        "--privacy-reviewed",
        action="store_true",
        help="acknowledge likely-sensitive disposition content after review",
    )
    _identity_options(p)
    p.add_argument("--json", action="store_true")
    return p


def _build_evaluate(prog: str) -> argparse.ArgumentParser:
    p = _parser(prog, "Build the immutable as-of evaluation manifest (C5).")
    p.add_argument("skill", nargs="?")
    p.add_argument(
        "--as-of",
        dest="as_of",
        required=True,
        help="RFC3339 cutoff; only events at/before it enter the evaluand",
    )
    p.add_argument("--pin", help="persist the immutable manifest to PATH")
    p.add_argument(
        "--estimator",
        choices=ESTIMATORS,
        help="gate and run a predeclared estimator over the cutoff population",
    )
    p.add_argument(
        "--target-policy",
        dest="target_policy",
        choices=TARGET_POLICIES,
        default=DEFAULT_TARGET_POLICY,
        help="the predeclared counterfactual target the estimator evaluates",
    )
    p.add_argument(
        "--profile",
        help="path to a versioned decision profile to freeze into the manifest",
    )
    p.add_argument(
        "--candidates",
        help="path to candidate metric bundles to score against --profile",
    )
    p.add_argument("--json", action="store_true")
    return p


def _build_readiness(prog: str) -> argparse.ArgumentParser:
    p = _parser(prog, "Report evaluation readiness gates (C5).")
    p.add_argument("skill", nargs="?")
    p.add_argument("--abandon-gate", dest="abandon_gate")
    p.add_argument("--abandon-rationale", dest="abandon_rationale")
    p.add_argument("--json", action="store_true")
    return p


def _build_pilot(prog: str) -> argparse.ArgumentParser:
    p = _parser(prog, "Authorize or dry-run a bounded pilot (C5 D8).")
    sub = p.add_subparsers(dest="action", required=True)
    authorize_p = sub.add_parser(
        "authorize", help="record a bounded maintainer-authorized pilot plan"
    )
    authorize_p.add_argument("skill")
    authorize_p.add_argument(
        "--payload",
        required=True,
        help="pilot authorization plan as JSON ('-' reads stdin)",
    )
    authorize_p.add_argument("--json", action="store_true")
    dry_run_p = sub.add_parser(
        "dry-run", help="validate deterministic pilot mechanics only"
    )
    dry_run_p.add_argument("skill")
    dry_run_p.add_argument("pilot_id")
    dry_run_p.add_argument("--seed", type=int, required=True)
    dry_run_p.add_argument("--json", action="store_true")
    return p


def _build_decision(prog: str) -> argparse.ArgumentParser:
    p = _parser(prog, "Log decisions and their later outcomes (C5).")
    sub = p.add_subparsers(dest="action", required=True)
    log_p = sub.add_parser("log", help="record a decision.logged policy context")
    log_p.add_argument("skill")
    log_p.add_argument(
        "--payload",
        required=True,
        help="decision.logged payload as JSON ('-' reads stdin)",
    )
    log_p.add_argument("--invocation")
    log_p.add_argument("--json", action="store_true")
    out_p = sub.add_parser("outcome", help="attach a later decision.outcome")
    out_p.add_argument("skill")
    out_p.add_argument("decision_id")
    out_p.add_argument("--outcome", required=True, choices=OUTCOMES)
    out_p.add_argument("--oracle", required=True)
    out_p.add_argument("--cost", type=float)
    out_p.add_argument("--json", action="store_true")
    strata_p = sub.add_parser(
        "strata", help="report decision/outcome coverage by pre-action stratum"
    )
    strata_p.add_argument("skill", nargs="?")
    strata_p.add_argument("--json", action="store_true")
    return p


def _build_verify(prog: str) -> argparse.ArgumentParser:
    p = _parser(prog, "Attach a verification receipt to a note (C2).")
    p.add_argument("skill")
    p.add_argument("id")
    p.add_argument("--receipt", help="receipt JSON file (or use --release with --test)")
    p.add_argument(
        "--release",
        metavar="X",
        help="release receipt: version X with a dated `## X — YYYY-MM-DD` CHANGELOG heading",
    )
    p.add_argument(
        "--test",
        metavar="ID",
        help="release receipt: the passing test (path[::name]); its file digest is bound",
    )
    p.add_argument(
        "--purpose",
        choices=("resolution", "preservation"),
        help="release receipt purpose (default resolution)",
    )
    p.add_argument("--json", action="store_true")
    return p


def _build_gate(prog: str) -> argparse.ArgumentParser:
    p = _parser(prog, "Fail (exit 5) while a note dated in a release window is still open.")
    p.add_argument("skill")
    p.add_argument("--since", metavar="DATE", help="notes dated on/after DATE (YYYY-MM-DD)")
    p.add_argument("--until", metavar="DATE", help="with --since: exclusive upper date")
    p.add_argument(
        "--release",
        metavar="X",
        help="notes from the previous release's date up to release X's date (CHANGELOG)",
    )
    p.add_argument("--json", action="store_true")
    return p


def _build_reopen(prog: str) -> argparse.ArgumentParser:
    p = _parser(prog, "Reopen a closed note on recorded recurrence (C2).")
    p.add_argument("skill")
    p.add_argument("id")
    p.add_argument("--recurrence", required=True)
    p.add_argument("--receipt-id", required=True)
    _identity_options(p)
    p.add_argument("--json", action="store_true")
    return p


def _build_start(prog: str) -> argparse.ArgumentParser:
    p = _parser(prog, "Begin an invocation; prints its id.")
    p.add_argument("skill")
    p.add_argument("--invocation-id")
    p.add_argument("--feature")
    _identity_options(p)
    _backend_options(p)
    p.add_argument("--json", action="store_true")
    return p


def _build_finish(prog: str) -> argparse.ArgumentParser:
    p = _parser(prog, "Finish an invocation started with start (idempotent).")
    p.add_argument("skill")
    p.add_argument("invocation_id")
    p.add_argument("--outcome", required=True, choices=OUTCOMES)
    p.add_argument("--evidence", action="append")
    p.add_argument("--duration-ms", type=int)
    p.add_argument("--cost-usd", type=float)
    p.add_argument("--input-tokens", type=int)
    p.add_argument("--output-tokens", type=int)
    p.add_argument("--retries", type=int)
    p.add_argument(
        "--allow-unknown",
        action="store_true",
        help="record a finish even when no invocation.started exists for the id",
    )
    _identity_options(p)
    _backend_options(p)
    p.add_argument("--json", action="store_true")
    return p


def _build_run(prog: str) -> argparse.ArgumentParser:
    # Task 0034: the parser lives beside cmd_run so the shim's run fast path
    # (cmd_usage.run_main) and this registry share one definition.
    return build_run_parser(prog)


def _build_hook(prog: str) -> argparse.ArgumentParser:
    return build_hook_parser(prog)


def _invoke_hook(command: Command, rest: list[str]) -> int:
    return hook_main(rest)


def _invoke_run(command: Command, rest: list[str]) -> int:
    args = parse_run_arguments(f"skill-feedback {command.name}", rest)
    if args is None:
        return EXIT_OK
    return cmd_run(args)


def _build_wrapper(prog: str) -> argparse.ArgumentParser:
    p = _parser(prog, "Plan or reconcile a source-owned instrumented adapter.")
    p.add_argument("skill")
    p.add_argument("--feature", required=True)
    p.add_argument(
        "--target",
        required=True,
        help="real executable; a relative path is relative to the --output directory",
    )
    p.add_argument("--output", required=True, help="adapter path to write or check")
    p.add_argument(
        "--success-exit-code",
        action="append",
        type=int,
        help="nonzero target exit code that means successful behavior",
    )
    p.add_argument("--apply", action="store_true")
    p.add_argument("--json", action="store_true")
    return p


def _build_coverage(prog: str) -> argparse.ArgumentParser:
    p = _parser(prog, "Audit automatic instrumentation coverage across the portfolio.")
    p.add_argument("--check", action="store_true")
    p.add_argument(
        "--declared-only",
        action="store_true",
        help="check only already-declared CLI boundaries",
    )
    p.add_argument("--json", action="store_true")
    return p


def _build_onboard(prog: str) -> argparse.ArgumentParser:
    p = _parser(prog, "Post-install feedback readiness plan for one or all skills.")
    p.add_argument("skill", nargs="?")
    p.add_argument("--check", action="store_true")
    p.add_argument("--json", action="store_true")
    return p


def _build_features(prog: str) -> argparse.ArgumentParser:
    p = _parser(
        prog,
        "Declared, derived, and observed features of one capability, with use counts "
        "and the declared features never used.",
    )
    p.add_argument("capability", help="skill name or mcp:/cli:/tool:/plugin: id")
    p.add_argument("--json", action="store_true")
    return p


def _build_events(prog: str) -> argparse.ArgumentParser:
    p = _parser(prog, "Inspect the shared event ledger.")
    _event_selector_options(p)
    p.add_argument(
        "--include-test",
        action="store_true",
        help="include events whose origin is test (excluded by default)",
    )
    p.add_argument(
        "--limit",
        type=int,
        help="newest matches per page (default 200; 0 = every match)",
    )
    p.add_argument(
        "--offset",
        type=int,
        default=0,
        help="skip this many newest matches (the continuation of a truncated page)",
    )
    p.add_argument("--json", action="store_true")
    return p


def _invoke_events(command: Command, rest: list[str]) -> int:
    args = command.parser().parse_args(rest)
    if args.limit is not None and args.limit < 0:
        raise UsageError("--limit must be zero or greater")
    if args.offset < 0:
        raise UsageError("--offset must be zero or greater")
    return cmd_events(args)


def _build_stats(prog: str) -> argparse.ArgumentParser:
    p = _parser(prog, "Denominator-aware outcome summaries.")
    p.add_argument("--skill", action="append")
    p.add_argument(
        "--feature",
        action="append",
        help="restrict to these features (whole invocations and their observations)",
    )
    p.add_argument("--after", help="inclusive RFC 3339 start-cohort bound")
    p.add_argument("--before", help="exclusive RFC 3339 start-cohort bound")
    p.add_argument(
        "--group-by",
        action="append",
        choices=GROUP_DIMENSIONS,
        help="dimension to group by (repeatable; default: skill)",
    )
    p.add_argument(
        "--by",
        choices=("capability", "feature", "version"),
        help="utility view (task 0060): uses, outcome shares, rating counts per level "
        "and median level per capability, capability+feature, or capability+version, "
        "with never-used declared features and the newest two rated versions side by "
        "side; replaces --group-by",
    )
    p.add_argument(
        "--allow-partial-descriptive",
        action="store_true",
        help="emit per-use rates for comparison-unready groups, "
        "explicitly marked non-comparable (ADR 0020 D4)",
    )
    p.add_argument(
        "--include-test",
        action="store_true",
        help="include events whose origin is test (excluded by default)",
    )
    _fields_option(p, "top-level result")
    p.add_argument("--json", action="store_true")
    return p


def _build_digest(prog: str) -> argparse.ArgumentParser:
    p = _parser(
        prog,
        "Counts since a date per skill: new notes by kind, ratings and median level, "
        "notes resolved or acted upon, new open-note groups, and features whose use "
        "stopped. Numbers only.",
    )
    p.add_argument("--since", required=True, help="inclusive start date YYYY-MM-DD")
    p.add_argument("--until", help="exclusive end date YYYY-MM-DD (default: now)")
    p.add_argument("--skill", action="append", help="limit to these skills")
    p.add_argument(
        "--include-test",
        action="store_true",
        help="include events whose origin is test (excluded by default)",
    )
    p.add_argument(
        "--brief",
        action="store_true",
        help="print one 'N reported notes resolved since DATE' line (SessionStart hook)",
    )
    p.add_argument("--json", action="store_true")
    return p


def _build_lesson(prog: str) -> argparse.ArgumentParser:
    p = _parser(
        prog,
        "Write a lesson record (ADR 0023 D7): a new file in the skill's docs/lessons/ "
        "linking observation ids and the change (FILE@COMMIT) it led to.",
    )
    p.add_argument("action", choices=("new",))
    p.add_argument("skill")
    p.add_argument("--title", required=True)
    p.add_argument(
        "--observations", required=True, help="comma-separated observation ids (fb-...)"
    )
    p.add_argument(
        "--change",
        required=True,
        help="FILE@COMMIT in the skill's git repository (read-only git)",
    )
    p.add_argument(
        "--capability",
        help="capability whose ratings measure the effect (default: SKILL)",
    )
    p.add_argument("--owner", help="lesson owner (default: $SKILL_FEEDBACK_BY or agent)")
    p.add_argument("--json", action="store_true")
    return p


def _build_lessons(prog: str) -> argparse.ArgumentParser:
    p = _parser(
        prog,
        "List a skill's lessons with the measured effect: the linked capability's "
        "rating distribution before and after the change's commit date, or "
        "'not yet measurable'.",
    )
    p.add_argument("skill")
    p.add_argument(
        "--minimum",
        type=int,
        default=EFFECT_MINIMUM_RATINGS,
        help=f"rated (non-unknown) ratings needed on each side (default "
        f"{EFFECT_MINIMUM_RATINGS})",
    )
    p.add_argument(
        "--include-test",
        action="store_true",
        help="include events whose origin is test (excluded by default)",
    )
    p.add_argument("--json", action="store_true")
    return p


def _fields_option(p: argparse.ArgumentParser, item: str) -> None:
    p.add_argument(
        "--fields",
        type=_field_list,
        help=f"comma-separated keys to keep in the {item} of the JSON output "
        "(task 0049); unknown keys are reported, not invented",
    )


def _field_list(value: str) -> list[str]:
    fields = [part.strip() for part in value.split(",") if part.strip()]
    if not fields:
        raise argparse.ArgumentTypeError("--fields needs at least one key")
    return fields


def _build_closeout(prog: str) -> argparse.ArgumentParser:
    p = _parser(prog, "Declared versus verified closure report for one skill (C2).")
    p.add_argument("--skill", required=True)
    p.add_argument("--json", action="store_true")
    return p


def _build_doctor(prog: str) -> argparse.ArgumentParser:
    p = _parser(prog, "Inspect privacy, note storage, and ledger health.")
    p.add_argument("--fix-permissions", action="store_true")
    p.add_argument("--migrate-privacy", action="store_true")
    p.add_argument(
        "--detail",
        action="store_true",
        help="emit every finding and sub-report (default: bounded summary by code)",
    )
    p.add_argument(
        "--acknowledge",
        metavar="CODE",
        choices=ACKNOWLEDGEABLE_CODES,
        help="acknowledge current historic findings of CODE (dry run without --apply)",
    )
    target = p.add_mutually_exclusive_group()
    target.add_argument("--ids", nargs="+", metavar="ID", help="finding ids to acknowledge")
    target.add_argument(
        "--all-current",
        action="store_true",
        help="acknowledge every current finding of CODE",
    )
    p.add_argument("--reason", choices=ACK_REASONS, default="accepted")
    p.add_argument(
        "--apply",
        action="store_true",
        help="write the acknowledgement to the private store",
    )
    p.add_argument("--json", action="store_true")
    return p


def _invoke_doctor(command: Command, rest: list[str]) -> int:
    args = command.parser().parse_args(rest)
    if args.acknowledge is None and (args.ids or args.all_current or args.apply):
        raise UsageError("--ids, --all-current and --apply require --acknowledge CODE")
    if args.acknowledge is not None and not (args.ids or args.all_current):
        raise UsageError("--acknowledge requires --ids ID ... or --all-current")
    return cmd_doctor(args)


def _build_export(prog: str) -> argparse.ArgumentParser:
    p = _parser(prog, "Export selected events as JSONL or JSON.")
    _event_selector_options(p)
    p.add_argument("--format", choices=("jsonl", "json"), default="jsonl")
    p.add_argument("--out")
    p.add_argument("--force", action="store_true")
    p.add_argument(
        "--json",
        action="store_true",
        help="machine-readable summary when --out is used",
    )
    return p


def _invoke_export(command: Command, rest: list[str]) -> int:
    args = command.parser().parse_args(rest)
    if args.json and not args.out:
        raise UsageError("export --json requires --out; use --format json for data")
    if args.force and not args.out:
        raise UsageError("export --force requires --out")
    return cmd_export(args)


def _build_delete(prog: str) -> argparse.ArgumentParser:
    p = _parser(prog, "Plan (default) or apply targeted event deletion.")
    _event_selector_options(p)
    p.add_argument("--apply", action="store_true")
    p.add_argument("--json", action="store_true")
    return p


def _build_retention(prog: str) -> argparse.ArgumentParser:
    p = _parser(prog, "Configure, plan, or apply event expiry.")
    group = p.add_mutually_exclusive_group()
    group.add_argument("--days", type=_positive_int)
    group.add_argument("--forever", action="store_true")
    group.add_argument("--clear", action="store_true")
    p.add_argument("--apply", action="store_true")
    p.add_argument("--json", action="store_true")
    return p


def _build_collection(prog: str) -> argparse.ArgumentParser:
    p = _parser(prog, "Show, permit, or disable automatic collection.")
    group = p.add_mutually_exclusive_group()
    group.add_argument("--manifest-opt-in", action="store_true")
    group.add_argument("--off", action="store_true")
    p.add_argument("--json", action="store_true")
    return p


def _build_explain(prog: str) -> argparse.ArgumentParser:
    p = _parser(prog, "Describe every command, or one: when to use it, flags, exit codes.")
    p.add_argument("command", nargs="?")
    p.add_argument("--json", action="store_true")
    return p


def _build_help(prog: str) -> argparse.ArgumentParser:
    p = _parser(prog, "Show the command overview, or one command's --help.")
    p.add_argument("command", nargs="?")
    return p


def cmd_explain(args: argparse.Namespace) -> int:
    if args.command:
        command = COMMANDS.get(args.command)
        if command is None:
            raise _unknown_command_error(args.command)
        described = command.describe()
        if args.json:
            print(json.dumps(described, indent=2))
            return EXIT_OK
        print(f"{described['name']}: {described['summary']}")
        print(f"usage: {described['usage']}")
        print(f"use when: {described['use_when']}")
        if described["not_for"]:
            print(f"not for: {described['not_for']}")
        print(f"writes: {described['writes']}")
        for code, meaning in described["exit_codes"].items():
            print(f"exit {code}: {meaning}")
        for step in described["next"]:
            print(f"next: {step}")
        return EXIT_OK
    catalog = {
        "version": ENVELOPE_VERSION,
        "skill_version": _skill_version(),
        "bare_form": "skill-feedback SKILL [options] NOTE  (same as: record SKILL NOTE)",
        "commands": [command.describe() for command in COMMANDS.values()],
        "exit_codes": {str(code): meaning for code, meaning in EXIT_TABLE.items()},
    }
    if args.json:
        print(json.dumps(catalog, indent=2))
        return EXIT_OK
    _print_overview()
    return EXIT_OK


def cmd_help(args: argparse.Namespace) -> int:
    if args.command:
        command = COMMANDS.get(args.command)
        if command is None:
            raise _unknown_command_error(args.command)
        command.parser().print_help()
        return EXIT_OK
    _print_overview()
    return EXIT_OK


GROUP_TITLES = {
    "notes": "Record and read notes",
    "lifecycle": "Close the loop on notes",
    "usage": "Usage events and instrumentation",
    "evaluation": "Evaluation (SIP C5)",
    "admin": "Privacy, retention, and health",
    "meta": "About this CLI",
}


def _print_overview() -> None:
    print(f"skill-feedback {_skill_version()}: per-skill notes plus a shared usage ledger.\n")
    print("  skill-feedback SKILL [options] NOTE   record a note (default kind: wish)")
    print("  echo NOTE | skill-feedback SKILL -    read the note from stdin\n")
    for group, title in GROUP_TITLES.items():
        members = [c for c in COMMANDS.values() if c.group == group]
        if not members:
            continue
        print(f"{title}:")
        for command in members:
            print(f"  {command.name:<14} {command.summary}")
        print()
    print("Exit codes:")
    for code, meaning in EXIT_TABLE.items():
        print(f"  {code:<4} {meaning}")
    print(
        "\nRun `skill-feedback COMMAND --help` for flags, or "
        "`skill-feedback explain [COMMAND] --json` for the machine-readable contract."
    )


_NOTE_EXITS = (EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_NOT_FOUND, EXIT_PRIVACY_REVIEW)
_SHORTCUT_NEXT = (
    "skill-feedback list SKILL --json  (confirm the note landed)",
    "skill-feedback triage SKILL ID --status ...  (owner: disposition it)",
)


def _shortcut_command(kind: str, summary: str, use_when: str) -> Command:
    return Command(
        kind,
        summary,
        _build_shortcut,
        cmd_record,
        use_when=use_when,
        not_for="feedback about the user's project code, or generic praise with no "
        "reusable lesson",
        next_steps=_SHORTCUT_NEXT,
        writes="one note in the skill's docs/feedback/ plus one ledger event",
        exits=_NOTE_EXITS,
        invoke=_shortcut(kind),
    )


COMMANDS: dict[str, Command] = {
    command.name: command
    for command in (
        Command(
            "record",
            "Record a note of any --kind (the bare form is an alias).",
            _build_record,
            cmd_record,
            use_when="a skill materially helped or hindered and a specific, reusable "
            "lesson exists",
            not_for="feedback about the user's project code",
            next_steps=_SHORTCUT_NEXT,
            writes="one note in the skill's docs/feedback/ plus one ledger event",
            exits=_NOTE_EXITS,
            invoke=_invoke_intermixed,
        ),
        _shortcut_command(
            "praise",
            "Record noteworthy positive value.",
            "a specific capability produced an observable benefit worth keeping",
        ),
        _shortcut_command(
            "friction",
            "Record something that impeded the task, with the smallest fix.",
            "existing behaviour made real use slower, harder, unsafe, or incomplete",
        ),
        _shortcut_command(
            "bug",
            "Record a defect: wrong output, crash, or contract violation.",
            "a skill behaved contrary to its documented contract",
        ),
        _shortcut_command(
            "wish",
            "Record a capability you wanted and did not have.",
            "a wanted outcome is missing (state the need; no solution required)",
        ),
        _shortcut_command(
            "idea",
            "Record an improvement idea.",
            "you propose a mechanism or experiment that might improve a skill "
            "(a hypothesis, not outcome evidence)",
        ),
        Command(
            "preserve",
            "Record a property that must survive changes, with a candidate guard.",
            _build_shortcut,
            cmd_record,
            use_when="a specific behaviour proved valuable and a test, check or example "
            "could keep it from regressing",
            not_for="generic praise with no property to guard (rate the capability instead)",
            next_steps=(
                "skill-feedback verify SKILL ID --receipt ...  (once the guard exists)",
            ),
            writes="one structured note plus one ledger event",
            exits=_NOTE_EXITS,
            invoke=_shortcut("preserve"),
        ),
        Command(
            "rate",
            "Rate one capability's utility this session on the nine-level scale.",
            _build_rate,
            cmd_record,
            use_when="at session end, once per capability used: level, features used, and "
            "the observable evidence that places it at that level",
            not_for="per-call counts (automatic events record those)",
            next_steps=("skill-feedback scale  (anchors and procedure)",),
            writes="one rating note plus one ledger event (level code, no text)",
            exits=_NOTE_EXITS,
            invoke=_shortcut("rating"),
        ),
        Command(
            "scale",
            "Print the nine utility levels, their anchors, and the rating procedure.",
            _build_scale,
            cmd_scale,
            use_when="before rating, to place a use on the right level",
        ),
        Command(
            "list",
            "List one skill's notes (metadata; bodies via --body ID).",
            _build_list,
            cmd_list,
            use_when="reading one skill's notes and their dispositions",
            next_steps=("skill-feedback list SKILL --body ID",),
            exits=(EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_NOT_FOUND),
        ),
        Command(
            "review",
            "Aggregate open notes and task follow-through; one skill's notes grouped.",
            _build_review,
            cmd_review,
            use_when="finding which skills have undispositioned notes, which became "
            "tasks, and reading one skill's open notes (SKILL --open --text)",
            next_steps=(
                "skill-feedback review SKILL --open --text --limit 20",
                "skill-feedback cluster SKILL --draft-tasks",
            ),
        ),
        Command(
            "cluster",
            "Group one skill's open notes by word overlap; draft proposed tasks.",
            _build_cluster,
            cmd_cluster,
            use_when="turning a skill's recurring open notes into proposed tasks, or "
            "seeing which skills carry the most open, ungrouped feedback (--all)",
            not_for="recording a disposition (that is triage)",
            next_steps=(
                "skill-feedback cluster SKILL --draft-tasks --apply  (write the drafts)",
                "skill-feedback triage SKILL ID --status planned --task NNNN --note ...",
            ),
            writes="nothing; with --draft-tasks --apply: new proposed task files in "
            "the skill's task folder",
            exits=(EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_NOT_FOUND),
            group="lifecycle",
        ),
        Command(
            "where",
            "Print the feedback directory a skill's notes would use.",
            _build_where,
            cmd_where,
            use_when="checking where a note will land before recording",
            exits=(EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_NOT_FOUND),
        ),
        Command(
            "deliver",
            "Preview or apply delivery of outboxed notes.",
            _build_deliver,
            cmd_deliver,
            use_when="notes were written to the private outbox because the skill "
            "source was read-only",
            writes="with --apply: moves pending notes into skill sources",
            group="notes",
        ),
        Command(
            "triage",
            "Record a disposition for one note.",
            _build_triage,
            cmd_triage,
            use_when="the owner decides what happens to a note (planned, resolved, ...)",
            writes="one disposition event (and the note's status sidecar)",
            exits=(EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_NOT_FOUND, EXIT_PRIVACY_REVIEW,
                   EXIT_INTEGRITY),
            group="lifecycle",
        ),
        Command(
            "verify",
            "Attach a verification receipt to a note.",
            _build_verify,
            cmd_verify,
            use_when="a fix has a passing check that proves a note is resolved",
            writes="one verification receipt event",
            exits=(EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_NOT_FOUND, EXIT_INTEGRITY),
            group="lifecycle",
            next_steps=("skill-feedback triage SKILL ID --status resolved --receipt-id R",),
        ),
        Command(
            "gate",
            "Fail while any note dated in a release window is still open.",
            _build_gate,
            cmd_gate,
            use_when="a release must not ship with undispositioned notes from its window "
            "(--release X reads the window from the CHANGELOG)",
            next_steps=("skill-feedback triage SKILL --from FILE  (disposition the open ids)",),
            exits=(EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_NOT_FOUND, EXIT_INTEGRITY),
            group="lifecycle",
        ),
        Command(
            "reopen",
            "Reopen a closed note on recorded recurrence.",
            _build_reopen,
            cmd_reopen,
            use_when="a resolved problem came back",
            writes="one reopen event",
            exits=(EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_NOT_FOUND, EXIT_INTEGRITY),
            group="lifecycle",
        ),
        Command(
            "closeout",
            "Declared versus verified closure report for a skill.",
            _build_closeout,
            cmd_closeout,
            use_when="checking how much claimed closure is backed by verification",
            group="lifecycle",
        ),
        Command(
            "run",
            "Run a CLI as a transparent instrumented boundary.",
            _build_run,
            cmd_run,
            use_when="wrapping a skill's CLI so each call records started/finished events",
            not_for="recording notes; commands that must not be wrapped",
            writes="invocation.started and invocation.finished events (content-free)",
            exits=(EXIT_OK, EXIT_ERROR, EXIT_USAGE, 126, 127),
            group="usage",
            invoke=_invoke_run,
            json_output=False,
        ),
        Command(
            "hook",
            "Handle a harness hook payload from stdin (fail-open).",
            _build_hook,
            cmd_hook,
            use_when="wiring Claude Code hooks (assets/claude-code-hooks.json) so skill "
            "activations and MCP calls record uses and session end asks for ratings",
            not_for="manual recording; harnesses without hooks (rate at session end instead)",
            writes="post-tool-use: invocation.started and invocation.finished; stop and "
            "session-start: per-session state under hook-state/",
            exits=(EXIT_OK,),
            group="usage",
            invoke=_invoke_hook,
            json_output=False,
        ),
        Command(
            "start",
            "Begin an invocation; prints its id.",
            _build_start,
            cmd_start,
            use_when="instrumenting a boundary that cannot be wrapped with run",
            writes="one invocation.started event",
            exits=(EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_NOT_FOUND),
            group="usage",
            next_steps=("skill-feedback finish SKILL ID --outcome success",),
        ),
        Command(
            "finish",
            "Finish a started invocation (idempotent).",
            _build_finish,
            cmd_finish,
            use_when="closing an invocation opened with start",
            writes="one invocation.finished event, at most once per invocation",
            exits=(EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_NOT_FOUND),
            group="usage",
        ),
        Command(
            "wrapper",
            "Plan or reconcile a source-owned instrumented adapter.",
            _build_wrapper,
            cmd_wrapper,
            use_when="giving a skill's CLI an automatic run boundary",
            writes="with --apply: the adapter file at --output",
            group="usage",
        ),
        Command(
            "coverage",
            "Audit automatic instrumentation coverage.",
            _build_coverage,
            cmd_coverage,
            use_when="checking which skills' CLIs record usage",
            group="usage",
        ),
        Command(
            "onboard",
            "Post-install feedback readiness plan.",
            _build_onboard,
            cmd_onboard,
            use_when="after installing or registering a skill",
            exits=(EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_NOT_FOUND),
            group="usage",
        ),
        Command(
            "features",
            "List a capability's features with uses and never-used ones.",
            _build_features,
            cmd_features,
            use_when="checking which declared features of a skill, CLI or MCP server "
            "are used, never used, or used without being declared",
            not_for="recording a use (start/finish or run)",
            group="usage",
        ),
        Command(
            "events",
            "Inspect the shared event ledger.",
            _build_events,
            cmd_events,
            use_when="looking at raw usage or lifecycle events",
            group="usage",
            invoke=_invoke_events,
        ),
        Command(
            "stats",
            "Denominator-aware outcome summaries.",
            _build_stats,
            cmd_stats,
            use_when="comparing outcome rates by skill or another dimension; with "
            "--by capability|feature|version, rating distributions, median levels, "
            "never-used features and the newest two rated versions side by side",
            group="usage",
        ),
        Command(
            "digest",
            "Per-skill counts since a date: notes, ratings, follow-through, groups.",
            _build_digest,
            cmd_digest,
            use_when="seeing what changed in the feedback since a date, or showing "
            "'N reported notes resolved since DATE' at session start (--brief)",
            not_for="reading note text (that is review)",
            next_steps=(
                "skill-feedback review SKILL --open --text",
                "skill-feedback cluster SKILL --draft-tasks",
                "skill-feedback stats --by version --skill SKILL",
            ),
            group="usage",
        ),
        Command(
            "lesson",
            "Write a lesson linking observations to the change they led to.",
            _build_lesson,
            cmd_lesson,
            use_when="recording what was learned from feedback and which commit "
            "changed a file because of it (ADR 0023 D7)",
            not_for="recording a note (that is record) or a task (that is cluster)",
            next_steps=("skill-feedback lessons SKILL",),
            writes="one new lesson file in the skill's docs/lessons/",
            exits=(EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_NOT_FOUND),
            group="lifecycle",
        ),
        Command(
            "lessons",
            "List lessons with their measured effect or 'not yet measurable'.",
            _build_lessons,
            cmd_lessons,
            use_when="checking whether a change made because of feedback moved the "
            "capability's ratings",
            group="lifecycle",
            exits=(EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_NOT_FOUND),
        ),
        Command(
            "decision",
            "Log decisions and their later outcomes.",
            _build_decision,
            cmd_decision,
            use_when="recording a policy decision for prospective evaluation",
            writes="decision.logged / decision.outcome events",
            exits=(EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_NOT_FOUND),
            group="evaluation",
        ),
        Command(
            "readiness",
            "Report evaluation readiness gates.",
            _build_readiness,
            cmd_readiness,
            use_when="asking whether a skill has enough evidence to evaluate a change",
            group="evaluation",
        ),
        Command(
            "evaluate",
            "Build the immutable as-of evaluation manifest.",
            _build_evaluate,
            cmd_evaluate,
            use_when="freezing an evaluation population at a cutoff",
            writes="with --pin: the manifest file",
            group="evaluation",
        ),
        Command(
            "pilot",
            "Authorize or dry-run a bounded pilot.",
            _build_pilot,
            cmd_pilot,
            use_when="the maintainer authorizes a bounded experiment",
            writes="authorize: one pilot.authorized event",
            exits=(EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_NOT_FOUND),
            group="evaluation",
        ),
        Command(
            "privacy-check",
            "Audit stored qualitative content.",
            _build_privacy_check,
            cmd_privacy_check,
            use_when="checking stored notes against the privacy screen",
            writes="with --acknowledge --apply: one review acknowledgement event",
            exits=(EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_NOT_FOUND, EXIT_PRIVACY_REVIEW),
            group="admin",
        ),
        Command(
            "doctor",
            "Inspect privacy, note storage, and ledger health.",
            _build_doctor,
            cmd_doctor,
            use_when="checking store health before relying on stats",
            writes="with --fix-permissions/--migrate-privacy, or --acknowledge "
            "--apply: the private acknowledgement store",
            exits=(EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_INTEGRITY),
            group="admin",
            invoke=_invoke_doctor,
        ),
        Command(
            "export",
            "Export selected events.",
            _build_export,
            cmd_export,
            use_when="taking events elsewhere for analysis",
            writes="with --out: the export file",
            group="admin",
            invoke=_invoke_export,
        ),
        Command(
            "delete",
            "Plan (default) or apply targeted event deletion.",
            _build_delete,
            cmd_delete,
            use_when="removing test traffic or events a user asked to delete",
            writes="with --apply: rewrites the ledger without the selected events",
            group="admin",
        ),
        Command(
            "retention",
            "Configure, plan, or apply event expiry.",
            _build_retention,
            cmd_retention,
            use_when="setting how long events are kept",
            writes="with a mode: privacy.json; with --apply: expired events removed",
            group="admin",
        ),
        Command(
            "collection",
            "Show, permit, or disable automatic collection.",
            _build_collection,
            cmd_collection,
            use_when="turning automatic usage collection on or off",
            writes="with a mode: privacy.json",
            group="admin",
        ),
        Command(
            "explain",
            "Machine-readable description of every command.",
            _build_explain,
            cmd_explain,
            use_when="an agent needs flags, exit codes, and next steps without reading code",
            group="meta",
        ),
        Command(
            "help",
            "Command overview, or one command's --help.",
            _build_help,
            cmd_help,
            use_when="a human wants the overview",
            group="meta",
            json_output=False,
        ),
    )
}


def _close_matches(word: str) -> list[str]:
    import difflib

    return difflib.get_close_matches(word, list(COMMANDS), n=3, cutoff=0.6)


class UnknownCommand(FeedbackError):
    code = "unknown_command"
    exit_code = EXIT_UNKNOWN_COMMAND

    def __init__(self, word: str, candidates: list[str]) -> None:
        self.word = word
        self.candidates = candidates
        hint = (
            f"did you mean: {', '.join(candidates)}?"
            if candidates
            else "run `skill-feedback help` for the command list"
        )
        super().__init__(f"unknown command {word!r}; {hint}")


def _unknown_command_error(word: str) -> UnknownCommand:
    return UnknownCommand(word, _close_matches(word))


def _looks_like_command_typo(head: str, argv: list[str]) -> list[str] | None:
    """Candidates when the first word is a near-miss of a command and not a known skill.

    An explicit --dir names a destination, so the bare record form stays unambiguous.
    """
    if head.startswith("-") or "--dir" in argv or any(a.startswith("--dir=") for a in argv):
        return None
    candidates = _close_matches(head)
    if not candidates:
        return None
    try:
        if head in known_skills():
            return None
    except FeedbackError:
        pass
    return candidates


# ---- envelope ---------------------------------------------------------------


def _wants_json(argv: list[str]) -> bool:
    if "--" in argv:
        argv = argv[: argv.index("--")]
    return "--json" in argv


def _envelope(payload, *, command: str, exit_code: int, diagnostics: list[dict]) -> dict:
    """Add the shared envelope keys beside the payload (additive, so older readers work)."""
    if not isinstance(payload, dict):
        payload = {"data": payload}
    envelope = dict(payload)
    envelope.setdefault("ok", exit_code == EXIT_OK)
    envelope["cli"] = "skill-feedback"
    envelope["envelope_version"] = ENVELOPE_VERSION
    envelope.setdefault("command", command)
    envelope["exit_code"] = exit_code
    existing = envelope.get("diagnostics")
    envelope["diagnostics"] = (list(existing) if isinstance(existing, list) else []) + (
        diagnostics
    )
    envelope.setdefault("next", [])
    return envelope


def _error_diagnostic(exc: FeedbackError) -> dict:
    diagnostic = {"code": exc.code, "severity": "error", "message": str(exc)}
    if isinstance(exc, UnknownCommand):
        diagnostic["candidates"] = exc.candidates
    return diagnostic


def _run_with_envelope(command_name: str, thunk) -> int:
    """Run a --json command, then wrap its single JSON document in the envelope."""
    import contextlib
    import io

    buffer = io.StringIO()
    try:
        with contextlib.redirect_stdout(buffer):
            code = thunk()
    except FeedbackError as exc:
        print(f"skill-feedback: {exc}", file=sys.stderr)
        print(
            json.dumps(
                _envelope(
                    {"ok": False},
                    command=command_name,
                    exit_code=exc.exit_code,
                    diagnostics=[_error_diagnostic(exc)],
                ),
                indent=2,
            )
        )
        return exc.exit_code
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else EXIT_USAGE
        if code == EXIT_OK:
            sys.stdout.write(buffer.getvalue())
            return EXIT_OK
        print(
            json.dumps(
                _envelope(
                    {"ok": False},
                    command=command_name,
                    exit_code=code,
                    diagnostics=[
                        {
                            "code": "usage",
                            "severity": "error",
                            "message": "invalid arguments (see stderr and --help)",
                        }
                    ],
                ),
                indent=2,
            )
        )
        return code
    output = buffer.getvalue()
    code = code if isinstance(code, int) else EXIT_OK
    try:
        payload = json.loads(output)
    except ValueError:
        # Not a single JSON document (for example text help): pass through untouched.
        sys.stdout.write(output)
        return code
    print(json.dumps(_envelope(payload, command=command_name, exit_code=code,
                               diagnostics=[]), indent=2))
    return code


class IoFailure(FeedbackError):
    """A filesystem operation failed (read-only store, permissions, full disk)."""

    code = "io_error"


def _io_guarded(thunk):
    """Report an escaped OSError as a typed error instead of a traceback."""

    def run():
        try:
            return thunk()
        except OSError as exc:
            where = f" ({exc.filename})" if getattr(exc, "filename", None) else ""
            raise IoFailure(f"{exc.strerror or exc}{where}") from exc

    return run


def print_help() -> None:
    _print_overview()


def main(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        _print_overview()
        return EXIT_OK
    if argv[0] in ("--version", "-V"):
        print(f"skill-feedback {_skill_version()}")
        return EXIT_OK

    head, rest = argv[0], argv[1:]
    command = COMMANDS.get(head)
    if command is not None:
        name = head
        thunk = lambda: command.run(rest)  # noqa: E731
    else:
        # Bare form: `skill-feedback [options] SKILL NOTE` records a note.
        name = "record"
        record = COMMANDS["record"]
        thunk = lambda: record.run(argv)  # noqa: E731

    thunk = _io_guarded(thunk)
    json_mode = _wants_json(argv) and (command is None or command.json_output)
    try:
        if command is None:
            candidates = _looks_like_command_typo(head, argv)
            if candidates:
                raise UnknownCommand(head, candidates)
        if json_mode:
            return _run_with_envelope(name, thunk)
        return thunk()
    except FeedbackError as exc:
        print(f"skill-feedback: {exc}", file=sys.stderr)
        if json_mode:
            print(
                json.dumps(
                    _envelope(
                        {"ok": False},
                        command=name,
                        exit_code=exc.exit_code,
                        diagnostics=[_error_diagnostic(exc)],
                    ),
                    indent=2,
                )
            )
        return exc.exit_code


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
