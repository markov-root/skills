"""Resolve a target CLI and run it safely: fresh cwd, no stdin, timeout, Feedback recording off."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

RUNNER_PREFIX = {
    "exec": [],
    "python3": ["python3"],
    "bash": ["bash"],
    "uv": ["uv", "run", "--script"],
}


class TargetError(LookupError):
    """The target could not be resolved (exit 3)."""


@dataclass(frozen=True)
class Target:
    name: str
    argv: tuple[str, ...]
    origin: str  # "path", "PATH", or "cli.json:<artifact>"


def find_artifact(path: Path) -> Path | None:
    """The skill artifact for PATH: itself, PATH/public, or PATH/<name> (skill-manager's layout)."""
    for candidate in (path, path / "public", path / path.name):
        if (candidate / "SKILL.md").is_file():
            return candidate
    return None


def declared_targets(artifact: Path) -> list[Target]:
    manifest = artifact / "assets" / "cli.json"
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise TargetError(f"{manifest}: cannot read a CLI declaration ({exc})") from exc
    commands = data.get("commands") if isinstance(data, dict) else None
    if not isinstance(commands, dict) or not commands:
        raise TargetError(f"{manifest}: declares no commands")
    return _targets(artifact, commands)


def declared_entry_points(artifact: Path) -> list[Target]:
    """The cli.json `entry_points` (hooks run by absolute path, never from PATH); [] when none.

    Only smoke-manifest cases run these; `lint` and `commands` never probe them (ADR 0004).
    """
    manifest = artifact / "assets" / "cli.json"
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise TargetError(f"{manifest}: cannot read a CLI declaration ({exc})") from exc
    entries = data.get("entry_points") if isinstance(data, dict) else None
    return _targets(artifact, entries) if isinstance(entries, dict) else []


def _targets(artifact: Path, commands: dict) -> list[Target]:
    out = []
    for name, spec in sorted(commands.items()):
        runner = spec.get("runner", "exec") if isinstance(spec, dict) else "exec"
        target = (
            artifact / str(spec.get("path", "")) if isinstance(spec, dict) else artifact
        )
        extra = [str(a) for a in spec.get("args", [])] if isinstance(spec, dict) else []
        argv = (*RUNNER_PREFIX.get(runner, []), str(target), *extra)
        out.append(Target(name, argv, f"cli.json:{artifact}"))
    return out


def resolve(spec: str, command: str | None = None) -> list[Target]:
    """TARGET may be a skill folder (all declared commands), an executable file, or a PATH name."""
    path = Path(spec).expanduser()
    if path.is_dir():
        artifact = find_artifact(path.resolve())
        if artifact is None:
            raise TargetError(
                f"{spec}: no SKILL.md in it, its public/ or its {path.name}/ folder"
            )
        targets = declared_targets(artifact)
        if command:
            targets = [t for t in targets if t.name == command]
            if not targets:
                raise TargetError(f"{spec}: declares no command named {command!r}")
        return targets
    if path.is_file():
        resolved = path.resolve()
        if os.access(resolved, os.X_OK):
            return [Target(path.name, (str(resolved),), "path")]
        if resolved.suffix == ".py":
            return [Target(path.stem, ("python3", str(resolved)), "path")]
        raise TargetError(f"{spec}: not executable and not a .py file")
    if os.sep not in spec:
        found = shutil.which(spec)
        if found:
            return [Target(spec, (found,), "PATH")]
    raise TargetError(
        f"{spec}: not a skill folder, an executable file or a command on PATH"
    )


@dataclass(frozen=True)
class Run:
    argv: tuple[str, ...]
    exit_code: int | None
    stdout: str
    stderr: str
    timed_out: bool = False
    error: str = ""


def run(
    argv: tuple[str, ...] | list[str],
    timeout: float = 30.0,
    cwd: str | None = None,
    env: dict | None = None,
    stdin: str | None = None,
) -> Run:
    """Run from a fresh temporary cwd unless one is given; never raises for the child.

    ``env`` is applied last, over ``SKILL_FEEDBACK_DISABLE=1``; a ``None`` value unsets the variable.
    Stdin is empty (``/dev/null``) unless ``stdin`` text is given (a smoke case's hook payload).
    """
    feed = {"stdin": subprocess.DEVNULL} if stdin is None else {"input": stdin}
    full_env = dict(os.environ)
    full_env["SKILL_FEEDBACK_DISABLE"] = "1"
    full_env.setdefault("NO_COLOR", "1")
    for key, value in (env or {}).items():
        if value is None:
            full_env.pop(key, None)
        else:
            full_env[key] = value
    with tempfile.TemporaryDirectory(prefix="cli-engineering-") as scratch:
        try:
            done = subprocess.run(
                list(argv),
                cwd=cwd or scratch,
                **feed,
                capture_output=True,
                text=True,
                errors="replace",
                timeout=timeout,
                env=full_env,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            out = (
                exc.stdout.decode(errors="replace")
                if isinstance(exc.stdout, bytes)
                else exc.stdout or ""
            )
            return Run(
                tuple(argv),
                None,
                out,
                "",
                timed_out=True,
                error=f"timed out after {timeout}s",
            )
        except OSError as exc:
            return Run(tuple(argv), None, "", "", error=str(exc))
    return Run(tuple(argv), done.returncode, done.stdout, done.stderr)


def parse_json(text: str) -> tuple[object | None, str]:
    """Parse stdout as exactly one JSON value; return (value, problem)."""
    stripped = text.strip()
    if not stripped:
        return None, "stdout is empty"
    try:
        return json.loads(stripped), ""
    except ValueError as exc:
        return None, f"stdout is not one JSON value ({exc.msg} at line {exc.lineno})"
