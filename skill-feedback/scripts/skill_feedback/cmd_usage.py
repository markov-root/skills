"""Usage and invocation command family: run, start, finish, wrapper, coverage, onboard, features, events, stats, collection.

Task 0089 split the handlers along their jobs; this module is the family's
stable facade and parser registration:

- ``usage_run`` -- invocation instrumentation, the hot path (``run``, ``start``,
  ``finish``, ``wrapper`` and the shim's ``run_main``);
- ``usage_onboard`` -- onboarding and coverage (``onboard``, ``coverage``);
- ``usage_reports`` -- read projections of the ledger (``stats``, ``events``,
  ``features``) and the ``collection`` switch; nothing from the exec path.

Every handler the registry imports, and ``run_main`` (the entry point the shim
and older callers name as ``skill_feedback.cmd_usage.run_main``), stays
importable from here. The shim's ``run`` fast path imports ``usage_run``
directly so an instrumented call never loads this facade or its siblings.
"""

from __future__ import annotations

import argparse

from .cli_options import (
    ParserSpec,
    _backend_options,
    _event_selector_options,
    _fields_option,
    _identity_options,
    _parser,
)
from .model import (
    OUTCOMES,
    UsageError,
)
from .usage_onboard import cmd_coverage, cmd_onboard
from .usage_reports import cmd_collection, cmd_events, cmd_features, cmd_stats
from .usage_run import (
    ENVELOPE_CAPTURE_BYTES,
    ENVELOPE_MAX_CODES,
    RUN_INVOCATION_ENV,
    _envelope_summary,
    build_run_parser,
    cmd_finish,
    cmd_run,
    cmd_start,
    cmd_wrapper,
    parse_run_arguments,
    run_main,
)

__all__ = [
    "ENVELOPE_CAPTURE_BYTES",
    "ENVELOPE_MAX_CODES",
    "PARSER_SPECS",
    "RUN_INVOCATION_ENV",
    "_envelope_summary",
    "build_run_parser",
    "cmd_collection",
    "cmd_coverage",
    "cmd_events",
    "cmd_features",
    "cmd_finish",
    "cmd_onboard",
    "cmd_run",
    "cmd_start",
    "cmd_stats",
    "cmd_wrapper",
    "parse_run_arguments",
    "run_main",
]


# ---------------------------------------------------------------------------
# Parser specs (task 0087): this family's parsers live beside its handlers;
# `commands` collects PARSER_SPECS into the one command registry.
# ---------------------------------------------------------------------------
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
    # (usage_run.run_main) and this registry share one definition.
    return build_run_parser(prog)


def _invoke_run(command, rest: list[str]) -> int:
    args = parse_run_arguments(f"skill-feedback {command.name}", rest)
    if args is None:
        return 0
    return cmd_run(args)


def _build_wrapper(prog: str) -> argparse.ArgumentParser:
    p = _parser(prog, "Plan or reconcile a source-owned instrumented adapter.")
    p.add_argument("skill")
    p.add_argument(
        "--feature",
        required=True,
        help="feature to record (with --feature-from-subcommand: the fallback)",
    )
    p.add_argument(
        "--scope",
        choices=("skill", "feature"),
        default="skill",
        help="feature marks an optional CLI that does not observe skill activation",
    )
    p.add_argument(
        "--feature-from-subcommand",
        action="store_true",
        help="record the first non-flag argument as the feature when it is an "
        "allowlisted subcommand, else --feature; no other argument is recorded. The "
        "allowlist is captured into the adapter now: --subcommand values, else the "
        "skill's assets/features.json, else the target's `explain --json` commands",
    )
    p.add_argument(
        "--subcommand",
        action="append",
        metavar="NAME",
        help="allowlisted subcommand (repeatable; overrides the derived allowlist)",
    )
    p.add_argument(
        "--target",
        required=True,
        help=(
            "real executable; a relative path is resolved from the directory that "
            "contains --output (the adapter's parent), not the working directory"
        ),
    )
    p.add_argument("--output", required=True, help="adapter path to write or check")
    p.add_argument(
        "--success-exit-code",
        action="append",
        type=int,
        help="nonzero target exit code that means successful behavior",
    )
    p.add_argument(
        "--control-exit-code",
        action="append",
        type=int,
        help="nonzero target exit code that is a documented control state (repeatable); "
        "run records it as outcome success with control_state true, not a failure",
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


def _invoke_events(command, rest: list[str]) -> int:
    args = command.parser().parse_args(rest)
    if args.limit is not None and args.limit < 0:
        raise UsageError("--limit must be zero or greater")
    if args.offset < 0:
        raise UsageError("--offset must be zero or greater")
    return cmd_events(args)


def _build_stats(prog: str) -> argparse.ArgumentParser:
    # Lazy: the read layer loads only when the stats parser is built.
    from .read_model import GROUP_DIMENSIONS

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
        "side; replaces --group-by. Ratings are split per --source tier "
        "(ratings.by_source); the blended median is withheld when sources differ",
    )
    p.add_argument(
        "--allow-partial-descriptive",
        action="store_true",
        help="emit per-use rates for comparison-unready groups, "
        "explicitly marked non-comparable (ADR 0020 D4)",
    )
    p.add_argument(
        "--include-legacy-praise",
        action="store_true",
        help="count praise recorded before ADR 0023 (2026-11-21); excluded by default "
        "and reported under excluded.legacy_praise",
    )
    p.add_argument(
        "--include-test",
        action="store_true",
        help="include events whose origin is test (excluded by default)",
    )
    _fields_option(p, "the single result record (version stays)")
    p.add_argument("--json", action="store_true")
    return p


def _build_collection(prog: str) -> argparse.ArgumentParser:
    p = _parser(prog, "Show, permit, or disable automatic collection.")
    group = p.add_mutually_exclusive_group()
    group.add_argument("--manifest-opt-in", action="store_true")
    group.add_argument("--off", action="store_true")
    p.add_argument("--json", action="store_true")
    return p


PARSER_SPECS: dict[str, ParserSpec] = {
    "run": ParserSpec(_build_run, _invoke_run),
    "start": ParserSpec(_build_start),
    "finish": ParserSpec(_build_finish),
    "wrapper": ParserSpec(_build_wrapper),
    "coverage": ParserSpec(_build_coverage),
    "onboard": ParserSpec(_build_onboard),
    "features": ParserSpec(_build_features),
    "events": ParserSpec(_build_events, _invoke_events),
    "stats": ParserSpec(_build_stats),
    "collection": ParserSpec(_build_collection),
}
