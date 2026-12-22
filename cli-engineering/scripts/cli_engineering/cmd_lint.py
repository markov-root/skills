"""`lint TARGET`: check a CLI against the house style by running only its discovery calls."""

from __future__ import annotations

import re

from . import exits
from .envelope import Result
from .helpparse import parse_explain, parse_help
from .probe import Target, TargetError, parse_json, resolve, run
from .registry import CommandSpec

ENVELOPE_KEYS = (
    "cli",
    "envelope_version",
    "ok",
    "command",
    "exit_code",
    "diagnostics",
    "next",
)
UNKNOWN_FLAG = "--cli-engineering-unknown-flag"

# rule id -> (severity when violated, knowledge file that states the rule)
RULES = {
    "help": ("error", "self-description"),
    "help-prog": ("warning", "grammar-and-naming"),
    "version": ("warning", "self-description"),
    "explain": ("warning", "self-description"),
    "explain-json": ("error", "json-envelope"),
    "envelope-keys": ("warning", "json-envelope"),
    "exit-codes-declared": ("warning", "exit-codes"),
    "json-flag": ("warning", "json-envelope"),
    "doctor": ("info", "self-description"),
    "usage-exit": ("warning", "exit-codes"),
}


def _find(obj, key: str):
    if isinstance(obj, dict):
        if key in obj:
            return obj[key]
        data = obj.get("data")
        if isinstance(data, dict) and key in data:
            return data[key]
    return None


def lint_target(target: Target, timeout: float) -> list[dict]:
    checks: list[dict] = []

    def record(rule: str, passed: bool, detail: str) -> None:
        severity = RULES[rule][0]
        checks.append(
            {
                "rule": rule,
                "status": "pass" if passed else severity,
                "detail": detail,
                "knowledge": RULES[rule][1],
            }
        )

    help_run = run((*target.argv, "--help"), timeout)
    help_ok = help_run.exit_code == 0 and help_run.stdout.strip() != ""
    record(
        "help",
        help_ok,
        "--help exits 0 with text on stdout"
        if help_ok
        else f"--help: exit {help_run.exit_code} {help_run.error}".strip(),
    )
    help_text = help_run.stdout
    usage = re.search(r"^usage:\s*(\S+)", help_text, re.MULTILINE)
    if usage:
        prog = usage.group(1)
        record(
            "help-prog",
            prog == target.name,
            f"usage names {prog!r}"
            + ("" if prog == target.name else f", not the public name {target.name!r}"),
        )
    tree = parse_help(help_text)

    version_run = run((*target.argv, "--version"), timeout)
    record(
        "version",
        version_run.exit_code == 0,
        f"--version exits {version_run.exit_code}",
    )

    explain_run = run((*target.argv, "explain", "--json"), timeout)
    explained = None
    if explain_run.exit_code == 0:
        record("explain", True, "explain --json exits 0")
        explained, problem = parse_json(explain_run.stdout)
        record(
            "explain-json",
            explained is not None and isinstance(explained, dict),
            problem or "stdout is one JSON object",
        )
    else:
        older = "contract" in tree["subcommands"]
        record(
            "explain",
            False,
            "only the older `contract` verb exists"
            if older
            else f"explain --json exits {explain_run.exit_code}",
        )
    if isinstance(explained, dict):
        missing = [k for k in ENVELOPE_KEYS if k not in explained]
        record(
            "envelope-keys",
            not missing,
            "envelope v1 keys present"
            if not missing
            else f"missing {', '.join(missing)}",
        )
        codes = _find(explained, "exit_codes")
        record(
            "exit-codes-declared",
            bool(codes),
            "exit_codes declared" if codes else "explain --json declares no exit_codes",
        )
    explained_commands = parse_explain(explained) if explained is not None else []

    help_options = set(tree["options"])
    explained_options = {o for c in explained_commands for o in c["options"]}
    has_json = bool({"--json", "-j"} & (help_options | explained_options))
    if not has_json:
        for sub in tree["subcommands"][:3]:
            sub_help = run((*target.argv, sub, "--help"), timeout)
            if "--json" in parse_help(sub_help.stdout)["options"]:
                has_json = True
                break
    record(
        "json-flag",
        has_json,
        "--json offered" if has_json else "no --json flag found in help or explain",
    )

    names = set(tree["subcommands"]) | {c["path"] for c in explained_commands}
    record(
        "doctor",
        "doctor" in names,
        "doctor offered" if "doctor" in names else "no read-only doctor command",
    )

    bad = run((*target.argv, UNKNOWN_FLAG), timeout)
    usage_ok = bad.exit_code == 2 and not bad.stdout.strip()
    record(
        "usage-exit",
        usage_ok,
        f"an unknown flag exits {bad.exit_code}"
        + ("" if bad.stdout.strip() == "" else " and prints to stdout"),
    )
    return checks


def handle(args) -> Result:
    result = Result("lint")
    try:
        targets = resolve(args.target, args.command)
    except TargetError as exc:
        result.diag("target_not_found", "error", str(exc))
        result.exit_code = exits.UNAVAILABLE
        return result
    reports = []
    for target in targets:
        checks = lint_target(target, args.timeout)
        reports.append(
            {
                "name": target.name,
                "origin": target.origin,
                "argv": list(target.argv),
                "checks": checks,
            }
        )
        result.human.append(f"{target.name} ({target.origin})")
        for check in checks:
            result.human.append(
                f"  {check['status']:<7} {check['rule']:<20} {check['detail']}"
            )
            if check["status"] in ("error", "warning"):
                result.diag(
                    f"lint.{check['rule']}",
                    check["status"],
                    check["detail"],
                    where=target.name,
                )
    errors = sum(c["status"] == "error" for r in reports for c in r["checks"])
    warnings = sum(c["status"] == "warning" for r in reports for c in r["checks"])
    result.payload = {
        "targets": reports,
        "errors": errors,
        "warnings": warnings,
        "rules": {k: {"severity": v[0], "knowledge": v[1]} for k, v in RULES.items()},
    }
    result.exit_code = exits.FAILURE if errors else exits.OK
    result.human.append(
        f"{len(reports)} target(s): {errors} error(s), {warnings} warning(s)"
    )
    if warnings or errors:
        result.next.append(f"cli-engineering commands {args.target}")
    return result


def _arguments(parser) -> None:
    parser.add_argument(
        "target",
        metavar="TARGET",
        help="skill folder (lints every declared command), executable file, or command on PATH",
    )
    parser.add_argument(
        "--command", help="with a skill folder: lint only this declared command"
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=30.0,
        help="seconds per probe call (default 30)",
    )


SPEC = CommandSpec(
    name="lint",
    summary="Check a CLI against the house style (help, explain, envelope, exit codes, --json, doctor)",
    use_when="reviewing a new or changed agent-facing CLI before release",
    not_for="validating the cli.json declaration itself; use validate",
    effects={
        "executes": "the target with --help, --version, explain --json and one unknown flag, from a temporary cwd, SKILL_FEEDBACK_DISABLE=1",
        "writes": "none (the target's own discovery calls are assumed read-only)",
    },
    add_arguments=_arguments,
    handler=handle,
    next=("cli-engineering commands TARGET",),
)
