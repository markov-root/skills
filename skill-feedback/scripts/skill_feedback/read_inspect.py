"""Storage inspection for doctor: the event ledger, note storage and qualitative privacy.

Each inspection returns content-free, typed diagnostics (task 0045); the privacy
audit reports findings by note and part, never the prose. Split out of read_model
(task 0090); read_model re-exports every name here.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from .inventory import known_skills
from .model import (
    DELIVERY_STATES,
    FeedbackError,
    UnknownEventType,
    _validate_event,
    _validate_skill_name,
)
from .privacy import _text_privacy_findings
from .read_common import _reconcile_entries
from .read_entries import (
    SkillEntriesOnce,
    _delivery_states,
    authoritative_entries,
)
from .storage import (
    FEEDBACK_HOME,
    LedgerIndex,
    LedgerIndexOnce,
    _event_lock_path,
    _event_path,
    _file_lock,
    _notes_lock_path,
    valid_line_cache,
)


_EVENT_TYPE_LABEL = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")


def _inspect_event_ledger(
    unknown_types: dict[str, int] | None = None,
    line_keys: list[bytes | None] | None = None,
) -> tuple[list[dict], list[dict]]:
    """Validated known events plus per-line typed diagnostics (task 0045).

    Events of a type this release does not know (written by a newer release) are
    neither events nor errors: they are skipped and, when *unknown_types* is given,
    counted into it by (sanitized) type name (task 0027).

    Task 0073: a line already known to validate (``valid_line_cache``) skips
    re-validation. When *line_keys* is given, it receives each returned event's line
    digest (None with caching off), so the caller can cache its own per-line checks."""
    path = _event_path()
    if not path.exists():
        return [], []
    with _file_lock(_event_lock_path(), shared=True, private=True):
        try:
            lines = path.read_text().splitlines()
        except OSError as exc:
            return [], [
                {
                    "code": "ledger_unreadable",
                    "severity": "error",
                    "message": f"cannot read event ledger: {exc}",
                }
            ]
    known = valid_line_cache()
    events, errors = _inspect_ledger_lines(
        lines, known=known, unknown_types=unknown_types, line_keys=line_keys
    )
    if known is not None:
        known.save()
    return events, errors


def _inspect_ledger_lines(
    lines: list[str],
    *,
    first_line: int = 1,
    known=None,
    unknown_types: dict[str, int] | None = None,
    line_keys: list[bytes | None] | None = None,
) -> tuple[list[dict], list[dict]]:
    """The per-line loop of :func:`_inspect_event_ledger` over already-read *lines*.

    *first_line* numbers the first line (the ledger projection inspects only the
    lines appended after its verified prefix). *known* is the valid-line key set or
    None; the caller saves it."""
    events = []
    errors = []
    for line_number, line in enumerate(lines, start=first_line):
        if not line.strip():
            continue
        key = known.key(line) if known is not None else None
        try:
            event = json.loads(line)
            if key is None or key not in known:
                _validate_event(event, reading=True)
        except UnknownEventType:
            if unknown_types is not None:
                raw = event.get("event_type")
                label = raw if _EVENT_TYPE_LABEL.fullmatch(raw) else "<invalid>"
                unknown_types[label] = unknown_types.get(label, 0) + 1
            continue
        except (json.JSONDecodeError, FeedbackError) as exc:
            errors.append(
                {
                    "code": "ledger_line_invalid",
                    "severity": "error",
                    "field": "line",
                    "line": line_number,
                    "message": f"line {line_number}: {exc}",
                }
            )
            continue
        events.append(event)
        if key is not None:
            known.keep(key)
        if line_keys is not None:
            line_keys.append(key)
    return events, errors


def _inspect_note_storage(
    ledger: LedgerIndexOnce | None = None, parsed: SkillEntriesOnce | None = None
) -> dict:
    if ledger is None:
        ledger = LedgerIndexOnce()
    if parsed is None:
        parsed = SkillEntriesOnce()
    try:
        index = ledger.get()
        index_error = None
    except (FeedbackError, OSError) as exc:
        index = LedgerIndex.from_events([])
        index_error = str(exc)

    def inspect() -> dict:
        counts = {state: 0 for state in DELIVERY_STATES}
        conflicts = 0
        errors: dict[str, str] = {}
        if index_error is not None:
            errors["ledger"] = index_error
        orphan_delivery_states: dict[str, list[str]] = {}
        delivery_state_conflicts: dict[str, list[str]] = {}
        all_entries: list[dict] = []
        for skill in known_skills():
            try:
                entries = parsed.get(skill, locked=False)
                all_entries.extend(entries)
                for entry in entries:
                    counts[entry["delivery"]] += 1
                    conflicts += int(entry["delivery_conflict"])
                source_entries: dict[str, list[dict]] = {}
                for entry in entries:
                    if entry["delivery"] in {"source", "delivered"}:
                        source_entries.setdefault(entry["id"], []).append(entry)
                states = _delivery_states(skill)
                orphaned = sorted(set(states) - set(source_entries))
                if orphaned:
                    orphan_delivery_states[skill] = orphaned
                invalid = []
                for feedback_id, state in states.items():
                    candidates = source_entries.get(feedback_id, [])
                    if len(candidates) != 1:
                        continue
                    entry = candidates[0]
                    if (
                        state["entry_sha256"] != entry["entry_sha256"]
                        or state["note_sha256"] != entry["note_sha256"]
                        or state["to"] != f"docs/feedback/{Path(entry['file']).name}"
                    ):
                        invalid.append(feedback_id)
                if invalid:
                    delivery_state_conflicts[skill] = sorted(invalid)
            except (FeedbackError, OSError) as exc:
                errors[skill] = str(exc)
        _, integrity_conflicts, orphans, reconciled = _reconcile_entries(
            all_entries,
            index=index,
            include_event_orphans=not errors,
        )
        return {
            "ok": (
                not errors
                and not conflicts
                and not orphan_delivery_states
                and not delivery_state_conflicts
                and not integrity_conflicts
                and not orphans
            ),
            "counts": counts,
            "delivery_conflicts": conflicts,
            "orphan_delivery_states": orphan_delivery_states,
            "delivery_state_conflicts": delivery_state_conflicts,
            "integrity_conflicts": integrity_conflicts,
            "orphans": orphans,
            "reconciled": reconciled,
            "ledger_authoritative": True,
            "errors": errors,
            "outbox_root": str(FEEDBACK_HOME / "note-outbox"),
        }

    lock = _notes_lock_path()
    if not lock.exists():
        return inspect()
    with _file_lock(lock, shared=True, private=True):
        return inspect()


def _inspect_qualitative_privacy(
    skill: str | None = None,
    *,
    ledger: LedgerIndexOnce | None = None,
    parsed: SkillEntriesOnce | None = None,
) -> dict:
    """Audit parsed observation and disposition prose without returning content."""
    skills = [_validate_skill_name(skill)] if skill else known_skills()
    if ledger is None:
        ledger = LedgerIndexOnce()
    if parsed is None:
        parsed = SkillEntriesOnce()
    findings = []
    errors = {}
    entries_scanned = 0
    for name in skills:
        try:
            entries = authoritative_entries(parsed.get(name), index=ledger.get())
        except (FeedbackError, OSError) as exc:
            errors[name] = str(exc)
            continue
        entries_scanned += len(entries)
        for entry in entries:
            parts = (
                (
                    "observation",
                    entry.get("text"),
                    bool(entry.get("privacy_reviewed")),
                ),
                (
                    "disposition",
                    entry.get("resolution"),
                    bool(entry.get("resolution_privacy_reviewed")),
                ),
            )
            for part, text, reviewed in parts:
                if not text:
                    continue
                item_findings = _text_privacy_findings(text)
                if not item_findings:
                    continue
                findings.append(
                    {
                        "skill": name,
                        "feedback_id": entry["id"],
                        "note_file": Path(entry["file"]).name,
                        "part": part,
                        "reviewed": reviewed,
                        "findings": item_findings,
                    }
                )
    block_count = sum(
        1
        for item in findings
        for finding in item["findings"]
        if finding["severity"] == "block"
    )
    review_count = sum(
        1
        for item in findings
        for finding in item["findings"]
        if finding["severity"] == "review"
    )
    unreviewed_count = sum(
        1
        for item in findings
        if not item["reviewed"]
        and any(finding["severity"] == "review" for finding in item["findings"])
    )
    return {
        "ok": not errors and block_count == 0 and unreviewed_count == 0,
        "skills_scanned": len(skills),
        "entries_scanned": entries_scanned,
        "finding_groups": len(findings),
        "block_findings": block_count,
        "review_findings": review_count,
        "unreviewed_groups": unreviewed_count,
        "findings": findings,
        "errors": errors,
    }
