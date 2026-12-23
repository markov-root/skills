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
import os
import sys
import time
from pathlib import Path

from .cli_options import (
    ParserSpec,
    _parser,
    # Re-exported: the shared option helpers' historical home (task 0087).
    _GivenOnce as _GivenOnce,
    record_parser as record_parser,
)
from .cmd_admin import (
    PARSER_SPECS as _ADMIN_SPECS,
    cmd_delete,
    cmd_doctor,
    cmd_export,
    cmd_retention,
)
from .cmd_metrics import (
    PARSER_SPECS as _METRICS_SPECS,
    cmd_digest,
    cmd_lesson,
    cmd_lessons,
)
from .cmd_cluster import (
    PARSER_SPECS as _CLUSTER_SPECS,
    cmd_cluster,
)
from .cmd_hooks import (
    PARSER_SPECS as _HOOKS_SPECS,
    cmd_hook,
)
from .cmd_eval import (
    PARSER_SPECS as _EVAL_SPECS,
    cmd_decision,
    cmd_evaluate,
    cmd_pilot,
    cmd_readiness,
)
from .cmd_lifecycle import (
    PARSER_SPECS as _LIFECYCLE_SPECS,
    cmd_closeout,
    cmd_gate,
    cmd_reopen,
    cmd_triage,
    cmd_verify,
)
from .cmd_notes import (
    NOTE_TARGET_CONTRACT,
    PARSER_SPECS as _NOTES_SPECS,
    cmd_deliver,
    cmd_list,
    cmd_privacy_check,
    cmd_record,
    cmd_review,
    cmd_scale,
    cmd_where,
    _resolve_evidence_reference as _resolve_evidence_reference,
)
from .cmd_usage import (
    PARSER_SPECS as _USAGE_SPECS,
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
)
from .inventory import (
    known_skills,
)
from .model import (
    FeedbackError,
    _new_id,
)
from .cmd_common import (
    FIELDS_CONTRACT,
    _automatic_collection_enabled,
    _build_event,
    _origin,
)
from .features import SELF_UNCOUNTED_COMMANDS
from .storage import _append_fresh_events


def _collect_parser_specs(*families: dict[str, ParserSpec]) -> dict[str, ParserSpec]:
    """Merge each family's PARSER_SPECS in the given order; a name may appear once."""
    specs: dict[str, ParserSpec] = {}
    for family in families:
        for name, spec in family.items():
            if name in specs:
                raise RuntimeError(f"two command families register {name!r}")
            specs[name] = spec
    return specs


# Task 0087: each command family declares its parsers beside its handlers;
# this fixed order is the only place the families meet.
_SPECS = _collect_parser_specs(
    _NOTES_SPECS,
    _CLUSTER_SPECS,
    _LIFECYCLE_SPECS,
    _USAGE_SPECS,
    _HOOKS_SPECS,
    _METRICS_SPECS,
    _EVAL_SPECS,
    _ADMIN_SPECS,
)


# ---------------------------------------------------------------------------
# CLI contract: exit codes, JSON envelope, and the command registry.
# One table drives dispatch, --help, explain, and close-match candidates
# (tasks 0042, 0043, 0051, 0054). Add a command by adding a Command entry here
# and its parser to the owning cmd_* module's PARSER_SPECS (task 0087).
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
                    # Task 0093 AC-1: one canonical name, older spellings as
                    # aliases that still parse.
                    "name": (action.option_strings or [action.dest])[0],
                    "aliases": list(action.option_strings[1:]),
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


