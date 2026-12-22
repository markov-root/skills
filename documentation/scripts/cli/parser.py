"""Deterministic parser composition from the static command registry."""

from __future__ import annotations

import argparse

from .registry import (
    COMMAND_SPECS,
    DESCRIPTION,
    PROG,
    PROJECT_ROOT_HELP,
    configure_command,
    release_version,
    select_explanations,
)
from .rendering import render_explanations


class _ExplicitProjectRoot(argparse.Action):
    """Record that --project-root was supplied, so commands can refuse to walk upward (0146)."""

    def __call__(self, parser, namespace, values, option_string=None) -> None:  # type: ignore[no-untyped-def]
        setattr(namespace, self.dest, values)
        namespace.project_root_explicit = True


def _common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--json", action="store_true", help="emit one versioned JSON object")
    parser.add_argument("--debug", action="store_true", help="print a traceback on internal errors")
    parser.add_argument(
        "--project-root",
        default=".",
        metavar="PATH",
        action=_ExplicitProjectRoot,
        help=PROJECT_ROOT_HELP,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=PROG,
        description=DESCRIPTION,
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {release_version()}",
    )
    subparsers = parser.add_subparsers(dest="command", metavar="COMMAND")
    for spec in COMMAND_SPECS:
        command = subparsers.add_parser(spec.name, help=spec.help)
        spec.configure(command)
        _common(command)
        configure_command(spec.name, command)
        command.set_defaults(
            _command_spec=spec,
            _explanation_selector=select_explanations,
            _explanation_renderer=render_explanations,
        )
    return parser
