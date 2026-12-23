"""Durable storage seam for skill-feedback.

AC-1 establishes the module boundary.  Ledger and projection I/O move behind
this seam without behavior changes as the later acceptance groups land.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import secrets
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from types import MappingProxyType
from collections.abc import Mapping

from .derived_cache import KeySet, discard_ledger_projection
from .model import (
    AUTOMATIC_COLLECTION_MODES,
    PRIVACY_CONFIG_VERSION,
    QUALITATIVE_PRIVACY_SCANNER_VERSION,
    FeedbackError,
    NotFound,
    IntegrityConflict,
    StoreUnwritable,
    UnknownEventType,
    _canonical_json,
    _empty_managed_note_file,
    _entry_sha256,
    _parse_timestamp,
    _utc_now,
    _validate_event,
    _skill_dirname,
    _validate_skill_reference,
    _without_matches,
)

__all__: tuple[str, ...] = ()

HOME = Path(os.environ.get("HOME", str(Path.home())))


def resolve_feedback_home(
    environment: Mapping[str, str] | None = None, *, platform: str | None = None
) -> tuple[Path, str]:
    """The one feedback-home resolver (task 0074): ``(path, source)``.

    ``source`` names the rule that chose the path: ``override``
    (``SKILL_FEEDBACK_HOME``), ``legacy`` (an existing
    ``~/Skills/exported-data/skill-feedback``, so old data is never stranded) or
    ``platform_default`` (XDG state, macOS Application Support, or Windows
    LOCALAPPDATA). ``environment`` defaults to the process environment; readers that
    resolve another process's stores pass that environment instead. An empty
    variable counts as unset.
    """
    env = os.environ if environment is None else environment
    home = Path(env.get("HOME") or str(Path.home()))
    explicit = env.get("SKILL_FEEDBACK_HOME")
    if explicit:
        if explicit == "~" or explicit.startswith("~/"):
            return home / explicit[2:], "override"
        return Path(explicit).expanduser(), "override"
    legacy = home / "Skills" / "exported-data" / "skill-feedback"
    if legacy.exists():
        return legacy, "legacy"
    platform = sys.platform if platform is None else platform
    if platform == "win32":
        local = Path(env.get("LOCALAPPDATA") or home / "AppData" / "Local")
        return local / "Skill Feedback", "platform_default"
    if platform == "darwin":
        return (
            home / "Library" / "Application Support" / "Skill Feedback",
            "platform_default",
        )
    state = Path(env.get("XDG_STATE_HOME") or home / ".local" / "state")
    return state / "skill-feedback", "platform_default"


def _feedback_home_source() -> str:
    """Which rule chose FEEDBACK_HOME: override, legacy, or platform_default."""
    return resolve_feedback_home()[1]


FEEDBACK_HOME = resolve_feedback_home()[0]

# ---- portable lock layer (task 0027) ------------------------------------------
#
# One lock abstraction with a conditionally imported backend: fcntl.flock on POSIX,
# msvcrt.locking on Windows. Importing the package never fails for lack of either;
# without a backend, exclusive (write) locks fail closed with an actionable error
# and shared (read) locks degrade to the existing best-effort unlocked read.

try:
    import fcntl as _fcntl
except ImportError:  # Windows, or a sandbox without fcntl
    _fcntl = None
_msvcrt = None
if _fcntl is None:
    try:
        import msvcrt as _msvcrt
    except ImportError:
        _msvcrt = None

LOCK_BACKEND = "fcntl" if _fcntl is not None else ("msvcrt" if _msvcrt else "none")
#: Whether the backend offers a true shared (reader) lock. msvcrt.locking has no
#: shared mode, so reads serialize on an exclusive lock there (reduced concurrency).
SHARED_LOCKS = LOCK_BACKEND == "fcntl"
#: Bounded wait for a contended msvcrt lock; fcntl.flock blocks like before.
LOCK_TIMEOUT_SECONDS = 30.0

_STORE_ERRNOS = frozenset({errno.EROFS, errno.EACCES, errno.EPERM})

STORE_HINT = (
    "set SKILL_FEEDBACK_HOME to a writable directory (for example one inside the "
    "workspace) or grant write access to the feedback store"
)


def _store_unwritable(path: Path, exc: OSError) -> StoreUnwritable:
    reason = exc.strerror or exc.__class__.__name__
    return StoreUnwritable(
        f"feedback store is not writable: {path} ({reason}); nothing was recorded. "
        + STORE_HINT
    )


def _lock_acquire(handle, *, shared: bool) -> None:
    if _fcntl is not None:
        _fcntl.flock(handle.fileno(), _fcntl.LOCK_SH if shared else _fcntl.LOCK_EX)
        return
    if _msvcrt is not None:
        # One-byte region at offset 0; no shared mode, so every lock is exclusive.
        deadline = time.monotonic() + LOCK_TIMEOUT_SECONDS
        while True:
            handle.seek(0)
            try:
                _msvcrt.locking(handle.fileno(), _msvcrt.LK_NBLCK, 1)
                return
            except OSError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.05)
    raise OSError(errno.ENOLCK, "no file-lock backend is available")


def _lock_release(handle) -> None:
    if _fcntl is not None:
        _fcntl.flock(handle.fileno(), _fcntl.LOCK_UN)
    elif _msvcrt is not None:
        handle.seek(0)
        _msvcrt.locking(handle.fileno(), _msvcrt.LK_UNLCK, 1)


def _owned_by_caller(path: Path) -> bool:
    geteuid = getattr(os, "geteuid", None)
    if geteuid is None:
        return True
    try:
        return path.stat().st_uid == geteuid()
    except OSError:
        return False


def _restrict_mode(path: Path, mode: int) -> None:
    """Tighten *path* to *mode* only when it differs and the caller owns it.

    Never chmod a file or directory another user owns (a shared or sandbox-mounted
    store): the attempt fails with EPERM and protects nothing (task 0027)."""
    try:
        current = path.stat().st_mode & 0o777
    except OSError:
        return
    if current == mode or not _owned_by_caller(path):
        return
    try:
        path.chmod(mode)
    except OSError as exc:
        if exc.errno in _STORE_ERRNOS:
            raise _store_unwritable(path, exc) from exc
        raise


def _ensure_private_directory(path: Path) -> None:
    try:
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError as exc:
        if exc.errno in _STORE_ERRNOS:
            raise _store_unwritable(path, exc) from exc
        raise
    _restrict_mode(path, 0o700)


@contextmanager
def _file_lock(path: Path, *, shared: bool = False, private: bool = False):
    """Hold a process lock for the complete transaction guarded by *path*."""
    if shared:
        # Inspection must remain usable in read-only sandboxes. Existing writers
        # publish the lock before mutation; a missing legacy lock therefore
        # permits a best-effort read without creating repository or state files.
        if not path.exists():
            yield
            return
        try:
            handle = path.open("r", encoding="utf-8")
        except OSError:
            yield
            return
        with handle:
            try:
                _lock_acquire(handle, shared=SHARED_LOCKS)
            except OSError:
                yield
            else:
                try:
                    yield
                finally:
                    _lock_release(handle)
        return
    try:
        if private:
            _ensure_private_directory(path.parent)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
        handle = path.open("a+", encoding="utf-8")
    except OSError as exc:
        if exc.errno in _STORE_ERRNOS:
            raise _store_unwritable(path.parent, exc) from exc
        raise
    with handle:
        if private:
            _restrict_mode(path, 0o600)
        try:
            _lock_acquire(handle, shared=False)
        except OSError as exc:
            raise StoreUnwritable(
                f"cannot acquire the feedback store lock {path} "
                f"(backend {LOCK_BACKEND}): {exc.strerror or exc}; nothing was written"
            ) from exc
        try:
            yield
        finally:
            _lock_release(handle)


def lock_probe(home: Path | None = None) -> dict:
    """Bounded, ephemeral writability + lock probe of the store (doctor, task 0027).

    Creates one private probe file in the existing store, takes and releases an
    exclusive lock, then a shared one, and removes it. Never writes an event or a
    note and never creates the store directory itself."""
    home = FEEDBACK_HOME if home is None else home
    result = {
        "backend": LOCK_BACKEND,
        "shared_locks": SHARED_LOCKS,
        "status": "not_tested",
        "detail": None,
        "cleanup": "not_needed",
    }
    if LOCK_BACKEND == "none":
        result.update(status="blocked", detail="no file-lock backend is available")
        return result
    if not home.is_dir():
        result["detail"] = "store does not exist yet; it is created on first write"
        return result
    try:
        fd, raw = tempfile.mkstemp(prefix=".doctor-probe.", dir=home)
    except OSError as exc:
        result.update(status="blocked", detail=exc.strerror or str(exc))
        return result
    probe = Path(raw)
    try:
        with os.fdopen(fd, "a+", encoding="utf-8") as handle:
            _lock_acquire(handle, shared=False)
            _lock_release(handle)
            _lock_acquire(handle, shared=SHARED_LOCKS)
            _lock_release(handle)
        result["status"] = "ok"
    except OSError as exc:
        result.update(status="blocked", detail=exc.strerror or str(exc))
    finally:
        try:
            probe.unlink()
            result["cleanup"] = "removed"
        except OSError as exc:
            result["cleanup"] = f"failed: {exc.strerror or exc}"
    return result


def _write_json_atomic(path: Path, value: dict, *, mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    target_mode = (
        mode
        if mode is not None
        else (path.stat().st_mode & 0o777 if path.exists() else 0o644)
    )
    fd, raw_temp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temp = Path(raw_temp)
    try:
        with os.fdopen(fd, "w") as handle:
            json.dump(value, handle, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        temp.chmod(target_mode)
        os.replace(temp, path)
    finally:
        if temp.exists():
            temp.unlink()


def _write_text_atomic(path: Path, content: str, *, mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    target_mode = (
        mode
        if mode is not None
        else (path.stat().st_mode & 0o777 if path.exists() else 0o644)
    )
    fd, raw_temp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temp = Path(raw_temp)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        temp.chmod(target_mode)
        os.replace(temp, path)
    finally:
        if temp.exists():
            temp.unlink()


def _write_bytes_atomic(path: Path, content: bytes, *, mode: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, raw_temp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temp = Path(raw_temp)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        temp.chmod(mode)
        os.replace(temp, path)
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        if temp.exists():
            temp.unlink()


def _event_path() -> Path:
    return FEEDBACK_HOME / "events.jsonl"


def _event_lock_path() -> Path:
    return FEEDBACK_HOME / ".events.lock"


def _notes_lock_path() -> Path:
    return FEEDBACK_HOME / ".notes.lock"


def _note_outbox_dir(skill: str) -> Path:
    # Plugin references (task 0069) hold their pending notes here too; the
    # colon in the id maps to '--' in the filesystem directory name.
    return (
        FEEDBACK_HOME
        / "note-outbox"
        / _skill_dirname(_validate_skill_reference(skill))
        / "docs"
        / "feedback"
    )


def _last_invocation_path(skill: str) -> Path:
    """Task 0038: the newest ``run`` invocation of *skill* (private, content-free)."""
    return (
        FEEDBACK_HOME
        / "last-invocation"
        / f"{_skill_dirname(_validate_skill_reference(skill))}.json"
    )


def _write_last_invocation(skill: str, record: dict) -> None:
    """Atomically replace the skill's last-invocation pointer.

    Readers see the old or the new record, never a torn one. It is deliberately
    not fsynced (task 0034): the pointer is a convenience for ``--invocation
    last`` and losing it on power loss only leaves a later note unlinked.
    """
    path = _last_invocation_path(skill)
    _ensure_private_directory(path.parent)
    fd, raw_temp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temp = Path(raw_temp)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(record, handle, sort_keys=True)
            handle.write("\n")
        os.replace(temp, path)
    finally:
        if temp.exists():
            temp.unlink()


def _read_last_invocation(skill: str) -> dict | None:
    """The skill's last-invocation record, or None when absent or unreadable."""
    try:
        record = json.loads(_last_invocation_path(skill).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return record if isinstance(record, dict) else None


def _privacy_config_path() -> Path:
    return FEEDBACK_HOME / "privacy.json"


def _session_key_path() -> Path:
    return FEEDBACK_HOME / "session-hash.key"


def _session_key_lock_path() -> Path:
    return FEEDBACK_HOME / ".session-key.lock"


def _default_privacy_config() -> dict:
    return {
        "version": PRIVACY_CONFIG_VERSION,
        "automatic_collection": "off",
        "content_capture": False,
        "retention": {"mode": "unset", "days": None},
        "session_identifiers": "hmac-sha256",
        "note_locations": "skill-relative",
    }


def _read_privacy_config() -> tuple[dict, bool]:
    path = _privacy_config_path()
    if not path.exists():
        return _default_privacy_config(), False
    try:
        value = json.loads(path.read_text())
    except (json.JSONDecodeError, OSError) as exc:
        raise FeedbackError(f"cannot read privacy configuration {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise FeedbackError(f"privacy configuration must be an object: {path}")
    if value.get("version") == 1:
        expected = {
            "version",
            "automatic_collection",
            "content_capture",
            "retention_days",
        }
        unknown = set(value) - expected
        if unknown:
            raise FeedbackError(
                f"privacy configuration has unknown fields: {', '.join(sorted(unknown))}"
            )
        days = value.get("retention_days")
        if days is not None and (
            not isinstance(days, int) or isinstance(days, bool) or days < 1
        ):
            raise FeedbackError("retention_days must be null or at least 1")
        value = {
            **_default_privacy_config(),
            "automatic_collection": (
                "manifest_opt_in"
                if value.get("automatic_collection") is True
                else "off"
            ),
            "content_capture": value.get("content_capture"),
            "retention": {
                "mode": "days" if days is not None else "unset",
                "days": days,
            },
        }
    elif value.get("version") == 2:
        value = {
            **value,
            "version": PRIVACY_CONFIG_VERSION,
            "automatic_collection": (
                "manifest_opt_in"
                if value.get("automatic_collection") is True
                else "off"
            ),
        }
    config = _default_privacy_config()
    unknown = set(value) - set(config)
    if unknown:
        raise FeedbackError(
            f"privacy configuration has unknown fields: {', '.join(sorted(unknown))}"
        )
    config.update(value)
    if config["version"] != PRIVACY_CONFIG_VERSION:
        raise FeedbackError("unsupported privacy configuration version")
    if config["automatic_collection"] not in AUTOMATIC_COLLECTION_MODES:
        raise FeedbackError("automatic_collection must be off or manifest_opt_in")
    if config["content_capture"] is not False:
        raise FeedbackError("content_capture cannot be enabled in this release")
    retention = config["retention"]
    if not isinstance(retention, dict) or set(retention) != {"mode", "days"}:
        raise FeedbackError("retention must contain exactly mode and days")
    mode = retention["mode"]
    days = retention["days"]
    if mode not in ("unset", "forever", "days"):
        raise FeedbackError("retention.mode must be unset, forever, or days")
    if mode == "days":
        if not isinstance(days, int) or isinstance(days, bool) or days < 1:
            raise FeedbackError("retention.days must be at least 1 in days mode")
    elif days is not None:
        raise FeedbackError("retention.days must be null unless mode is days")
    if config["session_identifiers"] != "hmac-sha256":
        raise FeedbackError("session_identifiers must be hmac-sha256")
    if config["note_locations"] != "skill-relative":
        raise FeedbackError("note_locations must be skill-relative")
    return config, True


def _write_privacy_config(config: dict) -> Path:
    _ensure_private_directory(FEEDBACK_HOME)
    path = _privacy_config_path()
    _write_json_atomic(path, config, mode=0o600)
    return path


def _session_hash_key() -> bytes:
    path = _session_key_path()
    with _file_lock(_session_key_lock_path(), private=True):
        if not path.exists():
            _write_bytes_atomic(path, secrets.token_bytes(32), mode=0o600)
        try:
            key = path.read_bytes()
        except OSError as exc:
            raise FeedbackError(f"cannot read session hash key {path}: {exc}") from exc
        if len(key) != 32:
            raise FeedbackError(f"session hash key must be exactly 32 bytes: {path}")
        _restrict_mode(path, 0o600)
        return key


def _ledger_has_event_id(path: Path, event_id: object) -> bool:
    """Whether a ledger line already carries this top-level ``event_id``.

    Appending is the hot path of every instrumented CLI call, so it must not parse and validate
    the whole ledger (that grew linearly with every event ever recorded). A whitespace-tolerant
    textual pre-filter selects candidate lines and only those are parsed, so an id that appears
    nested inside another event never counts. Full-ledger validation stays with readers and
    ``doctor``. Call with the ledger lock held."""
    if not path.exists():
        return False
    needle = re.compile(r'"event_id"\s*:\s*' + re.escape(json.dumps(event_id)))
    try:
        with path.open(encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                if not needle.search(line):
                    continue
                try:
                    item = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise FeedbackError(
                        f"invalid event JSON at {path}:{line_number}: {exc}"
                    ) from exc
                if isinstance(item, dict) and item.get("event_id") == event_id:
                    return True
    except OSError as exc:
        raise FeedbackError(f"cannot read event ledger {path}: {exc}") from exc
    return False


def _append_event(event: dict, *, fresh: bool = False, durable: bool = True) -> Path:
    """Append one validated event.

    ``fresh`` asserts the event_id derives from an id minted in this process (a
    timestamped random ``_new_id``), so the duplicate scan of the whole ledger is
    skipped. ``durable=False`` writes and flushes without ``fsync``: the line
    survives the writer's own death (it is in the page cache) and becomes durable
    with the next fsync of the ledger — task 0034 uses this for ``run``'s started
    event, which the finished event's fsync then covers.
    """
    return EventLedger(_event_path()).append(
        event, check_duplicate=not fresh, durable=durable
    )


def _append_fresh_events(events: list[dict]) -> Path:
    """Append several validated, freshly minted events under one lock and one fsync.

    Task 0059: a harness hook records a whole call (started + finished) in one
    write. The events must carry ids minted in this process, so no duplicate scan.
    """
    for event in events:
        _validate_event(event)
    lines = "".join(
        json.dumps(event, separators=(",", ":"), sort_keys=True) + "\n"
        for event in events
    )
    path = _event_path()
    with _file_lock(_event_lock_path(), private=True):
        _ensure_private_directory(path.parent)
        with path.open("a", encoding="utf-8") as handle:
            _restrict_mode(path, 0o600)
            handle.write(lines)
            handle.flush()
            os.fsync(handle.fileno())
    return path


def _append_event_once(event: dict, *, durable: bool = True) -> tuple[Path, bool]:
    """Append *event* unless its stable event_id is already present."""
    path = _event_path()
    line = json.dumps(event, separators=(",", ":"), sort_keys=True) + "\n"
    with _file_lock(_event_lock_path(), private=True):
        if _ledger_has_event_id(path, event["event_id"]):
            return path, False
        _ensure_private_directory(path.parent)
        with path.open("a", encoding="utf-8") as handle:
            _restrict_mode(path, 0o600)
            handle.write(line)
            handle.flush()
            if durable:
                os.fsync(handle.fileno())
    return path, True


def _append_events_once_unlocked(events: list[dict]) -> int:
    """Append each validated event whose ``event_id`` the ledger lacks (task 0076).

    One parse of the ledger, one write, one fsync. The caller holds the event lock.
    Returns how many events were appended; the rest were already present.
    """
    path = _event_path()
    present = {
        event.get("event_id") for event in _parse_ledger(path, keep_unknown=True)
    }
    fresh: list[dict] = []
    for event in events:
        _validate_event(event)
        if event["event_id"] in present:
            continue
        present.add(event["event_id"])
        fresh.append(event)
    if not fresh:
        return 0
    lines = "".join(
        json.dumps(event, separators=(",", ":"), sort_keys=True) + "\n"
        for event in fresh
    )
    _ensure_private_directory(path.parent)
    with path.open("a", encoding="utf-8") as handle:
        _restrict_mode(path, 0o600)
        handle.write(lines)
        handle.flush()
        os.fsync(handle.fileno())
    return len(fresh)


def _scan_events_unlocked(path: Path, needle: str, predicate) -> list[dict]:
    """Events whose line contains the JSON string *needle* and satisfy *predicate*.

    A byte scan rejects non-matching lines before parsing, so a lookup by id costs one
    read of the ledger rather than a full parse and validation.
    """
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return []
    encoded = json.dumps(needle).encode()
    found = []
    for line in data.splitlines():
        if encoded not in line:
            continue
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and predicate(event):
            found.append(event)
    return found


def _scan_events(needle: str, predicate) -> list[dict]:
    path = _event_path()
    if not path.exists():
        return []
    with _file_lock(_event_lock_path(), shared=True, private=True):
        return _scan_events_unlocked(path, needle, predicate)


def _invocation_events_unlocked(path: Path, invocation_id: str) -> list[dict]:
    """Events naming *invocation_id*."""
    return _scan_events_unlocked(
        path, invocation_id, lambda event: event.get("invocation_id") == invocation_id
    )


def _append_invocation_finish(
    event: dict, *, require_started: bool
) -> tuple[Path, dict | None]:
    """Append a finish once per invocation; return the earlier finish instead if one exists.

    The check and the append share the ledger lock, so concurrent finishes cannot both land.
    """
    path = _event_path()
    invocation_id = event["invocation_id"]
    line = json.dumps(event, separators=(",", ":"), sort_keys=True) + "\n"
    with _file_lock(_event_lock_path(), private=True):
        related = _invocation_events_unlocked(path, invocation_id)
        for earlier in related:
            if earlier.get("event_type") == "invocation.finished":
                return path, earlier
        if require_started and not any(
            earlier.get("event_type") == "invocation.started" for earlier in related
        ):
            raise NotFound(
                f"unknown invocation id {invocation_id!r}: no invocation.started event; "
                "pass --allow-unknown to record a finish without a start"
            )
        _ensure_private_directory(path.parent)
        with path.open("a", encoding="utf-8") as handle:
            _restrict_mode(path, 0o600)
            handle.write(line)
            handle.flush()
            os.fsync(handle.fileno())
    return path, None


def _parse_ledger(path: Path, *, keep_unknown: bool = False) -> list[dict]:
    """Parse and validate the ledger at *path* (caller holds the lock).

    Forward-compatible (task 0027): a well-formed event of a type a newer release
    wrote is skipped, not fatal, so one new event type cannot make the whole ledger
    unreadable. Rewriters pass ``keep_unknown=True`` so such events survive a
    retention/delete/migration rewrite instead of being silently dropped; doctor
    counts them via :func:`ledger_unknown_event_types`.
    """
    if not path.exists():
        return []
    events = []
    try:
        lines = path.read_text().splitlines()
    except OSError as exc:
        raise FeedbackError(f"cannot read event ledger {path}: {exc}") from exc
    # Task 0073: skip re-validating a line already known to validate (the store's
    # own ledger only; see valid_line_cache).
    known = valid_line_cache() if path == _event_path() else None
    for line_number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError as exc:
            raise FeedbackError(
                f"invalid event JSON at {path}:{line_number}: {exc}"
            ) from exc
        key = known.key(line) if known is not None else None
        if key is not None and key in known:
            known.keep(key)
            events.append(event)
            continue
        try:
            _validate_event(event, reading=True)
        except UnknownEventType:
            if keep_unknown:
                events.append(event)
            continue
        events.append(event)
        if key is not None:
            known.keep(key)
    if known is not None:
        known.save()
    return events


def valid_line_cache() -> KeySet | None:
    """Digests of ledger lines known to pass ``_validate_event(reading=True)``.

    Task 0073: validation is a pure function of the line's bytes and the ``model``
    source, so a line that validated once validates again; the set is bound to a
    fingerprint of ``model.py`` and rebuilt when it changes. Unknown-type and invalid
    lines are never remembered, so they are re-checked (and re-reported) every read.
    None when caching is off or the store does not exist.
    """
    return KeySet.open(FEEDBACK_HOME, "ledger-valid-lines", "model")


def _read_events_unlocked(*, keep_unknown: bool = False) -> list[dict]:
    return _parse_ledger(_event_path(), keep_unknown=keep_unknown)


def _read_events() -> list[dict]:
    if not _event_path().exists():
        return []
    with _file_lock(_event_lock_path(), shared=True, private=True):
        return _read_events_unlocked()


class EventLedger:
    """Validated append-only event seam with one-use capability enforcement."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.lock_path = self.path.parent / ".events.lock"

    def _read_unlocked(self) -> list[dict]:
        return _parse_ledger(self.path)

    def append(
        self, event: dict, *, check_duplicate: bool = True, durable: bool = True
    ) -> Path:
        _validate_event(event)
        line = json.dumps(event, separators=(",", ":"), sort_keys=True) + "\n"
        with _file_lock(self.lock_path, private=True):
            if check_duplicate and _ledger_has_event_id(
                self.path, event.get("event_id")
            ):
                raise IntegrityConflict("event_id already exists in the ledger")
            if event.get("event_type") == "privacy.review.acknowledged":
                events = self._read_unlocked()
                nonce = (event.get("payload") or {}).get("capability_nonce")
                if any(
                    item.get("event_type") == "privacy.review.acknowledged"
                    and (item.get("payload") or {}).get("capability_nonce") == nonce
                    for item in events
                ):
                    raise IntegrityConflict(
                        "operator privacy-review capability was already consumed"
                    )
            _ensure_private_directory(self.path.parent)
            with self.path.open("a", encoding="utf-8") as handle:
                _restrict_mode(self.path, 0o600)
                handle.write(line)
                handle.flush()
                if durable:
                    os.fsync(handle.fileno())
        return self.path


class LedgerIndex:
    """Lock-scoped, immutable authorities derived only from ledger events.

    A plain immutable class, not a frozen dataclass (task 0073): the write hot path
    imports this module and must not pay for ``dataclasses``.
    """

    __slots__ = ("observations", "dispositions", "reviews")

    observations: Mapping[str, tuple[ObservationAuthority, ...]]
    dispositions: Mapping[str, DispositionAuthority]
    reviews: Mapping[str, ReviewAuthority]

    def __init__(
        self,
        *,
        observations: Mapping[str, tuple[ObservationAuthority, ...]],
        dispositions: Mapping[str, DispositionAuthority],
        reviews: Mapping[str, ReviewAuthority],
    ) -> None:
        object.__setattr__(self, "observations", observations)
        object.__setattr__(self, "dispositions", dispositions)
        object.__setattr__(self, "reviews", reviews)

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError(f"LedgerIndex is immutable; cannot set {name!r}")

    def __delattr__(self, name: str) -> None:
        raise AttributeError(f"LedgerIndex is immutable; cannot delete {name!r}")

    def __repr__(self) -> str:
        return (
            f"LedgerIndex(observations={len(self.observations)}, "
            f"dispositions={len(self.dispositions)}, reviews={len(self.reviews)})"
        )

    @classmethod
    def from_events(cls, events: list[dict]) -> "LedgerIndex":
        from .records import (
            DispositionAuthority,
            ObservationAuthority,
            ReviewAuthority,
        )

        observations: dict[str, list[ObservationAuthority]] = {}
        dispositions: dict[str, DispositionAuthority] = {}
        reviews: dict[str, ReviewAuthority] = {}
        for event in events:
            payload = event.get("payload") or {}
            feedback_id = payload.get("feedback_id")
            if not isinstance(feedback_id, str) or not feedback_id:
                continue
            event_type = event.get("event_type")
            if event_type == "observation.recorded":
                digest = payload.get("note_digest") or {}
                body_sha256 = (
                    digest.get("sha256")
                    if isinstance(digest, dict)
                    and digest.get("canonicalization") == "body-v1"
                    else None
                )
                authority = ObservationAuthority(
                    feedback_id=feedback_id,
                    skill=(event.get("skill") or {}).get("name"),
                    kind=payload.get("kind"),
                    author=(event.get("actor") or {}).get("id"),
                    actor_type=(event.get("actor") or {}).get("type"),
                    signal=payload.get("signal"),
                    source=event.get("source"),
                    feature=payload.get("feature"),
                    impact=payload.get("impact"),
                    outcome=payload.get("outcome"),
                    invocation_id=event.get("invocation_id"),
                    session=(event.get("session") or {}).get("id"),
                    tags=tuple(event.get("tags") or ()),
                    note_sha256=payload.get("note_sha256"),
                    body_sha256=body_sha256,
                    entry_sha256=payload.get("entry_sha256"),
                    canonicalization=payload.get("canonicalization"),
                    note_file=payload.get("note_file"),
                    delivery=payload.get("delivery", "source"),
                    event_id=event.get("event_id"),
                    links_json=_canonical_json(payload.get("links") or {}),
                )
                observations.setdefault(feedback_id, []).append(authority)
            elif event_type == "disposition.changed":
                dispositions[feedback_id] = DispositionAuthority(
                    feedback_id=feedback_id,
                    status=payload.get("status"),
                    rationale_sha256=payload.get("rationale_sha256"),
                    links_json=_canonical_json(payload.get("links") or {}),
                    event_id=event.get("event_id"),
                )
            elif event_type == "privacy.review.acknowledged":
                reviews[feedback_id] = ReviewAuthority(
                    feedback_id=feedback_id,
                    entry_sha256=payload.get("entry_sha256"),
                    findings_sha256=payload.get("findings_sha256"),
                    scanner_version=payload.get("scanner_version"),
                    event_id=event.get("event_id"),
                )
        return cls(
            observations=MappingProxyType(
                {key: tuple(value) for key, value in observations.items()}
            ),
            dispositions=MappingProxyType(dispositions),
            reviews=MappingProxyType(reviews),
        )

    @classmethod
    def read(cls) -> "LedgerIndex":
        path = _event_path()
        if not path.exists():
            return cls.from_events([])
        with _file_lock(_event_lock_path(), shared=True, private=True):
            return cls.from_events(_read_events_unlocked())

    def origins_for(self, feedback_id: str) -> tuple[ObservationAuthority, ...]:
        return self.observations.get(feedback_id, ())


class LedgerIndexOnce:
    """Read the ledger into a ``LedgerIndex`` at most once per command (task 0044).

    Each read is still a single shared-lock snapshot (ADR 0017); the snapshot is
    simply shared by every per-skill reconciliation in one read-only command
    instead of being rebuilt per skill. A failed read is remembered and re-raised
    to every caller, exactly as repeated reads would have failed.
    """

    def __init__(self, events: list[dict] | None = None) -> None:
        """Optionally seed from events the caller already read and validated in full."""
        self._loaded = events is not None
        self._index: LedgerIndex | None = (
            LedgerIndex.from_events(events) if events is not None else None
        )
        self._error: FeedbackError | OSError | None = None

    def get(self) -> LedgerIndex:
        if not self._loaded:
            self._loaded = True
            try:
                self._index = LedgerIndex.read()
            except (FeedbackError, OSError) as exc:
                self._error = exc
        if self._error is not None:
            raise self._error
        assert self._index is not None
        return self._index


def _write_events_unlocked(events: list[dict]) -> Path:
    _ensure_private_directory(FEEDBACK_HOME)
    path = _event_path()
    fd, raw_temp = tempfile.mkstemp(prefix=".events.", dir=FEEDBACK_HOME)
    temp = Path(raw_temp)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            for event in events:
                handle.write(
                    json.dumps(event, separators=(",", ":"), sort_keys=True) + "\n"
                )
            handle.flush()
            os.fsync(handle.fileno())
        temp.chmod(0o600)
        # Task 0073: the doctor projection may hold events this rewrite removes;
        # delete it first so a crash cannot leave it behind.
        discard_ledger_projection(FEEDBACK_HOME)
        os.replace(temp, path)
        _restrict_mode(path, 0o600)
        directory_fd = os.open(FEEDBACK_HOME, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        if temp.exists():
            temp.unlink()
    return path


def _read_object_sidecar(path: Path, label: str) -> dict[str, dict]:
    if not path.exists():
        return {}
    try:
        value = json.loads(path.read_text())
    except (json.JSONDecodeError, OSError) as exc:
        raise FeedbackError(f"cannot read {label} {path}: {exc}") from exc
    if not isinstance(value, dict) or not all(
        isinstance(key, str) and isinstance(item, dict) for key, item in value.items()
    ):
        raise FeedbackError(f"invalid {label} data: {path}")
    return value


def _read_delivery_sidecar(path: Path) -> dict[str, dict]:
    states = _read_object_sidecar(path, "feedback delivery")
    required = {
        "from",
        "to",
        "entry_sha256",
        "note_sha256",
        "delivered_at",
    }
    for feedback_id, state in states.items():
        if set(state) != required:
            raise FeedbackError(
                f"feedback delivery {path} entry {feedback_id!r} must contain "
                f"exactly {', '.join(sorted(required))}"
            )
        if not isinstance(state["from"], str) or not re.fullmatch(
            r"note-outbox/[^/]+/docs/feedback/[^/]+\.md", state["from"]
        ):
            raise FeedbackError(
                f"feedback delivery {path} entry {feedback_id!r} has invalid from"
            )
        if not isinstance(state["to"], str) or not re.fullmatch(
            r"docs/feedback/[^/]+\.md", state["to"]
        ):
            raise FeedbackError(
                f"feedback delivery {path} entry {feedback_id!r} has invalid to"
            )
        for key in ("entry_sha256", "note_sha256"):
            if not isinstance(state[key], str) or not re.fullmatch(
                r"[0-9a-f]{64}", state[key]
            ):
                raise FeedbackError(
                    f"feedback delivery {path} entry {feedback_id!r} has invalid {key}"
                )
        if not isinstance(state["delivered_at"], str):
            raise FeedbackError(
                f"feedback delivery {path} entry {feedback_id!r} has invalid delivered_at"
            )
        _parse_timestamp(state["delivered_at"], "delivery delivered_at")
    return states


def _managed_note_records(
    directory: Path,
) -> tuple[dict[str, list[dict]], dict[Path, str], list[str]]:
    records: dict[str, list[dict]] = {}
    contents: dict[Path, str] = {}
    unmanaged: list[str] = []
    if not directory.is_dir():
        return records, contents, unmanaged
    try:
        paths = sorted(directory.glob("*.md"))
    except OSError as exc:
        raise FeedbackError(
            f"cannot enumerate feedback notes {directory}: {exc}"
        ) from exc
    for path in paths:
        try:
            text = path.read_text()
        except OSError as exc:
            raise FeedbackError(f"cannot read feedback note {path}: {exc}") from exc
        contents[path] = text
        matches = list(
            re.finditer(
                r"(?ms)^### (?P<header>[^\n]+)\n\n(?P<body>.*?)(?=^### |\Z)",
                text,
            )
        )
        if not matches:
            if not _empty_managed_note_file(text):
                unmanaged.append(str(path))
            continue
        if not _empty_managed_note_file(_without_matches(text, matches)):
            unmanaged.append(str(path))
        for match in matches:
            header = match.group("header")
            body = match.group("body").strip()
            parts = [piece.strip() for piece in header.split("·")]
            metadata = {
                key: value
                for part in parts[3:]
                if "=" in part
                for key, value in [part.split("=", 1)]
            }
            feedback_id = metadata.get("id")
            if not feedback_id:
                unmanaged.append(f"{path}: structured entry without explicit id")
                continue
            block = f"### {header}\n\n{body}\n\n"
            records.setdefault(feedback_id, []).append(
                {
                    "id": feedback_id,
                    "path": path,
                    "filename": path.name,
                    "header": header,
                    "body": body,
                    "block": block,
                    "entry_sha256": _entry_sha256(header, body),
                    "note_sha256": hashlib.sha256(body.encode()).hexdigest(),
                    "start": match.start(),
                    "end": match.end(),
                }
            )
    return records, contents, unmanaged


def _require_authoritative_review(
    authorization: PromotionAuthorization, ledger_path: Path
) -> None:
    """A sealed operator privacy-review authority must exist on the current
    ledger for the exact (entry, findings, scanner) tuple — never re-derived."""
    if not ledger_path.is_file():
        raise IntegrityConflict("privacy review authority ledger is absent")
    try:
        lines = ledger_path.read_text().splitlines()
    except OSError as exc:
        raise FeedbackError(
            f"cannot read privacy review ledger {ledger_path}: {exc}"
        ) from exc
    for line in lines:
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("event_type") != "privacy.review.acknowledged":
            continue
        payload = event.get("payload") or {}
        if (
            payload.get("feedback_id") == authorization.feedback_id
            and payload.get("entry_sha256") == authorization.entry_sha256
            and isinstance(payload.get("findings_sha256"), str)
            and payload.get("scanner_version") == authorization.privacy_scanner_version
        ):
            return
    raise IntegrityConflict(
        "no valid operator privacy review is bound to the delivery tuple"
    )


def _promote_record(authorization: PromotionAuthorization, source_text: str) -> None:
    """Write the origin-verified block to the destination, copy the status
    projection, record delivery state after the body is durable, then prune the
    outbox record whose bytes are still the exact authorized bytes."""
    destination = Path(authorization.destination_dir)
    destination.mkdir(parents=True, exist_ok=True)
    target = destination / authorization.filename

    if authorization.note_action == "copy":
        content = ""
        if target.exists():
            try:
                content = target.read_text()
            except OSError as exc:
                raise FeedbackError(
                    f"cannot read destination feedback {target}: {exc}"
                ) from exc
        if not content:
            content = (
                f"# Feedback — {authorization.skill} — {Path(target).stem}\n\n"
                "<!-- Agent observations. Triage actionable problems and preserve "
                "proven useful behavior. -->\n\n"
            )
        if not content.endswith("\n\n"):
            content = content.rstrip() + "\n\n"
        # Task 0070: the delivered file ends with exactly one newline.
        content += authorization.block.rstrip("\n") + "\n"
        _write_text_atomic(target, content)

    dst_status_path = Path(authorization.destination_status_path)
    if (
        authorization.status_action == "copy"
        and authorization.pending_status is not None
    ):
        statuses = _read_object_sidecar(dst_status_path, "feedback status")
        statuses[authorization.feedback_id] = authorization.pending_status
        _write_json_atomic(dst_status_path, statuses)

    delivery_path = Path(authorization.delivery_path)
    delivery_states = _read_delivery_sidecar(delivery_path)
    delivery_states.setdefault(
        authorization.feedback_id,
        {
            "from": f"note-outbox/{authorization.skill}/docs/feedback/{authorization.filename}",
            "to": f"docs/feedback/{authorization.filename}",
            "entry_sha256": authorization.entry_sha256,
            "note_sha256": authorization.note_sha256,
            "delivered_at": _utc_now(),
        },
    )
    _write_json_atomic(delivery_path, delivery_states)

    outbox_path = Path(authorization.source_path)
    # Locate THIS record's exact authorized bytes by content and prune only those:
    # pruning an earlier entry shifts later offsets, and concurrent appends land
    # elsewhere, so fixed offsets are unsafe. Un-findable bytes = tampered → abort.
    authorized_block = authorization.source_original[
        authorization.start : authorization.end
    ]
    index = source_text.find(authorized_block)
    if index == -1:
        raise IntegrityConflict(
            "outbox changed during promotion; destination is durable but outbox retained"
        )
    updated = source_text[:index] + source_text[index + len(authorized_block) :]
    _write_text_atomic(outbox_path, updated)

    outbox_status_path = Path(authorization.outbox_status_path)
    if outbox_status_path.exists():
        outbox_statuses = _read_object_sidecar(outbox_status_path, "feedback status")
        outbox_statuses.pop(authorization.feedback_id, None)
        _write_json_atomic(outbox_status_path, outbox_statuses, mode=0o600)


def apply_delivery(
    authorization: PromotionAuthorization, environment: Mapping | None = None
) -> None:
    """Origin-bound, TOCTOU-reclosed delivery of exactly one verified record.

    Holds the notes lock and the event lock across the entire re-verify + write so
    no event can advance the ledger and no writer can race the destination write.
    A moved ledger head, changed outbox bytes, or an invalidated privacy review
    aborts before any promotion — never re-derives authorization from on-disk
    bytes (R6)."""
    ledger_path = Path(authorization.ledger_path)
    event_lock = ledger_path.parent / ".events.lock"
    notes_lock = Path(authorization.notes_lock_path)
    with _file_lock(notes_lock, private=True), _file_lock(event_lock, private=True):
        # The append-only ledger guarantees the origin event is immutable once
        # written, so re-confirm it is still present by id rather than requiring a
        # frozen whole-ledger head — a concurrent unrelated record legitimately
        # advances the head without touching this record's origin authority.
        if not any(
            event.get("event_id") == authorization.origin_event_id
            and event.get("event_type") == "observation.recorded"
            for event in EventLedger(ledger_path)._read_unlocked()
        ):
            raise IntegrityConflict(
                "origin event missing since the delivery authorization"
            )
        source = Path(authorization.source_path)
        if not source.is_file():
            raise IntegrityConflict("outbox record is absent before promotion")
        try:
            source_text = source.read_text()
        except OSError as exc:
            raise FeedbackError(f"cannot read outbox record {source}: {exc}") from exc
        # Bind to THIS record's exact authorized bytes, located by content (not by
        # fixed offsets): pruning an earlier entry in the same daily file shifts
        # later offsets, and a concurrent unrelated append must not invalidate an
        # in-flight authorization (R6 = exact preauthorized bytes, scoped to the
        # record). Tampering this record's bytes makes them un-findable → conflict.
        authorized_block = authorization.source_original[
            authorization.start : authorization.end
        ]
        if authorized_block not in source_text:
            raise IntegrityConflict(
                "outbox record bytes changed since the delivery authorization"
            )
        if authorization.privacy_review_required:
            if (
                authorization.privacy_scanner_version
                != QUALITATIVE_PRIVACY_SCANNER_VERSION
            ):
                raise IntegrityConflict(
                    "privacy scanner version advanced; review must be redone"
                )
            _require_authoritative_review(authorization, ledger_path)
        _promote_record(authorization, source_text)


def _private_mode(path: Path, expected: int) -> tuple[bool, str | None]:
    if not path.exists():
        return True, None
    mode = path.stat().st_mode & 0o777
    return mode == expected, oct(mode)
