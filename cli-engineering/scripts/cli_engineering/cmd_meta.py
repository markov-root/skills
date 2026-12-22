"""`explain [ID]` and `doctor`: self-description and read-only readiness."""

from __future__ import annotations

import shutil
import sys

from . import ARTIFACT_ROOT, SCHEMA_DIR, exits, schema, version
from .envelope import Result
from .registry import CommandSpec, describe

SCHEMAS = ("cli.schema.json", "smoke-manifest.schema.json", "cli-envelope.schema.json")


def make_explain(specs_and_parsers):
    def handle(args) -> Result:
        result = Result("explain")
        entries = [describe(spec, parser) for spec, parser in specs_and_parsers()]
        if args.id:
            entries = [e for e in entries if e["name"] == args.id]
            if not entries:
                names = [s.name for s, _ in specs_and_parsers()]
                result.diag(
                    "unknown_command",
                    "error",
                    f"no command {args.id!r}",
                    candidates=names,
                )
                result.exit_code = exits.USAGE
                return result
        result.payload = {
            "version": version(),
            "commands": entries,
            "exit_codes": {
                str(code): meaning for code, meaning in exits.MEANING.items()
            },
            "schemas": {name: str(SCHEMA_DIR / name) for name in SCHEMAS},
        }
        for entry in entries:
            result.human.append(f"{entry['name']:<16} {entry['summary']}")
        return result

    def arguments(parser) -> None:
        parser.add_argument("id", nargs="?", help="one command to describe")

    return CommandSpec(
        name="explain",
        summary="Describe every command (or one) with its effects, flags and exit codes",
        use_when="an agent needs the full machine-readable contract",
        effects={},
        add_arguments=arguments,
        handler=handle,
    )


def doctor(args) -> Result:
    result = Result("doctor")
    checks = [
        {
            "check": "python",
            "status": "ok" if sys.version_info >= (3, 11) else "fail",
            "detail": sys.version.split()[0],
        }
    ]
    for name in SCHEMAS:
        try:
            schema.load(name)
            checks.append(
                {
                    "check": f"schema {name}",
                    "status": "ok",
                    "detail": str(SCHEMA_DIR / name),
                }
            )
        except (OSError, ValueError) as exc:
            checks.append(
                {"check": f"schema {name}", "status": "fail", "detail": str(exc)}
            )
    feedback = shutil.which("skill-feedback")
    checks.append(
        {
            "check": "skill-feedback (optional)",
            "status": "ok" if feedback else "warn",
            "detail": feedback
            or "not on PATH; the adapter runs the CLI uninstrumented",
        }
    )
    checks.append(
        {
            "check": "version",
            "status": "ok" if version() != "unknown" else "fail",
            "detail": f"{version()} from {ARTIFACT_ROOT / 'SKILL.md'}",
        }
    )
    result.payload = {"checks": checks}
    for item in checks:
        result.human.append(f"{item['status']:<5} {item['check']}: {item['detail']}")
    if any(c["status"] == "fail" for c in checks):
        result.diag("not_ready", "error", "a required check failed")
        result.exit_code = exits.UNAVAILABLE
    return result


DOCTOR = CommandSpec(
    name="doctor",
    summary="Report readiness: Python, bundled schemas, release identity, optional skill-feedback",
    use_when="the CLI misbehaves or before relying on it in a new environment",
    effects={"reads": "the bundled schemas and SKILL.md; PATH"},
    add_arguments=lambda parser: None,
    handler=doctor,
)
