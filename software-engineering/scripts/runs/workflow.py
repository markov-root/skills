"""Adopted start/finish workflow orchestration independent of CLI presentation."""

from __future__ import annotations

import hashlib
import os
import re
import shlex
import subprocess
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from ..policy.manifest import Check, Manifest, ManifestError, ReviewerDeclaration
from ..policy.project_root import load_explicit_manifest, resolve_explicit_project_root
from ..project.classifier import Change, classify_changes, git_commit
from ..project.discovery import Project
from ..reviewers.semantic import build_review_packet, run_review
from ..verification.checks import CheckResult, inspect_check_executable, run_check
from ..verification.fitness import Selection, select_affected
from .baseline import (
    BaselineIdentity,
    BaselineRecord,
    CheckRecord,
    ToolIdentity,
    incompatibilities,
    manifest_digest,
    read_baseline,
    record_digest,
    tool_identities_digest,
)
from .evidence import compare
from .evidence import to_json as evidence_json
from .git_state import (
    _git_root,
    _head_advance,
    _head_recovery_commands,
    _project_changes,
    _replacement_start_command,
    _repository_state,
)
from .lifecycle import (
    LATE_APPLICABLE_REASON,
    AuthorityRecord,
    ChangeFact,
    CheckPlan,
    ClassificationFact,
    EvidenceFact,
    FinishRecord,
    LifecycleError,
    ReviewPlan,
    StartRecord,
    ValidationFact,
    finish_reasons,
    read_finish,
    read_start,
    start_digest,
    write_finish,
    write_start_bundle,
)
from .rendering import render_finish, render_start
from .scope import (
    _authority,
    _authority_changes,
    _declared_changes,
    _selection_plan,
    _validate_requested_paths,
    _within_declared_scope,
)
from .validations import _finish_validations


@dataclass(frozen=True)
class WorkflowResult:
    status: str
    root: Path
    data: dict[str, Any]
    human: str | None = None


def _result_status(results: Sequence[CheckResult]) -> str:
    statuses = {result.status for result in results}
    if statuses & {"failed", "timed_out"}:
        return "failed"
    if "unavailable" in statuses:
        return "unavailable"
    return "passed"


def _check_records(results: Sequence[CheckResult]) -> tuple[CheckRecord, ...]:
    return tuple(
        CheckRecord(
            result.name,
            result.status,
            result.exit_code,
            round(result.duration_seconds * 1000),
            result.stdout + result.stderr,
        )
        for result in results
    )


def _identity(
    root: Path,
    manifest: Manifest,
    profile: str,
    tools: Sequence[ToolIdentity],
    *,
    repository_state: tuple[str | None, str],
) -> BaselineIdentity:
    commit, dirty_fingerprint = repository_state
    return BaselineIdentity(
        str(root.resolve()),
        commit,
        dirty_fingerprint,
        manifest_digest(manifest.raw),
        profile,
        "engineering/0.1.0",
        tool_identities_digest(tools),
    )


def _tool_identities_for_checks(checks: Sequence[Check], root: Path) -> tuple[ToolIdentity, ...]:
    tools: list[ToolIdentity] = []
    for check in checks:
        identity = inspect_check_executable(check, root)
        tools.append(
            ToolIdentity(
                check=check.name,
                executable=identity.executable,
                resolved_executable=identity.resolved_executable,
                executable_sha256=identity.executable_sha256,
                version_command=identity.version_command,
                version_status=identity.version_status,
                version_output=identity.version_output,
            )
        )
    return tuple(tools)


def _recovery_code(value: str) -> str:
    if not re.fullmatch(r"[a-z][a-z0-9._-]{0,79}", value):
        raise ValueError(
            f"invalid manual recovery code {value!r}; use a non-sensitive lowercase identifier"
        )
    return value


def _ancestor_manifest_root(root: Path) -> Path | None:
    for parent in root.parents:
        if (parent / "engineering.yaml").is_file():
            return parent
    return None


