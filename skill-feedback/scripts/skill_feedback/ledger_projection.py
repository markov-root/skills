"""Doctor's view of the event ledger, from an append-verified projection (task 0073).

Doctor validates and secret-screens every ledger line, but from the ~92% of lines that
are ``invocation.*`` events it reads only a few fields. Parsing the whole ledger as
JSON on every run was most of doctor's time, so this module keeps a *projection*: the
facts doctor needs, per line, for a verified byte prefix of the ledger. The ledger
format and every other reader are unchanged.

* **What it holds.** For each event line of the prefix: the event (``invocation.*``
  events reduced to :data:`INVOCATION_FIELDS`, every other type whole), the
  likely-secret field paths per event id, and per-type counts of unknown-type lines.
  Ledger events carry no note text, so neither does the projection.
* **Verification.** The projection records how many leading ledger bytes it covers
  and their SHA-256. A read hashes that many bytes of the ledger; any difference (a
  delete or retention rewrite, a truncation, an edit) discards the projection and the
  whole file is inspected. A match inspects only the appended tail. The projection is
  also bound to a fingerprint of the code that derives it (``model``, ``privacy``,
  ``read_inspect`` and this module), and each segment to a digest of its own bytes,
  so a new release or a damaged cache file falls back to the full inspection.
* **Segments.** The file is a header line followed by segments, each one line of
  segment header and one line of body, covering the ledger bytes appended since the
  previous segment. A run that inspected an appended tail adds one segment with a
  single append, so a growing ledger never rewrites the whole projection. A cold
  build, a damaged or over-long segment chain, or a stale file is replaced atomically
  with one segment. A run that found an invalid ledger line, or a ledger not ending in
  a newline, does not extend the projection.
* **Storage.** ``<feedback home>/cache/ledger-projection.json`` (0600, in the 0700
  cache directory), never consulted when ``SKILL_FEEDBACK_CACHE=0``. A rewrite of the
  ledger deletes it (``storage._write_events_unlocked``), so deleted events do not
  linger in the cache.

Doctor's output is identical with the projection cold, warm or off: the reduced
fields are every field doctor reads from an invocation event.
"""

from __future__ import annotations

import codecs
import hashlib
import io
import json
import locale
import os
from pathlib import Path

from . import derived_cache
from .derived_cache import KeySet
from .privacy import _likely_secret_fields
from .read_inspect import _inspect_event_ledger, _inspect_ledger_lines
from .storage import (
    FEEDBACK_HOME,
    _event_lock_path,
    _event_path,
    _file_lock,
    valid_line_cache,
)

PROJECTION_FORMAT = "skill-feedback-ledger-projection/v1"
PROJECTION_FILE = derived_cache.LEDGER_PROJECTION_FILE
#: Past this many segments the next extension rewrites the file as one segment.
MAX_SEGMENTS = 32

#: The fields of an ``invocation.*`` event doctor reads (``None``: the whole value;
#: a tuple: those keys of a nested object). Everything else is dropped from the
#: projection. A doctor check that starts reading another invocation field must add
#: it here; the cold/warm/off equivalence tests catch a missing one.
INVOCATION_FIELDS: dict[str, tuple[str, ...] | None] = {
    "event_id": None,
    "event_type": None,
    "origin": None,
    "privacy": ("content_included",),
    "session": ("id",),
    "skill": ("name",),
    "payload": ("outcome", "feature"),
}


def reduce_event(event: dict) -> dict:
    """*event* as the projection keeps it: invocation events reduced, others whole."""
    event_type = event.get("event_type")
    if not (isinstance(event_type, str) and event_type.startswith("invocation.")):
        return event
    reduced: dict = {}
    for field, keys in INVOCATION_FIELDS.items():
        if field not in event:
            continue
        value = event[field]
        if keys is not None and isinstance(value, dict):
            value = {key: value[key] for key in keys if key in value}
        reduced[field] = value
    return reduced


