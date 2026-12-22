"""One CommandSpec registry builds the parser, dispatch, help and explain (knowledge/self-description.md)."""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from typing import Callable

from . import CLI_NAME, version


@dataclass(frozen=True)
class CommandSpec:
    name: str
    summary: str
    use_when: str
    effects: dict
    add_arguments: Callable[[argparse.ArgumentParser], None]
    handler: Callable[[argparse.Namespace], object]
    not_for: str = ""
    next: tuple[str, ...] = field(default_factory=tuple)
    implemented: bool = True


EFFECT_KEYS = ("reads", "writes", "executes", "network", "spend")


class UsageError(Exception):
    """Raised instead of argparse's own exit so --json callers still get an envelope."""

    def __init__(self, parser: argparse.ArgumentParser, message: str):
        super().__init__(message)
        self.parser = parser


class _Parser(argparse.ArgumentParser):
    def error(self, message: str):  # argparse's documented override point
        raise UsageError(self, message)


def build_parser(specs: list[CommandSpec]) -> tuple[argparse.ArgumentParser, dict]:
    parser = _Parser(
        prog=CLI_NAME,
        description="Check agent-facing CLIs and their assets/cli.json against the portfolio house style.",
        epilog="Every command takes --json (envelope v1). Exit codes: 0 ok, 1 finding/invalid, "
        "2 usage, 3 unavailable or no coverage. See `cli-engineering explain --json`.",
    )
    parser.add_argument(
        "--version", action="version", version=f"{CLI_NAME} {version()}"
    )
    sub = parser.add_subparsers(
        dest="command", metavar="{" + ",".join(s.name for s in specs) + "}"
    )
    sub.required = True
    parsers = {}
    for spec in specs:
        child = sub.add_parser(spec.name, help=spec.summary, description=spec.summary)
        spec.add_arguments(child)
        child.add_argument(
            "--json", action="store_true", help="print one envelope v1 JSON object"
        )
        child.set_defaults(_spec=spec)
        parsers[spec.name] = child
    return parser, parsers


def flags_of(parser: argparse.ArgumentParser) -> list[dict]:
    out = []
    for action in parser._actions:  # argparse exposes no public iterator over actions
        if isinstance(action, argparse._HelpAction):
            continue
        positional = not action.option_strings
        out.append(
            {
                "name": action.dest
                if positional
                else max(action.option_strings, key=len),
                "aliases": [
                    s
                    for s in action.option_strings
                    if s != max(action.option_strings, key=len)
                ],
                "positional": positional,
                "required": bool(action.required)
                if not positional
                else action.nargs not in ("?", "*"),
                "repeatable": isinstance(action, argparse._AppendAction)
                or action.nargs in ("*", "+"),
                "choices": list(action.choices) if action.choices else None,
                "help": action.help or "",
            }
        )
    return out


def describe(spec: CommandSpec, parser: argparse.ArgumentParser) -> dict:
    return {
        "name": spec.name,
        "summary": spec.summary,
        "use_when": spec.use_when,
        "not_for": spec.not_for,
        "implemented": spec.implemented,
        "effects": {key: spec.effects.get(key, "none") for key in EFFECT_KEYS},
        "usage": parser.format_usage().strip().removeprefix("usage: "),
        "flags": flags_of(parser),
        "next": list(spec.next),
    }
