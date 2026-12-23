"""`deliver --from-store`: bring an isolated worker's scratch store home (task 0076).

A worker that may not write the real store runs with ``SKILL_FEEDBACK_HOME`` set to
a scratch directory and ``SKILL_FEEDBACK_WORKER=1``, so every note it records waits
in that store's outbox and every event goes to that store's ledger. This module
plans and applies the import of such a store into the real one:

1. each scratch note is authenticated against its origin event in the *scratch*
   ledger, and re-screened, by the same ``authorize_delivery`` used for ordinary
   delivery (ADR 0008, ADR 0017 R6);
2. a note already in the real outbox or the skill source with the same entry hash
   is reported ``already_present`` and skipped; the same id with different bytes,
   or a different origin event for the id in the real ledger, blocks the skill;
3. under the notes lock then the event lock, the scratch events are appended to
   the real ledger by ``event_id`` (re-runs append nothing), the notes and their
   status entries are copied into the real outbox, and a content-free provenance
   record (source store, origin event, entry hash, time) is kept in
   ``$SKILL_FEEDBACK_HOME/store-imports.json``.

The imported notes are then ordinary pending notes, so the existing delivery
moves them into a writable skill source. The scratch store is only read; it is
never modified or deleted.
"""

from __future__ import annotations

import os
from pathlib import Path

from .model import (
    DeliveryBlocked,
    FeedbackError,
    NotFound,
    UsageError,
    _skill_dirname,
    _utc_now,
    _validate_skill_reference,
)
from .read_model import _body_directories, authorize_delivery
from .storage import (
    FEEDBACK_HOME,
    LedgerIndex,
    _append_events_once_unlocked,
    _event_lock_path,
    _file_lock,
    _managed_note_records,
    _note_outbox_dir,
    _notes_lock_path,
    _parse_ledger,
    _read_object_sidecar,
    _write_json_atomic,
    _write_text_atomic,
)

IMPORTS_FILE = "store-imports.json"


def _imports_path() -> Path:
    return FEEDBACK_HOME / IMPORTS_FILE


def _scratch_outbox(store: Path, dirname: str) -> Path:
    return store / "note-outbox" / dirname / "docs" / "feedback"


def _resolve_store(value: str) -> Path:
    store = Path(value).expanduser().resolve()
    if store == FEEDBACK_HOME.expanduser().resolve():
        raise UsageError(
            "--from-store names the real feedback store; give the worker's scratch "
            "store (its SKILL_FEEDBACK_HOME)"
        )
    if not store.is_dir():
        raise NotFound(f"no feedback store at {store}")
    if not (store / "events.jsonl").is_file() and not (store / "note-outbox").is_dir():
        raise NotFound(
            f"{store} is not a feedback store (no events.jsonl or note-outbox/)"
        )
    return store


def _event_dirname(event: dict) -> str | None:
    name = (event.get("skill") or {}).get("name")
    try:
        return _skill_dirname(name) if isinstance(name, str) else None
    except FeedbackError:
        return None


def _presence(
    feedback_id: str, entry_sha256: str, places: list[tuple[str, dict]]
) -> tuple[str | None, bool]:
    """Where the real store already holds this note, and whether it conflicts."""
    for label, records in places:
        found = records.get(feedback_id, [])
        if not found:
            continue
        if len(found) != 1 or found[0]["entry_sha256"] != entry_sha256:
            return label, True
        return label, False
    return None, False


