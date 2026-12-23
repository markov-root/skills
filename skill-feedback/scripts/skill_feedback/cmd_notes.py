"""Qualitative-note command family: record, list, review, deliver, where, privacy-check.

Task 0088 split the handlers along their jobs; this module is the family's
stable facade and parser registration:

- ``notes_record`` -- the write path (``record``, shortcuts, ``--from`` batches);
- ``notes_evidence`` -- evidence and invocation resolution for a record;
- ``notes_review`` -- read projections (``list``, ``review``); no storage writes;
- ``notes_delivery`` -- the privacy boundary (``where``, ``deliver``,
  ``privacy-check``) and a note's write target.

Every handler the registry imports stays importable from here.
"""

from __future__ import annotations

import argparse
import json

from .cli_options import (
    ParserSpec,
    _fields_option,
    _GivenOnce,
    _parser,
    outbox_option,
    record_parser,
)
from .model import ACTOR_TYPES, KINDS, STATUSES, _positive_int
from .notes_delivery import (
    NOTE_TARGET_CONTRACT,
    cmd_deliver,
    cmd_privacy_check,
    cmd_where,
)
from .notes_evidence import _resolve_evidence_reference
from .notes_record import cmd_record
from .notes_review import cmd_list, cmd_review
from .observation import scale, scale_text

__all__ = [
    "NOTE_TARGET_CONTRACT",
    "PARSER_SPECS",
    "_resolve_evidence_reference",
    "cmd_deliver",
    "cmd_list",
    "cmd_privacy_check",
    "cmd_record",
    "cmd_review",
    "cmd_scale",
    "cmd_where",
]


# ---------------------------------------------------------------------------
# Parser specs (task 0087): this family's parsers live beside its handlers;
# `commands` collects PARSER_SPECS into the one command registry.
# ---------------------------------------------------------------------------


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
    return 0


def _build_list(prog: str) -> argparse.ArgumentParser:
    p = _parser(prog, "List one skill's recorded notes (metadata; bodies by handle).")
    p.add_argument("skill")
    p.add_argument("--dir")
    p.add_argument("--status", action="append", choices=STATUSES)
    p.add_argument("--kind", action="append", choices=KINDS)
    # Task 0093 AC-1: `--text` takes a note ID here but is a switch on `review`;
    # `--body ID` is the canonical name and `--text ID` the kept old spelling.
    p.add_argument(
        "--body",
        "--text",
        dest="body_id",
        metavar="ID",
        action=_GivenOnce,
        help="redeem one note's body by feedback ID through the isolated inspector; "
        "--text ID is the old spelling, kept as an alias (review --text is a "
        "different switch)",
    )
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
        help="open friction, bug, wish and idea notes (planned ones are counted "
        "separately); with SKILL, grouped as in cluster",
    )
    p.add_argument(
        "--limit",
        type=_positive_int,
        help="show at most N notes (grouped view default 20)",
    )
    p.add_argument(
        "--text",
        action="store_true",
        help="with SKILL --open: show privacy-screened note text rendered by the isolated "
        "inspector (ADR 0017 R7; unavailable without bubblewrap)",
    )
    p.add_argument(
        "--closable",
        action="store_true",
        help="notes whose linked task is done but whose status is open, planned or "
        "fix_candidate, each with its verify/triage closing steps (task 0083); "
        "combines with --since, --kind, --limit, --fields, --json",
    )
    _fields_option(p, "each entry (--closable: each item)")
    p.add_argument("--json", action="store_true")
    return p


def _build_where(prog: str) -> argparse.ArgumentParser:
    p = _parser(prog, "Print the feedback directory a skill's notes would use.")
    p.add_argument("skill")
    p.add_argument("--dir")
    outbox_option(p)
    p.add_argument("--json", action="store_true")
    return p


def _build_deliver(prog: str) -> argparse.ArgumentParser:
    p = _parser(prog, "Preview or apply delivery of pending (outboxed) notes.")
    p.add_argument("skill", nargs="?")
    p.add_argument(
        "--from-store",
        metavar="PATH",
        help="first import a worker's scratch store (its SKILL_FEEDBACK_HOME): "
        "origin-verified notes and their events, deduplicated, with provenance; "
        "the scratch store is only read",
    )
    p.add_argument("--apply", action="store_true")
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


PARSER_SPECS: dict[str, ParserSpec] = {
    "record": ParserSpec(_build_record),
    "praise": ParserSpec(_build_shortcut),
    "friction": ParserSpec(_build_shortcut),
    "bug": ParserSpec(_build_shortcut),
    "wish": ParserSpec(_build_shortcut),
    "idea": ParserSpec(_build_shortcut),
    "preserve": ParserSpec(_build_shortcut),
    "rate": ParserSpec(_build_rate),
    "scale": ParserSpec(_build_scale),
    "list": ParserSpec(_build_list),
    "review": ParserSpec(_build_review),
    "where": ParserSpec(_build_where),
    "deliver": ParserSpec(_build_deliver),
    "privacy-check": ParserSpec(_build_privacy_check),
}
