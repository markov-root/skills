"""Adapters for `documentation transition` and `documentation supersede` (task 0020)."""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from ..documents.authoring import _project_containment
from ..documents.lifecycle import (
    LifecyclePlan,
    apply_lifecycle,
    plan_supersede,
    plan_transition,
)
from ..documents.role_scope import role_scope
from ..documents.validation import scan_typed_documents
from .contracts import (
    EXIT_CHECK_FAILED,
    EXIT_OK,
    CommandResult,
    CommandSpec,
    Effects,
    explanation,
)


def _common(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--role", default="task", help="the record's role (default: task)")
    parser.add_argument("--reason", required=True, help="one line recorded with the transition")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="write the previewed edits (default: preview only, write nothing)",
    )
    parser.add_argument("--project", metavar="ID", help="select one manifest-v2 document project")


def configure_transition(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("identifier", metavar="ID", help="the record id, for example 0042")
    parser.add_argument("--to", required=True, dest="to_state", metavar="STATE")
    parser.add_argument(
        "--evidence",
        metavar="TEXT",
        help="task --to done: add this line under Completion evidence",
    )
    _common(parser)


def configure_supersede(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("identifier", metavar="ID", help="the record being superseded")
    parser.add_argument("--by", required=True, dest="successor", metavar="ID")
    _common(parser)


def _context(args: argparse.Namespace) -> tuple[Any, Any, tuple[Any, ...]]:
    root, policy, docs_root, _paths = role_scope(
        args.project_root, args.project, args.role, "this verb"
    )
    declaration = next(item for item in policy.roles if item.name == args.role and item.contract)
    containment = _project_containment(root, docs_root)
    records = scan_typed_documents(root, policy, containment=containment).records
    return root, declaration, records


def handle_transition(args: argparse.Namespace) -> CommandResult:
    root, declaration, records = _context(args)
    plan = plan_transition(
        root,
        records,
        declaration,
        args.identifier,
        args.to_state,
        args.reason,
        datetime.now(UTC).date().isoformat(),
        evidence=args.evidence,
    )
    return _result(root, plan, args, "transition")


def handle_supersede(args: argparse.Namespace) -> CommandResult:
    root, declaration, records = _context(args)
    plan = plan_supersede(
        root,
        records,
        declaration,
        args.identifier,
        args.successor,
        args.reason,
        datetime.now(UTC).date().isoformat(),
    )
    return _result(root, plan, args, "supersede")


def _result(root: Any, plan: LifecyclePlan, args: argparse.Namespace, action: str) -> CommandResult:
    applied = False
    if args.apply and not plan.errors:
        apply_lifecycle(root, plan)
        applied = True
    data: dict[str, Any] = {
        "action": action,
        "role": args.role,
        "applied": applied,
        "edits": [
            {"path": path, "changes": plan.changes.get(path, [])}
            for path, (before, after) in sorted(plan.edits.items())
            if before != after
        ],
        "errors": plan.errors,
        "notes": plan.notes,
        "next": ["documentation validate"] if applied else [],
        "limitations": [
            "Only the lines this verb owns change; review the preview before --apply.",
        ],
    }
    if plan.errors:
        status, exit_code = "failed", EXIT_CHECK_FAILED
    else:
        status, exit_code = ("partial" if plan.notes else "passed"), EXIT_OK
    return CommandResult(status, root, data, exit_code, _render(data))


def _render(data: Mapping[str, Any]) -> str:
    verb = "Applied" if data["applied"] else "Preview (pass --apply to write)"
    lines = [f"# documentation {data['action']}", "", f"{verb}.", ""]
    for edit in data["edits"]:
        lines.append(f"- {edit['path']}")
        lines.extend(f"  - {change}" for change in edit["changes"])
    for error in data["errors"]:
        lines.append(f"- error: {error}")
    for note in data["notes"]:
        lines.append(f"- note: {note}")
    return "\n".join((*lines, ""))


_EFFECTS = Effects(
    "reads the adopted role's records and its index",
    "none",
    "none by default; --apply rewrites the previewed frontmatter lines, transition history, "
    "relationships and index status cells",
    "none",
)

TRANSITION_SPEC = CommandSpec(
    "transition",
    "preview, then apply, one record's state change with its history, updated date and index cell",
    configure_transition,
    handle_transition,
    explanation(
        "transition",
        "Record transition",
        "Move one record to a new state, recording the transition, updated dates, the index "
        "status cell and, for a done task, its completion evidence.",
        (
            "closing, starting, blocking or declining a task",
            "accepting or rejecting an ADR",
        ),
        ("changing a record's content or criteria",),
        prerequisites=("an adopted engineering.yaml docs.currency role contract",),
        effects=_EFFECTS,
        evidence=("per-file edits, errors that refuse the write, and notes to review",),
        limitations=("a legacy-unknown history from a non-initial state records no event",),
        next_commands=(
            "documentation transition 0042 --to done --reason 'Shipped' --evidence 'Commit abc'",
            "documentation validate",
        ),
        references=(
            "docs/tasks/0020-write-what-you-validate-intent-verbs-for-document-lifecycle.md",
        ),
    ),
)

SUPERSEDE_SPEC = CommandSpec(
    "supersede",
    "preview, then apply, superseding one record by another of the same role",
    configure_supersede,
    handle_supersede,
    explanation(
        "supersede",
        "Record supersession",
        "Mark a record superseded by a successor: state, transition, superseded-by relationship, "
        "supersedes/superseded_by fields and the index status cell, both sides at once.",
        ("an ADR or task is replaced by a newer record",),
        ("linking records of different roles",),
        prerequisites=("an adopted engineering.yaml docs.currency role contract",),
        effects=_EFFECTS,
        evidence=("per-file edits for both records and the index",),
        limitations=("the successor's own state is not changed",),
        next_commands=(
            "documentation supersede 0003 --by 0009 --role adr --reason 'Replaced' --apply",
            "documentation validate",
        ),
        references=(
            "docs/tasks/0020-write-what-you-validate-intent-verbs-for-document-lifecycle.md",
        ),
    ),
)