def _build_explain(prog: str) -> argparse.ArgumentParser:
    p = _parser(
        prog, "Describe every command, or one: when to use it, flags, exit codes."
    )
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
        # Flag contracts shared across commands, documented once (task 0093).
        "conventions": {
            "--fields": FIELDS_CONTRACT,
            # Task 0027: where a note goes, the opt-in outbox mode, and why.
            "note_target": NOTE_TARGET_CONTRACT,
        },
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
    print(
        f"skill-feedback {_skill_version()}: per-skill notes plus a shared usage ledger.\n"
    )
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
        _SPECS[kind].build,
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
            _SPECS["record"].build,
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
            _SPECS["preserve"].build,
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
            _SPECS["rate"].build,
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
            _SPECS["scale"].build,
            cmd_scale,
            use_when="before rating, to place a use on the right level",
        ),
        Command(
            "list",
            "List one skill's notes (metadata; bodies via --body ID).",
            _SPECS["list"].build,
            cmd_list,
            use_when="reading one skill's notes and their dispositions",
            next_steps=("skill-feedback list SKILL --body ID",),
            exits=(EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_NOT_FOUND),
        ),
        Command(
            "review",
            "Aggregate open notes and task follow-through; one skill's notes grouped; "
            "notes ready to close.",
            _SPECS["review"].build,
            cmd_review,
            use_when="finding which skills have undispositioned notes, which became "
            "tasks, reading one skill's open notes (SKILL --open --text), and which "
            "notes' tasks are done so they can be verified and resolved (--closable)",
            next_steps=(
                "skill-feedback review SKILL --open --text --limit 20",
                "skill-feedback cluster SKILL --draft-tasks",
                "skill-feedback review SKILL --closable  (then run each entry's steps)",
            ),
        ),
        Command(
            "cluster",
            "Group one skill's open notes by word overlap; draft proposed tasks.",
            _SPECS["cluster"].build,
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
            _SPECS["where"].build,
            cmd_where,
            use_when="checking where a note will land before recording",
            exits=(EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_NOT_FOUND),
        ),
        Command(
            "deliver",
            "Preview or apply delivery of outboxed notes.",
            _SPECS["deliver"].build,
            cmd_deliver,
            use_when="notes were written to the private outbox because the skill "
            "source was read-only, or an isolated worker recorded into a scratch "
            "store (--from-store PATH)",
            writes="with --apply: moves pending notes into skill sources; with "
            "--from-store also appends the scratch events, notes and a provenance "
            "record (store-imports.json) to the real store",
            exits=(EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_NOT_FOUND),
            group="notes",
        ),
        Command(
            "triage",
            "Record a disposition for one note.",
            _SPECS["triage"].build,
            cmd_triage,
            use_when="the owner decides what happens to a note (planned, resolved, ...)",
            writes="one disposition event (and the note's status sidecar)",
            exits=(
                EXIT_OK,
                EXIT_ERROR,
                EXIT_USAGE,
                EXIT_NOT_FOUND,
                EXIT_PRIVACY_REVIEW,
                EXIT_INTEGRITY,
            ),
            group="lifecycle",
        ),
        Command(
            "verify",
            "Attach a verification receipt to a note.",
            _SPECS["verify"].build,
            cmd_verify,
            use_when="a fix has a passing check that proves a note is resolved",
            writes="one verification receipt event",
            exits=(EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_NOT_FOUND, EXIT_INTEGRITY),
            group="lifecycle",
            next_steps=(
                "skill-feedback triage SKILL ID --status resolved --receipt-id R",
            ),
        ),
        Command(
            "gate",
            "Fail while any note dated in a release window is still open.",
            _SPECS["gate"].build,
            cmd_gate,
            use_when="a release must not ship with undispositioned notes from its window "
            "(--release X reads the window from the CHANGELOG)",
            next_steps=(
                "skill-feedback triage SKILL --from FILE  (disposition the open ids)",
            ),
            exits=(EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_NOT_FOUND, EXIT_INTEGRITY),
            group="lifecycle",
        ),
        Command(
            "reopen",
            "Reopen a closed note on recorded recurrence.",
            _SPECS["reopen"].build,
            cmd_reopen,
            use_when="a resolved problem came back",
            writes="one reopen event",
            exits=(EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_NOT_FOUND, EXIT_INTEGRITY),
            group="lifecycle",
        ),
        Command(
            "closeout",
            "Declared versus verified closure report for a skill.",
            _SPECS["closeout"].build,
            cmd_closeout,
            use_when="checking how much claimed closure is backed by verification",
            group="lifecycle",
        ),
        Command(
            "run",
            "Run a CLI as a transparent instrumented boundary.",
            _SPECS["run"].build,
            cmd_run,
            use_when="wrapping a skill's CLI so each call records started/finished events",
            not_for="recording notes; commands that must not be wrapped",
            writes="invocation.started and invocation.finished events (content-free)",
            exits=(EXIT_OK, EXIT_ERROR, EXIT_USAGE, 126, 127),
            group="usage",
            invoke=_SPECS["run"].invoke,
            json_output=False,
        ),
        Command(
            "hook",
            "Handle a harness hook payload from stdin (fail-open).",
            _SPECS["hook"].build,
            cmd_hook,
            use_when="wiring Claude Code hooks (assets/claude-code-hooks.json) so skill "
            "activations and MCP calls record uses and session end asks for ratings",
            not_for="manual recording; harnesses without hooks (rate at session end instead)",
            writes="post-tool-use: invocation.started and invocation.finished; stop and "
            "session-start: per-session state under hook-state/",
            exits=(EXIT_OK,),
            group="usage",
            invoke=_SPECS["hook"].invoke,
            json_output=False,
        ),
        Command(
            "start",
            "Begin an invocation; prints its id.",
            _SPECS["start"].build,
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
            _SPECS["finish"].build,
            cmd_finish,
            use_when="closing an invocation opened with start",
            writes="one invocation.finished event, at most once per invocation",
            exits=(EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_NOT_FOUND),
            group="usage",
        ),
        Command(
            "wrapper",
            "Plan or reconcile a source-owned instrumented adapter.",
            _SPECS["wrapper"].build,
            cmd_wrapper,
            use_when="giving a skill's CLI an automatic run boundary",
            writes="with --apply: the adapter file at --output",
            group="usage",
        ),
        Command(
            "coverage",
            "Audit automatic instrumentation coverage.",
            _SPECS["coverage"].build,
            cmd_coverage,
            use_when="checking which skills' CLIs record usage",
            group="usage",
        ),
        Command(
            "onboard",
            "Post-install feedback readiness plan.",
            _SPECS["onboard"].build,
            cmd_onboard,
            use_when="after installing or registering a skill",
            exits=(EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_NOT_FOUND),
            group="usage",
        ),
        Command(
            "features",
            "List a capability's features with uses and never-used ones.",
            _SPECS["features"].build,
            cmd_features,
            use_when="checking which declared features of a skill, CLI or MCP server "
            "are used, never used, or used without being declared",
            not_for="recording a use (start/finish or run)",
            group="usage",
        ),
        Command(
            "events",
            "Inspect the shared event ledger.",
            _SPECS["events"].build,
            cmd_events,
            use_when="looking at raw usage or lifecycle events",
            group="usage",
            invoke=_SPECS["events"].invoke,
        ),
        Command(
            "stats",
            "Denominator-aware outcome summaries.",
            _SPECS["stats"].build,
            cmd_stats,
            use_when="comparing outcome rates by skill or another dimension; with "
            "--by capability|feature|version, rating distributions, median levels, "
            "never-used features and the newest two rated versions side by side",
            group="usage",
        ),
        Command(
            "digest",
            "Per-skill counts since a date: notes, ratings, follow-through, groups.",
            _SPECS["digest"].build,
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
            _SPECS["lesson"].build,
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
            _SPECS["lessons"].build,
            cmd_lessons,
            use_when="checking whether a change made because of feedback moved the "
            "capability's ratings",
            group="lifecycle",
            exits=(EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_NOT_FOUND),
        ),
        Command(
            "decision",
            "Log decisions and their later outcomes.",
            _SPECS["decision"].build,
            cmd_decision,
            use_when="recording a policy decision for prospective evaluation",
            writes="decision.logged / decision.outcome events",
            exits=(EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_NOT_FOUND),
            group="evaluation",
        ),
        Command(
            "readiness",
            "Report evaluation readiness gates.",
            _SPECS["readiness"].build,
            cmd_readiness,
            use_when="asking whether a skill has enough evidence to evaluate a change",
            group="evaluation",
        ),
        Command(
            "evaluate",
            "Build the immutable as-of evaluation manifest.",
            _SPECS["evaluate"].build,
            cmd_evaluate,
            use_when="freezing an evaluation population at a cutoff",
            writes="with --pin: the manifest file",
            group="evaluation",
        ),
        Command(
            "pilot",
            "Authorize or dry-run a bounded pilot.",
            _SPECS["pilot"].build,
            cmd_pilot,
            use_when="the maintainer authorizes a bounded experiment",
            writes="authorize: one pilot.authorized event",
            exits=(EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_NOT_FOUND),
            group="evaluation",
        ),
        Command(
            "privacy-check",
            "Audit stored qualitative content.",
            _SPECS["privacy-check"].build,
            cmd_privacy_check,
            use_when="checking stored notes against the privacy screen",
            writes="with --acknowledge --apply: one review acknowledgement event",
            exits=(
                EXIT_OK,
                EXIT_ERROR,
                EXIT_USAGE,
                EXIT_NOT_FOUND,
                EXIT_PRIVACY_REVIEW,
            ),
            group="admin",
        ),
        Command(
            "doctor",
            "Inspect privacy, note storage, and ledger health.",
            _SPECS["doctor"].build,
            cmd_doctor,
            use_when="checking store health before relying on stats",
            writes="with --fix-permissions/--migrate-privacy, or --acknowledge "
            "--apply: the private acknowledgement store",
            exits=(EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_INTEGRITY),
            group="admin",
            invoke=_SPECS["doctor"].invoke,
        ),
        Command(
            "export",
            "Export selected events.",
            _SPECS["export"].build,
            cmd_export,
            use_when="taking events elsewhere for analysis",
            writes="with --out: the export file",
            group="admin",
            invoke=_SPECS["export"].invoke,
        ),
        Command(
            "delete",
            "Plan (default) or apply targeted event deletion.",
            _SPECS["delete"].build,
            cmd_delete,
            use_when="removing test traffic or events a user asked to delete",
            writes="with --apply: rewrites the ledger without the selected events",
            group="admin",
        ),
        Command(
            "retention",
            "Configure, plan, or apply event expiry.",
            _SPECS["retention"].build,
            cmd_retention,
            use_when="setting how long events are kept",
            writes="with a mode: privacy.json; with --apply: expired events removed",
            group="admin",
        ),
        Command(
            "collection",
            "Show, permit, or disable automatic collection.",
            _SPECS["collection"].build,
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
    if (
        head.startswith("-")
        or "--dir" in argv
        or any(a.startswith("--dir=") for a in argv)
    ):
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


def _envelope(
    payload, *, command: str, exit_code: int, diagnostics: list[dict]
) -> dict:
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
    print(
        json.dumps(
            _envelope(payload, command=command_name, exit_code=code, diagnostics=[]),
            indent=2,
        )
    )
    return code


class IoFailure(FeedbackError):
    """A filesystem operation failed (read-only store, permissions, full disk)."""

    code = "io_error"


def _io_guarded(thunk):
    """Report an escaped OSError as a typed error instead of a traceback."""

    def run():
        try:
            return thunk()
        except BrokenPipeError:
            raise  # task 0077 AC-4: main() exits quietly on a closed reader
        except OSError as exc:
            where = f" ({exc.filename})" if getattr(exc, "filename", None) else ""
            raise IoFailure(f"{exc.strerror or exc}{where}") from exc

    return run


def print_help() -> None:
    _print_overview()


# Task 0082 (audit 0022): the CLI counts its own uses, except SELF_UNCOUNTED_COMMANDS
# (`run` and `hook`; see features.py for why).
SELF_ACTOR = "skill-feedback-self"
SELF_COUNT_OFF = frozenset({"0", "false", "no", "off"})


def _self_use_feature(argv: list[str]) -> str | None:
    """The command a CLI call ran, from the fixed registry only (never an argument)."""
    if not argv or argv[0] in ("-h", "--help", "--version", "-V"):
        return None
    name = argv[0] if argv[0] in COMMANDS else "record"
    return None if name in SELF_UNCOUNTED_COMMANDS else name


def _count_self_use(feature: str, exit_code: int, started_ns: int) -> None:
    """Fail-open: one started+finished pair for this call, under one lock.

    Skipped when collection is off for skill-feedback (SKILL_FEEDBACK_DISABLE or
    SKILL_FEEDBACK_DISABLE_SKILLS included), SKILL_FEEDBACK_SELF_COUNT is 0, or the call
    is test traffic. No recursion: this appends directly, never via `run`.
    """
    try:
        if os.environ.get("SKILL_FEEDBACK_SELF_COUNT", "").lower() in SELF_COUNT_OFF:
            return
        if _origin() == "test" or not _automatic_collection_enabled("skill-feedback"):
            return
        invocation_id = _new_id("use")
        common = {
            "skill": "skill-feedback",
            "skill_version": _skill_version(),
            "invocation_id": invocation_id,
            "actor_type": "automation",
            "actor_id": SELF_ACTOR,
            "source": "automation",
            "tags": ["automatic", "self"],
        }
        backend = {"router": None, "provider": None, "model": None, "effort": None}
        started = _build_event(
            event_type="invocation.started",
            payload={"feature": feature, "backend": dict(backend)},
            **common,
        )
        finished = _build_event(
            event_type="invocation.finished",
            payload={
                "outcome": "success" if exit_code == EXIT_OK else "failure",
                "backend": dict(backend),
                "metrics": {
                    "duration_ms": max(
                        0, (time.monotonic_ns() - started_ns) // 1_000_000
                    ),
                    "cost_usd": None,
                    "input_tokens": None,
                    "output_tokens": None,
                    "retries": None,
                },
                "evidence": [],
            },
            **common,
        )
        _append_fresh_events([started, finished])
    except (FeedbackError, OSError, ValueError):
        pass


def main(argv: list[str]) -> int:
    feature = _self_use_feature(argv)
    started_ns = time.monotonic_ns()
    exit_code: int = EXIT_ERROR
    try:
        exit_code = _dispatch(argv)
        # Flush here so a closed reader surfaces as BrokenPipeError inside this
        # handler, not as "Exception ignored" during interpreter shutdown.
        sys.stdout.flush()
        return exit_code
    except BrokenPipeError:
        # Task 0077 AC-4: the reader closed stdout (`... | head`). Exit quietly with
        # the conventional SIGPIPE status instead of a traceback.
        exit_code = _quiet_broken_pipe()
        return exit_code
    except SystemExit as exc:  # argparse --help or a usage error outside --json
        exit_code = exc.code if isinstance(exc.code, int) else EXIT_USAGE
        raise
    finally:
        if feature is not None and exit_code != EXIT_UNKNOWN_COMMAND:
            _count_self_use(feature, exit_code, started_ns)


EXIT_BROKEN_PIPE = 141  # 128 + SIGPIPE, what a shell reports for a killed writer


def _quiet_broken_pipe() -> int:
    """Point stdout at /dev/null so the interpreter's exit flush cannot raise again."""
    try:
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, sys.stdout.fileno())
        os.close(devnull)
    except (OSError, ValueError):
        pass
    return EXIT_BROKEN_PIPE


def _dispatch(argv: list[str]) -> int:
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