class _Projection:
    """The verified content of a projection file (or an empty, cold one)."""

    def __init__(self) -> None:
        self.prefix_bytes = 0
        self.lines = 0
        self.hasher = hashlib.sha256()
        self.events: list[dict] = []
        self.secrets: dict[str, list[str]] = {}
        self.unknown: dict[str, int] = {}
        self.segments = 0
        self.file_bytes = 0  # length of the verified file content; 0 = rewrite it

    @property
    def cold(self) -> bool:
        return self.segments == 0


def doctor_ledger(
    unknown_types: dict[str, int],
) -> tuple[list[dict], list[dict], dict[str, list[str]]]:
    """``(events, ledger errors, likely-secret fields by event id)`` for doctor.

    *unknown_types* receives per-type counts of skipped unknown-type lines.
    Invocation events come back reduced whenever the projection is in use. With the
    projection off or unusable this is the plain full inspection.
    """
    fingerprint = _fingerprint()
    if fingerprint is None:
        return _uncached(unknown_types)
    path = _event_path()
    if not path.exists():
        return [], [], {}
    try:
        with _file_lock(_event_lock_path(), shared=True, private=True):
            data = path.read_bytes()
            identity = _identity(path)
    except OSError:
        return _uncached(unknown_types)
    projection = _load(fingerprint, data)
    tail = data[projection.prefix_bytes :]
    try:
        lines = io.TextIOWrapper(io.BytesIO(tail), encoding="utf-8").read().splitlines()
    except UnicodeDecodeError:
        # The full read reports (or raises) exactly as it always did.
        return _uncached(unknown_types)
    # A cold build sees every line, so it keeps the per-line key sets complete (each
    # saves exactly the keys kept in this run); a warm run sees only the tail and
    # leaves them alone.
    known = secret_free = None
    if projection.cold:
        known = valid_line_cache()
        secret_free = KeySet.open(
            FEEDBACK_HOME, "ledger-secret-free-lines", "privacy", "model"
        )
    line_keys: list[bytes | None] = []
    unknown: dict[str, int] = {}
    tail_events, errors = _inspect_ledger_lines(
        lines,
        first_line=projection.lines + 1,
        known=known,
        unknown_types=unknown,
        line_keys=line_keys,
    )
    secrets: dict[str, list[str]] = {}
    reduced = []
    for event, key in zip(tail_events, line_keys):
        if secret_free is not None and key is not None and key in secret_free:
            secret_free.keep(key)
        else:
            fields = _likely_secret_fields(event)
            if fields:
                secrets[event["event_id"]] = fields
            elif secret_free is not None and key is not None:
                secret_free.keep(key)
        reduced.append(reduce_event(event))
    for key_set in (known, secret_free):
        if key_set is not None:
            key_set.save()
    if tail and not errors and data.endswith(b"\n"):
        _extend(
            fingerprint,
            projection,
            identity,
            tail,
            len(lines),
            {"events": reduced, "secrets": list(secrets.items()), "unknown": unknown},
        )
    events = projection.events + reduced
    all_secrets = {**projection.secrets}
    for event_id, fields in secrets.items():
        all_secrets[event_id] = fields
    for label, count in (*projection.unknown.items(), *unknown.items()):
        unknown_types[label] = unknown_types.get(label, 0) + count
    return events, errors, all_secrets


def _uncached(
    unknown_types: dict[str, int],
) -> tuple[list[dict], list[dict], dict[str, list[str]]]:
    """The full inspection, with the per-line key-set caches when caching is on."""
    line_keys: list[bytes | None] = []
    events, errors = _inspect_event_ledger(unknown_types, line_keys)
    secret_free = KeySet.open(
        FEEDBACK_HOME, "ledger-secret-free-lines", "privacy", "model"
    )
    secrets: dict[str, list[str]] = {}
    for event, key in zip(events, line_keys):
        if secret_free is not None and key is not None and key in secret_free:
            secret_free.keep(key)
            continue
        fields = _likely_secret_fields(event)
        if fields:
            secrets[event["event_id"]] = fields
        elif secret_free is not None and key is not None:
            secret_free.keep(key)
    if secret_free is not None:
        secret_free.save()
    return events, errors, secrets


