"""One declaration per command; parser, --help, explain and contract derive from it.

Global flags (--format, --config, --limit …) are extracted from argv by hand so
they work before or after the verb; argparse handles the rest, and its usage
errors map to exit 2.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass

from .contract import USAGE, CliError


@dataclass(frozen=True)
class Arg:
    dest: str
    help: str
    flags: tuple = ()
    positional: bool = False
    nargs: str | None = None
    metavar: str | None = None
    choices: tuple = ()
    default: object = None
    is_flag: bool = False
    int_type: bool = False
    float_type: bool = False
    repeated: bool = False

    def add_to(self, p: argparse.ArgumentParser) -> None:
        kw: dict = {"help": self.help}
        if self.positional:
            if self.nargs:
                kw["nargs"] = self.nargs
            if self.metavar:
                kw["metavar"] = self.metavar
            if self.choices:
                kw["choices"] = self.choices
            p.add_argument(self.dest, **kw)
            return
        kw["dest"] = self.dest
        if self.is_flag:
            kw["action"] = "store_true"
            kw["default"] = bool(self.default)
        elif self.repeated:
            kw["action"] = "append"
            kw["default"] = None
        else:
            if self.metavar:
                kw["metavar"] = self.metavar
            if self.choices:
                kw["choices"] = list(self.choices)
            if self.int_type:
                kw["type"] = int
            if self.float_type:
                kw["type"] = float
            kw["default"] = self.default
        p.add_argument(*self.flags, **kw)

    def as_dict(self) -> dict:
        d = {"dest": self.dest, "help": self.help}
        if self.positional:
            d["kind"] = "positional"
            if self.nargs:
                d["nargs"] = self.nargs
            if self.choices:
                d["choices"] = list(self.choices)
        else:
            d["flags"] = list(self.flags)
            if self.is_flag:
                d["kind"] = "flag"
            if self.choices:
                d["choices"] = list(self.choices)
            if self.default not in (None, False):
                d["default"] = self.default
        return d


@dataclass(frozen=True)
class Command:
    name: str
    summary: str
    details: str
    effect: str
    args: tuple = ()
    examples: tuple = ()

    def as_dict(self) -> dict:
        return {
            "name": self.name,
            "summary": self.summary,
            "details": self.details,
            "effect": self.effect,
            "arguments": [a.as_dict() for a in self.args],
            "examples": list(self.examples),
        }


GLOBALS = (
    Arg(
        "format",
        "output: json envelope (default), jsonl findings stream, or compiler-style text",
        flags=("--format",),
        choices=("json", "jsonl", "text"),
        default="json",
    ),
    Arg(
        "config",
        "config file (default: nearest .writing.toml, then ~/.config/writing/config.toml)",
        flags=("--config",),
        metavar="PATH",
    ),
    Arg("quiet", "no progress on stderr", flags=("--quiet", "-q"), is_flag=True),
)
_GLOBAL_VALUE = {"--format", "--config"}
_GLOBAL_FLAG = {"--quiet", "-q"}


def extract_globals(argv: list[str]) -> tuple[dict, list[str]]:
    g = {"format": "json", "config": None, "quiet": False}
    rest: list[str] = []
    it = iter(range(len(argv)))
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--":
            rest.extend(argv[i:])
            break
        key, _, val = a.partition("=")
        if key in _GLOBAL_VALUE:
            if not val:
                if i + 1 >= len(argv):
                    raise CliError(USAGE, f"{key} needs a value", "usage")
                val = argv[i + 1]
                i += 1
            name = key[2:]
            if name == "format" and val not in ("json", "jsonl", "text"):
                raise CliError(
                    USAGE, f"--format must be json, jsonl or text, not {val!r}", "usage"
                )
            g[name] = val
        elif a in _GLOBAL_FLAG:
            g["quiet"] = True
        else:
            rest.append(a)
        i += 1
    del it
    return g, rest


class _Parser(argparse.ArgumentParser):
    def error(self, message):  # argparse usage errors -> exit 2 envelope
        raise CliError(USAGE, message, "usage", ("writing explain", "writing --help"))


def build_parser(commands: tuple, version: str) -> argparse.ArgumentParser:
    p = _Parser(
        prog="writing",
        description="Proofing checks for human-facing prose "
        "(ADR 0010). Every command prints one JSON envelope; see `writing explain`.",
    )
    p.add_argument("--version", action="version", version=f"writing {version}")
    for a in GLOBALS:
        a.add_to(p)
    sub = p.add_subparsers(dest="command", metavar="COMMAND", parser_class=_Parser)
    for c in commands:
        sp = sub.add_parser(c.name, help=c.summary, description=c.details)
        for a in c.args:
            a.add_to(sp)
    return p


def parse(commands: tuple, version: str, argv: list[str]) -> argparse.Namespace:
    """Parse one command with intermixed positionals and options.

    `writing check copyedit --model glm a.md b.md` must work: argparse cannot
    intermix with subparsers, so each command gets a standalone parser and
    `parse_intermixed_args`; the top-level parser only serves --help/--version.
    """
    by_name = {c.name: c for c in commands}
    if argv and argv[0] in by_name:
        c = by_name[argv[0]]
        p = _Parser(prog=f"writing {c.name}", description=c.details)
        for a in c.args:
            a.add_to(p)
        ns = p.parse_intermixed_args(argv[1:])
        ns.command = c.name
        return ns
    ns = build_parser(commands, version).parse_args(argv)
    if not getattr(ns, "command", None):
        raise CliError(USAGE, "no command given", "usage", ("writing explain",))
    return ns
