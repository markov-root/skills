"""Administrative command handlers: doctor, export, delete, retention."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .crosscheck import (
    rating_contradictions,
)
from .features import (
    undeclared_feature_diagnostics,
)
from .inventory import (
    _path_is_writable,
    feedback_dir,
)
from .model import (
    EVENT_SCHEMA_VERSION,
    IntegrityConflict,
    FeedbackError,
    _new_id,
    _utc_now,
    _validate_event,
)
from .privacy import (
    _likely_secret_fields,
)
from .read_model import (
    SkillEntriesOnce,
    _inspect_event_ledger,
    _inspect_note_storage,
    _inspect_qualitative_privacy,
    _migrate_note_sessions,
    reconcile_disposition_status,
)
from .storage import (
    FEEDBACK_HOME,
    LOCK_BACKEND,
    SHARED_LOCKS,
    STORE_HINT,
    _ensure_private_directory,
    _write_json_atomic,
    LedgerIndexOnce,
    _feedback_home_source,
    _restrict_mode,
    lock_probe,
    _default_privacy_config,
    _event_lock_path,
    _event_path,
    _file_lock,
    _notes_lock_path,
    _privacy_config_path,
    _private_mode,
    _read_events,
    _read_events_unlocked,
    _read_privacy_config,
    _session_key_lock_path,
    _session_key_path,
    _write_events_unlocked,
    _write_privacy_config,
)
from .cmd_common import (
    _event_filters,
    _filter_summary,
    _has_event_selector,
    _select_events,
    _stored_session_id,
)


def _write_export(path: Path, content: str, *, force: bool) -> None:
    path = path.expanduser().resolve()
    if path.exists() and not force:
        raise FeedbackError(f"export target exists: {path}; pass --force to replace it")
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, raw_temp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temp = Path(raw_temp)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        temp.chmod(0o600)
        os.replace(temp, path)
        path.chmod(0o600)
    finally:
        if temp.exists():
            temp.unlink()


def cmd_export(args: argparse.Namespace) -> int:
    filters = _event_filters(args)
    events = _select_events(_read_events(), filters)
    if args.format == "json":
        content = json.dumps(
            {
                "version": EVENT_SCHEMA_VERSION,
                "count": len(events),
                "filters": _filter_summary(filters),
                "events": events,
            },
            indent=2,
        )
        content += "\n"
    else:
        content = "".join(
            json.dumps(event, separators=(",", ":"), sort_keys=True) + "\n"
            for event in events
        )
    if args.out:
        target = Path(args.out)
        _write_export(target, content, force=args.force)
        result = {
            "version": EVENT_SCHEMA_VERSION,
            "count": len(events),
            "file": str(target.expanduser().resolve()),
            "format": args.format,
            "filters": _filter_summary(filters),
        }
        print(
            json.dumps(result, indent=2)
            if args.json
            else f"exported {len(events)} event(s) -> {result['file']}"
        )
    else:
        sys.stdout.write(content)
    return 0


def _deletion_plan(events: list[dict], filters: dict) -> dict:
    selected = _select_events(events, filters)
    return {
        "version": EVENT_SCHEMA_VERSION,
        "matched": len(selected),
        "retained": len(events) - len(selected),
        "filters": _filter_summary(filters),
        "sample_event_ids": [event["event_id"] for event in selected[:20]],
    }


def _apply_event_deletion(
    filters: dict, *, deletion_reason: str = "targeted_delete"
) -> tuple[dict, Path]:
    with _file_lock(_event_lock_path(), private=True):
        events = _read_events_unlocked(keep_unknown=True)
        selected = _select_events(events, filters)
        if deletion_reason == "retention":
            # Tombstones are content-free retention evidence, not retained content;
            # expiring them would erase the only signal that historical windows were
            # censored and could make old manifests appear valid again.
            selected = [
                event
                for event in selected
                if event.get("event_type") != "observation.tombstoned"
            ]
        selected_ids = {event["event_id"] for event in selected}
        retained = [event for event in events if event["event_id"] not in selected_ids]
        expiring = [
            event
            for event in selected
            if event.get("event_type") == "observation.recorded"
        ]
        existing_versions = [
            (event.get("payload") or {}).get("corpus_version")
            for event in events
            if event.get("event_type") == "observation.tombstoned"
        ]
        corpus_version = max(
            (
                version
                for version in existing_versions
                if isinstance(version, int) and not isinstance(version, bool)
            ),
            default=1,
        )
        tombstones = [
            _tombstone_event(
                origin,
                corpus_version + offset + 1,
                deletion_reason=deletion_reason,
            )
            for offset, origin in enumerate(expiring)
        ]
        plan = {
            "version": EVENT_SCHEMA_VERSION,
            "matched": len(selected_ids),
            "retained": len(retained),
            "tombstones_emitted": len(tombstones),
            "filters": _filter_summary(filters),
            "sample_event_ids": sorted(selected_ids)[:20],
            "applied": True,
        }
        path = (
            _write_events_unlocked([*retained, *tombstones])
            if selected_ids
            else _event_path()
        )
    return plan, path


def cmd_delete(args: argparse.Namespace) -> int:
    if not _has_event_selector(args):
        raise FeedbackError("delete requires at least one selector")
    filters = _event_filters(args)
    if args.apply:
        plan, path = _apply_event_deletion(filters)
    else:
        plan = _deletion_plan(_read_events(), filters)
        plan["applied"] = False
        plan["tombstones_emitted"] = 0
        path = _event_path()
    plan["event_file"] = str(path)
    if args.json:
        print(json.dumps(plan, indent=2))
    elif args.apply:
        print(f"deleted {plan['matched']} event(s); retained {plan['retained']}")
    else:
        print(
            f"would delete {plan['matched']} event(s); retained {plan['retained']}. "
            "Pass --apply to execute."
        )
    return 0


def _tombstone_event(
    origin: dict, corpus_version: int, *, deletion_reason: str = "retention"
) -> dict:
    """Build content-free deletion evidence without reconstructing note content.

    The opaque prior IDs/digest preserve doctor linkage; the prior class/timestamp
    support aggregate censoring, and corpus_version monotonically versions the
    retained evidence (ADR 0017 R5 / ADR 0022 D7).
    """
    payload = origin.get("payload") or {}
    event = {
        "schema_version": EVENT_SCHEMA_VERSION,
        "event_type": "observation.tombstoned",
        "event_id": _new_id("evt"),
        "occurred_at": _utc_now(),
        "skill": origin.get("skill"),
        "actor": origin.get("actor"),
        "source": origin.get("source"),
        "invocation_id": None,
        "tags": [],
        "privacy": {"content_included": False, "redacted": False},
        "payload": {
            "feedback_id": payload.get("feedback_id"),
            "prior_event_id": origin.get("event_id"),
            "prior_note_sha256": payload.get("note_sha256"),
            "prior_event_type": origin.get("event_type"),
            "prior_occurred_at": origin.get("occurred_at"),
            "deletion_reason": deletion_reason,
            "corpus_version": corpus_version,
        },
    }
    _validate_event(event)
    return event


def _retention_filters(days: int) -> dict:
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    return {
        "event_ids": [],
        "skills": [],
        "invocations": [],
        "sessions": [],
        "event_types": [],
        "before": cutoff.isoformat().replace("+00:00", "Z"),
        "after": None,
    }


def cmd_retention(args: argparse.Namespace) -> int:
    if args.clear and args.apply:
        raise FeedbackError("retention --clear cannot be combined with --apply")
    config, configured = _read_privacy_config()
    if args.days is not None:
        config["retention"] = {"mode": "days", "days": args.days}
        _write_privacy_config(config)
        configured = True
    elif args.forever:
        config["retention"] = {"mode": "forever", "days": None}
        _write_privacy_config(config)
        configured = True
    elif args.clear:
        config["retention"] = {"mode": "unset", "days": None}
        _write_privacy_config(config)
        configured = True

    retention = config["retention"]
    mode = retention["mode"]
    days = retention["days"]
    if args.apply and mode == "unset":
        raise FeedbackError(
            "retention is not configured; set --days or --forever before --apply"
        )
    if mode in ("unset", "forever"):
        plan = {
            "version": EVENT_SCHEMA_VERSION,
            "configured": configured,
            "retention": retention,
            "automatic_collection": config["automatic_collection"],
            "content_capture": False,
            "matched": 0,
            "retained": len(_read_events()),
            "tombstones_emitted": 0,
            "applied": False,
            "event_file": str(_event_path()),
        }
    else:
        filters = _retention_filters(days)
        if args.apply:
            plan, path = _apply_event_deletion(filters, deletion_reason="retention")
        else:
            plan = _deletion_plan(_read_events(), filters)
            plan["applied"] = False
            plan["tombstones_emitted"] = 0
            path = _event_path()
        plan.update(
            {
                "configured": configured,
                "retention": retention,
                "automatic_collection": config["automatic_collection"],
                "content_capture": False,
                "event_file": str(path),
            }
        )
    if args.json:
        print(json.dumps(plan, indent=2))
    else:
        retention_label = (
            f"{days} day(s)"
            if mode == "days"
            else ("forever" if mode == "forever" else "not configured")
        )
        action = "deleted" if plan["applied"] else "would delete"
        print(
            f"retention: {retention_label}; {action} {plan['matched']} event(s); "
            f"retain {plan['retained']}"
        )
    return 0


def _portable_existing_note_location(skill: str, value: str) -> str:
    path = Path(value)
    if not path.is_absolute():
        return path.as_posix()
    try:
        root = feedback_dir(skill).parent.parent.resolve()
        return path.resolve().relative_to(root).as_posix()
    except (FeedbackError, ValueError):
        parts = path.parts
        for index in range(len(parts) - 1):
            if parts[index : index + 2] == ("docs", "feedback"):
                return Path(*parts[index:]).as_posix()
    return value


def _migrate_privacy_storage() -> dict:
    changed_fields = 0
    hashed_sessions = 0
    relative_locations = 0
    authoritative_sessions: dict[str, str] = {}
    with _file_lock(_event_lock_path(), private=True):
        events = _read_events_unlocked(keep_unknown=True)
        for event in events:
            session = (event.get("session") or {}).get("id")
            if session and not session.startswith("hmac-sha256:"):
                event["session"]["id"] = _stored_session_id(session)
                if event.get("event_type") == "observation.recorded":
                    event["payload"].pop("entry_sha256", None)
                    event["payload"].pop("record_sha256", None)
                hashed_sessions += 1
                changed_fields += 1
            if event.get("event_type") == "observation.recorded":
                feedback_id = (event.get("payload") or {}).get("feedback_id")
                stored_session = (event.get("session") or {}).get("id")
                if feedback_id and stored_session:
                    authoritative_sessions[feedback_id] = stored_session
                note_file = (event.get("payload") or {}).get("note_file")
                if isinstance(note_file, str) and Path(note_file).is_absolute():
                    portable = _portable_existing_note_location(
                        event["skill"]["name"], note_file
                    )
                    if portable != note_file:
                        event["payload"]["note_file"] = portable
                        relative_locations += 1
                        changed_fields += 1
        if changed_fields:
            _write_events_unlocked(events)
    changed_note_files = _migrate_note_sessions(
        _stored_session_id, authoritative_sessions
    )
    return {
        "fields_changed": changed_fields,
        "sessions_hashed": hashed_sessions,
        "note_locations_relativized": relative_locations,
        "markdown_files_changed": changed_note_files,
    }


def _capability_diagnostics(events: list[dict]) -> list[dict]:
    """Undeclared features (task 0058) and ratings contradicting events (task 0064)."""
    diagnostics = rating_contradictions(events)
    try:
        diagnostics = undeclared_feature_diagnostics(events) + diagnostics
    except FeedbackError as exc:
        diagnostics.append(
            {
                "code": "feature_check_unavailable",
                "severity": "warning",
                "message": str(exc),
            }
        )
    return diagnostics


def _store_report() -> dict:
    """Content-free store writability/lock report for doctor (task 0027).

    ``status`` is ``ok`` (probe wrote, locked, and removed a private file),
    ``degraded`` (writable, but reads serialize on an exclusive lock), ``blocked``
    (writes cannot succeed: no lock backend or an unwritable store), or
    ``not_tested`` (the store does not exist yet but its parent is writable)."""
    probe = lock_probe(FEEDBACK_HOME)
    degraded_modes = []
    if probe["status"] == "not_tested" and not _path_is_writable(FEEDBACK_HOME):
        probe = {
            **probe,
            "status": "blocked",
            "detail": "store does not exist and its parent is not writable",
        }
    status = probe["status"]
    if LOCK_BACKEND == "msvcrt":
        degraded_modes.append(
            {
                "mode": "exclusive_reads",
                "affects": "concurrent readers serialize",
                "remediation": "none needed; reduced read concurrency only",
            }
        )
        if status == "ok":
            status = "degraded"
    if probe["status"] == "blocked":
        degraded_modes.append(
            {
                "mode": "read_only_store",
                "affects": "record, triage, run/finish, retention and every other write",
                "remediation": STORE_HINT,
            }
        )
    return {
        "status": status,
        "home": str(FEEDBACK_HOME),
        "home_source": _feedback_home_source(),
        "exists": FEEDBACK_HOME.is_dir(),
        "lock_probe": probe,
        "degraded_modes": degraded_modes,
    }


# ---- doctor: typed diagnostics, acknowledgements, summary-first output ------
#
# Task 0045: every finding is one typed shape ``{code, severity, id?, field?,
# message}`` (plus ``type``, a deprecated alias of ``code``, so older readers that
# select ``.type`` keep working). Task 0049: the default JSON is a bounded summary;
# ``--detail`` restores every list.

DOCTOR_ACK_FILE = "doctor-acknowledgements.json"
DOCTOR_SUMMARY_TOP_IDS = 3

# Historic integrity findings whose evidence cannot be rebuilt (a lost note, a
# removed skill, a legacy sidecar). Safety findings -- permissions, content or
# secrets in events, invalid ledger lines, privacy configuration, qualitative
# secrets and unbacked privacy-review claims -- are never acknowledgeable.
ACKNOWLEDGEABLE_CODES = (
    "event_note_orphan",
    "note_event_orphan",
    "origin_event_ambiguous",
    "note_body_integrity_conflict",
    "note_metadata_integrity_conflict",
    "status_integrity_conflict",
    "delivery_origin_conflict",
    "sidecar_status_unbacked",
)
ACK_REASONS = (
    "note_lost",
    "skill_removed",
    "test_data",
    "historic_edit",
    "legacy_sidecar",
    "accepted",
)

_INTEGRITY_MESSAGES = {
    "note_event_orphan": "note {id} has no origin event in the ledger",
    "event_note_orphan": "ledger observation {id} has no note in any known skill store",
    "origin_event_ambiguous": "note {id} matches more than one origin event",
    "note_body_integrity_conflict": "note {id} body differs from its ledger hash",
    "note_metadata_integrity_conflict": "note {id} header field {field} differs "
    "from its origin event",
    "status_integrity_conflict": "note {id} sidecar {field} differs from the "
    "ledger disposition",
    "unbacked_review_claim": "note {id} claims a privacy review ({field}) that no "
    "matching review event backs; repair with privacy-check --acknowledge",
    "delivery_origin_conflict": "note {id} delivery origin differs from the ledger",
}


def _typed(
    code: str,
    severity: str,
    message: str,
    *,
    id: str | None = None,
    field: str | None = None,
    **extra,
) -> dict:
    diagnostic: dict = {"code": code, "severity": severity}
    if id is not None:
        diagnostic["id"] = id
    if field is not None:
        diagnostic["field"] = field
    diagnostic.update({key: value for key, value in extra.items() if value is not None})
    diagnostic["message"] = message
    diagnostic["type"] = code
    return diagnostic


def _retyped(diagnostic: dict, severity: str = "error") -> dict:
    """Normalise a helper diagnostic (``{id,type,field}`` or typed) to the doctor shape."""
    code = diagnostic.get("code") or diagnostic.get("type") or "unknown"
    template = _INTEGRITY_MESSAGES.get(code, "{code} for {id}")
    message = diagnostic.get("message") or template.format(
        id=diagnostic.get("id"), field=diagnostic.get("field"), code=code
    )
    extra = {
        key: value
        for key, value in diagnostic.items()
        if key not in {"code", "type", "severity", "id", "field", "message"}
    }
    return _typed(
        code,
        diagnostic.get("severity") or severity,
        message,
        id=diagnostic.get("id"),
        field=diagnostic.get("field"),
        **extra,
    )


def _doctor_ack_path() -> Path:
    return FEEDBACK_HOME / DOCTOR_ACK_FILE


def _read_doctor_acks() -> tuple[list[dict], dict | None]:
    """Read the private acknowledgement store; a broken store is itself a finding."""
    path = _doctor_ack_path()
    if not path.exists():
        return [], None
    try:
        value = json.loads(path.read_text())
        acks = value["acknowledgements"]
        if value.get("version") != 1 or not isinstance(acks, list):
            raise ValueError("unsupported acknowledgement store")
        for ack in acks:
            if (
                not isinstance(ack, dict)
                or ack.get("code") not in ACKNOWLEDGEABLE_CODES
            ):
                raise ValueError("invalid acknowledgement entry")
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return [], _typed(
            "acknowledgement_store_invalid",
            "error",
            f"cannot read doctor acknowledgements {path}: {exc}",
        )
    return acks, None


def _ack_key(diagnostic: dict) -> tuple:
    return (diagnostic.get("code"), diagnostic.get("id"), diagnostic.get("field"))


def _ack_fingerprint(diagnostic: dict, reconciled: dict) -> str:
    """Bind an acknowledgement to the state it accepted, so a later change re-surfaces.

    Orphans are absences, so the id identifies them; a sidecar closure is bound to
    its status pair; any other integrity conflict to the note's current body hash.
    Content-free: ids, enum statuses and hashes only.
    """
    basis = {
        "code": diagnostic.get("code"),
        "id": diagnostic.get("id"),
        "field": diagnostic.get("field"),
    }
    if diagnostic.get("code") == "sidecar_status_unbacked":
        basis["message"] = diagnostic.get("message")
    elif diagnostic.get("code") not in ("event_note_orphan", "note_event_orphan"):
        basis["body_sha256"] = (reconciled.get(diagnostic.get("id")) or {}).get(
            "body_sha256"
        )
    encoded = json.dumps(basis, sort_keys=True).encode()
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def _write_doctor_acks(acks: list[dict]) -> Path:
    _ensure_private_directory(FEEDBACK_HOME)
    path = _doctor_ack_path()
    _write_json_atomic(path, {"version": 1, "acknowledgements": acks}, mode=0o600)
    return path


def _aggregate(diagnostics: list[dict]) -> list[dict]:
    """One typed entry per (code, severity) with a count, top ids and first message."""
    groups: dict[tuple[str, str], list[dict]] = {}
    for diagnostic in diagnostics:
        groups.setdefault((diagnostic["code"], diagnostic["severity"]), []).append(
            diagnostic
        )
    aggregated = []
    for (code, severity), items in groups.items():
        count = len(items)
        first = items[0]
        if count == 1:
            # A single finding is already bounded: keep its typed extras (e.g. the
            # capability and call counts of rating_contradicts_events).
            aggregated.append(
                {
                    **first,
                    "count": 1,
                    "top_ids": [first["id"]] if first.get("id") else [],
                }
            )
            continue
        if not any(item.get("id") for item in items):
            # Id-less findings (permissions, ledger lines): the messages are the
            # identity, so keep the first few instead of only the first.
            shown = [item["message"] for item in items[:DOCTOR_SUMMARY_TOP_IDS]]
            more = count - len(shown)
            message = (
                f"{count} finding(s): "
                + "; ".join(shown)
                + (f"; and {more} more" if more else "")
            )
        else:
            message = f"{count} finding(s); first: {first['message']}"
        aggregated.append(
            _typed(
                code,
                severity,
                message,
                count=count,
                top_ids=[item["id"] for item in items if item.get("id")][
                    :DOCTOR_SUMMARY_TOP_IDS
                ],
            )
        )
    return aggregated


def _doctor_findings() -> dict:
    """Collect every doctor finding as typed diagnostics plus the detailed reports."""
    errors: list[dict] = []
    warnings: list[dict] = []
    try:
        config, configured = _read_privacy_config()
    except FeedbackError as exc:
        config, configured = _default_privacy_config(), False
        errors.append(_typed("privacy_config_invalid", "error", str(exc)))

    modes: dict[str, str | None] = {}
    for key, label, path, expected in (
        ("home", "feedback home", FEEDBACK_HOME, 0o700),
        ("events", "event ledger", _event_path(), 0o600),
        ("event_lock", "event lock", _event_lock_path(), 0o600),
        ("notes_lock", "notes lock", _notes_lock_path(), 0o600),
        ("config", "privacy configuration", _privacy_config_path(), 0o600),
        ("session_hash_key", "session hash key", _session_key_path(), 0o600),
        ("session_key_lock", "session key lock", _session_key_lock_path(), 0o600),
        ("acknowledgements", "doctor acknowledgements", _doctor_ack_path(), 0o600),
    ):
        private, mode = _private_mode(path, expected)
        modes[key] = mode
        if not private:
            errors.append(
                _typed(
                    "permission_mode",
                    "error",
                    f"{label} permissions differ from required mode ({mode})",
                    field=key,
                )
            )

    # Task 0027: a store that cannot be written is an error (every write fails).
    store = _store_report()
    if store["status"] == "blocked":
        errors.append(
            _typed(
                "store_unwritable",
                "error",
                f"feedback store is not writable ({store['lock_probe']['detail']}); "
                + STORE_HINT,
                field="store",
            )
        )
    unknown_types: dict[str, int] = {}
    events, ledger_errors = _inspect_event_ledger(unknown_types)
    errors.extend(_retyped(item) for item in ledger_errors)
    unknown_total = sum(unknown_types.values())
    if unknown_total:
        warnings.append(
            _typed(
                "unknown_event_type",
                "warning",
                f"unknown_event_type: {unknown_total} event(s) of a type this release "
                "does not know were skipped (written by a newer skill-feedback); "
                "upgrade to read them",
                count=unknown_total,
            )
        )
    for event in events:
        if (event.get("privacy") or {}).get("content_included") is not False:
            errors.append(
                _typed(
                    "event_content_included",
                    "error",
                    f"event {event['event_id']} includes content",
                    id=event["event_id"],
                )
            )
    secret_events = {
        event["event_id"]: fields
        for event in events
        if (fields := _likely_secret_fields(event))
    }
    for event_id, fields in secret_events.items():
        errors.append(
            _typed(
                "event_likely_secret",
                "error",
                f"event {event_id} contains a likely secret in {', '.join(fields)}",
                id=event_id,
                field=fields[0] if fields else None,
            )
        )
    raw_session_events = [
        event["event_id"]
        for event in events
        if (event.get("session") or {}).get("id")
        and not event["session"]["id"].startswith("hmac-sha256:")
    ]
    absolute_note_events = [
        event["event_id"]
        for event in events
        if event["event_type"] == "observation.recorded"
        and Path(event["payload"]["note_file"]).is_absolute()
    ]
    for event_id in raw_session_events:
        warnings.append(
            _typed(
                "legacy_unhashed_session",
                "warning",
                f"legacy event {event_id} has an unhashed session identifier; "
                "run doctor --migrate-privacy",
                id=event_id,
                field="session",
            )
        )
    for event_id in absolute_note_events:
        warnings.append(
            _typed(
                "legacy_absolute_note_location",
                "warning",
                f"legacy event {event_id} has an absolute note location; "
                "run doctor --migrate-privacy",
                id=event_id,
                field="note_file",
            )
        )
    # A clean full-ledger inspection is the same validated event list a fresh
    # read would return, so seed the index from it; otherwise re-read and let
    # the read surface its own error exactly as before.
    ledger = LedgerIndexOnce(events if not ledger_errors else None)
    parsed = SkillEntriesOnce()
    note_storage = _inspect_note_storage(ledger, parsed)
    integrity = [
        *note_storage.get("integrity_conflicts", []),
        *note_storage.get("orphans", []),
    ]
    errors.extend(_retyped(item) for item in integrity)
    # ADR 0019 D7: the ledger is authoritative; flag any sidecar closure the ledger
    # does not back (a torn two-phase triage commit or an out-of-band edit).
    errors.extend(
        _retyped(item) for item in reconcile_disposition_status(events, parsed=parsed)
    )
    if not note_storage["ok"] and not integrity:
        warnings.append(
            _typed(
                "note_storage_problem",
                "warning",
                "qualitative note storage has conflicts, orphan delivery states, or "
                "unreadable skill stores; inspect doctor --json --detail",
            )
        )
    qualitative_privacy = _inspect_qualitative_privacy(ledger=ledger, parsed=parsed)
    unreviewed = qualitative_privacy["unreviewed_groups"]
    for group in qualitative_privacy["findings"]:
        severities = {finding["severity"] for finding in group["findings"]}
        if "block" in severities:
            errors.append(
                _typed(
                    "qualitative_secret",
                    "error",
                    f"note {group['feedback_id']} ({group['skill']}) {group['part']} "
                    "has a likely secret finding",
                    id=group["feedback_id"],
                    field=group["part"],
                    skill=group["skill"],
                )
            )
        if "review" in severities and not group["reviewed"]:
            warnings.append(
                _typed(
                    "privacy_review_required",
                    "warning",
                    f"{unreviewed} qualitative feedback item(s) need privacy review; "
                    f"note {group['feedback_id']} ({group['skill']}) {group['part']}: "
                    "run privacy-check",
                    id=group["feedback_id"],
                    field=group["part"],
                    skill=group["skill"],
                )
            )
    for skill, error in qualitative_privacy["errors"].items():
        warnings.append(
            _typed(
                "privacy_audit_unavailable",
                "warning",
                f"some qualitative feedback could not be privacy-audited ({skill}): "
                f"{error}",
                skill=skill,
            )
        )
    # Tasks 0058/0064: capability diagnostics are warnings; they never fail doctor.
    for item in _capability_diagnostics(events):
        warnings.append(_retyped({**item, "severity": "warning"}))
    if not configured:
        warnings.append(
            _typed(
                "privacy_config_unwritten",
                "warning",
                "privacy configuration has not been written",
            )
        )
    if config["retention"]["mode"] == "unset":
        warnings.append(
            _typed(
                "retention_unset",
                "warning",
                "retention is not configured; automatic collection remains blocked",
            )
        )
    return {
        "errors": errors,
        "warnings": warnings,
        "config": config,
        "configured": configured,
        "modes": modes,
        "events": events,
        "secret_events": secret_events,
        "raw_session_events": raw_session_events,
        "absolute_note_events": absolute_note_events,
        "note_storage": note_storage,
        "qualitative_privacy": qualitative_privacy,
        "store": store,
        "unknown_types": unknown_types,
    }


def _plan_acknowledgement(
    args: argparse.Namespace, errors: list[dict], reconciled: dict
) -> tuple[dict, list[dict]]:
    """Match requested ids to CURRENT findings of one code; unknown ids never persist."""
    code = args.acknowledge
    by_id: dict[str, list[dict]] = {}
    for item in errors:
        if item["code"] == code and item.get("id"):
            by_id.setdefault(item["id"], []).append(item)
    requested = (
        sorted(by_id) if args.all_current else list(dict.fromkeys(args.ids or []))
    )
    matched = [item for key in requested for item in by_id.get(key, [])]
    now = _utc_now()
    entries = [
        {
            "code": code,
            "id": item["id"],
            "field": item.get("field"),
            "fingerprint": _ack_fingerprint(item, reconciled),
            "reason": args.reason,
            "acknowledged_at": now,
        }
        for item in matched
    ]
    plan = {
        "code": code,
        "reason": args.reason,
        "requested": len(requested),
        "matched": len({item["id"] for item in matched}),
        "matched_ids": sorted({item["id"] for item in matched})[
            :DOCTOR_SUMMARY_TOP_IDS
        ],
        "not_matched": [key for key in requested if key not in by_id],
        "applied": False,
    }
    return plan, entries


def _note_storage_summary(note_storage: dict) -> dict:
    summary = {
        key: note_storage.get(key)
        for key in (
            "ok",
            "counts",
            "delivery_conflicts",
            "errors",
            "ledger_authoritative",
            "outbox_root",
        )
    }
    summary.update(
        {
            "orphans": len(note_storage.get("orphans", [])),
            "integrity_conflicts": len(note_storage.get("integrity_conflicts", [])),
            "orphan_delivery_states": sum(
                len(ids)
                for ids in note_storage.get("orphan_delivery_states", {}).values()
            ),
            "delivery_state_conflicts": sum(
                len(ids)
                for ids in note_storage.get("delivery_state_conflicts", {}).values()
            ),
        }
    )
    return summary


def cmd_doctor(args: argparse.Namespace) -> int:
    repaired = []
    if args.fix_permissions and FEEDBACK_HOME.exists():
        # _restrict_mode never chmods a path the caller does not own (task 0027).
        _restrict_mode(FEEDBACK_HOME, 0o700)
        repaired.append(str(FEEDBACK_HOME))
        for path in (
            _event_path(),
            _event_lock_path(),
            _notes_lock_path(),
            _privacy_config_path(),
            _session_key_path(),
            _session_key_lock_path(),
            _doctor_ack_path(),
        ):
            if path.exists():
                _restrict_mode(path, 0o600)
                repaired.append(str(path))
    migrated = (
        _migrate_privacy_storage()
        if args.migrate_privacy
        else {
            "fields_changed": 0,
            "sessions_hashed": 0,
            "note_locations_relativized": 0,
            "markdown_files_changed": 0,
        }
    )

    findings = _doctor_findings()
    note_storage = findings["note_storage"]
    reconciled = note_storage.get("reconciled", {})
    acknowledgement = None
    if getattr(args, "acknowledge", None):
        acknowledgement, entries = _plan_acknowledgement(
            args, findings["errors"], reconciled
        )
        if args.apply and entries:
            existing, store_error = _read_doctor_acks()
            if store_error is not None:
                raise FeedbackError(store_error["message"])
            fresh = {_ack_key(entry): entry for entry in entries}
            kept = [entry for entry in existing if _ack_key(entry) not in fresh]
            acknowledgement["file"] = str(_write_doctor_acks([*kept, *fresh.values()]))
            acknowledgement["applied"] = True

    acks, store_error = _read_doctor_acks()
    active = {_ack_key(ack): ack for ack in acks}
    errors: list[dict] = []
    acknowledged: list[dict] = []
    used = set()
    for item in findings["errors"]:
        ack = active.get(_ack_key(item))
        if (
            ack is not None
            and item["code"] in ACKNOWLEDGEABLE_CODES
            and ack.get("fingerprint") == _ack_fingerprint(item, reconciled)
        ):
            used.add(_ack_key(item))
            acknowledged.append(
                {**item, "severity": "info", "acknowledged_reason": ack.get("reason")}
            )
        else:
            errors.append(item)
    if store_error is not None:
        errors.append(store_error)
    warnings = findings["warnings"]

    store = findings["store"]
    unknown_types = findings["unknown_types"]
    unknown_total = sum(unknown_types.values())
    config = findings["config"]
    configured = findings["configured"]
    retention_set = config["retention"]["mode"] != "unset"
    legacy_clean = (
        not findings["raw_session_events"] and not findings["absolute_note_events"]
    )
    qualitative_privacy = findings["qualitative_privacy"]
    modes = findings["modes"]
    # Counts only; the per-code entries in errors/warnings carry the top ids.
    by_code: dict[str, dict] = {}
    for item in [*errors, *warnings, *acknowledged]:
        bucket = by_code.setdefault(
            item["code"], {"severity": item["severity"], "count": 0}
        )
        bucket["count"] += 1
    detail = bool(getattr(args, "detail", False))
    result = {
        "version": EVENT_SCHEMA_VERSION,
        "ok": not errors,
        "detail": detail,
        "safe_for_automatic_collection": (
            not errors and configured and retention_set and legacy_clean
        ),
        "automatic_collection_active": (
            not errors
            and configured
            and config["automatic_collection"] == "manifest_opt_in"
            and retention_set
            and legacy_clean
        ),
        "home": str(FEEDBACK_HOME),
        "runtime": {
            "os": sys.platform,
            "python": platform.python_version(),
            "lock_backend": LOCK_BACKEND,
            "shared_locks": SHARED_LOCKS,
        },
        "store": store,
        "forward_compatibility": {
            "unknown_event_type": unknown_total,
            "unknown_event_types": dict(sorted(unknown_types.items())),
        },
        "event_file": str(_event_path()),
        "event_count": len(findings["events"]),
        "summary": {
            "errors": len(errors),
            "warnings": len(warnings),
            "acknowledged": len(acknowledged),
            "stale_acknowledgements": len(set(active) - used),
            "by_code": dict(sorted(by_code.items())),
        },
        "privacy": config,
        "permissions": {
            "home": modes["home"],
            "events": modes["events"],
            "lock": modes["event_lock"],
            "event_lock": modes["event_lock"],
            "notes_lock": modes["notes_lock"],
            "config": modes["config"],
            "session_hash_key": modes["session_hash_key"],
            "session_key_lock": modes["session_key_lock"],
            "acknowledgements": modes["acknowledgements"],
        },
        "acknowledgements_file": str(_doctor_ack_path()),
        "repaired": repaired,
        "migrated": migrated,
    }
    if acknowledgement is not None:
        result["acknowledgement"] = acknowledgement
    if detail:
        result.update(
            {
                "note_storage": note_storage,
                "read_model": {
                    "ledger_authoritative": note_storage.get(
                        "ledger_authoritative", True
                    ),
                    "reconciled": reconciled,
                },
                "qualitative_privacy": qualitative_privacy,
                "likely_secret_events": findings["secret_events"],
                "errors": errors,
                "warnings": warnings,
                "acknowledged": acknowledged,
                "diagnostics": [*errors, *warnings],
                "next": [],
            }
        )
    else:
        aggregated_errors = _aggregate(errors)
        aggregated_warnings = _aggregate(warnings)
        result.update(
            {
                "note_storage": _note_storage_summary(note_storage),
                "read_model": {
                    "ledger_authoritative": note_storage.get(
                        "ledger_authoritative", True
                    ),
                    "reconciled": len(reconciled),
                },
                "qualitative_privacy": {
                    key: value
                    for key, value in qualitative_privacy.items()
                    if key != "findings"
                },
                "likely_secret_events": len(findings["secret_events"]),
                "errors": aggregated_errors,
                "warnings": aggregated_warnings,
                "acknowledged": _aggregate(acknowledged),
                "diagnostics": [*aggregated_errors, *aggregated_warnings],
                "next": (
                    ["skill-feedback doctor --json --detail"]
                    if errors or warnings
                    else []
                ),
            }
        )
    if any(item["code"] in ACKNOWLEDGEABLE_CODES for item in errors):
        result["next"].append(
            "skill-feedback doctor --acknowledge CODE --ids ID ... --reason REASON "
            "(dry run; add --apply) once a historic finding cannot be repaired"
        )
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"skill-feedback doctor: {'ok' if result['ok'] else 'problems found'}")
        print(f"events: {len(findings['events'])} at {_event_path()}")
        print(
            f"store: {store['status']} at {FEEDBACK_HOME} ({store['home_source']}); "
            f"os {sys.platform}, lock backend {LOCK_BACKEND}"
        )
        retention = config["retention"]
        retention_label = (
            str(retention["days"]) if retention["mode"] == "days" else retention["mode"]
        )
        print(f"retention: {retention_label}")
        if acknowledgement is not None:
            verb = "acknowledged" if acknowledgement["applied"] else "would acknowledge"
            print(
                f"{verb} {acknowledgement['matched']} {acknowledgement['code']} "
                f"finding(s); not matched: {len(acknowledgement['not_matched'])}"
                + ("" if acknowledgement["applied"] else ". Pass --apply to execute.")
            )
        shown = (
            [*warnings, *errors]
            if detail
            else [
                *_aggregate(warnings),
                *_aggregate(errors),
            ]
        )
        for item in shown:
            label = "warning" if item["severity"] == "warning" else "error"
            print(f"{label}: [{item['code']}] {item['message']}")
        if acknowledged:
            print(f"acknowledged: {len(acknowledged)} historic finding(s)")
        if not detail and (errors or warnings):
            print("more: skill-feedback doctor --detail")
    return 0 if result["ok"] else IntegrityConflict.exit_code