def _exact_project(start: str | Path) -> tuple[Path, Manifest, Project, dict[str, object]]:
    resolution = resolve_explicit_project_root(start)
    if not resolution.requested_has_manifest:
        ancestor = _ancestor_manifest_root(resolution.root)
        if ancestor is not None:
            raise ManifestError(
                [
                    (
                        f"no engineering.yaml at the exact root {resolution.root}; "
                        f"the adopted project root is {ancestor}. start and finish require the "
                        f"exact root, so rerun with `--project-root {shlex.quote(str(ancestor))}`"
                    )
                ]
            )
    manifest = load_explicit_manifest(resolution, required=True)
    assert manifest is not None
    project = Project(resolution.root, manifest.path, _git_root(resolution.root))
    return resolution.root, manifest, project, resolution.to_dict()


def start_run(
    start: str | Path,
    *,
    intent: str,
    paths: Sequence[str] = (),
    run_id: str | None = None,
    global_agents: str | Path | None = None,
) -> WorkflowResult:
    if not intent.strip():
        raise ValueError("intent must not be empty")
    root, manifest, project, root_resolution = _exact_project(start)
    requested_paths = _validate_requested_paths(paths, manifest.artifact_roots)
    authority = _authority(project, global_agents)
    try:
        preexisting = (
            _project_changes(root, manifest.artifact_roots) if project.git_root is not None else ()
        )
    except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
        return WorkflowResult("unavailable", root, {"reason": str(exc)})
    known_paths = {item.path for item in preexisting}
    prospective = tuple(
        Change(path, "intent") for path in requested_paths if path not in known_paths
    )
    scoped_preexisting = _declared_changes(preexisting, requested_paths)
    classifications = classify_changes(
        (*scoped_preexisting, *prospective),
        manifest.classifiers,
        manifest.approval_required,
    )
    approvals = tuple(
        dict.fromkeys(item.category for item in classifications if item.approval_required)
    )
    affected_paths = requested_paths or tuple(item.path for item in preexisting)
    check_selections, fitness_plans = _selection_plan(manifest, root, affected_paths)
    selected_checks = tuple(
        manifest.checks[name] for name in manifest.checks if check_selections[name].selected
    )
    try:
        repository_state = _repository_state(root, manifest.artifact_roots)
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        return WorkflowResult("unavailable", root, {"reason": str(exc)})
    tools = _tool_identities_for_checks(selected_checks, root)
    identity = _identity(root, manifest, "start", tools, repository_state=repository_state)
    results = tuple(run_check(check, root) for check in selected_checks)
    result_by_name = {result.name: result for result in results}
    baseline_checks: list[CheckRecord] = []
    check_plans: list[CheckPlan] = []
    for name in manifest.checks:
        selection = check_selections[name]
        record = (
            _check_records((result_by_name[name],))[0]
            if selection.selected
            else CheckRecord(name, "not_applicable", None, 0, "")
        )
        baseline_checks.append(record)
        check_plans.append(CheckPlan(name, selection.selected, selection.reason, record.status))
    baseline = BaselineRecord(identity, tuple(baseline_checks), tools)
    selected_run_id = run_id or hashlib.sha256(os.urandom(32)).hexdigest()[:16]
    start_record = StartRecord(
        run_id=selected_run_id,
        intent=intent.strip(),
        requested_paths=requested_paths,
        authority=authority,
        baseline_digest=record_digest(baseline),
        preexisting_changes=tuple(
            ChangeFact(item.path, item.status, item.old_path) for item in preexisting
        ),
        classifications=tuple(
            ClassificationFact(
                item.category,
                item.path,
                item.rule,
                item.evidence,
                item.approval_required,
            )
            for item in classifications
        ),
        approvals_required=approvals,
        checks=tuple(check_plans),
        fitness=fitness_plans,
        next_command=f"engineering finish {selected_run_id}",
    )
    baseline_path, start_path = write_start_bundle(root, selected_run_id, baseline, start_record)
    status = "approval_required" if approvals else _result_status(results)
    return WorkflowResult(
        status,
        root,
        {
            "run_id": selected_run_id,
            "root_resolution": root_resolution,
            "baseline": baseline_path.relative_to(root).as_posix(),
            "start": start_path.relative_to(root).as_posix(),
            "record": asdict(start_record),
            "results": [result.to_dict() for result in results],
        },
        render_start(start_record, root),
    )


def _reviewer_blocking(declaration: ReviewerDeclaration) -> tuple[bool, str]:
    if not declaration.blocking:
        return False, "advisory project policy"
    if declaration.exception_expires is not None:
        expires = date.fromisoformat(declaration.exception_expires)
        if expires >= datetime.now(UTC).date():
            return False, (
                f"blocking exception through {expires.isoformat()}: {declaration.exception_reason}"
            )
    return True, f"blocking project policy owned by {declaration.owner}"