def plan_store_import(value: str, skill: str | None = None) -> dict:
    """Read-only plan: what importing the scratch store would do. Writes nothing."""
    store = _resolve_store(value)
    selected = _skill_dirname(_validate_skill_reference(skill)) if skill else None
    ledger = store / "events.jsonl"
    all_events = _parse_ledger(ledger, keep_unknown=True)
    events = _parse_ledger(ledger)
    unknown = len(all_events) - len(events)

    outbox_root = store / "note-outbox"
    try:
        dirnames = (
            sorted(path.name for path in outbox_root.iterdir() if path.is_dir())
            if outbox_root.is_dir()
            else []
        )
    except OSError as exc:
        raise FeedbackError(f"cannot enumerate {outbox_root}: {exc}") from exc
    if selected is not None:
        dirnames = [name for name in dirnames if name == selected]

    environment = dict(os.environ)
    scratch_environment = {**environment, "SKILL_FEEDBACK_HOME": str(store)}
    real_index = LedgerIndex.read()
    skills: list[dict] = []
    for dirname in dirnames:
        scratch_dir = _scratch_outbox(store, dirname)
        result: dict = {
            "skill": dirname,
            "ready": True,
            "blocked_reason": None,
            "diagnostics": [],
            "notes": [],
            "destination": None,
        }
        skills.append(result)
        try:
            records, _contents, unmanaged = _managed_note_records(scratch_dir)
            scratch_statuses = _read_object_sidecar(
                scratch_dir / ".status.json", "feedback status"
            )
            directories = _body_directories(dirname, environment)
            canonical = directories[0] if directories else None
            real_outbox, _, _ = _managed_note_records(_note_outbox_dir(dirname))
            canonical_records = (
                _managed_note_records(canonical)[0] if canonical is not None else {}
            )
        except (FeedbackError, OSError) as exc:
            result.update(ready=False, blocked_reason=str(exc))
            continue
        result["destination"] = (
            "source"
            if canonical is not None
            and os.access(_nearest_existing(canonical), os.W_OK)
            else "pending"
        )
        if unmanaged:
            result.update(
                ready=False,
                blocked_reason=f"{len(unmanaged)} unmanaged text block(s) in the "
                "scratch outbox",
            )
        places = [("source", canonical_records), ("outbox", real_outbox)]
        for feedback_id, found in sorted(records.items()):
            note: dict = {"id": feedback_id, "state": "import"}
            result["notes"].append(note)
            if len(found) != 1:
                note["state"] = "blocked"
                result["diagnostics"].append(
                    {"id": feedback_id, "type": "duplicate_feedback_id", "field": "id"}
                )
                continue
            record = found[0]
            try:
                authorization = authorize_delivery(
                    skill=dirname,
                    feedback_id=feedback_id,
                    environment=scratch_environment,
                )
            except DeliveryBlocked as exc:
                note["state"] = "blocked"
                result["diagnostics"].append(
                    {"id": feedback_id, "type": exc.conflict_type, "field": exc.field}
                )
                continue
            except (FeedbackError, OSError):
                note["state"] = "blocked"
                result["diagnostics"].append(
                    {"id": feedback_id, "type": "delivery_origin_conflict", "field": ""}
                )
                continue
            entry_sha256 = authorization.entry_sha256
            note.update(
                origin_event_id=authorization.origin_event_id,
                entry_sha256=entry_sha256,
                filename=record["filename"],
            )
            other_origins = [
                origin
                for origin in real_index.origins_for(feedback_id)
                if origin.event_id != authorization.origin_event_id
            ]
            if other_origins:
                note["state"] = "blocked"
                result["diagnostics"].append(
                    {
                        "id": feedback_id,
                        "type": "origin_event_ambiguous",
                        "field": "event",
                    }
                )
                continue
            where, conflict = _presence(feedback_id, entry_sha256, places)
            if conflict:
                note["state"] = "blocked"
                result["diagnostics"].append(
                    {
                        "id": feedback_id,
                        "type": "delivery_origin_conflict",
                        "field": where,
                    }
                )
                continue
            if where is not None:
                note["state"] = "already_present"
                note["present_in"] = where
                continue
            note["_block"] = record["block"]
            note["_status"] = scratch_statuses.get(feedback_id)
        if any(note["state"] == "blocked" for note in result["notes"]):
            result["ready"] = False
            result["blocked_reason"] = result["blocked_reason"] or (
                "a scratch note failed verification; nothing of this skill is imported"
            )

    blocked = {item["skill"] for item in skills if not item["ready"]}
    scoped = [
        event
        for event in events
        if (selected is None or _event_dirname(event) == selected)
        and _event_dirname(event) not in blocked
    ]
    return {
        "store": str(store),
        "skill": selected,
        "skills": skills,
        "events": scoped,
        "events_held": sum(1 for event in events if _event_dirname(event) in blocked),
        "events_unknown_type": unknown,
    }


def _nearest_existing(path: Path) -> Path:
    current = path
    while not current.exists() and current != current.parent:
        current = current.parent
    return current


def _append_block(path: Path, skill: str, block: str) -> None:
    content = path.read_text() if path.exists() else ""
    if not content:
        content = (
            f"# Feedback — {skill} — {path.stem}\n\n"
            "<!-- Agent observations. Triage actionable problems and preserve "
            "proven useful behavior. -->\n\n"
        )
    if not content.endswith("\n\n"):
        content = content.rstrip("\n") + "\n\n"
    _write_text_atomic(path, content + block.rstrip("\n") + "\n", mode=0o600)


def apply_store_import(plan: dict) -> dict:
    """Write the plan: events by id, then notes, status and provenance. Idempotent."""
    store = plan["store"]
    imported: list[str] = []
    with (
        _file_lock(_notes_lock_path(), private=True),
        _file_lock(_event_lock_path(), private=True),
    ):
        appended = _append_events_once_unlocked(plan["events"])
        provenance = _read_object_sidecar(_imports_path(), "store import provenance")
        for result in plan["skills"]:
            if not result["ready"]:
                continue
            skill = result["skill"]
            outbox = _note_outbox_dir(skill)
            # Re-read under the lock: a concurrent writer may have landed the note.
            current, _, _ = _managed_note_records(outbox)
            statuses_path = outbox / ".status.json"
            statuses = _read_object_sidecar(statuses_path, "feedback status")
            statuses_changed = False
            for note in result["notes"]:
                if note["state"] != "import":
                    continue
                if note["id"] in current:
                    note["state"] = "already_present"
                    note["present_in"] = "outbox"
                    continue
                outbox.mkdir(parents=True, exist_ok=True)
                _append_block(outbox / note["filename"], skill, note["_block"])
                if note.get("_status") is not None:
                    statuses[note["id"]] = note["_status"]
                    statuses_changed = True
                provenance.setdefault(
                    note["id"],
                    {
                        "skill": skill,
                        "from_store": store,
                        "origin_event_id": note["origin_event_id"],
                        "entry_sha256": note["entry_sha256"],
                        "imported_at": _utc_now(),
                    },
                )
                note["state"] = "imported"
                imported.append(note["id"])
            if statuses_changed:
                _write_json_atomic(statuses_path, statuses, mode=0o600)
        if imported:
            _write_json_atomic(_imports_path(), provenance, mode=0o600)
    return {"events_appended": appended, "imported": imported}


def public_plan(plan: dict) -> dict:
    """The plan without note bytes, status bodies or event payloads."""
    return {
        "store": plan["store"],
        "skills": [
            {
                **{key: value for key, value in item.items() if key != "notes"},
                "notes": [
                    {
                        key: value
                        for key, value in note.items()
                        if not key.startswith("_")
                    }
                    for note in item["notes"]
                ],
            }
            for item in plan["skills"]
        ],
        "events": len(plan["events"]),
        "events_held": plan["events_held"],
        "events_unknown_type": plan["events_unknown_type"],
    }


__all__ = ("apply_store_import", "plan_store_import", "public_plan")
