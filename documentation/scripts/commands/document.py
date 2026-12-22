"""Adapter for adopted typed-document roles, authoring, queries, and graph projections."""

from __future__ import annotations

import argparse
import re
import shlex
import subprocess
from collections.abc import Sequence
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..documents.authoring import (
    UnadoptedTreeError,
    allocate_document,
    register_in_index,
)
from ..documents.backfill import backfill_document
from ..documents.contracts import (
    DOCUMENT_ROLES,
    GENERIC_ROLES,
    RECORD_ROLES,
    ROLE_CONTRACTS,
    project_identities,
    role_purpose,
    role_purpose_lines,
)
from ..documents.coverage import render_coverage, role_coverage, untyped_findings
from ..documents.currency import validate_currency
from ..documents.graph import (
    build_document_graph,
    explain_graph_node,
    graph_checks,
    trace_graph,
)
from ..documents.index import (
    list_documents,
    load_document_index,
    show_document,
)
from ..documents.query import compact as compact_document_query
from ..documents.query import inventory as document_query
from ..documents.task_folders import render_task_folders, task_folder_counts
from ..documents.validation import (
    expand_markdown_paths,
    role_catalog,
    scan_typed_documents,
    validate_adopted_documents,
    validate_documents,
)
from ..execution import run_process
from ..policy.document_paths import DocumentContainment
from ..policy.document_selection import DocumentSelection, resolve_document_selection
from ..policy.manifest import (
    _RECORD_ID_GLOB,
    _RECORD_ROLE_FOLDERS,
    DocsCurrencyPolicy,
    DocsPolicy,
    DocumentContractPolicy,
    DocumentRolePolicy,
    ManifestV2,
)
from ..policy.project_root import load_explicit_manifest, resolve_explicit_project_root
from ..project.classifier import git_changes
from ..project.discovery import discover_observation_root
from .contracts import (
    DOCUMENT_AUTHORING,
    EXIT_CHECK_FAILED,
    EXIT_OK,
    EXIT_UNAVAILABLE,
    CommandResult,
    CommandSpec,
    Explanation,
    explanation,
)


def configure_options(parser: argparse.ArgumentParser) -> None:
    """Options shared by every record verb; each verb is a top-level command (ADR 0008 D2)."""
    parser.add_argument("identifiers", nargs="*", metavar="IDENTIFIER")
    parser.add_argument("--base", help="ratchet document validation against this Git ref")
    parser.add_argument(
        "--strict-coverage",
        action="store_true",
        help="'validate': report Markdown under docs.include that no role types as errors",
    )
    parser.add_argument("--direction", choices=("inbound", "outbound", "both"), default="both")
    parser.add_argument("--max-depth", type=int, default=8)
    parser.add_argument("--title", help="reviewed title for 'document new/backfill'")
    parser.add_argument("--summary", help="reviewed one-line summary for 'document new/backfill'")
    parser.add_argument(
        "--owner",
        help="'backfill': the record owner written to owner and authority.owner",
    )
    parser.add_argument(
        "--dir",
        dest="allocation_dir",
        metavar="FOLDER",
        help="'new': write into this repository-relative folder the role's include selects",
    )
    parser.add_argument(
        "--register",
        action="store_true",
        help="'new': append the record's row to the role index, modelled on its last record row",
    )
    parser.add_argument(
        "--docs-root",
        metavar="PATH",
        help=(
            "manifestless authoring root for 'document new/backfill'; requires an "
            "explicit --project-root and conflicts with adopted document policy"
        ),
    )
    parser.add_argument("--status", help="reviewed status when an existing document has none")
    parser.add_argument("--state", help="filter 'document list' to one lifecycle state")
    parser.add_argument(
        "--state-not", help="filter 'document list' to states other than this value"
    )
    parser.add_argument(
        "--role",
        choices=DOCUMENT_ROLES,
        help="role for 'document query/list' or reviewed role for 'document backfill'",
    )
    parser.add_argument(
        "--compact",
        action="store_true",
        help="emit dependency-aware actionable and blocked task buckets",
    )
    parser.add_argument(
        "--all-folders",
        action="store_true",
        help="count task states in every folder named tasks under the root, adopted or not",
    )
    parser.add_argument(
        "--planning-filter",
        action="append",
        default=[],
        metavar="FIELD=VALUE",
        help="filter compact rows by an explicitly adopted planning value; repeatable",
    )
    parser.add_argument(
        "--planning-order",
        action="append",
        default=[],
        metavar="FIELD",
        help="order compact buckets by a field with an explicitly adopted order; repeatable",
    )


def _public_finding(item: Any) -> dict[str, Any]:
    stable_id = item.code if item.code.startswith("document.") else f"document.{item.code}"
    return {
        "id": stable_id,
        "severity": getattr(item, "severity", "error"),
        "message": item.message,
        "provenance": {"path": item.path, "line": item.line},
        "rationale": getattr(item, "rationale", "the requested document contract was violated"),
        "repair": getattr(item, "repair", "repair the reported Markdown path or structure"),
        "ci_blocking": getattr(item, "ci_blocking", True),
    }


def _builtin_role_catalog() -> tuple[dict[str, Any], ...]:
    rows = []
    for role in DOCUMENT_ROLES:
        contract = ROLE_CONTRACTS[role]
        rows.append(
            {
                "role": role,
                "authority_kind": contract.authority_kind,
                "lifecycle": contract.lifecycle,
                "schema_version": 2,
                "states": list(contract.states),
                "initial_states": list(contract.initial_states),
                "settled_states": list(contract.settled_states),
                "required_sections": list(contract.required_sections),
                "include": [],
                "index": None,
                "template": f"bundled:assets/templates/{role}.md",
                "contract": {"version": 1, "role": role},
                "adopted": False,
            }
        )
    return tuple(rows)


def _missing_doc_policy(root: Path, *, role: str | None = None) -> ValueError:
    field = "$.docs.currency.roles"
    role_note = f" for role {role!r}" if role else ""
    command = f"documentation roles --project-root {shlex.quote(str(root))}"
    return ValueError(
        f"missing manifest field `{field}`{role_note}; run `{command}` to retrieve the "
        "built-in role/template contract, then adopt the selected role under docs.currency.roles"
    )


def _render_roles(roles: Sequence[dict[str, Any]]) -> str:
    lines = ["# Adopted typed document roles", ""]
    if not roles:
        return "\n".join((*lines, "No typed roles are adopted.", ""))
    for role in roles:
        lines.extend(
            (
                f"## {role['role']}",
                "",
                *_purpose_bullets(str(role["role"])),
                f"- Authority: `{role['authority_kind']}`",
                f"- States: {', '.join(f'`{state}`' for state in role['states'])}",
                f"- Template: `{role['template']}`",
                f"- Index: `{role['index']}`",
                "",
            )
        )
    return "\n".join(lines)


def _purpose_bullets(role: str) -> tuple[str, ...]:
    purpose = role_purpose(role)
    if not purpose:
        return ()
    return (f"- Holds: {purpose['holds']}", f"- Never holds: {purpose['never_holds']}")


def _render_findings(findings: Sequence[dict[str, Any]]) -> str:
    lines = ["# Typed document validation", ""]
    if not findings:
        return "\n".join((*lines, "No findings.", ""))
    for item in findings:
        provenance = item["provenance"]
        lines.extend(
            (
                f"- `{item['id']}` at `{provenance['path']}:{provenance['line']}`: {item['message']}",
                f"  Why: {item['rationale']}",
                f"  Repair: {item['repair']}",
            )
        )
    return "\n".join((*lines, ""))