def _validate_run_id(run_id: str) -> None:
    if (
        not run_id
        or run_id in {".", ".."}
        or any(character in run_id for character in ("/", "\\", "\x00"))
    ):
        raise LifecycleError("invalid run id")


def _read_run(root: Path, run_id: str) -> tuple[Path, BaselineRecord, StartRecord]:
    """The sealed baseline and start record of one run, checked against each other."""
    run_directory = root / ".engineering" / "runs" / run_id
    if not run_directory.is_dir():
        raise LifecycleError(f"start run does not exist: {run_id}")
    baseline = read_baseline(run_directory / "baseline.json")
    start_record = read_start(run_directory / "start.json")
    if start_record.run_id != run_id:
        raise LifecycleError("start record run id does not match target")
    if start_record.baseline_digest != record_digest(baseline):
        raise LifecycleError("start record does not bind the stored baseline")
    return run_directory, baseline, start_record


def _incompatible_result(
    root: Path,
    run_id: str,
    root_resolution: dict[str, object],
    fields: list[str],
    detail: dict[str, Any],
    recovery: list[str],
    explanation: tuple[str, ...],
) -> WorkflowResult:
    """A finish that cannot compare against its baseline, with the commands that recover it."""
    return WorkflowResult(
        "incompatible",
        root,
        {
            "run_id": run_id,
            "root_resolution": root_resolution,
            "incompatible_fields": fields,
            **detail,
            "next_commands": recovery,
        },
        "\n".join(
            (
                f"Traversal root: `{root}`",
                *explanation,
                *(f"- `{command}`" for command in recovery),
            )
        ),
    )


def _run_selected_checks(
    manifest: Manifest,
    check_selections: dict[str, Selection],
    selected_checks: Sequence[Check],
    root: Path,
) -> tuple[tuple[CheckResult, ...], list[CheckRecord], list[CheckPlan]]:
    results = tuple(run_check(check, root) for check in selected_checks)
    result_by_name = {item.name: item for item in results}
    final_checks: list[CheckRecord] = []
    check_plans: list[CheckPlan] = []
    for name in manifest.checks:
        selection = check_selections[name]
        check_record = (
            _check_records((result_by_name[name],))[0]
            if selection.selected
            else CheckRecord(name, "not_applicable", None, 0, "")
        )
        final_checks.append(check_record)
        check_plans.append(
            CheckPlan(name, selection.selected, selection.reason, check_record.status)
        )
    return results, final_checks, check_plans


def _mark_late_applicable(
    check_plans: list[CheckPlan],
    final_checks: list[CheckRecord],
    final_selections: dict[str, Selection],
) -> list[str]:
    """Checks that became applicable only after the verification subprocesses ran."""
    late_applicable: list[str] = []
    for index, plan in enumerate(check_plans):
        if not plan.selected and final_selections[plan.name].selected:
            late_applicable.append(plan.name)
            final_checks[index] = CheckRecord(plan.name, "skipped", None, 0, "")
            check_plans[index] = CheckPlan(
                plan.name,
                False,
                LATE_APPLICABLE_REASON,
                "skipped",
            )
    return late_applicable


_INCLUDED_REVIEW_EVIDENCE = (
    "stated intent and requested paths",
    "final changed paths and deterministic classifications",
    "declared check, fitness, and validation evidence",
    "candidate completion claims and assumptions",
    "repository files available in an isolated copy except declared exclusions",
)
_OMITTED_REVIEW_EVIDENCE = (
    "hidden reasoning traces",
    "production runtime state and traces not present in the repository",
    "credentials and paths declared sensitive or forbidden by project policy",
)


