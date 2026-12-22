"""Derive a command tree from a CLI's own parser output (argparse --help) or its explain --json.

Help text shapes handled:
- argparse with subparser choices `{a,b,c}` in "positional arguments";
- argparse with a subparser metavar (`COMMAND`), whose choices are listed at four-space indent;
- hand-written help listing `  verb   summary` lines under any heading other than options.
"""

from __future__ import annotations

import re

_SECTION = re.compile(r"^(\S[^:]*):\s*$")
_CHOICES = re.compile(r"^\s{2,}\{([A-Za-z0-9_,.-]+)\}")
_OPTION = re.compile(r"(?<![\w-])(--?[A-Za-z0-9][\w-]*)")
_ENTRY = re.compile(r"^( {2,4})([a-z][a-z0-9_-]*)(?:\s{2,}\S|\s*$)")


def _add(items: list[str], name: str) -> None:
    if name and name not in items:
        items.append(name)


def parse_help(text: str) -> dict:
    """Return {subcommands, options, positionals} from help text."""
    subcommands: list[str] = []
    options: list[str] = []
    positionals: list[str] = []
    section = ""
    in_usage = False
    for line in text.splitlines():
        if not line.strip():
            in_usage = False
            continue
        if line.lower().startswith("usage:"):
            in_usage = True
            continue
        if in_usage:
            continue
        heading = _SECTION.match(line)
        if heading:
            section = heading.group(1).lower()
            continue
        stripped = line.lstrip()
        indent = len(line) - len(stripped)
        if stripped.startswith("-") and indent <= 4:
            head = re.split(r"\s{2,}", stripped, maxsplit=1)[0]
            for flag in _OPTION.findall(head):
                _add(options, flag)
            continue
        choices = _CHOICES.match(line)
        if choices and ("positional" in section or "command" in section):
            for name in choices.group(1).split(","):
                _add(subcommands, name)
            continue
        if "option" in section:
            continue
        entry = _ENTRY.match(line)
        if not entry:
            continue
        name = entry.group(2)
        if "positional" in section:
            # argparse: plain positionals at two spaces, subparser choices at four.
            _add(subcommands if len(entry.group(1)) == 4 else positionals, name)
        else:
            _add(subcommands, name)
    return {"subcommands": subcommands, "options": options, "positionals": positionals}


def _commands_from_explain(obj) -> list | dict | None:
    if not isinstance(obj, dict):
        return None
    for key in ("commands", "capabilities", "verbs"):
        if isinstance(obj.get(key), (list, dict)) and obj[key]:
            return obj[key]
    data = obj.get("data")
    if isinstance(data, dict):
        return _commands_from_explain(data)
    return None


def parse_explain(obj) -> list[dict]:
    """Commands and options from an explain --json object, across the shapes the portfolio uses."""
    raw = _commands_from_explain(obj)
    if raw is None:
        return []
    items = raw.items() if isinstance(raw, dict) else ((None, item) for item in raw)
    out = []
    for key, item in items:
        if isinstance(item, str):
            out.append({"path": item, "options": [], "source": "explain"})
            continue
        if not isinstance(item, dict):
            continue
        name = (
            item.get("name")
            or item.get("verb")
            or item.get("command")
            or item.get("id")
            or key
        )
        if not isinstance(name, str):
            continue
        options: list[str] = []
        for flag in (
            item.get("flags") or item.get("options") or item.get("arguments") or []
        ):
            fname = flag.get("name") if isinstance(flag, dict) else flag
            if isinstance(fname, str) and fname.startswith("-"):
                _add(options, fname)
        if not options and isinstance(item.get("usage"), str):
            options = sorted(set(_OPTION.findall(item["usage"])) - {"-h"})
        out.append({"path": name, "options": options, "source": "explain"})
    return out