def _validation_scope(
    root: Path,
    requested: Sequence[str],
    policies: Sequence[DocsCurrencyPolicy | None],
    markdown_paths: Sequence[str] = (),
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if not requested:
        return {"mode": "repository", "selected_paths": None, "skipped_rules": []}, []
    adopted = set(markdown_paths)
    for policy in policies:
        for role in () if policy is None else policy.roles:
            adopted.update(expand_markdown_paths(root, role.include))
            if role.index is not None and (root / role.index).is_file():
                adopted.add(role.index)
    selected: set[str] = set()
    errors = []
    for raw in requested:
        try:
            path = (root / raw).resolve().relative_to(root.resolve()).as_posix()
        except (OSError, RuntimeError, ValueError):
            path = raw
        if path in adopted:
            selected.add(path)
        else:
            errors.append(
                {
                    "id": "document.path-not-adopted",
                    "severity": "error",
                    "message": "requested path is missing or outside the adopted document set",
                    "provenance": {"path": path, "line": 1},
                    "ci_blocking": True,
                    "rationale": "an explicit validation request must not silently omit a path",
                    "repair": "select an existing adopted document path",
                }
            )
    return {
        "mode": "paths",
        "requested_paths": list(requested),
        "selected_paths": sorted(selected),
        "context": "adopted documents are scanned for cross-document consistency",
        "skipped_rules": [
            "unselected-document-local-rules",
            "cross-document-rules-unrelated-to-selection",
        ],
    }, errors


def _scope_findings(
    findings: Sequence[dict[str, Any]],
    scope: dict[str, Any],
    errors: Sequence[dict[str, Any]],
) -> list[dict[str, Any]]:
    if scope["mode"] == "repository":
        return list(findings)
    selected = set(scope["selected_paths"])
    return [
        *[
            item
            for item in findings
            if item["provenance"]["path"] in selected
            or item["id"] == "document.source-truncated"
            or any(
                re.search(rf"(?<![\w./-]){re.escape(path)}(?![\w./-])", item["message"])
                for path in selected
            )
        ],
        *errors,
    ]


def _scope_human(scope: dict[str, Any]) -> str:
    if scope["mode"] == "repository":
        return ""
    return (
        f"Validation scope: {', '.join(scope['selected_paths']) or '(no adopted paths)'}\n"
        f"Skipped rules: {', '.join(scope['skipped_rules'])}\n"
    )


def _render_graph(payload: dict[str, Any]) -> str:
    action = payload["action"]
    lines = [f"# Document {action}", ""]
    if action == "index":
        lines.extend(
            f"- `{item['id']}` — {item['title']} ({item['state']})" for item in payload["nodes"]
        )
    elif action == "trace":
        lines.extend(
            f"- depth {item['distance']}: `{item['id']}` ({item['state']})"
            for item in payload["trace"]["nodes"]
        )
    elif action == "explain":
        item = payload["explanation"]["node"]
        lines.extend(
            (
                f"- Node: `{item['id']}`",
                f"- Selected because: {payload['explanation']['selected_because']}",
                f"- Precedence: {payload['explanation']['precedence']}",
            )
        )
    else:
        lines.extend(
            (
                f"- Nodes: {len(payload['graph']['nodes'])}",
                f"- Edges: {len(payload['graph']['edges'])}",
                f"- Findings: {len(payload['graph']['findings'])}",
                f"- Partial: {str(payload['graph']['partial']).lower()}",
            )
        )
    findings = payload["graph"]["findings"] if action == "graph" else payload.get("findings", ())
    if findings:
        lines.extend(("", "## Findings", ""))
        for item in findings:
            provenance = item["provenance"]
            lines.extend(
                (
                    f"- `{item['id']}` at `{provenance['path']}:{provenance['line']}`: {item['message']}",
                    f"  Repair: {item['repair']}",
                )
            )
    return "\n".join((*lines, ""))


def _render_list(payload: dict[str, Any]) -> str:
    lines = ["# Document list", ""]
    if not payload["documents"]:
        return "\n".join((*lines, "No adopted documents matched.", ""))
    lines.extend(
        f"- `{item['id']}` — {item['title']} ({item['state']}): {item['summary']}"
        for item in payload["documents"]
    )
    return "\n".join((*lines, ""))


def _render_show(payload: dict[str, Any]) -> str:
    document = payload["document"]
    lines = [
        f"# {document['id']}",
        "",
        f"- Title: {document['title']}",
        f"- State: {document['state']}",
        f"- Summary: {document['summary']}",
        f"- Sections: {len(payload['body']['sections'])}",
    ]
    return "\n".join((*lines, ""))


def _render_inventory(report: dict[str, Any]) -> str:
    summary = report["summary"]
    if report.get("view") == "compact":

        def task_label(item: dict[str, Any]) -> str:
            planning = item.get("planning", {})
            suffix = ", ".join(
                f"{name}={detail['value']}" for name, detail in sorted(planning.items())
            )
            return f"{item['id']} [{suffix}]" if suffix else item["id"]

        def task_ids(name: str) -> str:
            return ", ".join(task_label(item) for item in report[name]) or "none"

        lines = [
            "# Task planning view",
            "",
            f"- Actionable: {task_ids('actionable')}",
            f"- Dependency-blocked: {task_ids('dependency_blocked')}",
            f"- Explicitly blocked: {task_ids('declared_blocked')}",
            f"- Needs inspection: {task_ids('needs_inspection')}",
            f"- Completed: {summary['completed']}",
            f"- Contradictions: {summary['contradictions']}",
        ]
        if rule := report.get("planning_rule"):
            filters = ", ".join(f"{item['field']}={item['value']}" for item in rule["filters"])
            lines.extend(
                (
                    f"- Planning filters: {filters or 'none'}",
                    f"- Planning order: {', '.join(rule['order_by']) or 'none'}",
                    f"- Missing planning values: {rule['missing_values']}",
                    f"- Planning tie-breaker: {rule['tie_breaker']}",
                )
            )
        return "\n".join(lines)
    counts = ", ".join(
        f"{name}={count}" for name, count in summary["status_counts"].items() if count
    )
    lines = [
        "# Task inventory",
        "",
        f"- Tasks: {summary['task_count']} ({counts or 'none'})",
        f"- Partial extractions: {summary['partial_extractions']}",
        f"- Contradictions: {summary['contradictions']}",
        f"- Stale handoffs: {summary['stale_handoffs']}",
    ]
    planned = [item for item in report["tasks"] if item.get("planning")]
    if planned:
        lines.extend(("", "## Authored planning metadata", ""))
        for item in planned:
            values = ", ".join(
                f"{name}={detail['value']} ({detail['provenance']['path']}:{detail['provenance']['line']})"
                for name, detail in sorted(item["planning"].items())
            )
            lines.append(f"- {item['id']}: {values}")
    return "\n".join(lines)


def _changed_entries(root: Path) -> list[tuple[str, str]]:
    observed = discover_observation_root(root)
    git_root = observed.git_root
    if git_root is None:
        raise RuntimeError("Git changed-path context is unavailable")
    prefix = root.resolve().relative_to(git_root.resolve()).as_posix()
    entries = []
    for item in git_changes(git_root):
        relative = item.path
        if prefix not in {"", "."}:
            marker = f"{prefix}/"
            if not relative.startswith(marker):
                continue
            relative = relative[len(marker) :]
        entries.append((relative, item.status))
    return entries


def _rename_only(entries: list[tuple[str, str]]) -> frozenset[str]:
    """Paths whose only change is a pure rename (git R100) in every listing."""
    renamed = {path for path, status in entries if status == "R100"}
    edited = {path for path, status in entries if status != "R100"}
    return frozenset(renamed - edited)


def _validate_options(args: argparse.Namespace) -> None:
    if args.action != "validate" and args.base is not None:
        raise ValueError("--base requires 'document validate'")
    if args.action != "trace" and (args.direction != "both" or args.max_depth != 8):
        raise ValueError("--direction and --max-depth require 'document trace'")
    if args.action not in {"new", "backfill"} and args.title is not None:
        raise ValueError("--title requires 'document new' or 'document backfill'")
    if args.action != "backfill" and args.status is not None:
        raise ValueError("--status requires 'document backfill'")
    if args.action != "backfill" and getattr(args, "owner", None) is not None:
        raise ValueError("--owner requires 'document backfill'")
    if args.action not in {"new", "backfill"} and args.summary is not None:
        raise ValueError("--summary requires 'document new' or 'document backfill'")
    if args.action != "new" and (
        getattr(args, "allocation_dir", None) is not None or getattr(args, "register", False)
    ):
        raise ValueError("--dir and --register require 'document new'")
    if args.action != "list" and (args.state is not None or args.state_not is not None):
        raise ValueError("--state and --state-not require 'document list'")
    if args.state is not None and args.state_not is not None:
        raise ValueError("--state and --state-not are mutually exclusive")


def _query(args: argparse.Namespace) -> CommandResult:
    if args.identifiers:
        raise ValueError("document query does not accept identifiers")
    if args.role != "task":
        raise ValueError("document query currently requires --role task")
    if (args.planning_filter or args.planning_order) and not args.compact:
        raise ValueError("--planning-filter and --planning-order require --compact")
    if getattr(args, "all_folders", False) and args.compact:
        raise ValueError("--all-folders cannot be combined with --compact")
    selection = resolve_document_selection(
        args.project_root,
        action="query",
        project_id=getattr(args, "project", None),
    )
    if getattr(args, "all_folders", False):
        return _query_all_folders(args, selection)
    if isinstance(selection.manifest, ManifestV2):
        return _query_v2(args, selection)
    # Task 0136: an adopted ancestor manifest anchors the query at its own root;
    # the manifestless exact-root fallback only applies when nothing resolved.
    if selection.manifest is not None:
        manifest = selection.manifest
        root = selection.repository_root
        serialized_resolution = selection.to_dict()
    else:
        resolution = resolve_explicit_project_root(args.project_root)
        manifest = load_explicit_manifest(resolution, required=False)
        root = resolution.root
        serialized_resolution = resolution.to_dict()
    policy = manifest.task_inventory if manifest is not None else None
    report = document_query(root, policy)
    if args.compact:
        report = compact_document_query(
            report,
            None if policy is None else policy.planning,
            filters=tuple(args.planning_filter),
            order_by=tuple(args.planning_order),
        )
    data = {
        "action": "query",
        "role": "task",
        "root_resolution": serialized_resolution,
        **{
            key: value
            for key, value in report.items()
            if key not in {"schema_version", "status", "root"}
        },
    }
    human = _render_inventory(report)
    if manifest is None and resolution.changed:
        human = (
            f"> Warning: requested `{resolution.requested}` resolved to `{resolution.root}`; "
            "traversal remains anchored there and no ancestor repository was substituted.\n\n"
            + human
        )
    return CommandResult(report["status"], root, data, human=human)


def _query_all_folders(args: argparse.Namespace, selection: DocumentSelection) -> CommandResult:
    """Task 0004: state counts for every task folder under the root, adopted or not."""
    if selection.manifest is not None:
        root = selection.repository_root
        serialized_resolution = selection.to_dict()
    else:
        resolution = resolve_explicit_project_root(args.project_root)
        root = resolution.root
        serialized_resolution = resolution.to_dict()
    manifest = selection.manifest
    include: tuple[str, ...] = ()
    if manifest is not None and not isinstance(manifest, ManifestV2):
        include = tuple(manifest.task_inventory.include) if manifest.task_inventory else ()
    report = task_folder_counts(root, include)
    data = {
        "action": "query",
        "role": "task",
        "root_resolution": serialized_resolution,
        **report,
        "limitations": [
            (
                "A folder counts as adopted only when the manifest's task_inventory selects "
                "every file in it; version 2 manifests are not consulted for adoption here."
            ),
            (
                "States come from the first declaring source per file (frontmatter, body Status "
                "line, done/ folder); the sources column says which, and nothing is validated."
            ),
        ],
    }
    return CommandResult("passed", root, data, human=render_task_folders(report))


def _query_v2(args: argparse.Namespace, selection: DocumentSelection) -> CommandResult:
    scope = selection.selected_project
    if scope is None:
        raise AssertionError("manifest-v2 query selection did not resolve one project")
    root = _v2_repository_root(selection)
    report = document_query(
        root,
        scope.task_inventory,
        docs_root=scope.docs_root,
    )
    if args.compact:
        report = compact_document_query(
            report,
            scope.task_inventory.planning,
            filters=tuple(args.planning_filter),
            order_by=tuple(args.planning_order),
        )
    data = {
        "action": "query",
        "role": "task",
        "root_resolution": selection.to_dict(),
        "selected_project": scope.id,
        **{
            key: value
            for key, value in report.items()
            if key not in {"schema_version", "status", "root"}
        },
    }
    return CommandResult(
        report["status"],
        root,
        data,
        human=_render_inventory(report),
    )


def _working_directory() -> Path | None:
    """The invocation directory that anchors adopted-tree nearness, if it still exists."""
    try:
        return Path.cwd()
    except OSError:
        return None


def _synthetic_manifestless_policy(docs_root_rel: str, role: str) -> DocsCurrencyPolicy:
    """Task 0106: built-in defaults for one role, expressed against the selected docs root.

    Record roles allocate in their canonical subfolder; living/meta roles allocate
    FLAT in the docs root (document_id "role-NNNN"), mirroring the adopted
    convention where living/meta roles sit beside their catalog index.
    """
    if role in RECORD_ROLES:
        folder = _RECORD_ROLE_FOLDERS[role]
        index = f"{docs_root_rel}/{folder}/README.md"
        include = (f"{docs_root_rel}/{folder}/{_RECORD_ID_GLOB}",)
    else:
        index = f"{docs_root_rel}/catalog.md"
        include = (f"{docs_root_rel}/{_RECORD_ID_GLOB}",)
    return DocsCurrencyPolicy(
        roles=(
            DocumentRolePolicy(
                role,
                include,
                index,
                4,
                (),
                None,
                DocumentContractPolicy(1, role),
            ),
        )
    )


def _reject_nested_project_directory(directory: Path, root: Path, purpose: str) -> None:
    """Task 0106: refuse writes whose ancestry crosses into another project.

    Walks from the target directory up to (excluding) the explicit project root;
    a manifest anywhere in that ancestry means the write would land inside a
    nested project. Unrelated sibling manifests are not in the ancestry and do
    not block. No scan caps, no fail-open truncation; runs before any mutation.
    """
    current = directory.resolve()
    boundary = root.resolve()
    while current != boundary:
        if (current / "engineering.yaml").is_file():
            raise ValueError(
                f"{purpose} lies inside another project ({current}); manifestless "
                "authoring cannot write across a project boundary"
            )
        parent = current.parent
        if parent == current:
            break
        current = parent


def _handle_manifestless(args: argparse.Namespace, root_argument: str) -> CommandResult:
    """Task 0106: explicit --project-root + --docs-root authoring with built-in defaults.

    Authority reuses the existing resolver (manifest-optional 'roles' probe, non-
    mutating): an exact non-adopting v1 manifest is allowed and shadows ancestors;
    any exact v2 or ancestor v2 registry means adopted policy takes precedence and
    the explicit --docs-root selection conflicts; a malformed manifest surfaces its
    diagnostics and is never treated as absence.
    """
    authority = resolve_document_selection(root_argument, action="roles", project_id=None)
    manifest = authority.manifest
    if isinstance(manifest, ManifestV2):
        # ValueError (not TypeError) so app.py maps this to EXIT_INVALID_POLICY.
        # Name the ACTUAL registry manifest, not the requested child root.
        raise ValueError(  # noqa: TRY004
            f"--docs-root conflicts with the adopted manifest-v2 registry at "
            f"{manifest.path}; use --project <id> with the adopted registry instead"
        )
    if manifest is not None and manifest.docs.currency is not None:
        raise ValueError(
            f"--docs-root conflicts with adopted document policy at "
            f"{manifest.path}; omit --docs-root to author under the adopted policy"
        )

    if args.allocation_dir is not None or args.register:
        raise ValueError("--dir and --register need adopted document policy, not --docs-root")
    resolution = resolve_explicit_project_root(root_argument)
    root = resolution.root
    docs_root_request = Path(args.docs_root)
    docs_root = docs_root_request if docs_root_request.is_absolute() else root / docs_root_request
    containment = DocumentContainment.for_project_docs(root, docs_root)
    docs_root_resolved = containment.docs_root
    docs_root_rel = docs_root_resolved.relative_to(root).as_posix()

    if args.action == "new":
        if len(args.identifiers) != 1:
            raise ValueError("document new requires exactly one adopted role")
        role = args.identifiers[0]
        policy = _synthetic_manifestless_policy(docs_root_rel, role)
        allocation_directory = docs_root_resolved / _RECORD_ROLE_FOLDERS.get(role, "")
        _reject_nested_project_directory(
            allocation_directory,
            root,
            purpose=f"{role!r} allocation directory {allocation_directory}",
        )
        allocation = allocate_document(
            root,
            policy,
            role,
            title=args.title,
            summary=args.summary,
            docs_root=docs_root_resolved,
        )
        data = {
            "action": "new",
            "allocation": asdict(allocation),
            "adopted": False,
            "docs_root": str(docs_root_resolved),
            "defaults": "synthesized built-in role contract (unadopted)",
            "root_resolution": resolution.to_dict(),
            "limitations": [
                "Identity and dates are mechanical; ownership, scope, criteria, and evidence remain reviewed input.",
                "The new record still requires reviewed index registration where the adopted index demands it.",
                "Manifestless authoring writes no manifest and adopts no policy.",
            ],
        }
        return CommandResult(
            "passed",
            root,
            data,
            human=(
                f"Created {allocation.path} ({allocation.uid})\n"
                f"Manifestless mode: built-in defaults (unadopted); docs root: {docs_root_resolved}\n"
                "Review substantive placeholders; there is no adopted index to register in "
                "unless a manifest is adopted later."
            ),
        )

    # backfill
    if len(args.identifiers) != 1:
        raise ValueError("document backfill requires exactly one repository-relative path")
    candidate = Path(args.identifiers[0])
    if not candidate.is_absolute():
        candidate = root / candidate
    try:
        candidate_directory = candidate.resolve().parent
    except OSError as exc:
        raise ValueError(f"backfill target is unreachable: {exc}") from exc
    _reject_nested_project_directory(
        candidate_directory,
        root,
        purpose=f"backfill target {args.identifiers[0]!r}",
    )
    result = backfill_document(
        root,
        args.identifiers[0],
        role=args.role,
        title=args.title,
        summary=args.summary,
        status=args.status,
        owner=args.owner,
        policy=None,
        docs_root=docs_root_resolved,
    )
    data = {
        "action": "backfill",
        "document": asdict(result),
        "adopted": False,
        "docs_root": str(docs_root_resolved),
        "defaults": "synthesized built-in role contract (unadopted)",
        "root_resolution": resolution.to_dict(),
        "limitations": [
            "Only missing or derived v2 core metadata is minted; prose and review authority remain unchanged.",
            "Record-role documents get an engineering_document extension with legacy-unknown history; review it and the body contract.",
            "Manifestless authoring writes no manifest and adopts no policy.",
        ],
    }
    return CommandResult(
        "passed",
        root,
        data,
        human=(
            f"Backfilled {result.path} ({result.uid}); Markdown body bytes preserved.\n"
            f"Manifestless mode: built-in defaults (unadopted); docs root: {docs_root_resolved}"
        ),
    )


def handle(args: argparse.Namespace) -> CommandResult:
    """Dispatch one document verb; `new` and `backfill` also state the role's purpose."""
    result = _dispatch(args)
    if args.action in {"new", "backfill"} and result.status == "passed":
        return _with_role_purpose(result)
    if args.action == "roles" and isinstance(result.data.get("roles"), list):
        rows = [
            {**row, "purpose": role_purpose(str(row.get("role")))} if isinstance(row, dict) else row
            for row in result.data["roles"]
        ]
        return replace(result, data={**result.data, "roles": rows})
    return result


def _with_role_purpose(result: CommandResult) -> CommandResult:
    """Task 0033: say what the chosen role holds and never holds where the agent chose it."""
    record = result.data.get("allocation") or result.data.get("document") or {}
    role = str(record.get("role", ""))
    purpose = role_purpose(role)
    if not purpose:
        return result
    data = {**result.data, "role_purpose": purpose}
    human = result.human or ""
    human = f"{human.rstrip()}\n{role_purpose_lines(role)}" if human else role_purpose_lines(role)
    return replace(result, data=data, human=human)


def _dispatch(args: argparse.Namespace) -> CommandResult:
    # Task 0106: normalize an omitted --project-root to "." for every document verb
    # (parser sets the document default to None so explicitness is detectable), then
    # route the explicit docs-root write mode before any mutation.
    explicit_project_root = getattr(args, "project_root", None) is not None
    if not explicit_project_root:
        args.project_root = "."
    _validate_options(args)
    # Task 0012 (resume): --docs-root applies only to new/backfill; check it before the query
    # early return, which used to answer and silently ignore it.
    if getattr(args, "docs_root", None) is not None and args.action not in {
        "new",
        "backfill",
    }:
        raise ValueError("--docs-root requires 'document new' or 'document backfill'")
    if getattr(args, "all_folders", False) and args.action != "query":
        raise ValueError("--all-folders requires 'document query'")
    if args.action == "query":
        return _query(args)
    if (
        (args.action not in {"backfill", "list"} and args.role is not None)
        or args.compact
        or args.planning_filter
        or args.planning_order
    ):
        raise ValueError(
            "--role requires 'document query', 'document list', or 'document backfill'; "
            "--compact, --planning-filter, and --planning-order require 'document query'"
        )
    # Task 0106: the manifestless route runs AFTER the shared option checks above so
    # explicit mode preserves the same rejection semantics (e.g. --compact/--planning-*
    # on new/backfill are still rejected before any write; backfill --role stays valid).
    if getattr(args, "docs_root", None) is not None:
        if args.action not in {"new", "backfill"}:
            raise ValueError("--docs-root requires 'document new' or 'document backfill'")
        if not explicit_project_root:
            raise ValueError(
                "manifestless --docs-root authoring requires an explicit --project-root"
            )
        if getattr(args, "project", None) is not None:
            raise ValueError("--project conflicts with --docs-root; choose one selection")
        return _handle_manifestless(args, args.project_root)
    selection = resolve_document_selection(
        args.project_root,
        action=args.action,
        project_id=getattr(args, "project", None),
    )
    if isinstance(selection.manifest, ManifestV2):
        return _handle_v2(args, selection)
    # Task 0136: an adopted ancestor manifest anchors every legacy verb at its own
    # root; the manifestless exact-root fallback only applies when nothing resolved.
    if selection.manifest is not None:
        root = selection.repository_root
        manifest = selection.manifest
        root_resolution = selection.to_dict()
    else:
        resolution = resolve_explicit_project_root(args.project_root)
        root = resolution.root
        manifest = load_explicit_manifest(resolution, required=False)
        root_resolution = resolution.to_dict()
    adopted_roles = role_catalog(manifest.docs.currency) if manifest is not None else ()
    if args.action == "roles":
        if args.identifiers:
            raise ValueError("document roles does not accept identifiers")
        roles = adopted_roles or _builtin_role_catalog()
        adopted = bool(adopted_roles)
        return CommandResult(
            "passed",
            root,
            {
                "action": "roles",
                "adopted": adopted,
                "root_resolution": root_resolution,
                "count": len(roles),
                "roles": list(roles),
                "limitations": [
                    (
                        "Only explicitly adopted typed roles are listed."
                        if adopted
                        else "Built-in templates are retrieval aids; they are not adopted project policy."
                    ),
                    "A role/template declaration does not establish prose truth or approval.",
                ],
            },
            human=_render_roles(roles),
        )
    if args.action == "validate" and (manifest is None or manifest.docs.currency is None):
        if args.base is not None:
            raise ValueError("--base requires adopted docs.currency roles")
        docs_policy = manifest.docs if manifest is not None else DocsPolicy()
        paths = expand_markdown_paths(root, docs_policy.include or ("**/*.md",))
        scope, scope_errors = _validation_scope(root, args.identifiers, (), paths)
        findings = validate_documents(root, docs_policy, paths)
        public_findings = _scope_findings(
            [_public_finding(item) for item in findings], scope, scope_errors
        )
        return CommandResult(
            "failed" if public_findings else "passed",
            root,
            {
                "action": "validate",
                "adopted": False,
                "root_resolution": root_resolution,
                "roles": [],
                "findings": public_findings,
                "validation_scope": scope,
                "limitations": [
                    "Without docs.currency adoption, validation is limited to read-only Markdown/link structure.",
                    "Run documentation roles to retrieve templates before adopting typed roles.",
                ],
            },
            EXIT_CHECK_FAILED if public_findings else EXIT_OK,
            _scope_human(scope) + _render_findings(public_findings),
        )
    if manifest is None:
        load_explicit_manifest(resolution, required=True)
        raise AssertionError("required manifest loader did not fail")
    if manifest.docs.currency is None:
        role = args.identifiers[0] if args.action == "new" and args.identifiers else None
        raise _missing_doc_policy(root, role=role)
    roles = adopted_roles
    if args.action == "new" and args.identifiers:
        requested_role = args.identifiers[0]
        if not any(item["role"] == requested_role for item in roles):
            raise _missing_doc_policy(root, role=requested_role)
    if args.action == "backfill":
        if len(args.identifiers) != 1:
            raise ValueError("document backfill requires exactly one repository-relative path")
        result = backfill_document(
            root,
            args.identifiers[0],
            role=args.role,
            title=args.title,
            summary=args.summary,
            status=args.status,
            owner=args.owner,
            policy=manifest.docs.currency,
        )
        data = {
            "action": "backfill",
            "document": asdict(result),
            "limitations": [
                "Only missing or derived v2 core metadata is minted; prose and review authority remain unchanged.",
                "Record-role documents get an engineering_document extension with legacy-unknown history; review it and the body contract.",
            ],
        }
        return CommandResult(
            "passed",
            root,
            data,
            human=f"Backfilled {result.path} ({result.uid}); Markdown body bytes preserved.",
        )
    if args.action == "new":
        if len(args.identifiers) != 1:
            raise ValueError("document new requires exactly one adopted role")
        allocation = _allocate_naming_manifest(
            manifest.path,
            root,
            manifest.docs.currency,
            args.identifiers[0],
            title=args.title,
            summary=args.summary,
            anchor=_working_directory(),
            directory=args.allocation_dir,
        )
        data = {
            "action": "new",
            "allocation": asdict(allocation),
            "limitations": [
                "Identity and dates are mechanical; ownership, scope, criteria, and evidence remain reviewed input.",
                "The new record still requires reviewed index registration where the adopted index demands it.",
            ],
        }
        human = (
            f"Created {allocation.path} ({allocation.uid})\n"
            "Review substantive placeholders and register the record in its adopted index."
        )
        return _registered(args, root, manifest.docs.currency, allocation, data, human)
    if args.action == "validate":
        markdown_paths = expand_markdown_paths(root, manifest.docs.include or ("**/*.md",))
        scope, scope_errors = _validation_scope(
            root, args.identifiers, (manifest.docs.currency,), markdown_paths
        )
        changed_document_paths, changed_provenance = _changed_paths_provenance(root, args.base)
        if scope["mode"] == "paths" and changed_document_paths is not None:
            changed_document_paths = sorted(
                set(changed_document_paths) | set(scope["selected_paths"])
            )
        current_date = datetime.now(UTC).date().isoformat()
        # Task 0008: adopted roles must not switch off the Markdown structure and link checks
        # that unadopted validation runs over docs.include. They ratchet: Markdown under
        # docs.include that changed against the base (or the worktree) is checked; untouched
        # link debt stays with `documentation check`. Without a usable base, all are checked.
        if changed_document_paths is None:
            ratcheted_markdown = markdown_paths
        else:
            changed_markdown = {path.removeprefix("./") for path in changed_document_paths}
            ratcheted_markdown = tuple(path for path in markdown_paths if path in changed_markdown)
        findings = validate_documents(
            root,
            manifest.docs,
            ratcheted_markdown,
            changed_paths=changed_document_paths,
            rename_only_paths=frozenset(changed_provenance.get("rename_only") or ()),
            current_date=current_date,
            date_changed_paths=changed_provenance.get("worktree_paths"),
        )
        coverage = role_coverage(root, manifest.docs, markdown_paths)
        strict_coverage = bool(getattr(args, "strict_coverage", False))
        public_findings = _scope_findings(
            [
                *[_public_finding(item) for item in findings],
                *(untyped_findings(coverage) if strict_coverage else ()),
            ],
            scope,
            scope_errors,
        )
        blocking = [
            item for item in public_findings if item["severity"] == "error" or item["ci_blocking"]
        ]
        human = (
            f"Manifest: {manifest.path}\n"
            + _scope_human(scope)
            + _base_human(changed_provenance, public_findings)
            + _render_findings(public_findings)
            + render_coverage(coverage)
        )
        if changed_provenance["mode"] == "unavailable":
            status = "unavailable"
            exit_code = EXIT_UNAVAILABLE
            human = f"{_unavailable_human(changed_provenance)}\n{human}"
        else:
            status = (
                "failed"
                if blocking
                else (
                    "partial"
                    if public_findings or changed_provenance.get("base_fallback")
                    else "passed"
                )
            )
            exit_code = EXIT_CHECK_FAILED if blocking else EXIT_OK
        return CommandResult(
            status,
            root,
            {
                "action": "validate",
                "adopted": True,
                "manifest": str(manifest.path),
                "root_resolution": root_resolution,
                "roles": [role["role"] for role in roles],
                "findings": public_findings,
                "validation_scope": scope,
                "coverage": {**coverage, "strict": strict_coverage},
                "inherited_findings_count": sum(
                    not item["ci_blocking"] for item in public_findings
                ),
                "changed_paths": {
                    **changed_provenance,
                    "validation_date": current_date,
                },
                "limitations": [
                    "Validation proves recorded structure and internal lifecycle consistency only.",
                    "It does not prove prose truth, approval, evidence quality, or relationship completeness.",
                ],
            },
            exit_code,
            human,
        )
    document_index = load_document_index(root, manifest.docs.currency)
    if args.action == "list":
        if args.identifiers:
            raise ValueError("document list does not accept identifiers")
        report = list_documents(
            document_index,
            role=args.role,
            state=args.state,
            state_not=args.state_not,
        )
        data = {"action": "list", **report}
        return CommandResult(
            "partial" if document_index.scan.partial else "passed",
            root,
            data,
            human=_render_list(data),
        )
    if args.action == "show":
        if len(args.identifiers) != 1:
            raise ValueError("document show requires exactly one identifier")
        data = {
            "action": "show",
            **show_document(document_index, root, args.identifiers[0]),
        }
        return CommandResult(
            "partial" if document_index.scan.partial else "passed",
            root,
            data,
            human=_render_show(data),
        )
    scan = document_index.scan
    graph = build_document_graph(
        scan,
        validate_currency(root, manifest.docs.currency),
        graph_checks(manifest.checks, manifest.profiles, manifest.fitness),
    )
    graph_data = graph.to_dict()
    has_errors = any(item.severity == "error" for item in graph.findings)
    status = "failed" if has_errors else ("partial" if graph.partial else "passed")
    if args.action == "index":
        if args.identifiers:
            raise ValueError("document index does not accept identifiers")
        data = {
            "action": "index",
            "nodes": graph_data["nodes"],
            "findings": graph_data["findings"],
            "partial": graph.partial,
            "limits": graph_data["limits"],
            "cache": document_index.cache,
        }
    elif args.action == "graph":
        if args.identifiers:
            raise ValueError("document graph does not accept identifiers")
        data = {"action": "graph", "graph": graph_data, "cache": document_index.cache}
    elif args.action == "trace":
        data = {
            "action": "trace",
            "trace": trace_graph(
                graph,
                tuple(args.identifiers),
                direction=args.direction,
                max_depth=args.max_depth,
            ),
            "findings": graph_data["findings"],
            "limits": graph_data["limits"],
            "cache": document_index.cache,
        }
    else:
        if len(args.identifiers) != 1:
            raise ValueError("document explain requires exactly one identifier")
        data = {
            "action": "explain",
            "explanation": explain_graph_node(graph, args.identifiers[0]),
            "findings": graph_data["findings"],
            "limits": graph_data["limits"],
            "cache": document_index.cache,
        }
    return CommandResult(
        status,
        root,
        data,
        EXIT_CHECK_FAILED if has_errors else EXIT_OK,
        _render_graph(data),
    )


def _v2_catalog(selection: DocumentSelection) -> tuple[dict[str, Any], ...]:
    manifest = selection.manifest
    if not isinstance(manifest, ManifestV2):
        raise TypeError("manifest-v2 catalog received a legacy selection")
    scope = selection.selected_project
    if scope is None:
        raise AssertionError("manifest-v2 identity selection did not resolve one project")
    return (*role_catalog(scope.currency), *role_catalog(manifest.docs.currency))


def _v2_repository_root(selection: DocumentSelection) -> Path:
    manifest = selection.manifest
    if not isinstance(manifest, ManifestV2):
        raise TypeError("manifest-v2 root guard received a legacy selection")
    repository_root = selection.repository_root.resolve()
    manifest_root = manifest.path.parent.resolve()
    if repository_root != manifest_root:
        raise AssertionError("manifest-v2 capability root must remain the manifest repository root")
    return repository_root


def _tagged_public_finding(item: Any, project: str) -> dict[str, Any]:
    finding = _public_finding(item)
    finding["project"] = project
    return finding


def _dedupe_v2_findings(findings: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[tuple[object, ...]] = set()
    deduped = []
    for finding in findings:
        provenance = finding["provenance"]
        identity = (
            finding["project"],
            finding["id"],
            provenance["path"],
            provenance["line"],
            finding["message"],
        )
        if identity in seen:
            continue
        seen.add(identity)
        deduped.append(finding)
    return deduped


def _git_output(root: Path, *arguments: str) -> str:
    result = run_process(
        ("git", "-C", str(root), *arguments),
        root=root,
        timeout_seconds=10,
        max_output_bytes=65_536,
    )
    if result.status != "passed" or result.stdout_truncated or result.stderr_truncated:
        raise RuntimeError(
            result.stderr.decode(errors="replace").strip() or "Git base discovery failed"
        )
    return result.stdout.decode(errors="strict").strip()


def _base_context(root: Path, requested: str | None) -> dict[str, Any]:
    if requested is None:
        remote_defaults = _git_output(
            root, "for-each-ref", "--format=%(symref)", "refs/remotes"
        ).splitlines()
        candidates = sorted({value for value in remote_defaults if value})
        if not candidates:
            candidates = _git_output(
                root,
                "for-each-ref",
                "--format=%(refname)",
                "refs/heads/main",
                "refs/heads/master",
            ).splitlines()
        if len(candidates) != 1:
            return {
                "base_ref": None,
                "effective_base": None,
                "base_fallback": "strict-all-documents",
                "base_reason": "default branch unavailable or ambiguous; pass --base REF",
            }
        reference = candidates[0]
    else:
        reference = requested
    commit = _git_output(
        root, "rev-parse", "--verify", "--end-of-options", f"{reference}^{{commit}}"
    )
    effective = _git_output(root, "merge-base", "HEAD", commit) if requested is None else commit
    return {
        "base_ref": reference,
        "effective_base": effective,
        "base_fallback": None,
        "base_reason": None,
    }


def _base_human(provenance: dict[str, Any], findings: Sequence[dict[str, Any]]) -> str:
    inherited = sum(not item["ci_blocking"] for item in findings)
    if provenance.get("base_fallback"):
        return f"Validation base unavailable: {provenance['base_reason']}; fallback: {provenance['base_fallback']}.\n"
    if provenance.get("effective_base"):
        return f"Validation base: {provenance['base_ref']} ({provenance['effective_base']}); inherited findings: {inherited}.\n"
    return ""


def _changed_paths_provenance(
    root: Path, base: str | None = None
) -> tuple[list[str] | None, dict[str, Any]]:
    """Resolve changed paths once per validate path and describe the ratchet inputs.

    Task 0105: discovery failure is explicit — the report records an unavailable
    mode with the reason and the strict-legacy fallback policy instead of a silent
    all-clear. Task 0125 adds base-relative committed changes to the local worktree
    set. A missing default branch enforces all documents and reports that fallback.
    """
    worktree_paths: list[str] | None = None
    try:
        entries = _changed_entries(root)
        worktree_paths = sorted({path for path, _status in entries})
        context = _base_context(root, base)
        if context["effective_base"]:
            observed = discover_observation_root(root)
            git_root = observed.git_root
            if git_root is None:
                raise RuntimeError("Git base context is unavailable")
            prefix = root.resolve().relative_to(git_root.resolve()).as_posix()
            for item in git_changes(git_root, context["effective_base"]):
                path = item.path
                if prefix not in {"", "."}:
                    if not path.startswith(f"{prefix}/"):
                        continue
                    path = path[len(prefix) + 1 :]
                entries.append((path, item.status))
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        return None, {
            "mode": "unavailable",
            "paths": None,
            "count": None,
            "reason": str(exc) or type(exc).__name__,
            "policy": "strict-legacy-fallback",
            "worktree_paths": worktree_paths,
            "base_ref": base,
            "effective_base": None,
            "base_fallback": "strict-all-documents",
            "base_reason": str(exc),
        }
    paths = [path for path, _status in entries]
    unique = sorted({path.removeprefix("./") for path in paths if path})
    return (None if context["base_fallback"] else paths), {
        "mode": "listed",
        "paths": unique,
        "count": len(unique),
        "rename_only": sorted(_rename_only(entries)),
        "reason": None,
        "policy": "base-and-current-worktree"
        if context["effective_base"]
        else "strict-all-documents",
        "worktree_paths": worktree_paths,
        **context,
    }


def _unavailable_human(provenance: dict[str, Any]) -> str:
    return (
        f"Changed-path discovery unavailable: {provenance['reason']}\n"
        "Strict legacy fallback applied; this result is not a clean pass."
    )


def _registered_project_identities(
    root: Path, manifest: ManifestV2, current_date: str
) -> frozenset[str]:
    """Task 0016: `project:<id>` and `project:<id>/<role>/<record-id>` for every registered
    project, so a record may link to a record of a sibling project."""
    identities: set[str] = set()
    for scope in manifest.document_projects.projects:
        scan = scan_typed_documents(
            root,
            scope.currency,
            current_date=current_date,
            containment=DocumentContainment.for_scope(root, scope),
        )
        identities |= project_identities(
            scope.id,
            (f"{record.metadata['role']}:{record.metadata['id']}" for record in scan.records),
        )
    return frozenset(identities)


def _validate_v2(args: argparse.Namespace, selection: DocumentSelection) -> CommandResult:
    manifest = selection.manifest
    if not isinstance(manifest, ManifestV2):
        raise TypeError("manifest-v2 validation received a legacy selection")
    root = _v2_repository_root(selection)
    changed_document_paths, changed_provenance = _changed_paths_provenance(root, args.base)
    current_date = datetime.now(UTC).date().isoformat()

    markdown_policy = DocsPolicy(
        include=manifest.docs.include,
        required_headings=manifest.docs.required_headings,
        forbid_legacy_links=manifest.docs.forbid_legacy_links,
    )
    paths = expand_markdown_paths(root, markdown_policy.include or ("**/*.md",))
    validation_scope, scope_errors = _validation_scope(
        root,
        args.identifiers,
        (manifest.docs.currency, *(project.currency for project in selection.projects)),
        paths,
    )
    if validation_scope["mode"] == "paths" and changed_document_paths is not None:
        changed_document_paths = sorted(
            set(changed_document_paths) | set(validation_scope["selected_paths"])
        )
    tagged = [
        _tagged_public_finding(item, "global")
        for item in validate_documents(
            root,
            markdown_policy,
            paths,
            changed_paths=changed_document_paths,
            rename_only_paths=frozenset(changed_provenance.get("rename_only") or ()),
            current_date=current_date,
            date_changed_paths=changed_provenance.get("worktree_paths"),
        )
    ]

    global_containment = DocumentContainment.for_global(root)
    global_scan = scan_typed_documents(
        root,
        manifest.docs.currency,
        changed_paths=changed_provenance.get("worktree_paths") or (),
        rename_only_paths=frozenset(changed_provenance.get("rename_only") or ()),
        current_date=current_date,
        containment=global_containment,
    )
    tagged.extend(
        _tagged_public_finding(item, "global")
        for item in validate_adopted_documents(
            root,
            manifest.docs.currency,
            changed_paths=changed_document_paths,
            rename_only_paths=frozenset(changed_provenance.get("rename_only") or ()),
            current_date=current_date,
            containment=global_containment,
            typed_scan=global_scan,
        )
    )
    global_identities = frozenset(
        f"{record.metadata['role']}:{record.metadata['id']}"
        for record in global_scan.records
        if record.metadata.get("role") in GENERIC_ROLES
    ) | _registered_project_identities(root, manifest, current_date)

    for scope in selection.projects:
        containment = DocumentContainment.for_scope(root, scope)
        scan = scan_typed_documents(
            root,
            scope.currency,
            changed_paths=changed_provenance.get("worktree_paths") or (),
            rename_only_paths=frozenset(changed_provenance.get("rename_only") or ()),
            current_date=current_date,
            containment=containment,
            extra_known_identities=global_identities,
        )
        tagged.extend(
            _tagged_public_finding(item, scope.id)
            for item in validate_adopted_documents(
                root,
                scope.currency,
                changed_paths=changed_document_paths,
                rename_only_paths=frozenset(changed_provenance.get("rename_only") or ()),
                current_date=current_date,
                containment=containment,
                extra_known_identities=global_identities,
                typed_scan=scan,
            )
        )

    public_findings = _scope_findings(_dedupe_v2_findings(tagged), validation_scope, scope_errors)
    blocking = [
        item for item in public_findings if item["severity"] == "error" or item["ci_blocking"]
    ]
    role_names = []
    for scope in selection.projects:
        role_names.extend(item["role"] for item in role_catalog(scope.currency))
    role_names.extend(item["role"] for item in role_catalog(manifest.docs.currency))
    roles = list(dict.fromkeys(role_names))
    human = (
        _scope_human(validation_scope)
        + _base_human(changed_provenance, public_findings)
        + _render_findings(public_findings)
    )
    if changed_provenance["mode"] == "unavailable":
        status = "unavailable"
        exit_code = EXIT_UNAVAILABLE
        human = f"{_unavailable_human(changed_provenance)}\n{human}"
    else:
        status = (
            "failed"
            if blocking
            else (
                "partial"
                if public_findings or changed_provenance.get("base_fallback")
                else "passed"
            )
        )
        exit_code = EXIT_CHECK_FAILED if blocking else EXIT_OK
    return CommandResult(
        status,
        root,
        {
            "action": "validate",
            "adopted": True,
            "root_resolution": selection.to_dict(),
            "selected_project": (
                None if selection.selected_project is None else selection.selected_project.id
            ),
            "roles": roles,
            "findings": public_findings,
            "validation_scope": validation_scope,
            "inherited_findings_count": sum(not item["ci_blocking"] for item in public_findings),
            "changed_paths": {
                **changed_provenance,
                "validation_date": current_date,
            },
            "limitations": [
                "Validation proves recorded structure and internal lifecycle consistency only.",
                "It does not prove prose truth, approval, evidence quality, or relationship completeness.",
            ],
        },
        exit_code,
        human,
    )


def _registered(
    args: argparse.Namespace,
    root: Path,
    policy: Any,
    allocation: Any,
    data: dict[str, Any],
    human: str,
) -> CommandResult:
    """Task 0021: with --register, append the new record's index row (else unchanged output)."""
    if not args.register:
        return CommandResult("passed", root, data, human=human)
    line = register_in_index(root, policy, allocation)
    data["registered"] = {"line": line} if line is not None else None
    if line is None:
        human = (
            f"Created {allocation.path} ({allocation.uid})\n"
            "The index has no record row to model; register the record in its adopted index."
        )
    else:
        human = (
            f"Created {allocation.path} ({allocation.uid}) and added its index row at line "
            f"{line}\nReview substantive placeholders and the new index row."
        )
    return CommandResult("passed", root, data, human=human)


def _allocate_naming_manifest(manifest_path: Path, *args: Any, **kwargs: Any) -> Any:
    """Task 0025: a refusal over an unadopted nearer tree names the manifest that was resolved."""
    try:
        return allocate_document(*args, **kwargs)
    except UnadoptedTreeError as exc:
        raise UnadoptedTreeError(
            f"{exc} Resolved manifest: {manifest_path}. To adopt the nearer tree, give it its own "
            "engineering.yaml or register it as a manifest-v2 project "
            "(see documentation-structure.md, 'Adopt a per-skill dev/docs tree in a monorepo')."
        ) from exc


def _handle_v2(args: argparse.Namespace, selection: DocumentSelection) -> CommandResult:
    if args.action == "validate":
        return _validate_v2(args, selection)
    manifest = selection.manifest
    if not isinstance(manifest, ManifestV2):
        raise TypeError("manifest-v2 handler received a legacy selection")
    scope = selection.selected_project
    if scope is None:
        raise AssertionError("manifest-v2 identity selection did not resolve one project")
    root = _v2_repository_root(selection)
    roles = _v2_catalog(selection)
    if args.action == "roles":
        if args.identifiers:
            raise ValueError("document roles does not accept identifiers")
        return CommandResult(
            "passed",
            root,
            {
                "action": "roles",
                "adopted": True,
                "root_resolution": selection.to_dict(),
                "selected_project": scope.id,
                "count": len(roles),
                "roles": list(roles),
                "limitations": [
                    "Only explicitly adopted typed roles are listed.",
                    "A role/template declaration does not establish prose truth or approval.",
                ],
            },
            human=_render_roles(roles),
        )
    if args.action == "new" and args.identifiers:
        requested_role = args.identifiers[0]
        if not any(item["role"] == requested_role for item in roles):
            raise _missing_doc_policy(root, role=requested_role)
    if args.action == "backfill":
        if len(args.identifiers) != 1:
            raise ValueError("document backfill requires exactly one repository-relative path")
        result = backfill_document(
            root,
            args.identifiers[0],
            role=args.role,
            title=args.title,
            summary=args.summary,
            status=args.status,
            owner=args.owner,
            policy=scope.currency,
            docs_root=scope.docs_root,
        )
        return CommandResult(
            "passed",
            root,
            {
                "action": "backfill",
                "selected_project": scope.id,
                "document": asdict(result),
                "limitations": [
                    "Only missing or derived v2 core metadata is minted; prose and review authority remain unchanged.",
                    "Record-role documents get an engineering_document extension with legacy-unknown history; review it and the body contract.",
                ],
            },
            human=f"Backfilled {result.path} ({result.uid}); Markdown body bytes preserved.",
        )
    if args.action == "new":
        if len(args.identifiers) != 1:
            raise ValueError("document new requires exactly one adopted role")
        # Task 0025: an explicit --project names the tree; cwd proximity no longer overrides it.
        explicit_project = getattr(args, "project", None) is not None
        allocation = _allocate_naming_manifest(
            manifest.path,
            root,
            scope.currency,
            args.identifiers[0],
            title=args.title,
            summary=args.summary,
            docs_root=scope.docs_root,
            anchor=None if explicit_project else _working_directory(),
            directory=args.allocation_dir,
        )
        data = {
            "action": "new",
            "selected_project": scope.id,
            "allocation": asdict(allocation),
            "limitations": [
                "Identity and dates are mechanical; ownership, scope, criteria, and evidence remain reviewed input.",
                "The new record still requires reviewed index registration where the adopted index demands it.",
            ],
        }
        human = (
            f"Created {allocation.path} ({allocation.uid})\n"
            "Review substantive placeholders and register the record in its adopted index."
        )
        return _registered(args, root, scope.currency, allocation, data, human)

    document_index = load_document_index(
        root,
        scope.currency,
        docs_root=scope.docs_root,
        workspace_root=scope.root,
        project_id=scope.id,
    )
    if args.action == "list":
        if args.identifiers:
            raise ValueError("document list does not accept identifiers")
        report = list_documents(
            document_index,
            role=args.role,
            state=args.state,
            state_not=args.state_not,
        )
        data = {"action": "list", "selected_project": scope.id, **report}
        return CommandResult(
            "partial" if document_index.scan.partial else "passed",
            root,
            data,
            human=_render_list(data),
        )
    if args.action == "show":
        if len(args.identifiers) != 1:
            raise ValueError("document show requires exactly one identifier")
        data = {
            "action": "show",
            "selected_project": scope.id,
            **show_document(
                document_index,
                root,
                args.identifiers[0],
                docs_root=scope.docs_root,
            ),
        }
        return CommandResult(
            "partial" if document_index.scan.partial else "passed",
            root,
            data,
            human=_render_show(data),
        )
    scan = document_index.scan
    graph = build_document_graph(
        scan,
        validate_currency(root, scope.currency, docs_root=scope.docs_root),
        graph_checks(manifest.checks, manifest.profiles, manifest.fitness),
    )
    graph_data = graph.to_dict()
    has_errors = any(item.severity == "error" for item in graph.findings)
    status = "failed" if has_errors else ("partial" if graph.partial else "passed")
    if args.action == "index":
        if args.identifiers:
            raise ValueError("document index does not accept identifiers")
        data = {
            "action": "index",
            "selected_project": scope.id,
            "nodes": graph_data["nodes"],
            "findings": graph_data["findings"],
            "partial": graph.partial,
            "limits": graph_data["limits"],
            "cache": document_index.cache,
        }
    elif args.action == "graph":
        if args.identifiers:
            raise ValueError("document graph does not accept identifiers")
        data = {
            "action": "graph",
            "selected_project": scope.id,
            "graph": graph_data,
            "cache": document_index.cache,
        }
    elif args.action == "trace":
        data = {
            "action": "trace",
            "selected_project": scope.id,
            "trace": trace_graph(
                graph,
                tuple(args.identifiers),
                direction=args.direction,
                max_depth=args.max_depth,
            ),
            "findings": graph_data["findings"],
            "limits": graph_data["limits"],
            "cache": document_index.cache,
        }
    else:
        if len(args.identifiers) != 1:
            raise ValueError("document explain requires exactly one identifier")
        data = {
            "action": "explain",
            "selected_project": scope.id,
            "explanation": explain_graph_node(graph, args.identifiers[0]),
            "findings": graph_data["findings"],
            "limits": graph_data["limits"],
            "cache": document_index.cache,
        }
    return CommandResult(
        status,
        root,
        data,
        EXIT_CHECK_FAILED if has_errors else EXIT_OK,
        _render_graph(data),
    )


_REFERENCES = (
    "knowledge/documentation-structure.md",
    "knowledge/documentation-structure.md#role-purposes (what each role holds and never holds)",
    "docs/adr/0008-decompose-software-engineering-into-three-skills.md (portfolio)",
)
_PREREQUISITES = ("an adopted engineering.yaml docs.currency role contract",)
_LIMITATIONS = ("valid metadata does not prove prose truth, approval, or evidence quality",)
_DO_NOT_USE = (
    "grading prose truth",
    "generating ownership, approval, criteria, or evidence",
)
_VERBS: dict[str, tuple[str, str, str, tuple[str, ...], tuple[str, ...]]] = {
    "roles": (
        "list the built-in record roles and their template contracts",
        "Record roles",
        "List the role contracts a project can adopt, with states, sections and templates.",
        (
            "choosing which typed roles a project adopts",
            "choosing a role for a piece of writing: read Role purposes; a role that is not adopted is adopted or replaced by a task, never filled with another role",
        ),
        ("documentation roles --json",),
    ),
    "validate": (
        "validate adopted records against their metadata, lifecycle and currency contracts",
        "Record validation",
        (
            "Validate typed records, indexes, currency and links; ratchet against a Git ref with "
            "--base. Role selectors and docs.include take ordered `!pattern` exclusions (GitWildMatch)."
        ),
        (
            "document identity or currentness must be checked before continuation",
            "a change must leave every governed record valid",
        ),
        ("documentation validate --json", "documentation validate --base main --json"),
    ),
    "new": (
        "allocate one new record from its role template",
        "Record allocation",
        "Allocate the next identifier, dates and template for one new record without overwriting.",
        (
            "a new task, ADR, research note, lesson, handoff, plan or audit is needed",
            "choosing a role for a piece of writing: read Role purposes; a role that is not adopted is adopted or replaced by a task, never filled with another role",
        ),
        ("documentation new ROLE --title TITLE --json",),
    ),
    "backfill": (
        "atomically add reviewed frontmatter to one existing document",
        "Frontmatter backfill",
        "Replace one document's frontmatter atomically while preserving its body bytes.",
        ("an existing document needs the queryable core or a role extension",),
        ("documentation backfill PATH --role ROLE --title TITLE --summary SUMMARY --json",),
    ),
    "query": (
        "query the task and handoff inventory, optionally as compact ready/blocked buckets",
        "Record query",
        "Project task and handoff inventory, with dependency-aware compact buckets.",
        ("task state and dependency readiness must be reconstructed without writes",),
        ("documentation query --role task --compact --json",),
    ),
    "list": (
        "list records across roles from the cached index",
        "Record list",
        "List records by role and lifecycle state from the cached document index.",
        ("finding records by role or state",),
        ("documentation list --role ROLE --state STATE --json",),
    ),
    "show": (
        "show one record's metadata and sections from the cached index",
        "Record show",
        "Show one record by identifier with metadata, sections and selection provenance.",
        ("reading one record's metadata before its body",),
        ("documentation show IDENTIFIER --json",),
    ),
    "index": (
        "rebuild or report the cached document index",
        "Document index",
        "Build the cached cross-role index under .engineering/document-index-v1.json.",
        ("the cached index must be refreshed or inspected",),
        ("documentation index --json",),
    ),
    "graph": (
        "project the record relationship graph",
        "Record graph",
        "Project bounded nodes and edges between records, checks and fitness declarations.",
        ("relationships between records must be reviewed",),
        ("documentation graph --json",),
    ),
    "trace": (
        "trace one record's relationships inbound, outbound or both",
        "Record trace",
        "Traverse relationships from one record with direction and depth bounds.",
        ("the decisions, tasks or evidence linked to one record are needed",),
        ("documentation trace IDENTIFIER --json",),
    ),
    "explain": (
        "explain one record's graph node, or list and explain this CLI's capabilities",
        "Record and capability explanations",
        (
            "Explain a record's node and edges; with no identifier or command.* identifiers, "
            "list or explain the CLI's own capabilities."
        ),
        (
            "a record's relationships must be explained",
            "deciding which documentation command to run",
        ),
        ("documentation explain IDENTIFIER --json", "documentation explain"),
    ),
}
DOCUMENT_VERBS = tuple(_VERBS)
_CATALOG_PREFIX = "command."


def _configure_verb(verb: str):
    def configure_verb(parser: argparse.ArgumentParser) -> None:
        configure_options(parser)
        if verb == "explain":
            parser.add_argument(
                "--kind",
                choices=("command",),
                help="with no record identifier: filter the capability catalog by kind",
            )
        parser.set_defaults(action=verb)

    return configure_verb


def _normalize_explanation(item: Explanation) -> Explanation:
    """Keep legacy scalar fields atomic instead of iterating their characters."""
    fields = (
        "use_when",
        "do_not_use_when",
        "prerequisites",
        "evidence",
        "limitations",
        "next_commands",
        "references",
    )
    normalized = {
        field: (value,) if isinstance(value := getattr(item, field), str) else tuple(value)
        for field in fields
    }
    return replace(item, **normalized)


def _handle_explain(args: argparse.Namespace) -> CommandResult:
    """`explain` with no identifier, or only command.* identifiers, is the capability catalog."""
    identifiers = tuple(args.identifiers)
    if identifiers and not all(item.startswith(_CATALOG_PREFIX) for item in identifiers):
        return handle(args)
    selected = tuple(
        _normalize_explanation(item)
        for item in args._explanation_selector(identifiers, kind=args.kind)
    )
    detailed = bool(identifiers)
    return CommandResult(
        "passed",
        None,
        {
            "mode": "detail" if detailed else "list",
            "count": len(selected),
            "capabilities": [item.to_dict() for item in selected],
        },
        human=args._explanation_renderer(selected, detailed=detailed),
    )


SPECS = tuple(
    CommandSpec(
        verb,
        help_text,
        _configure_verb(verb),
        _handle_explain if verb == "explain" else handle,
        explanation(
            verb,
            title,
            purpose,
            use_when,
            _DO_NOT_USE,
            prerequisites=_PREREQUISITES,
            effects=DOCUMENT_AUTHORING,
            evidence=(
                "stable findings with path/line provenance, rationale, repair, and CI semantics",
                "versioned JSON with explicit scope",
            ),
            limitations=_LIMITATIONS,
            next_commands=next_commands,
            references=_REFERENCES,
        ),
    )
    for verb, (help_text, title, purpose, use_when, next_commands) in _VERBS.items()
)
