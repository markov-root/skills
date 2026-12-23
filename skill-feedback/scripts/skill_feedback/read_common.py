"""Read-layer helpers shared by projections, statistics, and evaluation: timestamps, censoring, dispositions, reconciliation."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

from .model import (
    QUALITATIVE_PRIVACY_SCANNER_VERSION,
    STATUSES,
    _body_sha256,
    _canonical_json,
    _default_status,
)
from .privacy import (
    _privacy_findings_sha256,
    _text_privacy_findings,
)
from .storage import (
    LedgerIndex,
)


def _timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("event timestamp must include a timezone")
    return parsed.astimezone(timezone.utc)


def _tombstones_in_window(
    events: list[dict],
    *,
    after: datetime | None,
    before: datetime | None,
    skills: set[str],
    before_inclusive: bool = False,
) -> list[tuple[dict, datetime | None]]:
    selected = []
    for event in events:
        if event.get("event_type") != "observation.tombstoned":
            continue
        if skills and (event.get("skill") or {}).get("name") not in skills:
            continue
        payload = event.get("payload") or {}
        prior_at = payload.get("prior_occurred_at")
        if prior_at:
            try:
                prior_timestamp = _timestamp(prior_at)
            except (TypeError, ValueError):
                prior_timestamp = None
        else:
            prior_timestamp = None
        if prior_timestamp is not None and (
            (after and prior_timestamp < after)
            or (
                before
                and (
                    prior_timestamp > before
                    if before_inclusive
                    else prior_timestamp >= before
                )
            )
        ):
            continue
        if prior_timestamp is None:
            occurred = _timestamp(event["occurred_at"])
            if (after and occurred < after) or (
                before
                and (occurred > before if before_inclusive else occurred >= before)
            ):
                continue
        selected.append((event, prior_timestamp))
    return selected


def _build_censoring(
    events: list[dict],
    *,
    after: datetime | None,
    before: datetime | None,
    skills: set[str],
    before_inclusive: bool = False,
) -> dict:
    """Aggregate content-free tombstones into affected class/day buckets.

    The prior timestamp describes the deleted record's analytical bucket; the
    tombstone timestamp describes when deletion became observable. Keeping these
    separate makes post-deletion censoring distinguishable from original
    missingness without reconstructing deleted content (ADR 0022 D7).
    """
    selected = _tombstones_in_window(
        events,
        after=after,
        before=before,
        skills=skills,
        before_inclusive=before_inclusive,
    )

    by_class: dict[str, int] = {}
    by_bucket: dict[tuple[str, str], int] = {}
    corpus_versions = []
    for event, prior_timestamp in selected:
        payload = event.get("payload") or {}
        event_class = payload.get("prior_event_type") or "observation.recorded"
        day = prior_timestamp.date().isoformat() if prior_timestamp else "unknown"
        by_class[event_class] = by_class.get(event_class, 0) + 1
        key = (day, event_class)
        by_bucket[key] = by_bucket.get(key, 0) + 1
        version = payload.get("corpus_version")
        if isinstance(version, int) and not isinstance(version, bool):
            corpus_versions.append(version)

    censored = bool(selected)
    return {
        "status": "censored" if censored else "uncensored",
        "cause": "post_deletion" if censored else None,
        "post_deletion": censored,
        "original_missingness": "separate",
        "tombstone_count": len(selected),
        "corpus_version": max(corpus_versions) if corpus_versions else None,
        "affected_event_classes": dict(sorted(by_class.items())),
        "affected_time_buckets": [
            {
                "day": day,
                "event_class": event_class,
                "deleted_events": count,
            }
            for (day, event_class), count in sorted(by_bucket.items())
        ],
    }


def _latest_dispositions(events: list[dict]) -> dict[str, dict]:
    # Task 0073: filter before the (stable) sort; same result, without parsing the
    # timestamp of every invocation event.
    changes = [
        event for event in events if event["event_type"] == "disposition.changed"
    ]
    dispositions: dict[str, dict] = {}
    for event in sorted(changes, key=lambda item: _timestamp(item["occurred_at"])):
        dispositions[event["payload"]["feedback_id"]] = event
    return dispositions


def _diagnostic(feedback_id: str, conflict_type: str, field: str) -> dict:
    return {"id": feedback_id, "type": conflict_type, "field": field}


def _add_diagnostic(target: list[dict], diagnostic: dict) -> None:
    if diagnostic not in target:
        target.append(diagnostic)


def _reconcile_entries(
    entries: list[dict],
    *,
    index: LedgerIndex | None = None,
    include_event_orphans: bool = False,
) -> tuple[list[dict], list[dict], list[dict], dict[str, dict]]:
    """Join editable projections to immutable ledger authority without prose output."""
    if index is None:
        index = LedgerIndex.read()
    effective: list[dict] = []
    conflicts: list[dict] = []
    orphans: list[dict] = []
    reconciled: dict[str, dict] = {}
    note_ids: set[str] = set()

    for entry in entries:
        feedback_id = entry["id"]
        note_ids.add(feedback_id)
        origins = index.origins_for(feedback_id)
        if not origins:
            # Explicit fb-* IDs are created by the ledger-backed writer. Older
            # curated/manual notes remain readable but intentionally unverified.
            if feedback_id.startswith("fb-"):
                _add_diagnostic(
                    orphans,
                    _diagnostic(feedback_id, "note_event_orphan", "origin"),
                )
            item = dict(entry)
            item["_authority_reconciled"] = True
            item["_integrity"] = "unverified"
            effective.append(item)
            continue
        if len(origins) != 1:
            _add_diagnostic(
                conflicts,
                _diagnostic(feedback_id, "origin_event_ambiguous", "origin"),
            )
            # No arbitrary ledger event may win an ambiguous authority join.
            continue

        origin = origins[0]
        item_conflicts: list[dict] = []
        claims = {
            "kind": entry.get("kind"),
            "author": entry.get("author"),
            "signal": entry.get("signal"),
            "source": entry.get("source"),
            "feature": entry.get("feature"),
            "impact": entry.get("impact"),
            "outcome": entry.get("outcome"),
            "invocation_id": entry.get("invocation_id"),
            "session": entry.get("session"),
            "tags": tuple(entry.get("tags") or ()),
        }
        authoritative_claims = {
            "kind": origin.kind,
            "author": origin.author,
            "signal": origin.signal,
            "source": origin.source,
            "feature": origin.feature,
            "impact": origin.impact,
            "outcome": origin.outcome,
            "invocation_id": origin.invocation_id,
            "session": origin.session,
            "tags": origin.tags,
        }
        legacy_session_pending = bool(
            origin.session and not origin.session.startswith("hmac-sha256:")
        )
        for field, expected in authoritative_claims.items():
            if field == "session" and legacy_session_pending:
                continue
            if claims[field] != expected:
                _add_diagnostic(
                    item_conflicts,
                    _diagnostic(feedback_id, "note_metadata_integrity_conflict", field),
                )

        body_sha256 = entry.get("note_sha256") or _body_sha256(entry.get("text", ""))
        if origin.body_sha256 is not None:
            body_matches = body_sha256 == origin.body_sha256
        else:
            body_matches = origin.note_sha256 in {
                body_sha256,
                entry.get("_legacy_note_sha256"),
            }
        if not body_matches:
            _add_diagnostic(
                item_conflicts,
                _diagnostic(feedback_id, "note_body_integrity_conflict", "body"),
            )

        if (
            origin.entry_sha256 is not None
            and entry.get("entry_sha256") != origin.entry_sha256
            and not item_conflicts
            and not legacy_session_pending
        ):
            _add_diagnostic(
                item_conflicts,
                _diagnostic(feedback_id, "note_metadata_integrity_conflict", "record"),
            )

        disposition = index.dispositions.get(feedback_id)
        projection = entry.get("_status_projection") or {}
        if disposition is not None:
            if projection.get("status") != disposition.status:
                _add_diagnostic(
                    item_conflicts,
                    _diagnostic(feedback_id, "status_integrity_conflict", "status"),
                )
            rationale = projection.get("note")
            rationale_sha256 = (
                hashlib.sha256(rationale.encode()).hexdigest()
                if isinstance(rationale, str)
                else None
            )
            if rationale_sha256 != disposition.rationale_sha256:
                _add_diagnostic(
                    item_conflicts,
                    _diagnostic(feedback_id, "status_integrity_conflict", "rationale"),
                )
            if _canonical_json(projection.get("links") or {}) != disposition.links_json:
                _add_diagnostic(
                    item_conflicts,
                    _diagnostic(feedback_id, "status_integrity_conflict", "links"),
                )
        elif any(key in projection for key in ("status", "note", "links")):
            field = next(
                key for key in ("status", "note", "links") if key in projection
            )
            _add_diagnostic(
                item_conflicts,
                _diagnostic(
                    feedback_id,
                    "status_integrity_conflict",
                    "rationale" if field == "note" else field,
                ),
            )

        review = index.reviews.get(feedback_id)
        current_findings = _text_privacy_findings(entry.get("text", ""))
        review_valid = bool(
            review is not None
            and origin.entry_sha256 is not None
            and review.entry_sha256 == origin.entry_sha256
            and review.findings_sha256 == _privacy_findings_sha256(current_findings)
            and review.scanner_version == QUALITATIVE_PRIVACY_SCANNER_VERSION
        )
        if entry.get("_privacy_header_claim") and not review_valid:
            _add_diagnostic(
                item_conflicts,
                _diagnostic(feedback_id, "unbacked_review_claim", "privacy_reviewed"),
            )
        if (
            projection.get("privacy_review") is not None
            or projection.get("privacy_reviewed") is True
        ) and not review_valid:
            _add_diagnostic(
                item_conflicts,
                _diagnostic(feedback_id, "unbacked_review_claim", "privacy_review"),
            )

        for diagnostic in item_conflicts:
            _add_diagnostic(conflicts, diagnostic)

        item = dict(entry)
        status = disposition.status if disposition is not None else _default_status(origin.kind)
        if any(
            diagnostic["type"] == "status_integrity_conflict" and diagnostic["field"] == "status"
            for diagnostic in item_conflicts
        ):
            sidecar_status = projection.get("status")
            # Never render an arbitrary sidecar value, rationale, or path.
            item["_status_conflict"] = {
                "sidecar_status": sidecar_status if sidecar_status in STATUSES else None,
                "ledger_status": disposition.status if disposition is not None else None,
                "effective_status": status,
            }
        item.update(
            {
                "kind": origin.kind,
                "author": origin.author or "unknown",
                "signal": origin.signal,
                "source": origin.source,
                "feature": origin.feature,
                "impact": origin.impact,
                "outcome": origin.outcome,
                "invocation_id": origin.invocation_id,
                "session": origin.session,
                "tags": list(origin.tags),
                "status": status,
                "resolution": None,
                # Links come from the ledger, never the editable sidecar: the
                # observation's record-time links (task 0092), then the latest
                # disposition's, which win on a shared key.
                "links": {
                    **json.loads(origin.links_json),
                    **(
                        json.loads(disposition.links_json)
                        if disposition is not None
                        else {}
                    ),
                },
                "updated": None,
                "privacy_reviewed": review_valid,
                "privacy_review": None,
                "entry_sha256": origin.entry_sha256 or entry.get("entry_sha256"),
                "note_sha256": origin.note_sha256,
                "_actor_type": origin.actor_type,
                "_authority_reconciled": True,
                "_integrity": "conflict" if item_conflicts else "verified",
            }
        )
        effective.append(item)
        reconciled[feedback_id] = {
            "note_sha256": origin.note_sha256,
            "body_sha256": body_sha256,
            "entry_sha256": origin.entry_sha256,
            "canonicalization": "body-v1",
        }

    if include_event_orphans:
        for feedback_id in index.observations:
            if feedback_id not in note_ids:
                _add_diagnostic(
                    orphans,
                    _diagnostic(feedback_id, "event_note_orphan", "note"),
                )

    return effective, conflicts, orphans, reconciled