def _run_reviews(
    manifest: Manifest,
    root: Path,
    start_record: StartRecord,
    final_paths: Sequence[str],
    relevant_changes: Sequence[Change],
    classifications: Sequence[Any],
    review_evidence: dict[str, Any],
    *,
    full: bool,
) -> tuple[list[Any], list[ReviewPlan]]:
    """Run every adopted semantic reviewer profile the final paths select."""
    reviewer_declarations = tuple(manifest.reviewers.values())
    reviewer_selections = {
        item.check: item
        for item in select_affected(
            final_paths,
            {item.name: item.applies_to for item in reviewer_declarations},
            full=full,
        )
    }
    review_results = []
    review_plans: list[ReviewPlan] = []
    excluded_review_paths = tuple(
        dict.fromkeys((*manifest.paths.sensitive, *manifest.paths.forbidden))
    )
    for declaration in reviewer_declarations:
        selection = reviewer_selections[declaration.name]
        effective_blocking, policy_reason = _reviewer_blocking(declaration)
        for profile in declaration.profiles:
            if not selection.selected:
                review_plans.append(
                    ReviewPlan(
                        declaration.name,
                        profile,
                        False,
                        selection.reason,
                        "not_applicable",
                        effective_blocking,
                        declaration.owner,
                    )
                )
                continue
            packet = build_review_packet(
                profile,
                intent=start_record.intent,
                requested_paths=start_record.requested_paths,
                actual_changes=tuple(asdict(item) for item in relevant_changes),
                classifications=tuple(asdict(item) for item in classifications),
                evidence=review_evidence,
                included_evidence=_INCLUDED_REVIEW_EVIDENCE,
                omitted_evidence=_OMITTED_REVIEW_EVIDENCE,
            )
            result = run_review(
                declaration,
                root,
                profile,
                packet,
                excluded_patterns=excluded_review_paths,
            )
            review_results.append(result)
            outcome = (
                f"{result.status}; verdict={result.verdict}; {policy_reason}"
                if result.verdict is not None
                else f"{result.status}; {result.reason}; {policy_reason}"
            )
            review_plans.append(
                ReviewPlan(
                    declaration.name,
                    profile,
                    True,
                    outcome,
                    result.status,
                    effective_blocking,
                    declaration.owner,
                )
            )
    return review_results, review_plans


def _residual_risks(
    *,
    unexpected_paths: Sequence[str],
    scope_expansions: Sequence[str],
    approvals: Sequence[str],
    validations: Sequence[ValidationFact],
    late_applicable: Sequence[str],
    review_results: Sequence[Any],
    final_checks: Sequence[CheckRecord],
) -> tuple[list[str], tuple[str, ...]]:
    """The finish record's residual risks, plus the reviews that need a human."""
    residual_risks: list[str] = [
        "Deterministic checks do not establish semantic or system-level correctness."
    ]
    if unexpected_paths:
        residual_risks.append(
            f"Unexpected changed paths require review: {', '.join(unexpected_paths)}"
        )
    if scope_expansions:
        residual_risks.append(f"Change classifications expanded: {', '.join(scope_expansions)}")
    if approvals:
        residual_risks.append(f"Outstanding approvals: {', '.join(approvals)}")
    if validations:
        residual_risks.append(f"Documentation/generated validation findings: {len(validations)}")
    if late_applicable:
        residual_risks.append(
            "Checks became applicable after verification and were not run: "
            f"{', '.join(late_applicable)}"
        )
    unhealthy_reviews = tuple(
        f"{item.reviewer}/{item.profile}"
        for item in review_results
        if item.status != "completed" or item.verdict in {"concern", "incomplete"} or item.findings
    )
    if unhealthy_reviews:
        residual_risks.append(
            "Semantic review findings or unknowns require human review: "
            f"{', '.join(unhealthy_reviews)}"
        )
    if review_results:
        residual_risks.append(
            "Semantic review records examined evidence and unknowns; a no-finding verdict does not "
            "prove correctness."
        )
    failed_states = tuple(
        item.name for item in final_checks if item.status in {"failed", "timed_out", "unavailable"}
    )
    if failed_states:
        residual_risks.append(f"Checks not passing: {', '.join(failed_states)}")
    return residual_risks, unhealthy_reviews


def _finish_status(
    *,
    approvals: Sequence[str],
    results: Sequence[CheckResult],
    validations: Sequence[ValidationFact],
    unexpected_paths: Sequence[str],
    scope_expansions: Sequence[str],
    late_applicable: Sequence[str],
    review_plans: Sequence[ReviewPlan],
    review_results: Sequence[Any],
    unhealthy_reviews: Sequence[str],
) -> str:
    result_status = _result_status(results)
    blocking_review_failure = any(
        plan.blocking
        and plan.selected
        and (
            plan.status != "completed"
            or next(
                item.verdict
                for item in review_results
                if item.reviewer == plan.reviewer and item.profile == plan.profile
            )
            != "pass"
        )
        for plan in review_plans
    )
    if approvals:
        return "approval_required"
    if (
        result_status == "failed"
        or validations
        or unexpected_paths
        or scope_expansions
        or late_applicable
        or blocking_review_failure
    ):
        return "failed"
    if result_status == "unavailable":
        return "unavailable"
    if unhealthy_reviews:
        return "passed_with_advisories"
    return "passed"


