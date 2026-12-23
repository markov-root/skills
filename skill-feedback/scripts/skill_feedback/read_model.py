"""Body-free metadata projections; the read-layer facade.

read_model keeps the public projections of parsed notes (``metadata_view``,
``metadata_views``, ``reconcile_disposition_status``) and re-exports every name
callers import from it. The parts never import this facade (task 0054):

- read_entries: the parsed-note layer (``SkillEntriesOnce``, ``_parse_entries``,
  ``authoritative_entries``);
- read_body: body isolation, the sealed-read privacy boundary (``body_handle_for``,
  ``inspect_body``, ``inspect_bodies``);
- read_delivery: delivery planning and authorisation (``authorize_delivery``);
- read_tasks: task follow-through (``TaskStatusResolver``, ``task_portfolio``);
- read_inspect: doctor's storage inspection (``_inspect_*``);
- read_stats and read_evaluation: the statistics and evaluation builders.

Task 0090 split the first five out of this module.
"""

from __future__ import annotations


from .read_common import (
    _latest_dispositions,
    _reconcile_entries,
)
from .read_evaluation import (
    DECISION_ESTIMATOR_POLICY_VERSION as DECISION_ESTIMATOR_POLICY_VERSION,
    DECISION_PROFILE_VERSION as DECISION_PROFILE_VERSION,
    DEFAULT_TARGET_POLICY as DEFAULT_TARGET_POLICY,
    ESTIMATORS as ESTIMATORS,
    EVALUATION_MANIFEST_VERSION as EVALUATION_MANIFEST_VERSION,
    READINESS_POLICY_VERSION as READINESS_POLICY_VERSION,
    STRATUM_CONTRACT_VERSION as STRATUM_CONTRACT_VERSION,
    TARGET_POLICIES as TARGET_POLICIES,
    build_decision_strata as build_decision_strata,
    build_estimator_evaluation as build_estimator_evaluation,
    build_evaluation_manifest as build_evaluation_manifest,
    build_readiness as build_readiness,
    evaluate_promotion as evaluate_promotion,
    load_decision_profile as load_decision_profile,
)
from .read_stats import (
    COMPARISON_READINESS_POLICY_VERSION as COMPARISON_READINESS_POLICY_VERSION,
    OBSERVATION_KINDS as OBSERVATION_KINDS,
    OUTCOMES as OUTCOMES,
    build_activation_receipts as build_activation_receipts,
    build_closeout as build_closeout,
    build_stats as build_stats,
)
from .read_body import (
    _BODY_HANDLE_LOCATORS as _BODY_HANDLE_LOCATORS,
    _PATH_ENV_KEYS as _PATH_ENV_KEYS,
    _body_directories as _body_directories,
    _body_record as _body_record,
    _body_records as _body_records,
    _environment_path as _environment_path,
    _render_isolated as _render_isolated,
    _unique_body as _unique_body,
    body_handle_for as body_handle_for,
    inspect_bodies as inspect_bodies,
    inspect_body as inspect_body,
)
from .read_delivery import (
    _delivery_plan_for_skill as _delivery_plan_for_skill,
    _env_records as _env_records,
    _locate_record as _locate_record,
    authorize_delivery as authorize_delivery,
)
from .read_entries import (
    SkillEntriesOnce,
    _curated_entry as _curated_entry,
    _delivery_states as _delivery_states,
    _iter_feedback_files as _iter_feedback_files,
    _parse_entries as _parse_entries,
    _parse_entries_unlocked as _parse_entries_unlocked,
    authoritative_entries as authoritative_entries,
)
from .read_inspect import (
    _EVENT_TYPE_LABEL as _EVENT_TYPE_LABEL,
    _inspect_event_ledger as _inspect_event_ledger,
    _inspect_note_storage as _inspect_note_storage,
    _inspect_qualitative_privacy as _inspect_qualitative_privacy,
)
from .read_tasks import (
    ACTED_UPON_STATUSES as ACTED_UPON_STATUSES,
    TASK_DONE_STATUSES as TASK_DONE_STATUSES,
    _FRONTMATTER_STATUS as _FRONTMATTER_STATUS,
    _SAFE_TASK_REF as _SAFE_TASK_REF,
    _TASK_NUMBER_REF as _TASK_NUMBER_REF,
    _TASK_PATH_REF as _TASK_PATH_REF,
    TaskStatusResolver,
    task_portfolio as task_portfolio,
)
from .inventory import (
    _version_order,
    feedback_dir as feedback_dir,
    known_skills,
)
from .model import (
    BodyHandle as BodyHandle,
    BodyInspectionRequest as BodyInspectionRequest,
    BodyInspectionUnavailable as BodyInspectionUnavailable,
    DELIVERY_STATES as DELIVERY_STATES,
    FeedbackError,
    UnknownEventType as UnknownEventType,
    MetadataView,
    QUALITATIVE_PRIVACY_SCANNER_VERSION as QUALITATIVE_PRIVACY_SCANNER_VERSION,
    ScopedBodyInput as ScopedBodyInput,
    DeliveryBlocked as DeliveryBlocked,
    PromotionAuthorization as PromotionAuthorization,
)
from .storage import (
    FEEDBACK_HOME as FEEDBACK_HOME,
    EventLedger as EventLedger,
    LedgerIndex as LedgerIndex,
    LedgerIndexOnce as LedgerIndexOnce,
    resolve_feedback_home as resolve_feedback_home,
    valid_line_cache as valid_line_cache,
)


