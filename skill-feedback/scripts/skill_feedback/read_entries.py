"""Parsed note entries: each skill's managed and curated notes, read under the notes lock.

The internal, body-bearing parse that the projections, delivery planning and
doctor's storage inspection all start from; nothing here leaves the process
except through the body-free projections in read_model. Split out of read_model
(task 0090); read_model re-exports every name here.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from .inventory import feedback_dir
from .model import (
    DELIVERY_STATES,
    FeedbackError,
    _default_signal,
    _empty_managed_note_file,
    _entry_sha256,
    _without_matches,
)
from .privacy import (
    _stored_privacy_review_matches,
    _text_privacy_findings,
)
from .read_common import _reconcile_entries
from .storage import (
    LedgerIndex,
    _file_lock,
    _note_outbox_dir,
    _notes_lock_path,
    _read_delivery_sidecar,
    _read_object_sidecar,
)


class SkillEntriesOnce:
    """Parse each skill's notes at most once per read-only command (task 0044).

    doctor inspects note storage, sidecar dispositions, and qualitative privacy;
    each used to re-parse every skill. Results (or the parse error) are kept for
    the command's lifetime and handed out as fresh lists of the same entries,
    which no consumer mutates.
    """

    def __init__(self) -> None:
        self._results: dict[str, list[dict] | FeedbackError | OSError] = {}

    def get(self, name: str, *, locked: bool = True) -> list[dict]:
        if name not in self._results:
            try:
                self._results[name] = (
                    _parse_entries(name) if locked else _parse_entries_unlocked(name)
                )
            except (FeedbackError, OSError) as exc:
                self._results[name] = exc
        result = self._results[name]
        if isinstance(result, (FeedbackError, OSError)):
            raise result
        return list(result)


def authoritative_entries(
    entries: list[dict], *, index: LedgerIndex | None = None
) -> list[dict]:
    reconciled, _, _, _ = _reconcile_entries(entries, index=index)
    return reconciled


def _iter_feedback_files(name: str) -> list[Path]:
    files: list[Path] = []
    try:
        d = feedback_dir(name)
    except FeedbackError:
        d = None
    if d is not None and d.is_dir():
        files.extend(d.glob("*.md"))
    outbox = _note_outbox_dir(name)
    if outbox.is_dir():
        files.extend(outbox.glob("*.md"))
    return sorted(set(files))


def _delivery_states(name: str) -> dict[str, dict]:
    try:
        path = feedback_dir(name) / ".delivery.json"
    except FeedbackError:
        return {}
    return _read_delivery_sidecar(path)


def _curated_entry(
    name: str,
    path: Path,
    text: str,
    statuses: dict[str, dict],
    pending: bool,
) -> dict:
    explicit_ids = re.findall(
        r"(?mi)^\s*<!--\s*feedback-id\s*:\s*(.*?)\s*-->\s*$",
        text,
    )
    if len(explicit_ids) > 1:
        raise FeedbackError(
            f"curated feedback {path} has multiple explicit feedback IDs"
        )
    if explicit_ids and not re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", explicit_ids[0]
    ):
        raise FeedbackError(
            f"curated feedback {path} has an invalid explicit feedback ID"
        )
    body = re.sub(r"(?m)^# [^\n]+\n+", "", text, count=1)
    body = re.sub(r"(?ms)<!--.*?-->", "", body).strip()
    digest = hashlib.sha256(f"{path.name}:{body}".encode()).hexdigest()[:8]
    feedback_id = (
        explicit_ids[0]
        if explicit_ids
        else f"{path.stem.replace('-', '')}-curated-{digest}"
    )
    disposition = statuses.get(feedback_id, {})
    body_hash = hashlib.sha256(body.encode()).hexdigest()
    privacy_review = disposition.get("privacy_review")
    privacy_reviewed = _stored_privacy_review_matches(
        disposition,
        entry_sha256=body_hash,
        findings=_text_privacy_findings(body),
    )
    return {
        "id": feedback_id,
        "skill": name,
        "date": path.stem,
        "time": "",
        "kind": "curated",
        "author": "unknown",
        "session": None,
        "tags": [],
        "feature": None,
        "invocation_id": None,
        "signal": "mixed",
        "source": None,
        "impact": "unknown",
        "outcome": "unknown",
        "status": disposition.get("status", "open"),
        "resolution": disposition.get("note"),
        "privacy_reviewed": privacy_reviewed,
        "privacy_review": privacy_review,
        "resolution_privacy_reviewed": disposition.get("privacy_reviewed", False),
        "links": disposition.get("links", {}),
        "updated": disposition.get("updated"),
        "text": body,
        "file": str(path),
        "entry_sha256": body_hash,
        "note_sha256": body_hash,
        "delivery": "pending" if pending else "source",
        "delivery_conflict": False,
        "_status_projection": disposition,
        "_privacy_header_claim": False,
        "_legacy_note_sha256": body_hash,
    }


def _parse_entries_unlocked(name: str) -> list[dict]:
    files = _iter_feedback_files(name)
    if not files:
        return []
    statuses_by_directory = {
        path.parent: _read_object_sidecar(
            path.parent / ".status.json", "feedback status"
        )
        for path in files
    }
    delivery_states = _delivery_states(name)
    entries: list[dict] = []
    for path in files:
        try:
            text = path.read_text()
        except OSError as exc:
            raise FeedbackError(f"cannot read feedback note {path}: {exc}") from exc
        statuses = statuses_by_directory[path.parent]
        pending = path.parent == _note_outbox_dir(name)
        matches = list(
            re.finditer(
                r"(?ms)^### (?P<header>[^\n]+)\n\n(?P<body>.*?)(?=^### |\Z)",
                text,
            )
        )
        if not matches:
            if _empty_managed_note_file(text):
                continue
            entries.append(_curated_entry(name, path, text, statuses, pending))
            continue
        unmanaged = _without_matches(text, matches)
        if not _empty_managed_note_file(unmanaged):
            entries.append(_curated_entry(name, path, unmanaged, statuses, pending))
        for index, match in enumerate(matches, start=1):
            header = match.group("header")
            raw_body = match.group("body")
            # Blocks end "\n\n" before the next block; since task 0070 the last
            # block of a file ends with a single newline.
            if raw_body.endswith("\n\n"):
                raw_note = raw_body[:-2]
            elif raw_body.endswith("\n"):
                raw_note = raw_body[:-1]
            else:
                raw_note = raw_body
            body = raw_body.strip()
            parts = [part.strip() for part in header.split("·")]
            metadata = {
                key: value
                for part in parts[3:]
                if "=" in part
                for key, value in [part.split("=", 1)]
            }
            feedback_id = metadata.get("id")
            if not feedback_id:
                digest = hashlib.sha256(
                    f"{path.name}:{index}:{header}:{body}".encode()
                ).hexdigest()[:8]
                feedback_id = f"{path.stem.replace('-', '')}-{index:03d}-{digest}"
            disposition = statuses.get(feedback_id, {})
            kind = parts[1] if len(parts) > 1 else "unknown"
            status = disposition.get("status", "open")
            if not disposition and kind == "praise":
                status = "observed"
            entry_hash = _entry_sha256(header, body)
            privacy_review = disposition.get("privacy_review")
            privacy_reviewed = metadata.get(
                "privacy-reviewed"
            ) == "true" or _stored_privacy_review_matches(
                disposition,
                entry_sha256=entry_hash,
                findings=_text_privacy_findings(body),
            )
            delivery = "pending" if pending else "source"
            delivery_conflict = False
            if not pending and feedback_id in delivery_states:
                state = delivery_states[feedback_id]
                if state.get("entry_sha256") == entry_hash:
                    delivery = "delivered"
                else:
                    delivery_conflict = True
            entries.append(
                {
                    "id": feedback_id,
                    "skill": name,
                    "date": path.stem,
                    "time": parts[0] if parts else "",
                    "kind": kind,
                    "author": parts[2] if len(parts) > 2 else "unknown",
                    "session": metadata.get("session"),
                    "tags": [tag for tag in metadata.get("tags", "").split(",") if tag],
                    "feature": metadata.get("feature"),
                    "invocation_id": metadata.get("invocation"),
                    "signal": metadata.get("signal") or _default_signal(kind),
                    "source": metadata.get("source"),
                    "impact": metadata.get("impact"),
                    "outcome": metadata.get("outcome"),
                    "status": status,
                    "resolution": disposition.get("note"),
                    "privacy_reviewed": privacy_reviewed,
                    "privacy_review": privacy_review,
                    "resolution_privacy_reviewed": disposition.get(
                        "privacy_reviewed", False
                    ),
                    "links": disposition.get("links", {}),
                    "updated": disposition.get("updated"),
                    "text": body,
                    "file": str(path),
                    "entry_sha256": entry_hash,
                    "note_sha256": hashlib.sha256(body.encode()).hexdigest(),
                    "delivery": delivery,
                    "delivery_conflict": delivery_conflict,
                    "skill_version": metadata.get("version"),
                    "artifact_copy": metadata.get("copy"),
                    "installed_version": metadata.get("installed-version"),
                    "recorder": {
                        "harness": metadata.get("harness"),
                        "model": metadata.get("model"),
                        "sandbox": metadata.get("sandbox"),
                    },
                    "_status_projection": disposition,
                    "_privacy_header_claim": metadata.get("privacy-reviewed") == "true",
                    "_legacy_note_sha256": hashlib.sha256(
                        raw_note.encode()
                    ).hexdigest(),
                }
            )
    by_id: dict[str, list[dict]] = {}
    for entry in entries:
        by_id.setdefault(entry["id"], []).append(entry)

    result: list[dict] = []
    for duplicates in by_id.values():
        if len(duplicates) == 1:
            result.extend(duplicates)
            continue
        fingerprints = {
            (
                entry["entry_sha256"],
                entry["status"],
                entry["resolution"],
                entry["resolution_privacy_reviewed"],
                json.dumps(entry["privacy_review"], sort_keys=True),
                json.dumps(entry["links"], sort_keys=True),
                entry["updated"],
            )
            for entry in duplicates
        }
        if len(fingerprints) == 1:
            # A retry can persist the destination before pruning the outbox.
            # Prefer the canonical copy, but only when the immutable record and
            # disposition are exact matches.
            chosen = max(
                duplicates,
                key=lambda entry: DELIVERY_STATES.index(entry["delivery"]),
            )
            if chosen["delivery"] != "delivered" and any(
                entry["delivery"] == "pending" for entry in duplicates
            ):
                chosen["delivery"] = "pending"
            result.append(chosen)
            continue
        for entry in duplicates:
            entry["delivery_conflict"] = True
        result.extend(duplicates)
    return result


def _parse_entries(name: str) -> list[dict]:
    lock = _notes_lock_path()
    if not lock.exists():
        return _parse_entries_unlocked(name)
    with _file_lock(lock, shared=True, private=True):
        return _parse_entries_unlocked(name)