def _outcome(status: str, record: FinishRecord) -> dict[str, Any]:
    """Machine-readable finish status with the reasons it did not pass (empty when passed)."""
    return {"status": status, "reasons": [asdict(item) for item in finish_reasons(record)]}


def _sealed_outcome(final: Path) -> tuple[dict[str, Any], tuple[str, ...]]:
    """Why a sealed run ended as it did, re-derived from its final.json for a re-query."""
    try:
        record = read_finish(final)
    except (LifecycleError, OSError, ValueError, KeyError, TypeError):
        return {}, ()
    reasons = finish_reasons(record)
    detail = {"sealed_reasons": [asdict(item) for item in reasons]}
    lines = tuple(f"- Sealed with: {item.code} ({item.detail})" for item in reasons)
    return detail, lines


def _sealed_or_drifted(
    root: Path,
    run_id: str,
    root_resolution: dict[str, object],
    project: Project,
    run_directory: Path,
    baseline: BaselineRecord,
    start_record: StartRecord,
    global_agents: str | Path | None,
) -> tuple[WorkflowResult | None, tuple[AuthorityRecord, ...], tuple[str, ...]]:
    """Refuse a sealed run or one whose authority drifted; otherwise return current authority."""
    if (run_directory / "final.json").exists():
        sealed_detail, sealed_lines = _sealed_outcome(run_directory / "final.json")
        refusal = _incompatible_result(
            root,
            run_id,
            root_resolution,
            ["final"],
            sealed_detail,
            [_replacement_start_command(root, start_record)],
            (
                "A finish record already exists for this run; the run is sealed.",
                *sealed_lines,
                "Review it, then start a replacement run:",
            ),
        )
        return refusal, (), ()
    sealed_global = next(
        (item.path for item in start_record.authority if item.kind == "global"),
        None,
    )
    current_authority = _authority(project, global_agents or sealed_global, refuse_drift=False)
    authority_changes = _authority_changes(start_record.authority, current_authority)
    if not authority_changes:
        return None, current_authority, authority_changes
    head = {
        "baseline_commit": baseline.identity.commit,
        "current_commit": git_commit(root),
        "declared_path_changes": [],
    }
    refusal = _incompatible_result(
        root,
        run_id,
        root_resolution,
        ["authority"],
        {"authority_changes": list(authority_changes)},
        _head_recovery_commands(root, start_record, head),
        (
            "Authority changed after this run started.",
            "Review the authority drift, then start a replacement run:",
        ),
    )
    return refusal, current_authority, authority_changes


def _head_compatibility(
    root: Path,
    manifest: Manifest,
    baseline: BaselineRecord,
    start_record: StartRecord,
    tools: Sequence[ToolIdentity],
    repository_state: tuple[str | None, str],
) -> tuple[dict[str, Any], list[str]]:
    """The HEAD-advance verdict and the baseline fields the current state is incompatible with."""
    baseline_tool_names = {item.check for item in baseline.tools}
    compatibility_identity = _identity(
        root,
        manifest,
        baseline.identity.profile,
        tuple(item for item in tools if item.check in baseline_tool_names),
        repository_state=repository_state,
    )
    head_advance = _head_advance(
        root,
        baseline.identity.commit,
        compatibility_identity.commit,
        start_record.requested_paths,
        manifest.artifact_roots,
    )
    incompatible = list(incompatibilities(baseline.identity, compatibility_identity))
    if "commit" in incompatible and head_advance["status"] == "benign":
        incompatible.remove("commit")
    elif "commit" in incompatible and head_advance["status"] == "conflict":
        incompatible[incompatible.index("commit")] = "declared_paths"
    return head_advance, incompatible


def _unexpected_changes(
    all_final_changes: Sequence[Change], start_record: StartRecord
) -> tuple[Change, ...]:
    preexisting_paths = {item.path for item in start_record.preexisting_changes}
    requested_paths = start_record.requested_paths
    # Task 0123: omitting --paths declares whole-project scope, so no change is unexpected.
    return tuple(
        item
        for item in all_final_changes
        if item.path not in preexisting_paths
        and bool(requested_paths)
        and not _within_declared_scope(item.path, requested_paths)
    )


