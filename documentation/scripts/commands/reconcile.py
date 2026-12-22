"""Adapter for `documentation reconcile ROLE…`: check records' claims against the repository.

Read-only by default. `--apply` performs only the mechanical repairs the preview lists (an index
status cell re-read from its record, a frontmatter `updated` mirror re-synced from
`engineering_document`); it never changes a status and never writes evidence.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import tempfile
from collections.abc import Collection, Mapping, Sequence
from pathlib import Path
from typing import Any

from ..documents.coverage import role_coverage
from ..documents.reconcile import (
    ROLE_CHOICES,
    Edit,
    ReconcileFinding,
    ReconcileScope,
    expand_roles,
    reconcile,
)
from ..policy.document_paths import DocumentContainment
from ..policy.document_selection import resolve_document_selection
from ..policy.manifest import ManifestV2
from .contracts import (
    EXIT_CHECK_FAILED,
    EXIT_OK,
    CommandResult,
    CommandSpec,
    Effects,
    explanation,
)

GIT_TIMEOUT_SECONDS = 60
_BLOCKING = frozenset({"error", "warning"})


def configure(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "roles",
        nargs="+",
        choices=ROLE_CHOICES,
        metavar="ROLE",
        help=f"one or more of: {', '.join(ROLE_CHOICES)}",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="perform the previewed mechanical repairs (default: preview only, write nothing)",
    )
    parser.add_argument("--project", metavar="ID", help="select one manifest-v2 document project")


class GitRepository:
    """One repository answered in batches: one `cat-file` per question kind per run."""

    def __init__(self, toplevel: Path, names: frozenset[str] = frozenset()) -> None:
        self.toplevel = toplevel
        self.names = names or frozenset({toplevel.name.casefold()})
        self._tracked: frozenset[str] | None = None

    @classmethod
    def discover(cls, start: Path) -> GitRepository | None:
        try:
            result = subprocess.run(
                ("git", "-C", str(start), "rev-parse", "--show-toplevel", "--git-common-dir"),
                check=False,
                capture_output=True,
                timeout=GIT_TIMEOUT_SECONDS,
            )
            remotes = subprocess.run(
                ("git", "-C", str(start), "config", "--get-regexp", r"^remote\..*\.url$"),
                check=False,
                capture_output=True,
                timeout=GIT_TIMEOUT_SECONDS,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        values = result.stdout.decode(errors="replace").splitlines()
        if result.returncode != 0 or not values or not values[0].strip():
            return None
        toplevel = Path(values[0].strip()).resolve()
        # Names a record may use for this repository: the checkout, the main checkout a worktree
        # belongs to, and each remote's repository name.
        names = {toplevel.name}
        if len(values) > 1 and values[1].strip():
            common = Path(values[1].strip())
            common = common if common.is_absolute() else (Path(start) / common)
            names.add(common.resolve().parent.name)
        for line in remotes.stdout.decode(errors="replace").splitlines():
            url = line.split(maxsplit=1)[-1].rstrip("/")
            names.add(re.sub(r"\.git$", "", re.split(r"[/:]", url)[-1]))
        return cls(toplevel, frozenset(name.casefold() for name in names if name))

    def _run(self, arguments: Sequence[str], stdin: bytes) -> bytes:
        try:
            result = subprocess.run(
                ("git", "-C", str(self.toplevel), *arguments),
                input=stdin,
                check=False,
                capture_output=True,
                timeout=GIT_TIMEOUT_SECONDS,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise RuntimeError(f"git {arguments[0]} failed: {exc}") from exc
        if result.returncode != 0:
            message = result.stderr.decode(errors="replace").strip()
            raise RuntimeError(f"git {arguments[0]} failed: {message}")
        return result.stdout

    def resolve(self, objects: Collection[str]) -> Mapping[str, bool]:
        names = sorted(objects)
        if not names:
            return {}
        output = self._run(
            ("cat-file", "--batch-check=%(objecttype)"),
            "".join(f"{name}\n" for name in names).encode(),
        )
        answers = output.decode(errors="replace").splitlines()
        if len(answers) != len(names):
            raise RuntimeError("git cat-file returned an unexpected number of answers")
        # `ambiguous` means a short hash matches several objects: the commit exists.
        return {
            name: not answer.endswith(" missing")
            for name, answer in zip(names, answers, strict=True)
        }

    def read_blobs(self, objects: Collection[str]) -> Mapping[str, bytes | None]:
        names = sorted(objects)
        if not names:
            return {}
        output = self._run(("cat-file", "--batch"), "".join(f"{n}\n" for n in names).encode())
        contents: dict[str, bytes | None] = {}
        cursor = 0
        for name in names:
            newline = output.index(b"\n", cursor)
            header = output[cursor:newline].decode(errors="replace").split()
            cursor = newline + 1
            if len(header) == 3 and header[1].isalpha() and header[2].isdigit():
                size = int(header[2])
                contents[name] = output[cursor : cursor + size] if header[1] == "blob" else None
                cursor += size + 1
            else:
                contents[name] = None
        return contents

    def tracked(self) -> frozenset[str]:
        if self._tracked is None:
            output = self._run(("ls-files", "-z"), b"")
            self._tracked = frozenset(
                item for item in output.decode(errors="replace").split("\0") if item
            )
        return self._tracked


def _scopes(
    args: argparse.Namespace,
) -> tuple[Path, list[ReconcileScope], dict[str, Any], dict[str, Any] | None]:
    selection = resolve_document_selection(
        args.project_root or ".",
        action="validate",
        project_id=getattr(args, "project", None),
    )
    manifest = selection.manifest
    if manifest is None:
        raise ValueError(
            "reconcile needs an adopted engineering.yaml; run `documentation init` to preview one"
        )
    root = selection.repository_root.resolve()
    common = {
        "fitness": manifest.fitness,
        "checks": manifest.checks,
        "manifest_dir": manifest.path.parent.resolve(),
    }
    if isinstance(manifest, ManifestV2):
        scopes = [
            ReconcileScope(
                scope.id,
                scope.root.resolve(),
                scope.currency,
                DocumentContainment.for_scope(root, scope),
                **common,
            )
            for scope in selection.projects
        ]
        coverage = None
    else:
        scopes = [ReconcileScope(None, root, manifest.docs.currency, None, **common)]
        coverage = role_coverage(root, manifest.docs)
    return root, scopes, selection.to_dict(), coverage


def _public(item: ReconcileFinding, applied: set[int]) -> dict[str, Any]:
    finding: dict[str, Any] = {
        "id": item.code,
        "severity": item.severity,
        "role": item.role,
        "message": item.message,
        "provenance": {"path": item.path, "line": item.line},
        "evidence": dict(item.evidence),
        "repair": item.repair,
        "repairable": item.edit is not None,
    }
    if item.edit is not None:
        finding["repaired"] = id(item) in applied
    if item.project is not None:
        finding["project"] = item.project
    return finding


def _apply(root: Path, edits: Sequence[Edit]) -> dict[int, str]:
    """Apply exact line edits file by file; a line that changed since the scan is a conflict."""
    outcome: dict[int, str] = {}
    by_path: dict[str, list[tuple[int, Edit]]] = {}
    for position, edit in enumerate(edits):
        by_path.setdefault(edit.path, []).append((position, edit))
    for relative, items in by_path.items():
        path = (root / relative).resolve()
        if not path.is_relative_to(root) or not path.is_file():
            outcome.update({position: "refused" for position, _edit in items})
            continue
        original = path.read_bytes()
        text = original.decode("utf-8")
        lines = text.splitlines(keepends=True)
        changed = False
        for position, edit in items:
            index = edit.line - 1
            if index >= len(lines):
                outcome[position] = "conflict"
                continue
            current = lines[index]
            ending = current[len(current.rstrip("\r\n")) :]
            if current.rstrip("\r\n") != edit.before:
                outcome[position] = "conflict"
                continue
            lines[index] = edit.after + ending
            outcome[position] = "applied"
            changed = True
        if not changed:
            continue
        handle, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
        try:
            with os.fdopen(handle, "wb") as stream:
                stream.write("".join(lines).encode("utf-8"))
            os.chmod(temporary, path.stat().st_mode & 0o7777)
            os.replace(temporary, path)
        except BaseException:
            Path(temporary).unlink(missing_ok=True)
            raise
    return outcome


def _render(data: Mapping[str, Any]) -> str:
    lines = ["# Documentation reconcile", ""]
    lines.append(f"- Roles: {', '.join(data['roles'])}")
    lines.append(f"- Records checked: {sum(data['records'].values())}")
    lines.append(f"- Git objects checked: {data['git_objects']}")
    coverage = data.get("coverage")
    if coverage is not None:
        per_role = ", ".join(
            f"{name} {count}" for name, count in coverage["records_by_role"].items()
        )
        lines.append(f"- Records per declared role: {per_role or 'none'}")
        lines.append(
            f"- Untyped Markdown under docs.include: {coverage['untyped_count']} "
            f"of {coverage['markdown_files']} (`documentation validate --json` lists them)"
        )
    findings = data["findings"]
    if not findings:
        lines.append("- Findings: none")
    else:
        lines.append(f"- Findings: {len(findings)}")
        lines.append("")
        for item in findings:
            provenance = item["provenance"]
            suffix = f" [{item['project']}]" if item.get("project") else ""
            lines.append(
                f"- `{item['id']}` ({item['severity']}) at "
                f"`{provenance['path']}:{provenance['line']}`{suffix}: {item['message']}"
            )
            lines.append(f"  Repair: {item['repair']}")
    repairs = data["repairs"]
    if repairs:
        lines.append("")
        verb = "Applied repairs" if data["applied"] else "Planned repairs (preview; pass --apply)"
        lines.append(f"## {verb}")
        lines.append("")
        for repair in repairs:
            lines.append(f"- `{repair['path']}:{repair['line']}` [{repair['status']}]")
            lines.append(f"  - before: {repair['before']}")
            lines.append(f"  - after:  {repair['after']}")
    return "\n".join((*lines, ""))


def handle(args: argparse.Namespace) -> CommandResult:
    root, scopes, resolution, coverage = _scopes(args)
    git = GitRepository.discover(root)
    roles = expand_roles(args.roles)
    report = reconcile(root, scopes, roles, git)

    planned = [item for item in report.findings if item.edit is not None]
    outcome: dict[int, str] = {}
    if args.apply and planned:
        outcome = _apply(root, [item.edit for item in planned if item.edit is not None])
    applied_ids = {
        id(item) for position, item in enumerate(planned) if outcome.get(position) == "applied"
    }
    repairs = [
        {
            "finding": item.code,
            "path": item.edit.path,
            "line": item.edit.line,
            "before": item.edit.before,
            "after": item.edit.after,
            "status": outcome.get(position, "planned") if args.apply else "planned",
        }
        for position, item in enumerate(planned)
        if item.edit is not None
    ]
    findings = [_public(item, applied_ids) for item in report.findings]
    remaining = [
        item
        for item in report.findings
        if id(item) not in applied_ids and item.severity in _BLOCKING
    ]
    if remaining:
        status, exit_code = "failed", EXIT_CHECK_FAILED
    elif any(id(item) not in applied_ids for item in report.findings):
        status, exit_code = "partial", EXIT_OK
    else:
        status, exit_code = "passed", EXIT_OK

    by_code: dict[str, int] = {}
    by_role: dict[str, int] = {}
    for item in report.findings:
        by_code[item.code] = by_code.get(item.code, 0) + 1
        by_role[item.role] = by_role.get(item.role, 0) + 1
    next_commands: list[str] = []
    if repairs and not args.apply:
        next_commands.append(f"documentation reconcile {' '.join(args.roles)} --apply")
    if findings:
        next_commands.append("documentation validate")
    data: dict[str, Any] = {
        "action": "reconcile",
        "roles": list(roles),
        "applied": bool(args.apply),
        "root_resolution": resolution,
        "projects": [scope.project for scope in scopes if scope.project is not None],
        "units": list(report.units),
        "records": report.records,
        "coverage": None
        if coverage is None
        else {
            key: value
            for key, value in coverage.items()
            if key not in {"untyped", "unexamined_duplicate_ids"}
        },
        "git_available": report.git_available,
        "git_objects": report.git_objects,
        "count": len(findings),
        "counts": {"by_role": by_role, "by_code": by_code},
        "findings": findings,
        "repairs": repairs,
        "next": next_commands,
        "limitations": [
            (
                "Reconcile checks claims a machine can decide (paths, tests, commits, versions, "
                "supersession links, index cells); it does not judge whether prose is true."
            ),
            "An open task cited in a CHANGELOG is a finding to review, never an automatic close.",
            (
                "--apply rewrites only index status cells and frontmatter updated mirrors; it never "
                "changes a status or writes evidence."
            ),
            (
                "Paths are resolved against the record, project, unit and repository roots and "
                "tracked files; lines describing removals or renames are not checked."
            ),
        ],
    }
    return CommandResult(status, root, data, exit_code, _render(data))


RECONCILE_EFFECTS = Effects(
    "reads adopted records, their indexes, CHANGELOG, SKILL.md, the catalog and Git objects",
    "none",
    "none by default; --apply rewrites only previewed index status cells and frontmatter "
    "updated mirrors, each re-verified against the line it replaces",
    "none",
)

SPEC = CommandSpec(
    "reconcile",
    "check records' claims (paths, tests, commits, versions, supersession) against the repository",
    configure,
    handle,
    explanation(
        "reconcile",
        "Documentation reconcile",
        "Check what tasks, ADRs, lessons, handoffs and releases claim against the repository and "
        "report evidence-backed findings, with previewed mechanical repairs.",
        (
            "before reporting work done, to catch done tasks whose cited paths or tests are gone",
            "to find open tasks a CHANGELOG already cites as shipped",
            "to check ADR supersession chains, lesson and handoff commits, and release versions",
        ),
        (
            "judging whether a record's prose is true",
            "changing a record's status or writing evidence (reconcile never does)",
        ),
        prerequisites=(
            "an adopted engineering.yaml docs.currency role contract",
            "git, for commit claims in lessons and handoffs",
        ),
        effects=RECONCILE_EFFECTS,
        evidence=(
            "findings with id, severity, role, provenance{path,line}, evidence and repair",
            "a repairs list with exact before/after lines; status planned, applied or conflict",
        ),
        limitations=(
            "path and commit extraction from prose is heuristic; see the limitations field",
            "a commit from another repository cited without naming it is reported as missing",
        ),
        next_commands=(
            "documentation reconcile all --json",
            "documentation reconcile tasks --apply",
            "documentation validate --json",
        ),
        references=(
            "docs/tasks/0002-slice-3-documentation-reconcile.md",
            "docs/research/0001-reconcile-false-positive-sample.md",
        ),
    ),
)