def _fingerprint() -> str | None:
    """The code fingerprint, or None when the projection must not be used.

    Off with ``SKILL_FEEDBACK_CACHE=0``, without a store, and unless the ledger is
    read as UTF-8 (the tail is decoded on its own, which is exact only for UTF-8).
    """
    if not derived_cache.enabled() or not FEEDBACK_HOME.is_dir():
        return None
    try:
        if codecs.lookup(locale.getpreferredencoding(False)).name != "utf-8":
            return None
    except LookupError:
        return None
    return derived_cache.code_fingerprint(
        "model", "privacy", "read_inspect", "ledger_projection"
    )


def _projection_path() -> Path:
    return derived_cache.cache_dir(FEEDBACK_HOME) / PROJECTION_FILE


def _identity(path: Path) -> tuple[int, int, int]:
    stat = os.stat(path)
    return stat.st_dev, stat.st_ino, stat.st_size


def _file_header(fingerprint: str) -> bytes:
    header = {"format": PROJECTION_FORMAT, "fingerprint": fingerprint}
    return json.dumps(header, separators=(",", ":")).encode() + b"\n"


def _load(fingerprint: str, data: bytes) -> _Projection:
    """The verified projection of a prefix of *data*; empty when absent or unusable.

    Segments are read in order while each is intact and continues the previous one.
    A damaged or discontinuous segment ends the chain (and the next extension
    rewrites the file). The chain is then used only if the ledger's leading bytes
    still hash to its end digest; otherwise the projection is empty (cold)."""
    projection = _Projection()
    try:
        raw = _projection_path().read_bytes()
    except OSError:
        return projection
    header = _file_header(fingerprint)
    if not raw.startswith(header):
        return projection
    offset = len(header)
    prefix_bytes = lines = 0
    prefix_sha256 = None
    events: list[dict] = []
    secrets: dict[str, list[str]] = {}
    unknown: dict[str, int] = {}
    segments = 0
    intact = True
    while offset < len(raw):
        segment = _segment(raw, offset, prefix_bytes, lines)
        if segment is None:
            intact = False
            break
        offset, prefix_bytes, lines, prefix_sha256, body = segment
        events.extend(body["events"])
        for event_id, fields in body["secrets"]:
            secrets[event_id] = fields
        for label, count in body["unknown"].items():
            unknown[label] = unknown.get(label, 0) + count
        segments += 1
    if not segments or prefix_bytes > len(data):
        return projection
    hasher = hashlib.sha256(memoryview(data)[:prefix_bytes])
    if hasher.hexdigest() != prefix_sha256:
        return projection
    projection.prefix_bytes = prefix_bytes
    projection.lines = lines
    projection.hasher = hasher
    projection.events = events
    projection.secrets = secrets
    projection.unknown = unknown
    projection.segments = segments
    projection.file_bytes = offset if intact else 0
    return projection


def _segment(raw: bytes, offset: int, start: int, lines: int):
    """``(next offset, end, lines, end digest, body)`` of the segment at *offset*.

    None unless the segment is complete, its body matches its digest, it starts where
    the previous one ended, and its body has the expected shape."""
    header_end = raw.find(b"\n", offset)
    if header_end < 0:
        return None
    try:
        header = json.loads(raw[offset:header_end])
        if not isinstance(header, dict) or header.get("start") != start:
            return None
        end, total_lines, size = header["end"], header["lines"], header["body_bytes"]
        if not (
            type(end) is int
            and type(total_lines) is int
            and type(size) is int
            and end > start
            and total_lines >= lines
            and size >= 0
        ):
            return None
        body_start = header_end + 1
        body_end = body_start + size
        if raw[body_end : body_end + 1] != b"\n":
            return None
        body_bytes = raw[body_start:body_end]
        if hashlib.sha256(body_bytes).hexdigest() != header.get("body_sha256"):
            return None
        body = json.loads(body_bytes)
        if not _valid_body(body):
            return None
        end_sha256 = header["end_sha256"]
        if not isinstance(end_sha256, str):
            return None
    except (ValueError, KeyError, TypeError):
        return None
    return body_end + 1, end, total_lines, end_sha256, body


