"""Shared argparse option helpers and the parser-spec type (task 0087).

Every ``cmd_*`` family module declares its commands' parsers next to their
handlers and exposes them as one ``PARSER_SPECS`` mapping (command name to
``ParserSpec``); ``commands`` collects the mappings in a fixed order. The
helpers here are the option sets more than one family shares. This module
sits below the ``cmd_*`` modules, so it never imports them or ``commands``.
"""

from __future__ import annotations

import argparse
from typing import Callable, NamedTuple

from .model import (
    ACTOR_TYPES,
    EVENT_TYPES,
    IMPACTS,
    KINDS,
    OUTCOMES,
    SIGNALS,
    SOURCES,
    canonical_source,
)


class ParserSpec(NamedTuple):
    """How one command parses: its parser builder and optional custom invoker.

    ``invoke(command, rest)`` replaces the default ``parse_args`` + handler call
    when a command must validate flag combinations or parse intermixed args.
    """

    build: Callable[[str], argparse.ArgumentParser]
    invoke: Callable | None = None


def _parser(prog: str, description: str | None = None) -> argparse.ArgumentParser:
    return argparse.ArgumentParser(prog=prog, description=description)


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
        "--upstream",
        metavar="URL-OR-REF",
        help="where the fix lands upstream (issue URL, fork task); stored as "
        "links.upstream after the privacy screen",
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
    structured.add_argument(
        "--property", help="preserve: the property that must survive"
    )
    structured.add_argument(
        "--guard", help="preserve: candidate guard (test, check, example)"
    )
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
    outbox_option(p)
    p.add_argument("--json", action="store_true")
    return p


def outbox_option(p: argparse.ArgumentParser) -> None:
    """Task 0027: opt in to never writing a note into a repository."""
    p.add_argument(
        "--outbox",
        action="store_true",
        help="hold the note in $SKILL_FEEDBACK_HOME/note-outbox (delivery=pending, "
        "for `deliver --apply` later) and write nothing into a repository; same as "
        "SKILL_FEEDBACK_NOTE_TARGET=outbox; not with --dir",
    )


class _GivenOnce(argparse.Action):
    """A single-valued option that refuses a second use (any spelling) with exit 2."""

    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest, None) is not None:
            parser.error(f"{'/'.join(self.option_strings)} may be given only once")
        setattr(namespace, self.dest, values)


def _fields_option(p: argparse.ArgumentParser, item: str) -> None:
    p.add_argument(
        "--fields",
        type=_field_list,
        help=f"comma-separated keys to keep in {item} of the JSON output; "
        "requires --json; one contract for every command, see "
        "`explain --json` conventions['--fields'] (task 0093)",
    )


def _field_list(value: str) -> list[str]:
    fields = [part.strip() for part in value.split(",") if part.strip()]
    if not fields:
        raise argparse.ArgumentTypeError("--fields needs at least one key")
    return fields
