"""Delivery authorisation: plan an outbox-to-source delivery and authenticate each record.

``authorize_delivery`` is the read half of the sealed delivery path (SIP 0001 C1,
ADR 0017 R6): it checks one outbox record against its origin event and the current
privacy scanner and returns a ``PromotionAuthorization`` pinning the exact bytes;
``storage.apply_delivery`` does the writing. Nothing here writes. Split out of
read_model (task 0090); read_model re-exports every name here.
"""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

from .inventory import _path_is_writable, feedback_dir
from .model import (
    QUALITATIVE_PRIVACY_SCANNER_VERSION,
    DeliveryBlocked,
    PromotionAuthorization,
    _body_v1,
    _default_signal,
    _empty_managed_note_file,
    _entry_sha256,
    _validate_skill_name,
)
from .privacy import (
    _privacy_findings_sha256,
    _text_privacy_findings,
)
from .read_body import _body_directories
from .storage import (
    EventLedger,
    LedgerIndex,
    _file_lock,
    _managed_note_records,
    _note_outbox_dir,
    _read_delivery_sidecar,
    _read_object_sidecar,
    resolve_feedback_home,
)


def _delivery_plan_for_skill(name: str) -> tuple[dict, dict]:
    outbox = _note_outbox_dir(name)
    destination = feedback_dir(name)
    outbox_records, outbox_contents, unmanaged_outbox = _managed_note_records(outbox)
    source_records, source_contents, unmanaged_source = _managed_note_records(
        destination
    )
    outbox_status_path = outbox / ".status.json"
    source_status_path = destination / ".status.json"
    delivery_path = destination / ".delivery.json"
    outbox_statuses = _read_object_sidecar(outbox_status_path, "feedback status")
    source_statuses = _read_object_sidecar(source_status_path, "feedback status")
    delivery_states = _read_delivery_sidecar(delivery_path)

    conflicts: list[str] = []
    conflicts.extend(f"unmanaged outbox record: {item}" for item in unmanaged_outbox)
    duplicate_outbox = {
        feedback_id: items
        for feedback_id, items in outbox_records.items()
        if len(items) != 1
    }
    for feedback_id in duplicate_outbox:
        conflicts.append(f"{feedback_id}: duplicate id in outbox")
    duplicate_source = {
        feedback_id: items
        for feedback_id, items in source_records.items()
        if len(items) != 1
    }
    for feedback_id in duplicate_source:
        conflicts.append(f"{feedback_id}: duplicate id in canonical source")

    entries = []
    for feedback_id, outbox_items in sorted(outbox_records.items()):
        if len(outbox_items) != 1:
            continue
        record = outbox_items[0]
        existing_items = source_records.get(feedback_id, [])
        note_action = "copy"
        if existing_items:
            if len(existing_items) != 1:
                continue
            existing = existing_items[0]
            if (
                existing["entry_sha256"] != record["entry_sha256"]
                or existing["filename"] != record["filename"]
            ):
                conflicts.append(
                    f"{feedback_id}: canonical source contains a different record"
                )
                continue
            note_action = "already_present"
        target_path = destination / record["filename"]
        if note_action == "copy" and target_path.exists():
            target_text = source_contents.get(target_path, "")
            if not _empty_managed_note_file(target_text) and not source_records:
                conflicts.append(
                    f"{feedback_id}: destination file is not managed feedback format"
                )
                continue
            if str(target_path) in unmanaged_source:
                conflicts.append(
                    f"{feedback_id}: destination file contains unmanaged feedback"
                )
                continue

        pending_status = outbox_statuses.get(feedback_id)
        canonical_status = source_statuses.get(feedback_id)
        if (
            pending_status is not None
            and canonical_status is not None
            and pending_status != canonical_status
        ):
            conflicts.append(f"{feedback_id}: disposition differs at destination")
            continue
        status_action = (
            "copy"
            if pending_status is not None and canonical_status is None
            else "unchanged"
        )

        expected_state = {
            "from": f"note-outbox/{name}/docs/feedback/{record['filename']}",
            "to": f"docs/feedback/{record['filename']}",
            "entry_sha256": record["entry_sha256"],
            "note_sha256": record["note_sha256"],
        }
        existing_state = delivery_states.get(feedback_id)
        if existing_state is not None and any(
            existing_state.get(key) != value for key, value in expected_state.items()
        ):
            conflicts.append(f"{feedback_id}: delivery state differs from record")
            continue
        entries.append(
            {
                "id": feedback_id,
                "filename": record["filename"],
                "entry_sha256": record["entry_sha256"],
                "note_sha256": record["note_sha256"],
                "note_action": note_action,
                "status_action": status_action,
                "delivery_action": (
                    "unchanged" if existing_state is not None else "record"
                ),
            }
        )

    ready = not conflicts and (not entries or _path_is_writable(destination))
    blocked_reason = None
    if entries and not _path_is_writable(destination):
        blocked_reason = f"canonical feedback directory is not writable: {destination}"
    public = {
        "skill": name,
        "source": str(destination),
        "outbox": str(outbox),
        "pending": len(outbox_records),
        "ready": ready,
        "blocked_reason": blocked_reason,
        "conflicts": conflicts,
        "entries": entries,
    }
    transaction = {
        "destination": destination,
        "outbox": outbox,
        "outbox_records": outbox_records,
        "source_records": source_records,
        "outbox_contents": outbox_contents,
        "source_contents": source_contents,
        "outbox_status_path": outbox_status_path,
        "source_status_path": source_status_path,
        "delivery_path": delivery_path,
        "outbox_statuses": outbox_statuses,
        "source_statuses": source_statuses,
        "delivery_states": delivery_states,
    }
    return public, transaction