def _valid_body(body: object) -> bool:
    if not isinstance(body, dict):
        return False
    events, secrets, unknown = (
        body.get("events"),
        body.get("secrets"),
        body.get("unknown"),
    )
    return (
        isinstance(events, list)
        and all(isinstance(event, dict) for event in events)
        and isinstance(secrets, list)
        and all(
            isinstance(item, list)
            and len(item) == 2
            and isinstance(item[0], str)
            and isinstance(item[1], list)
            and all(isinstance(field, str) for field in item[1])
            for item in secrets
        )
        and isinstance(unknown, dict)
        and all(type(count) is int and count > 0 for count in unknown.values())
    )


def _segment_bytes(
    start: int, end: int, lines: int, end_sha256: str, body: dict
) -> bytes:
    body_bytes = json.dumps(body, separators=(",", ":")).encode()
    header = {
        "start": start,
        "end": end,
        "lines": lines,
        "end_sha256": end_sha256,
        "body_bytes": len(body_bytes),
        "body_sha256": hashlib.sha256(body_bytes).hexdigest(),
    }
    return (
        json.dumps(header, separators=(",", ":")).encode() + b"\n" + body_bytes + b"\n"
    )


def _extend(
    fingerprint: str,
    projection: _Projection,
    identity: tuple[int, int, int],
    tail: bytes,
    tail_lines: int,
    body: dict,
) -> bool:
    """Make the projection cover the ledger as read; False when it was not written.

    Written under the shared event lock, and only if the ledger is still the file
    that was read (appends since are fine: the projection covers a prefix of it). A
    rewrite holds the lock exclusively while it replaces the ledger and deletes the
    projection, so no projection of a rewritten-away ledger is written after it.
    """
    start = projection.prefix_bytes
    hasher = projection.hasher.copy()
    hasher.update(tail)
    end = start + len(tail)
    lines = projection.lines + tail_lines
    target = _projection_path()
    try:
        with _file_lock(_event_lock_path(), shared=True, private=True):
            device, inode, size = _identity(_event_path())
            if (device, inode) != identity[:2] or size < end:
                return False
            if (
                not projection.cold
                and projection.file_bytes
                and projection.segments < MAX_SEGMENTS
            ):
                return _append_segment(
                    target,
                    projection.file_bytes,
                    _segment_bytes(start, end, lines, hasher.hexdigest(), body),
                )
            whole = {
                "events": projection.events + body["events"],
                "secrets": [*projection.secrets.items(), *body["secrets"]],
                "unknown": _merged(projection.unknown, body["unknown"]),
            }
            content = _file_header(fingerprint) + _segment_bytes(
                0, end, lines, hasher.hexdigest(), whole
            )
            written = derived_cache.write_private(target, content)
            if written:
                # A writer killed between creating and renaming its temporary copy
                # leaves it behind; it holds ledger facts, so do not keep it.
                for stale in target.parent.glob(f".{PROJECTION_FILE}.*"):
                    try:
                        stale.unlink()
                    except OSError:
                        pass
            return written
    except OSError:
        return False


def _merged(first: dict[str, int], second: dict[str, int]) -> dict[str, int]:
    merged = dict(first)
    for label, count in second.items():
        merged[label] = merged.get(label, 0) + count
    return merged


def _append_segment(target: Path, expected_size: int, segment: bytes) -> bool:
    """Append *segment* if *target* still ends where the loaded chain ended.

    One ``write`` on an ``O_APPEND`` descriptor; a crash part-way leaves a damaged
    last segment, which the next load ignores (and the next extension rewrites)."""
    try:
        fd = os.open(target, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW)
    except OSError:
        return False
    try:
        stat = os.fstat(fd)
        if stat.st_size != expected_size or stat.st_mode & 0o077:
            return False
        return os.write(fd, segment) == len(segment)
    except OSError:
        return False
    finally:
        os.close(fd)
