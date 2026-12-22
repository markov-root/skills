"""`commands TARGET`: the parser-derived command and option list that hygiene R4 checks docs against."""

from __future__ import annotations

import hashlib
from concurrent.futures import ThreadPoolExecutor

from . import exits
from .envelope import Result
from .helpparse import parse_explain, parse_help
from .probe import Target, TargetError, parse_json, resolve, run
from .registry import CommandSpec

MAX_CALLS = 200
WORKERS = 6


def _help_entry(target: Target, path: list[str], timeout: float) -> dict:
    done = run((*target.argv, *path, "--help"), timeout)
    if done.exit_code != 0:
        return {
            "path": " ".join(path),
            "options": [],
            "positionals": [],
            "subcommands": [],
            "source": "help",
            "error": f"--help exit {done.exit_code}",
        }
    tree = parse_help(done.stdout)
    digest = hashlib.sha256(done.stdout.encode()).hexdigest()
    return {"path": " ".join(path), **tree, "source": "help", "_digest": digest}


def _many(target: Target, paths: list[list[str]], timeout: float) -> list[dict]:
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        return list(pool.map(lambda p: _help_entry(target, p, timeout), paths))


def from_help(target: Target, timeout: float, depth: int) -> tuple[list[dict], int]:
    """Walk `--help` level by level (calls within a level run in parallel).

    argparse renders a positional argument's choices exactly like a subparser's (`{a,b}`). A child
    whose help is byte-identical to its parent's did not reach a distinct parser, so it is kept as
    `kind: choice`, listed under the parent's `choices` instead of `subcommands`, and not walked.
    """
    entries: list[dict] = []
    level: list[list[str]] = [[]]
    by_path: dict[str, dict] = {}
    calls = 0
    while level and calls < MAX_CALLS:
        level = level[: MAX_CALLS - calls]
        calls += len(level)
        found = _many(target, level, timeout)
        for entry in found:
            words = entry["path"].split()
            parent = by_path.get(" ".join(words[:-1])) if words else None
            if parent is not None and entry.get("_digest") == parent.get("_digest"):
                entry["kind"] = "choice"
                entry["subcommands"] = []
                if words[-1] in parent["subcommands"]:
                    parent["subcommands"].remove(words[-1])
                parent.setdefault("choices", []).append(words[-1])
            by_path[entry["path"]] = entry
        entries.extend(found)
        level = [
            e["path"].split() + [name]
            for e in found
            if len(e["path"].split()) < depth
            for name in e.get("subcommands", [])
        ]
    for entry in entries:
        entry.pop("_digest", None)
    return entries, calls


def derive(target: Target, source: str, timeout: float, depth: int) -> dict:
    entries: list[dict] = []
    used = source
    calls = 0
    if source in ("help", "auto"):
        entries, calls = from_help(target, timeout, depth)
        used = "help"
    root_subs = entries[0].get("subcommands", []) if entries else []
    if source == "explain" or (source == "auto" and not root_subs):
        done = run((*target.argv, "explain", "--json"), timeout)
        calls += 1
        value, _ = parse_json(done.stdout) if done.exit_code == 0 else (None, "")
        explained = parse_explain(value)
        if explained and source == "auto":
            # Names from explain; options from each command's own parser where it answers --help.
            helped = _many(
                target, [item["path"].split() for item in explained], timeout
            )
            calls += len(helped)
            entries = entries[:1] + [
                h if h["options"] else item for h, item in zip(helped, explained)
            ]
            used = "explain names, help options"
        elif explained:
            entries = explained
            used = "explain"
    return {
        "name": target.name,
        "origin": target.origin,
        "source": used,
        "calls": calls,
        "commands": entries,
        "truncated": calls >= MAX_CALLS,
    }


def handle(args) -> Result:
    result = Result("commands")
    try:
        targets = resolve(args.target, args.command)
    except TargetError as exc:
        result.diag("target_not_found", "error", str(exc))
        result.exit_code = exits.UNAVAILABLE
        return result
    reports = [derive(t, args.source, args.timeout, args.depth) for t in targets]
    for report in reports:
        result.human.append(
            f"# {report['name']} (source: {report['source']}, {report['calls']} call(s))"
        )
        for entry in report["commands"]:
            label = f"{report['name']} {entry['path']}".strip()
            if entry.get("kind") == "choice":
                result.human.append(f"{label}  (choice)")
                continue
            result.human.append(
                f"{label}  {' '.join(entry.get('options', []))}".rstrip()
            )
        if len(report["commands"]) <= 1 and not (
            report["commands"] and report["commands"][0].get("subcommands")
        ):
            result.diag(
                "no_subcommands",
                "info",
                f"{report['name']}: no subcommands derived (single-command tool, or help the parser cannot read)",
                where=report["name"],
            )
        if report["truncated"]:
            result.diag(
                "truncated",
                "warning",
                f"stopped after {MAX_CALLS} --help calls",
                where=report["name"],
            )
    result.payload = {"targets": reports}
    return result


def _arguments(parser) -> None:
    parser.add_argument(
        "target",
        metavar="TARGET",
        help="skill folder (every declared command), executable file, or command on PATH",
    )
    parser.add_argument(
        "--command", help="with a skill folder: only this declared command"
    )
    parser.add_argument(
        "--source",
        choices=["auto", "help", "explain"],
        default="auto",
        help="walk --help (parser truth), read explain --json, or auto: help, then explain when help lists no subcommands",
    )
    parser.add_argument(
        "--depth", type=int, default=2, help="subcommand levels to walk (default 2)"
    )
    parser.add_argument(
        "--timeout", type=float, default=30.0, help="seconds per call (default 30)"
    )


SPEC = CommandSpec(
    name="commands",
    summary="List a CLI's commands and options as its own parser reports them (input to hygiene R4)",
    use_when="comparing documented commands with what the parser accepts, or seeding a smoke manifest",
    effects={
        "executes": "the target with --help per subcommand (and explain --json in auto/explain mode), from a temporary cwd"
    },
    add_arguments=_arguments,
    handler=handle,
    next=("cli-engineering smoke-manifest generate SKILL",),
)