GROUP_DIMENSIONS = (
    "skill",
    "origin",
    "source",
    "feature",
    "version",
    "task-class",
    "requested-router",
    "requested-provider",
    "requested-model",
    "requested-effort",
    "actual-router",
    "actual-provider",
    "actual-model",
    "actual-effort",
    "day",
)


def reconcile_disposition_status(
    events: list[dict], *, parsed: SkillEntriesOnce | None = None
) -> list[dict]:
    """Flag any feedback whose editable sidecar status is a closed/verified state
    (`resolved`/`preserve`) not backed by a matching latest ledger disposition
    (ADR 0019 D7).

    The append-only ledger is authoritative; `.status.json` is a rebuildable cache.
    The C2 triage commit writes the sidecar under the notes lock and appends the
    ledger event after releasing it (to avoid nesting the event lock), so a torn
    two-phase commit -- or an out-of-band sidecar edit -- can leave the sidecar
    asserting a closure the ledger does not back. Diagnostics are content-free
    (feedback id, skill, and enum statuses only) and typed (task 0045)."""
    latest = _latest_dispositions(events)
    diagnostics: list[dict] = []
    if parsed is None:
        parsed = SkillEntriesOnce()
    for skill in known_skills():
        try:
            entries = parsed.get(skill, locked=False)
        except (FeedbackError, OSError):
            continue
        for entry in entries:
            status = entry.get("status")
            if status not in ("resolved", "preserve"):
                continue
            disposition = latest.get(entry["id"])
            ledger_status = (
                disposition["payload"].get("status") if disposition else None
            )
            if ledger_status != status:
                diagnostics.append(
                    {
                        "code": "sidecar_status_unbacked",
                        "severity": "error",
                        "id": entry["id"],
                        "field": "status",
                        "skill": skill,
                        "message": (
                            f"feedback {entry['id']} ({skill}) sidecar status "
                            f"{status!r} is not backed by the ledger "
                            f"(ledger latest: {ledger_status!r})"
                        ),
                    }
                )
    return diagnostics


def _actor_type_for_source(source: str | None) -> str:
    if source in {"explicit_user", "observed_user"}:
        return "user"
    if source == "automation":
        return "automation"
    return "agent"


def metadata_view(
    entry: dict,
    authority: dict | None = None,
    *,
    tasks: TaskStatusResolver | None = None,
) -> MetadataView:
    """Project an internal parsed entry onto the body-free public contract."""
    authority = authority or {}
    source = authority.get("source", entry.get("source"))
    payload = authority.get("payload") or {}
    signal = payload.get("signal") or entry.get("signal") or "mixed"
    actor_type = entry.get("_actor_type") or (authority.get("actor") or {}).get("type")
    actor_type = actor_type or _actor_type_for_source(source)
    review_state = "reviewed" if entry.get("privacy_reviewed") else "unreviewed"
    source_summary = " · ".join(
        (
            f"source-class={source or 'unknown'}",
            f"signal={signal}",
            f"actor-type={actor_type}",
            f"review-state={review_state}",
        )
    )
    follow_through = (tasks or TaskStatusResolver()).fields(entry)
    return MetadataView(
        id=entry["id"],
        skill=entry["skill"],
        date=entry["date"],
        time=entry["time"],
        kind=entry["kind"],
        status=entry["status"],
        feature=entry.get("feature"),
        source_summary=source_summary,
        integrity=entry.get("_integrity", "unverified"),
        status_conflict=entry.get("_status_conflict"),
        author=entry.get("author", "unknown"),
        session=entry.get("session"),
        invocation_id=entry.get("invocation_id"),
        signal=signal,
        source=source,
        impact=entry.get("impact"),
        outcome=entry.get("outcome"),
        privacy_reviewed=bool(entry.get("privacy_reviewed")),
        updated=entry.get("updated"),
        delivery=entry["delivery"],
        delivery_conflict=bool(entry.get("delivery_conflict")),
        entry_sha256=entry["entry_sha256"],
        note_sha256=entry["note_sha256"],
        task=follow_through["task"],
        task_status=follow_through["task_status"],
        task_status_reason=follow_through["task_status_reason"],
        acted_upon=follow_through["acted_upon"],
        skill_version=entry.get("skill_version"),
        artifact_copy=entry.get("artifact_copy"),
        installed_version=entry.get("installed_version"),
        installed_stale=_installed_stale(
            entry.get("skill_version"), entry.get("installed_version")
        ),
        recorder=entry.get("recorder"),
        upstream=_upstream_link(entry),
    )


def _upstream_link(entry: dict) -> str | None:
    value = (entry.get("links") or {}).get("upstream")
    return value if isinstance(value, str) and value else None


def _installed_stale(source: str | None, installed: str | None) -> bool | None:
    """True when a separate installed copy is older than the recorded source."""
    newer, older = _version_order(source), _version_order(installed)
    if newer is None or older is None:
        return None
    return older < newer


def metadata_views(
    entries: list[dict], *, tasks: TaskStatusResolver | None = None
) -> list[dict]:
    """Serialize entries without retaining a path to body-bearing values."""
    if not all(entry.get("_authority_reconciled") for entry in entries):
        entries, _, _, _ = _reconcile_entries(entries)
    tasks = tasks or TaskStatusResolver()
    return [metadata_view(entry, tasks=tasks).to_dict() for entry in entries]
