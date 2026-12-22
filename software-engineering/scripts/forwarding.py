"""Forward the retired record commands to the installed `documentation` CLI (ADR 0008 D3).

`engineering document|docs|task|record ...` no longer runs any record code. It maps the arguments
onto the `documentation` verb surface and runs that command as a child process:

- stdin, stdout and stderr are inherited, so `--json` output reaches the caller byte for byte;
- the child's exit code is returned unchanged;
- exactly one deprecation line goes to stderr, never stdout;
- when `documentation` is not on PATH the call exits 3 with an install hint. There is no hidden
  fallback copy of the record code.

The child receives `DOCUMENTATION_LEGACY_COMMAND=<old command>` so its JSON envelope keeps the
`command` value the old CLI emitted (for example `document`, not `validate`). Existing `--json`
consumers therefore see identical stdout during the alias window.

Removal trigger (hygiene C5): delete this module and its registry hook once the ADR 0008 D3 count
reaches zero (no executable callers, no instruction-file mentions, no generators emitting the old
shapes) and at least one software-engineering minor release has shipped with the deprecation
line. Owner: software-engineering maintainer; the count is tracked in documentation task 0001.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from collections.abc import Sequence

from .commands.contracts import EXIT_UNAVAILABLE

DOCUMENTATION_COMMAND = "documentation"
LEGACY_COMMAND_ENV = "DOCUMENTATION_LEGACY_COMMAND"
FORWARDED_COMMANDS = ("document", "docs", "task", "record")
INSTALL_HINT = (
    "install the documentation skill (from ~/Skills: "
    "scripts/install-all.sh documentation --verify --apply) so `documentation` is on PATH"
)

# Options of the old `engineering document` and `engineering record` parsers that take a separate
# value. The verb is the first positional token that is not such a value.
_VALUE_OPTIONS = frozenset(
    {
        "--base",
        "--direction",
        "--max-depth",
        "--title",
        "--summary",
        "--docs-root",
        "--status",
        "--state",
        "--state-not",
        "--role",
        "--planning-filter",
        "--planning-order",
        "--project-root",
        "--project",
        "--mode",
    }
)


def _pop_verb(arguments: Sequence[str]) -> tuple[str | None, list[str]]:
    """Return the first positional token and the arguments without it."""
    rest = list(arguments)
    skip_value = False
    for index, token in enumerate(rest):
        if skip_value:
            skip_value = False
            continue
        if token == "--":
            break
        if token.startswith("-"):
            skip_value = token in _VALUE_OPTIONS
            continue
        del rest[index]
        return token, rest
    return None, rest


def map_arguments(argv: Sequence[str]) -> list[str]:
    """Map an old `engineering` argument vector onto the `documentation` verb surface.

    `document VERB ...` -> `VERB ...`; `docs ...` -> `check ...`; `task ...` -> `task ...`;
    `record lint ...` -> `lint ...`. A missing record verb forwards the remaining arguments
    unchanged, so `documentation` reports the usage error itself.
    """
    command, *arguments = argv
    if command == "docs":
        return ["check", *arguments]
    if command == "task":
        return ["task", *arguments]
    verb, rest = _pop_verb(arguments)
    if verb is None:
        return rest
    return [verb, *rest]


def forward(argv: Sequence[str] | None) -> int | None:
    """Run a retired record command through `documentation`; None for every other command."""
    arguments = list(sys.argv[1:] if argv is None else argv)
    if not arguments or arguments[0] not in FORWARDED_COMMANDS:
        return None
    mapped = map_arguments(arguments)
    executable = shutil.which(DOCUMENTATION_COMMAND)
    if executable is None:
        print(
            f"engineering {arguments[0]}: `documentation` is not installed; {INSTALL_HINT}. "
            "The record commands moved to the documentation skill (ADR 0008).",
            file=sys.stderr,
        )
        return EXIT_UNAVAILABLE
    shown = " ".join(["documentation", *mapped[:1]])
    print(
        f"engineering {arguments[0]} is deprecated; use `{shown}` (ADR 0008 D3).",
        file=sys.stderr,
    )
    sys.stdout.flush()
    sys.stderr.flush()
    env = dict(os.environ)
    env[LEGACY_COMMAND_ENV] = arguments[0]
    return subprocess.run([executable, *mapped], env=env, check=False).returncode
