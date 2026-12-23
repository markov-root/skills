"""Administrative command family: doctor, export, delete, retention.

Task 0091 split the handlers along their jobs; this module is the family's
stable facade and parser registration:

- ``admin_doctor`` -- diagnostics, acknowledgements and the privacy-storage
  migration (``doctor``);
- ``admin_lifecycle`` -- the data lifecycle (``export``, ``delete``,
  ``retention``), which rewrites the ledger and imports nothing from doctor.

Every handler the registry imports stays importable from here.
"""

from __future__ import annotations

import argparse

from .admin_doctor import ACK_REASONS, ACKNOWLEDGEABLE_CODES, cmd_doctor
from .admin_lifecycle import cmd_delete, cmd_export, cmd_retention
from .cli_options import (
    ParserSpec,
    _event_selector_options,
    _parser,
)
from .model import (
    UsageError,
    _positive_int,
)

__all__ = [
    "PARSER_SPECS",
    "cmd_delete",
    "cmd_doctor",
    "cmd_export",
    "cmd_retention",
]


# ---------------------------------------------------------------------------
# Parser specs (task 0087): this family's parsers live beside its handlers;
# `commands` collects PARSER_SPECS into the one command registry.
# ---------------------------------------------------------------------------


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
    target.add_argument(
        "--ids", nargs="+", metavar="ID", help="finding ids to acknowledge"
    )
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


def _invoke_doctor(command, rest: list[str]) -> int:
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


def _invoke_export(command, rest: list[str]) -> int:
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


PARSER_SPECS: dict[str, ParserSpec] = {
    "doctor": ParserSpec(_build_doctor, _invoke_doctor),
    "export": ParserSpec(_build_export, _invoke_export),
    "delete": ParserSpec(_build_delete),
    "retention": ParserSpec(_build_retention),
}