def _evidence_facts(evidence_items: Sequence[Any]) -> tuple[EvidenceFact, ...]:
    return tuple(
        EvidenceFact(
            item.name,
            item.classification,
            item.baseline.status if item.baseline else None,
            item.final.status if item.final else None,
        )
        for item in evidence_items
    )


def _scope_expansions(classifications: Sequence[Any], start_record: StartRecord) -> tuple[str, ...]:
    """Change classifications the final state has that the start record did not."""
    start_classifications = {(item.category, item.path) for item in start_record.classifications}
    return tuple(
        sorted(
            f"{item.category}:{item.path}"
            for item in classifications
            if (item.category, item.path) not in start_classifications
        )
    )


def _claims_and_assumptions(
    results: Sequence[CheckResult],
    final_checks: Sequence[CheckRecord],
    evidence_facts: Sequence[EvidenceFact],
    start_record: StartRecord,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    passed = sum(item.status == "passed" for item in final_checks)
    claims = (
        f"Executed {len(results)} selected declared checks; {passed} passed.",
        f"Compared {len(evidence_facts)} declared check states with the immutable baseline.",
        "Validated only the declared deterministic surfaces recorded in this artifact.",
    )
    assumptions = (
        (
            "Requested paths define intended scope; pre-existing changes are preserved separately."
            if start_record.requested_paths
            else "No requested paths were declared; the whole project is the declared scope."
        ),
    )
    return claims, assumptions


def finish_run(
    start: str | Path,
    run_id: str,
    *,
    full: bool = False,
    global_agents: str | Path | None = None,
    manual_recovery: Sequence[str] = (),
) -> WorkflowResult:
    _validate_run_id(run_id)
    root, manifest, project, root_resolution = _exact_project(start)
    run_directory, baseline, start_record = _read_run(root, run_id)
    refusal, current_authority, authority_changes = _sealed_or_drifted(
        root, run_id, root_resolution, project, run_directory, baseline, start_record, global_agents
    )
    if refusal is not None:
        return refusal
    try:
        all_actual_changes = (
            _project_changes(root, manifest.artifact_roots) if project.git_root is not None else ()
        )
    except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
        return WorkflowResult("unavailable", root, {"reason": str(exc)})
    actual_changes = _declared_changes(all_actual_changes, start_record.requested_paths)
    actual_paths = tuple(item.path for item in actual_changes)
    check_selections, fitness_plans = _selection_plan(manifest, root, actual_paths, full=full)
    for plan in start_record.checks:
        if plan.selected and not check_selections[plan.name].selected:
            check_selections[plan.name] = Selection(
                plan.name, True, "selected by the immutable start contract"
            )
    selected_checks = tuple(
        manifest.checks[name] for name in manifest.checks if check_selections[name].selected
    )
    try:
        repository_state = _repository_state(root, manifest.artifact_roots)
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        return WorkflowResult("unavailable", root, {"reason": str(exc)})
    tools = _tool_identities_for_checks(selected_checks, root)
    head_advance, incompatible = _head_compatibility(
        root, manifest, baseline, start_record, tools, repository_state
    )
    if incompatible:
        return _incompatible_result(
            root,
            run_id,
            root_resolution,
            list(dict.fromkeys(incompatible)),
            {"head_advance": head_advance},
            _head_recovery_commands(root, start_record, head_advance),
            (
                "The run overlaps a concurrent committed change in its declared paths.",
                "Inspect/reconcile that change, then start a replacement run:",
            ),
        )
    results, final_checks, check_plans = _run_selected_checks(
        manifest, check_selections, selected_checks, root
    )
    try:
        all_final_changes = (
            _project_changes(root, manifest.artifact_roots) if project.git_root is not None else ()
        )
    except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
        return WorkflowResult("unavailable", root, {"reason": str(exc)})
    final_changes = _declared_changes(all_final_changes, start_record.requested_paths)
    final_paths = tuple(item.path for item in final_changes)
    unexpected_changes = _unexpected_changes(all_final_changes, start_record)
    relevant_changes = tuple(dict.fromkeys((*final_changes, *unexpected_changes)))
    final_selections, final_fitness_plans = _selection_plan(
        manifest, root, tuple(item.path for item in relevant_changes), full=full
    )
    late_applicable = _mark_late_applicable(check_plans, final_checks, final_selections)
    fitness_plans = tuple(
        final_plan if final_plan.selected and not initial_plan.selected else initial_plan
        for initial_plan, final_plan in zip(fitness_plans, final_fitness_plans, strict=True)
    )
    classifications = classify_changes(
        relevant_changes, manifest.classifiers, manifest.approval_required
    )
    approvals = tuple(
        dict.fromkeys(item.category for item in classifications if item.approval_required)
    )
    validations = _finish_validations(root, manifest, final_paths, full=full)
    try:
        final_repository_state = _repository_state(root, manifest.artifact_roots)
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        return WorkflowResult("unavailable", root, {"reason": str(exc)})
    final_identity = _identity(
        root, manifest, "start", tools, repository_state=final_repository_state
    )
    evidence_items = compare(baseline.checks, final_checks)
    evidence_facts = _evidence_facts(evidence_items)
    unexpected_paths = tuple(sorted(item.path for item in unexpected_changes))
    scope_expansions = _scope_expansions(classifications, start_record)
    claims, assumptions = _claims_and_assumptions(
        results, final_checks, evidence_facts, start_record
    )
    manual_recovery_steps = tuple(dict.fromkeys(_recovery_code(value) for value in manual_recovery))
    review_results, review_plans = _run_reviews(
        manifest,
        root,
        start_record,
        final_paths,
        relevant_changes,
        classifications,
        {
            "checks": [asdict(item) for item in final_checks],
            "fitness": [asdict(item) for item in fitness_plans],
            "comparisons": [asdict(item) for item in evidence_facts],
            "validations": [asdict(item) for item in validations],
            "claims": list(claims),
            "assumptions": list(assumptions),
        },
        full=full,
    )
    residual_risks, unhealthy_reviews = _residual_risks(
        unexpected_paths=unexpected_paths,
        scope_expansions=scope_expansions,
        approvals=approvals,
        validations=validations,
        late_applicable=late_applicable,
        review_results=review_results,
        final_checks=final_checks,
    )
    finish_record = FinishRecord(
        run_id=run_id,
        baseline_digest=record_digest(baseline),
        start_digest=start_digest(start_record),
        identity=final_identity,
        checks=tuple(final_checks),
        tools=tools,
        authority=current_authority,
        authority_changes=authority_changes,
        actual_changes=tuple(
            ChangeFact(item.path, item.status, item.old_path) for item in relevant_changes
        ),
        classifications=tuple(
            ClassificationFact(
                item.category,
                item.path,
                item.rule,
                item.evidence,
                item.approval_required,
            )
            for item in classifications
        ),
        approvals_required=approvals,
        unexpected_paths=unexpected_paths,
        scope_expansions=scope_expansions,
        check_plans=tuple(check_plans),
        fitness=fitness_plans,
        evidence=evidence_facts,
        validations=validations,
        capability_plans=(),
        capabilities=(),
        review_plans=tuple(review_plans),
        reviews=tuple(review_results),
        claims=claims,
        checks_not_run=tuple(
            f"{item.name}: {item.reason}" for item in check_plans if not item.selected
        ),
        preexisting_failures=tuple(
            item.name
            for item in baseline.checks
            if item.status in {"failed", "timed_out", "unavailable"}
        ),
        manual_recovery_steps=manual_recovery_steps,
        assumptions=assumptions,
        residual_risks=tuple(residual_risks),
    )
    final_path = write_finish(root, run_id, finish_record)
    status = _finish_status(
        approvals=approvals,
        results=results,
        validations=validations,
        unexpected_paths=unexpected_paths,
        scope_expansions=scope_expansions,
        late_applicable=late_applicable,
        review_plans=review_plans,
        review_results=review_results,
        unhealthy_reviews=unhealthy_reviews,
    )
    return WorkflowResult(
        status,
        root,
        {
            "run_id": run_id,
            "root_resolution": root_resolution,
            "head_advance": head_advance,
            "final": final_path.relative_to(root).as_posix(),
            "record": asdict(finish_record),
            "summary": evidence_json(evidence_items)["summary"],
            "outcome": _outcome(status, finish_record),
        },
        render_finish(finish_record, root, status),
    )
