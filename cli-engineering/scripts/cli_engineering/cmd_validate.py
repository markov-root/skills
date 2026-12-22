"""`validate [PATH…]`: assets/cli.json against cli.schema.json plus the file checks a schema cannot make."""

from __future__ import annotations

import json
import os
from pathlib import Path

from . import exits, schema
from .envelope import Result
from .probe import find_artifact
from .registry import CommandSpec

SKIP_DIRS = {".git", ".claude", "node_modules", ".venv", "dev"}


def discover(root: Path) -> list[Path]:
    """cli.json files of the skills under ROOT (ROOT itself, ROOT/*/public, ROOT/*/<name>)."""
    found: list[Path] = []
    if (root / "assets" / "cli.json").is_file():
        found.append(root / "assets" / "cli.json")
    for child in sorted(
        p for p in root.iterdir() if p.is_dir() and p.name not in SKIP_DIRS
    ):
        artifact = find_artifact(child)
        if (
            artifact is not None
            and artifact != root
            and (artifact / "assets" / "cli.json").is_file()
        ):
            found.append(artifact / "assets" / "cli.json")
    return found


def locate(spec: str) -> Path | None:
    path = Path(spec).expanduser()
    if path.is_file():
        return path
    if path.is_dir():
        if (path / "assets" / "cli.json").is_file():
            return path / "assets" / "cli.json"
        artifact = find_artifact(path)
        if artifact is not None and (artifact / "assets" / "cli.json").is_file():
            return artifact / "assets" / "cli.json"
    return None


def check_file(path: Path) -> list[dict]:
    """Problems as {code, severity, path, message}; empty when the declaration is valid."""
    problems: list[dict] = []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        return [
            {
                "code": "unreadable",
                "severity": "error",
                "path": "/",
                "message": str(exc),
            }
        ]
    for err in schema.validate(data, schema.load("cli.schema.json")):
        problems.append({"code": "schema", "severity": "error", **err})
    if not isinstance(data, dict):
        return problems
    artifact = path.resolve().parent.parent
    commands = data.get("commands") if isinstance(data.get("commands"), dict) else {}
    entry_points = (
        data.get("entry_points") if isinstance(data.get("entry_points"), dict) else {}
    )
    for name in sorted(set(commands) & set(entry_points)):
        problems.append(
            {
                "code": "entry_point_shadows_command",
                "severity": "error",
                "path": f"/entry_points/{name}",
                "message": f"{name!r} is declared both as a command and as an entry point",
            }
        )
    declared = [("commands", n, s) for n, s in commands.items()] + [
        ("entry_points", n, s) for n, s in entry_points.items()
    ]
    for section, name, spec in declared:
        if not isinstance(spec, dict) or not isinstance(spec.get("path"), str):
            continue
        where = f"/{section}/{name}/path"
        target = (artifact / spec["path"]).resolve()
        if not target.is_relative_to(artifact.resolve()):
            problems.append(
                {
                    "code": "target_escapes",
                    "severity": "error",
                    "path": where,
                    "message": f"{spec['path']} resolves outside the artifact",
                }
            )
        elif not target.is_file():
            problems.append(
                {
                    "code": "target_missing",
                    "severity": "error",
                    "path": where,
                    "message": f"{spec['path']} does not exist (hygiene R2)",
                }
            )
        elif spec.get("runner") == "exec" and not os.access(target, os.X_OK):
            problems.append(
                {
                    "code": "target_not_executable",
                    "severity": "error",
                    "path": where,
                    "message": f"{spec['path']} has runner exec but is not executable (hygiene R2)",
                }
            )
        elif (
            spec.get("runner") == "uv"
            and not target.with_name(target.name + ".lock").is_file()
        ):
            problems.append(
                {
                    "code": "uv_lock_missing",
                    "severity": "warning",
                    "path": where,
                    "message": f"no adjacent {target.name}.lock for a uv-run script (standard.md §5)",
                }
            )
    for cname, component in (data.get("components") or {}).items():
        if not isinstance(component, dict):
            continue
        for cmd in component.get("commands", []):
            if cmd not in commands:
                problems.append(
                    {
                        "code": "component_unknown_command",
                        "severity": "error",
                        "path": f"/components/{cname}/commands",
                        "message": f"{cmd!r} is not a declared command",
                    }
                )
        for key in ("version_source", "changelog"):
            rel = component.get(key)
            if isinstance(rel, str) and not (artifact / rel).is_file():
                problems.append(
                    {
                        "code": f"{key}_missing",
                        "severity": "error",
                        "path": f"/components/{cname}/{key}",
                        "message": f"{rel} does not exist",
                    }
                )
    return problems


def handle(args) -> Result:
    result = Result("validate")
    if args.paths:
        files = []
        for spec in args.paths:
            located = locate(spec)
            if located is None:
                result.diag(
                    "not_found",
                    "error",
                    f"{spec}: no assets/cli.json there",
                    where=spec,
                )
                result.exit_code = exits.UNAVAILABLE
            else:
                files.append(located)
    else:
        files = discover(Path.cwd())
    reports = []
    for path in files:
        problems = check_file(path)
        valid = not any(p["severity"] == "error" for p in problems)
        reports.append({"path": str(path), "valid": valid, "problems": problems})
        for p in problems:
            result.diag(
                p["code"], p["severity"], p["message"], where=f"{path}#{p['path']}"
            )
        result.human.append(f"{'ok     ' if valid else 'INVALID'} {path}")
    result.payload = {
        "checked": len(reports),
        "invalid": sum(not r["valid"] for r in reports),
        "files": reports,
    }
    if not reports and result.exit_code == exits.OK:
        result.diag(
            "no_coverage",
            "error",
            "no assets/cli.json found; nothing was checked (hygiene V4)",
        )
        result.exit_code = exits.UNAVAILABLE
    elif result.payload["invalid"] and result.exit_code == exits.OK:
        result.exit_code = exits.FAILURE
    result.human.append(f"checked {len(reports)}, invalid {result.payload['invalid']}")
    return result


def _arguments(parser) -> None:
    parser.add_argument(
        "paths",
        nargs="*",
        metavar="PATH",
        help="cli.json file, skill artifact or skill folder; default: every skill under the cwd",
    )


SPEC = CommandSpec(
    name="validate",
    summary="Validate assets/cli.json files against the published schema and the file system",
    use_when="checking a skill's CLI declaration (hygiene R2), or every declaration in the monorepo",
    not_for="checking how the CLI itself behaves; use lint",
    effects={"reads": "the named cli.json files and the targets they declare"},
    add_arguments=_arguments,
    handler=handle,
    next=("cli-engineering lint SKILL",),
)
