"""Adapter for `documentation renumber ROLE`: preview-first record renumbering (task 0026)."""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..documents.authoring import (
    _allocation_directory,
    _allocation_folder,
    _project_containment,
)
from ..documents.renumber import RenumberPlan, apply_renumber, plan_renumber
from ..documents.role_scope import role_scope
from .contracts import (
    EXIT_CHECK_FAILED,
    EXIT_OK,
    CommandResult,
    CommandSpec,
    Effects,
    explanation,
)


def configure(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("role", metavar="ROLE", help="the numbered record role to renumber")
    parser.add_argument(
        "--retire",
        action="append",
        default=[],
        metavar="ID",
        help="remove this record and close the gap it leaves; repeatable",
    )
    parser.add_argument(
        "--keep-prose",
        action="store_true",
        help="do not rewrite `Label NNNN` prose mentions (they may name another project's record)",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="perform the previewed renames and edits (default: preview only, write nothing)",
    )
    parser.add_argument("--project", metavar="ID", help="select one manifest-v2 document project")


def handle(args: argparse.Namespace) -> CommandResult:
    root, policy, docs_root, paths = role_scope(
        args.project_root, getattr(args, "project", None), args.role, "renumber"
    )
    declaration = next(item for item in policy.roles if item.name == args.role and item.contract)
    containment = _project_containment(root, docs_root)
    folder = _allocation_folder(root, declaration, None, "renumber")
    directory = _allocation_directory(root, declaration, folder, containment=containment)
    plan = plan_renumber(
        root,
        directory,
        args.role,
        declaration.id_prefix_digits,
        paths,
        retire=tuple(args.retire),
        keep_prose=args.keep_prose,
        index=declaration.index,
        today=datetime.now(UTC).date().isoformat(),
    )
    applied = False
    if args.apply and not plan.refused and (plan.renames or plan.retired):
        apply_renumber(root, plan)
        applied = True
    data = _data(plan, applied=applied, requested_apply=bool(args.apply))
    if plan.refused:
        status, exit_code = "failed", EXIT_CHECK_FAILED
    elif plan.findings:
        status, exit_code = "partial", EXIT_OK
    else:
        status, exit_code = "passed", EXIT_OK
    return CommandResult(status, root, data, exit_code, _render(data))


def _data(plan: RenumberPlan, *, applied: bool, requested_apply: bool) -> dict[str, Any]:
    next_commands = []
    if not applied and not plan.refused and (plan.renames or plan.retired):
        retire = "".join(f" --retire {item.old_id}" for item in plan.retired)
        next_commands.append(f"documentation renumber {plan.role}{retire} --apply")
    if applied:
        next_commands.append("documentation validate")
    return {
        "action": "renumber",
        "role": plan.role,
        "folder": plan.folder,
        "applied": applied,
        "refused": plan.refused,
        "renames": [asdict(item) for item in plan.renames],
        "retired": [asdict(item) for item in plan.retired],
        "edits": [
            {"path": path, "changes": plan.changes.get(path, [])} for path in sorted(plan.edits)
        ],
        "dependency_diff": plan.dependency_diff,
        "findings": [
            {
                "id": item.code,
                "severity": item.severity,
                "message": item.message,
                "provenance": {"path": item.path, "line": item.line},
            }
            for item in plan.findings
        ],
        "next": next_commands,
        "limitations": [
            "Renames stay inside the role's folder; links from other repositories are not rewritten.",
            "Ranges such as '0046-0078' and bare numbers in prose are not rewritten; review them.",
            "`Label NNNN` mentions are rewritten even when they name another project's record; review the preview or pass --keep-prose.",
            "Retiring removes the file only when Git holds an identical committed copy.",
        ]
        + ([] if applied or not requested_apply else ["--apply wrote nothing: see findings."]),
    }


def _render(data: Mapping[str, Any]) -> str:
    verb = "Applied" if data["applied"] else "Preview (pass --apply to write)"
    lines = [
        f"# Renumber {data['role']} records in {data['folder']}",
        "",
        f"{verb}.",
        "",
    ]
    if not data["renames"] and not data["retired"]:
        lines.append("Nothing to renumber.")
    for item in data["retired"]:
        lines.append(f"- retire {item['old_path']} ({item['old_id']})")
    for item in data["renames"]:
        lines.append(f"- {item['old_path']} -> {Path(item['new_path']).name} (id {item['new_id']})")
    if data["edits"]:
        lines.extend(["", "## Edits", ""])
        for edit in data["edits"]:
            lines.append(f"- {edit['path']}: {len(edit['changes'])} change(s)")
            lines.extend(f"  - {change}" for change in edit["changes"])
    if data["dependency_diff"]:
        lines.extend(["", "## Dependency diff", ""])
        for item in data["dependency_diff"]:
            lines.append(
                f"- {item['record_before']} depends_on {item['depends_on_before']} -> "
                f"{item['record_after']} depends_on {item['depends_on_after']}"
            )
    if data["findings"]:
        lines.extend(["", "## Findings", ""])
        for item in data["findings"]:
            where = item["provenance"]
            lines.append(
                f"- `{item['id']}` ({item['severity']}) `{where['path']}:{where['line']}`: "
                f"{item['message']}"
            )
    return "\n".join((*lines, ""))


RENUMBER_EFFECTS = Effects(
    "reads the role's records and the Markdown under the project's docs tree",
    "none",
    "none by default; --apply rewrites the previewed files, renames records within the role "
    "folder and removes retired records that Git holds committed",
    "none",
)

SPEC = CommandSpec(
    "renumber",
    "preview, then apply, renaming a numbered role's records onto NNNN-slug and retiring records",
    configure,
    handle,
    explanation(
        "renumber",
        "Record renumbering",
        "Move legacy record names onto the NNNN-slug layout, or retire records and close the gap, "
        "rewriting ids, depends_on, relationship targets, prose mentions, links and index rows.",
        (
            "migrating task-NNNN-* or date-prefixed records to NNNN-slug",
            "deleting a record from a numbered plan and renumbering the ones after it",
        ),
        (
            "renumbering across repositories or rewriting Git history",
            "schema-version migration",
        ),
        prerequisites=("an adopted engineering.yaml docs.currency role with numbered ids",),
        effects=RENUMBER_EFFECTS,
        evidence=(
            "renames, per-file edits and a before/after dependency diff",
            "findings for collisions (refused), unresolved links and references to retired records",
        ),
        limitations=("prose ranges and bare numbers are reported by review, not rewritten",),
        next_commands=(
            "documentation renumber task --json",
            "documentation renumber task --retire 0045 --apply",
            "documentation validate",
        ),
        references=(
            "docs/tasks/0026-add-a-preview-first-command-to-renumber-legacy-records.md",
            "knowledge/documentation-structure.md",
        ),
    ),
)
