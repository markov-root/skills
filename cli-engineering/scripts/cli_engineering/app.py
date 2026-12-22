"""Entry point: assemble the registry, parse, dispatch, emit one envelope."""

from __future__ import annotations

import sys

from . import cmd_commands, cmd_lint, cmd_meta, cmd_smoke, cmd_validate, exits
from .envelope import Result
from .registry import UsageError, build_parser


def _parser():
    specs: list = []
    parsers: dict = {}
    explain = cmd_meta.make_explain(
        lambda: [(spec, parsers[spec.name]) for spec in specs]
    )
    specs.extend(
        [
            cmd_validate.SPEC,
            cmd_lint.SPEC,
            cmd_commands.SPEC,
            cmd_smoke.SPEC,
            explain,
            cmd_meta.DOCTOR,
        ]
    )
    parser, built = build_parser(specs)
    parsers.update(built)
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    parser = _parser()
    try:
        args = parser.parse_args(argv)
    except UsageError as exc:
        sys.stderr.write(exc.parser.format_usage())
        sys.stderr.write(f"{exc.parser.prog}: error: {exc}\n")
        if "--json" in argv:
            result = Result(
                next((a for a in argv if not a.startswith("-")), ""),
                exit_code=exits.USAGE,
            )
            result.diag("usage", "error", str(exc))
            result.emit(True)
        return exits.USAGE
    result = args._spec.handler(args)
    try:
        return result.emit(args.json)
    except BrokenPipeError:
        return exits.OK