def _env_records(directory: Path, feedback_id: str) -> list[dict]:
    records, _, _ = _managed_note_records(directory)
    return records.get(feedback_id, [])


def _locate_record(
    skill: str, feedback_id: str, environment: dict[str, str]
) -> dict | None:
    """Locate the pending note by scanning the actual write-target directories
    (mirrors the AC-3-green `_body_record` locator), preferring the outbox. The
    delivery source MUST resolve to the outbox record, never to an already-promoted
    destination copy (else recovery would prune the wrong file)."""
    outbox = (
        resolve_feedback_home(environment)[0]
        / "note-outbox"
        / skill
        / "docs"
        / "feedback"
    )
    ordered = [outbox] + [
        directory
        for directory in _body_directories(skill, environment)
        if directory != outbox
    ]
    for directory in ordered:
        if not directory.is_dir():
            continue
        try:
            paths = sorted(directory.glob("*.md"))
        except OSError:
            continue
        for path in paths:
            try:
                text = path.read_text()
            except OSError:
                continue
            for match in re.finditer(
                r"(?ms)^### (?P<header>[^\n]+)\n\n(?P<body>.*?)(?=^### |\Z)",
                text,
            ):
                header = match.group("header")
                body = match.group("body").strip()
                parts = [piece.strip() for piece in header.split("·")]
                metadata = {
                    key: value
                    for part in parts[3:]
                    if "=" in part
                    for key, value in [part.split("=", 1)]
                }
                if metadata.get("id") == feedback_id:
                    return {
                        "path": path,
                        "filename": path.name,
                        "header": header,
                        "body": body,
                        "block": f"### {header}\n\n{body}\n\n",
                        "start": match.start(),
                        "end": match.end(),
                        "text": text,
                        "entry_sha256": _entry_sha256(header, body),
                    }
    return None


