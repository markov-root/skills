"""Run the installed `documentation` CLI for finish and doctor (ADR 0008 D6).

software-engineering no longer carries record code or interprets the `docs`, `task_inventory` and
`projects` sections of engineering.yaml (D4). `finish` and `doctor` run the `documentation` CLI as
a child process, the same process boundary the D3 aliases use.

The verb is `documentation check --json` (formerly `engineering docs`), not `validate`: `check` is
the validation finish and doctor ran in-process before the split (Markdown links, anchors, tables
and headings over `docs.include`, plus role currency per v2 project). `validate` covers typed
records only and would silently drop the link checks (task 0001 of the documentation skill
records this deviation from the letter of D6).

Three outcomes, never a silent pass:

- `ran`: the CLI answered with a JSON envelope; its findings are returned as data;
- `skipped`: `documentation` is not on PATH (`skipped: documentation not installed`);
- `failed`: the CLI ran but gave no usable answer (bad JSON, an invalid, unavailable or internal
  status, or a timeout).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DOCUMENTATION_COMMAND = "documentation"
DOCUMENTATION_VERB = "check"
SKIPPED_NOT_INSTALLED = "skipped: documentation not installed"
INSTALL_HINT = (
    "install the documentation skill (from ~/Skills: "
    "scripts/install-all.sh documentation --verify --apply) so `documentation` is on PATH"
)
# The alias variable only makes sense for a forwarded call; never leak it into this one.
_LEGACY_COMMAND_ENV = "DOCUMENTATION_LEGACY_COMMAND"
_ANSWER_STATUSES = frozenset({"passed", "failed"})
# Findings without their own severity keep the pre-split doctor defaults.
_SEVERE_CODES = frozenset({"unsafe-link", "forbidden-syntax"})
DEFAULT_TIMEOUT_SECONDS = 600.0


@dataclass(frozen=True)
class DocumentationFinding:
    code: str
    path: str
    line: int | None
    message: str
    severity: str
    rationale: str
    repair: str
    ci_blocking: bool
    project: str | None = None


@dataclass(frozen=True)
class DocumentationRun:
    state: str  # "ran" | "skipped" | "failed"
    reason: str
    status: str | None = None
    exit_code: int | None = None
    findings: tuple[DocumentationFinding, ...] = field(default_factory=tuple)


def docs_configured(manifest_raw: Mapping[str, Any]) -> bool:
    """Whether the manifest declares documentation. Only the key's presence is read (D4)."""
    return "docs" in manifest_raw


def _finding(item: Mapping[str, Any]) -> DocumentationFinding:
    code = str(item.get("code", "unknown"))
    line = item.get("line")
    project = item.get("project")
    return DocumentationFinding(
        code=code,
        path=str(item.get("path", "")),
        line=line if isinstance(line, int) and not isinstance(line, bool) else None,
        message=str(item.get("message", "")),
        severity=str(item.get("severity") or ("error" if code in _SEVERE_CODES else "warning")),
        rationale=str(
            item.get("rationale")
            or "declared documentation must remain navigable and structurally current"
        ),
        repair=str(item.get("repair") or "repair the referenced documentation finding"),
        ci_blocking=bool(item.get("ci_blocking", True)),
        project=project if isinstance(project, str) else None,
    )


def run_documentation_check(
    root: Path, *, timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS
) -> DocumentationRun:
    """Run `documentation check --json` on root and report what happened."""
    executable = shutil.which(DOCUMENTATION_COMMAND)
    if executable is None:
        return DocumentationRun("skipped", SKIPPED_NOT_INSTALLED)
    env = {key: value for key, value in os.environ.items() if key != _LEGACY_COMMAND_ENV}
    command = f"documentation {DOCUMENTATION_VERB}"
    try:
        completed = subprocess.run(
            [executable, DOCUMENTATION_VERB, "--json", "--project-root", str(root)],
            cwd=root,
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return DocumentationRun("failed", f"{command} timed out after {timeout_seconds:g}s")
    except OSError as exc:
        return DocumentationRun("failed", f"{command} could not start: {exc}")
    try:
        payload = json.loads(completed.stdout)
    except json.JSONDecodeError:
        payload = None
    if not isinstance(payload, dict):
        return DocumentationRun(
            "failed",
            f"{command} exited {completed.returncode} without a JSON envelope",
            exit_code=completed.returncode,
        )
    status = payload.get("status")
    findings = payload.get("findings")
    if status not in _ANSWER_STATUSES or not isinstance(findings, list):
        errors = payload.get("errors") or []
        detail = "; ".join(str(item) for item in errors) if isinstance(errors, list) else ""
        return DocumentationRun(
            "failed",
            f"{command} status {status!r}" + (f": {detail}" if detail else ""),
            status=status if isinstance(status, str) else None,
            exit_code=completed.returncode,
        )
    return DocumentationRun(
        "ran",
        f"{command} status {status!r}",
        status=status,
        exit_code=completed.returncode,
        findings=tuple(_finding(item) for item in findings if isinstance(item, Mapping)),
    )
