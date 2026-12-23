"""Data lifecycle: export, delete and retention (task 0091).

The destructive verbs rewrite the append-only ledger under the event lock and
leave content-free tombstones (ADR 0017 R5 / ADR 0022 D7). Imports nothing from
doctor.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .model import (
    EVENT_SCHEMA_VERSION,
    FeedbackError,
    _new_id,
    _utc_now,
    _validate_event,
)
from .storage import (
    _event_lock_path,
    _event_path,
    _file_lock,
    _read_events,
    _read_events_unlocked,
    _read_privacy_config,
    _write_events_unlocked,
    _write_privacy_config,
)
from .cmd_common import (
    _event_filters,
    _filter_summary,
    _has_event_selector,
    _select_events,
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