def authorize_delivery(
    *,
    skill: str,
    feedback_id: str,
    environment: dict[str, str] | None = None,
) -> PromotionAuthorization:
    """Authenticate one outbox record against its immutable origin event (R6).

    Fails closed (raises ``DeliveryBlocked`` with a typed, content-free
    diagnostic) unless: exactly one origin event names the record; the body-v1
    digest and every header provenance field equal the event authority (new
    records also the canonical ``entry_sha256``); status/review projections
    reconcile; and the *current* privacy scanner approves the exact candidate
    bytes (review findings require a capability-backed acknowledgement). The
    returned authorization pins the exact source bytes and the ledger head so
    ``storage.apply_delivery`` can re-close the TOCTOU window at promotion.
    """
    _validate_skill_name(skill)
    environment = dict(os.environ if environment is None else environment)
    feedback_home = resolve_feedback_home(environment)[0]
    ledger_path = feedback_home / "events.jsonl"
    event_lock = feedback_home / ".events.lock"
    notes_lock = feedback_home / ".notes.lock"
    outbox_dir = feedback_home / "note-outbox" / skill / "docs" / "feedback"
    outbox_status_path = outbox_dir / ".status.json"
    directories = _body_directories(skill, environment)
    destination = directories[0] if directories else outbox_dir
    destination_status_path = destination / ".status.json"
    delivery_path = destination / ".delivery.json"

    with _file_lock(event_lock, shared=True, private=True):
        events = EventLedger(ledger_path)._read_unlocked()
    index = LedgerIndex.from_events(events)
    origins = index.origins_for(feedback_id)
    if not origins:
        raise DeliveryBlocked(feedback_id, "note_event_orphan", "event")
    if len(origins) > 1:
        raise DeliveryBlocked(feedback_id, "origin_event_ambiguous", "event")
    origin = origins[0]

    record = _locate_record(skill, feedback_id, environment)
    if record is None:
        raise DeliveryBlocked(feedback_id, "note_event_orphan", "source")
    body = record["body"]
    header = record["header"]
    entry_sha256 = _entry_sha256(header, body)

    # Body digest vs origin authority (never trust on-disk hashes as proof).
    if origin.body_sha256 is not None:
        if hashlib.sha256(_body_v1(body).encode()).hexdigest() != origin.body_sha256:
            raise DeliveryBlocked(feedback_id, "delivery_origin_conflict", "body")
    else:
        # Legacy origin attributes the whole-note hash; accept only when the
        # parsed body is byte-identical to that note.
        if hashlib.sha256(body.encode()).hexdigest() != origin.note_sha256:
            raise DeliveryBlocked(feedback_id, "delivery_origin_conflict", "body")
    if origin.entry_sha256 and entry_sha256 != origin.entry_sha256:
        raise DeliveryBlocked(feedback_id, "delivery_origin_conflict", "metadata")

    # Header provenance fields must equal the event authority.
    parts = [piece.strip() for piece in header.split("·")]
    metadata = {
        key: value
        for part in parts[3:]
        if "=" in part
        for key, value in [part.split("=", 1)]
    }
    kind = parts[1] if len(parts) > 1 else "unknown"
    author = parts[2] if len(parts) > 2 else "unknown"
    claims = (
        ("kind", kind, origin.kind),
        ("author", author, origin.author),
        ("source", metadata.get("source"), origin.source),
        ("signal", metadata.get("signal") or _default_signal(kind), origin.signal),
        ("impact", metadata.get("impact"), origin.impact),
        ("outcome", metadata.get("outcome"), origin.outcome),
        ("feature", metadata.get("feature"), origin.feature),
    )
    for field, claimed, expected in claims:
        if claimed != expected:
            raise DeliveryBlocked(feedback_id, "delivery_origin_conflict", field)

    # Status/review sidecars reconcile to authority (display-only caches).
    outbox_statuses = _read_object_sidecar(outbox_status_path, "feedback status")
    pending_status = outbox_statuses.get(feedback_id)
    if pending_status is not None:
        disposition = index.dispositions.get(feedback_id)
        if disposition is not None:
            if pending_status.get("status") != disposition.status:
                raise DeliveryBlocked(feedback_id, "delivery_origin_conflict", "status")
            rationale_sha = hashlib.sha256(
                str(pending_status.get("note") or "").encode()
            ).hexdigest()
            if (
                pending_status.get("note")
                and disposition.rationale_sha256
                and rationale_sha != disposition.rationale_sha256
            ):
                raise DeliveryBlocked(
                    feedback_id, "delivery_origin_conflict", "rationale"
                )

    # Current privacy scanner on the exact candidate bytes (R6: re-screen).
    findings = _text_privacy_findings(body)
    findings_sha = _privacy_findings_sha256(findings)
    blocked = any(item["severity"] == "block" for item in findings)
    review = [item for item in findings if item["severity"] == "review"]
    review_required = bool(review)
    if blocked:
        raise DeliveryBlocked(feedback_id, "privacy_block", "privacy")
    if review_required:
        authority = index.reviews.get(feedback_id)
        if not (
            authority is not None
            and authority.entry_sha256 == entry_sha256
            and authority.findings_sha256 == findings_sha
            and authority.scanner_version == QUALITATIVE_PRIVACY_SCANNER_VERSION
        ):
            raise DeliveryBlocked(feedback_id, "privacy_review_required", "privacy")

    # Destination presence decides copy vs already-present; a differing record
    # is a conflict (fails closed, never overwrites).
    note_action = "copy"
    existing = _env_records(destination, feedback_id)
    if existing:
        if len(existing) != 1 or existing[0]["entry_sha256"] != entry_sha256:
            raise DeliveryBlocked(
                feedback_id, "delivery_origin_conflict", "destination"
            )
        note_action = "already_present"

    destination_statuses = _read_object_sidecar(
        destination_status_path, "feedback status"
    )
    status_action = (
        "copy"
        if pending_status is not None
        and destination_statuses.get(feedback_id) != pending_status
        else "unchanged"
    )

    source_path = record["path"]
    source_original = record["text"]
    source_sha256 = hashlib.sha256(source_original.encode()).hexdigest()
    ledger_head = (
        ""
        if not ledger_path.is_file()
        else hashlib.sha256(ledger_path.read_bytes()).hexdigest()
    )
    return PromotionAuthorization(
        feedback_id=feedback_id,
        skill=skill,
        filename=record["filename"],
        source_path=str(source_path),
        destination_dir=str(destination),
        outbox_status_path=str(outbox_status_path),
        destination_status_path=str(destination_status_path),
        delivery_path=str(delivery_path),
        source_original=source_original,
        source_sha256=source_sha256,
        ledger_head=ledger_head,
        ledger_path=str(ledger_path),
        notes_lock_path=str(notes_lock),
        block=record["block"],
        entry_sha256=entry_sha256,
        note_sha256=hashlib.sha256(body.encode()).hexdigest(),
        origin_event_id=origin.event_id,
        privacy_scanner_version=QUALITATIVE_PRIVACY_SCANNER_VERSION,
        privacy_review_required=review_required,
        note_action=note_action,
        status_action=status_action,
        start=record["start"],
        end=record["end"],
        pending_status=pending_status,
    )
