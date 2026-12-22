"""Process entry, registry dispatch, and top-level exception translation."""

from __future__ import annotations

import subprocess
from collections.abc import Sequence

from ..commands.contracts import (
    EXIT_BASELINE_INCOMPATIBLE,
    EXIT_INTERNAL_ERROR,
    EXIT_INVALID_POLICY,
    EXIT_OK,
    EXIT_UNAVAILABLE,
    INCOMPATIBLE_ERRORS,
    INVALID_ERRORS,
    CommandResult,
)
from .parser import build_parser
from .registry import PROG, envelope_command, forward_command
from .rendering import emit
from .result import envelope


def main(argv: Sequence[str] | None = None) -> int:
    # A CLI may hand some argument vectors to another process before parsing (ADR 0008 D3).
    forwarded = forward_command(argv)
    if forwarded is not None:
        return forwarded
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return EXIT_OK
    spec = args._command_spec
    try:
        result = spec.handle(args)
    except INCOMPATIBLE_ERRORS as exc:
        result = CommandResult(
            "incompatible",
            None,
            {
                "errors": [str(exc)],
                "next_commands": [f"{PROG} explain command.{spec.name}"],
            },
            EXIT_BASELINE_INCOMPATIBLE,
        )
    except INVALID_ERRORS as exc:
        result = CommandResult(
            "invalid",
            None,
            {
                "errors": [str(exc)],
                "next_commands": [f"{PROG} explain command.{spec.name}"],
            },
            EXIT_INVALID_POLICY,
        )
    except (RuntimeError, subprocess.SubprocessError) as exc:
        result = CommandResult(
            "unavailable",
            None,
            {
                "errors": [str(exc)],
                "next_commands": [f"{PROG} explain command.{spec.name}"],
            },
            EXIT_UNAVAILABLE,
        )
    except Exception as exc:
        if getattr(args, "debug", False):
            raise
        result = CommandResult(
            "internal",
            None,
            {
                "errors": [f"{type(exc).__name__}: {exc}"],
                "next_commands": [
                    f"{PROG} explain command.{spec.name}",
                    "rerun with --debug for a full traceback",
                ],
            },
            EXIT_INTERNAL_ERROR,
        )
    payload = envelope(envelope_command(spec.name), result)
    emit(payload, json_output=args.json, human=result.human)
    return result.exit_code
