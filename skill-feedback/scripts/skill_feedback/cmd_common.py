"""Helpers shared by the command handlers: event construction, identity, event selection."""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
from pathlib import Path

from .model import (
    EVENT_SCHEMA_VERSION,
    FeedbackError,
    UsageError,
    _new_id,
    _parse_timestamp,
    _utc_now,
    _validate_event,
    _validate_skill_reference,
)
from .privacy import (
    _likely_secret_fields,
)
from .storage import (
    _read_privacy_config,
    _session_hash_key,
)


def _session_id(explicit: str | None = None) -> str | None:
    return explicit or next(
        (
            os.environ[name]
            for name in (
                "CLAUDE_SESSION_ID",
                "CLAUDE_CODE_SESSION_ID",
                "CODEX_THREAD_ID",
                "OPENCODE_SESSION_ID",
            )
            if os.environ.get(name)
        ),
        None,
    )


def _harness(explicit: str | None = None) -> str | None:
    if explicit:
        return explicit
    configured = os.environ.get("SKILL_FEEDBACK_HARNESS")
    if configured:
        return configured
    # Task 0037: detect the harness from its unambiguous marker variable;
    # never guess when none is present.
    if os.environ.get("CLAUDECODE") == "1":
        return "claude-code"
    if os.environ.get("CODEX_THREAD_ID"):
        return "codex"
    if os.environ.get("OPENCODE_SESSION_ID"):
        return "opencode"
    return None


# Task 0067: what recorded a note. Read only from explicit variables; a value
# that is absent (or not a plain token) stays None and is never inferred.
MODEL_VARIABLES = ("SKILL_FEEDBACK_MODEL", "ANTHROPIC_MODEL", "OPENAI_MODEL")
SANDBOX_VARIABLES = ("SKILL_FEEDBACK_SANDBOX", "CODEX_SANDBOX")
_RECORDER_TOKEN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@+=\[\]-]{0,127}$")


def _first_token(variables: tuple[str, ...]) -> str | None:
    for name in variables:
        value = (os.environ.get(name) or "").strip()
        if value:
            return value if _RECORDER_TOKEN.fullmatch(value) else None
    return None


def _recorder(harness: str | None = None) -> dict:
    """``{harness, model, sandbox}`` from the explicit flag/environment, else None."""
    return {
        "harness": _harness(harness),
        "model": _first_token(MODEL_VARIABLES),
        "sandbox": _first_token(SANDBOX_VARIABLES),
    }


def _load_batch(path: str, *, label: str) -> list[dict]:
    """Read a ``--from FILE`` proposal: a JSON array of objects ('-' = stdin).

    ``{"items": [...]}`` is accepted too. A malformed file is a usage error and the
    caller writes nothing (task 0065).
    """
    import sys

    try:
        if path == "-":
            raw = sys.stdin.read()
        else:
            raw = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise UsageError(f"cannot read {label} file {path}: {exc}") from exc
    try:
        items = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise UsageError(f"{label} file is not valid JSON: {exc}") from exc
    if isinstance(items, dict) and isinstance(items.get("items"), list):
        items = items["items"]
    if not isinstance(items, list) or not items:
        raise UsageError(f"{label} file must be a non-empty JSON array of objects")
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            raise UsageError(f"{label} item {index} must be a JSON object")
    return items


def _batch_error(exc: FeedbackError) -> dict:
    return {"code": getattr(exc, "code", "error"), "message": str(exc)}


#: Task 0077: a rejected batch names at most this many items on stderr, one per line.
BATCH_ERROR_LINES = 20


def _batch_summary(payload: dict, failed: list[dict]) -> str:
    """One line saying what a batch did, so a dry run cannot read as a write (0079)."""
    total = payload["count"]
    unchanged = payload.get("unchanged", 0)
    suffix = f", {unchanged} already recorded (unchanged)" if unchanged else ""
    if payload.get("dry_run"):
        valid = total - len(failed)
        return f"dry-run: nothing written; {valid} of {total} item(s) valid{suffix}"
    if failed and payload["written"] == 0 and not payload.get("read_back"):
        return f"rejected: nothing written; {len(failed)} of {total} item(s) invalid"
    line = f"written {payload['written']} of {total}{suffix}"
    if failed:
        line += f"; {len(failed)} item(s) failed"
    return line


def _emit_batch(payload: dict, *, as_json: bool, label: str) -> int:
    """Print a batch result; a rejected batch exits 2 naming its invalid items.

    Human output ends with a summary line (``dry-run: nothing written`` or
    ``written N of M``). Rejected items go to stderr one per line, capped at
    ``BATCH_ERROR_LINES``. A batch whose writes failed read-back exits 1.
    """
    import sys

    failed = [item for item in payload["items"] if not item["ok"]]
    read_back = payload.get("read_back") or {}
    if read_back.get("mismatches"):
        print(
            f"skill-feedback: {label} read-back failed: "
            f"{read_back['mismatches']} item(s) not stored as reported; "
            f"{payload['written']} confirmed",
            file=sys.stderr,
        )
        for item in failed[:BATCH_ERROR_LINES]:
            print(
                f"  item {item['index']}: {item['error']['message']}", file=sys.stderr
            )
        payload["diagnostics"] = [
            {
                "code": "read_back_mismatch",
                "severity": "error",
                "message": f"item {item['index']}: {item['error']['message']}",
                "item": item["index"],
            }
            for item in failed
        ]
    elif failed and payload["written"] == 0:
        print(
            f"skill-feedback: {label} rejected, nothing written; "
            f"{len(failed)} invalid item(s):",
            file=sys.stderr,
        )
        for item in failed[:BATCH_ERROR_LINES]:
            print(
                f"  item {item['index']}: {item['error']['message']}", file=sys.stderr
            )
        if len(failed) > BATCH_ERROR_LINES:
            print(
                f"  ... and {len(failed) - BATCH_ERROR_LINES} more "
                "(--json lists every item)",
                file=sys.stderr,
            )
        payload["diagnostics"] = [
            {
                "code": "batch_invalid",
                "severity": "error",
                "message": f"item {item['index']}: {item['error']['message']}",
                "item": item["index"],
            }
            for item in failed
        ]
    if as_json:
        print(json.dumps(payload, indent=2))
    else:
        for item in payload["items"]:
            if not item["ok"]:
                state = f"error: {item['error']['message']}"
            elif payload.get("dry_run"):
                state = "ok (dry-run, not written)"
            elif item.get("action") == "unchanged":
                state = "unchanged (already recorded)"
            elif item.get("written"):
                path = item.get("status_file") or item.get("file")
                state = f"written -> {path}" if path else "written"
            else:
                state = "ok, not written"
            print(f"item {item['index']}: {item.get('id') or '-'} {state}")
        print(_batch_summary(payload, failed))
    if read_back.get("mismatches"):
        return 1
    if failed:
        return 2 if payload["written"] == 0 else 1
    return 0


# Task 0037: where an event came from. ``SKILL_FEEDBACK_ORIGIN`` overrides;
# otherwise a test marker (``PYTEST_CURRENT_TEST``) marks the event as test
# traffic so stats/events can exclude it by default.
ORIGINS = ("interactive", "test", "scheduled", "automation")


def _origin() -> str:
    raw = os.environ.get("SKILL_FEEDBACK_ORIGIN")
    if raw is not None:
        if raw not in ORIGINS:
            raise UsageError(
                "SKILL_FEEDBACK_ORIGIN must be one of: " + ", ".join(ORIGINS)
            )
        return raw
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return "test"
    return "interactive"


def _stored_session_id(explicit: str | None = None) -> str | None:
    raw = _session_id(explicit)
    if raw is None or raw.startswith("hmac-sha256:"):
        return raw
    digest = hmac.new(_session_hash_key(), raw.encode(), hashlib.sha256).hexdigest()
    return f"hmac-sha256:{digest}"


def _automatic_collection_enabled(skill: str) -> bool:
    disabled = os.environ.get("SKILL_FEEDBACK_DISABLE", "").lower()
    if disabled in {"1", "true", "yes", "on"}:
        return False
    disabled_skills = {
        item.strip()
        for item in os.environ.get("SKILL_FEEDBACK_DISABLE_SKILLS", "").split(",")
        if item.strip()
    }
    if skill in disabled_skills:
        return False
    try:
        config, configured = _read_privacy_config()
    except FeedbackError:
        return False
    return (
        configured
        and config["automatic_collection"] == "manifest_opt_in"
        and config["retention"]["mode"] != "unset"
    )


def _build_event(
    *,
    event_type: str,
    skill: str,
    invocation_id: str | None,
    payload: dict,
    skill_version: str | None = None,
    session: str | None = None,
    harness: str | None = None,
    actor_type: str = "agent",
    actor_id: str | None = None,
    source: str = "agent_judgment",
    task_class: str | None = None,
    tags: list[str] | None = None,
    event_id: str | None = None,
    occurred_at: str | None = None,
) -> dict:
    _validate_skill_reference(skill)
    event = {
        "schema_version": EVENT_SCHEMA_VERSION,
        "event_id": event_id or _new_id("evt"),
        "event_type": event_type,
        "occurred_at": occurred_at or _utc_now(),
        "skill": {"name": skill, "version": skill_version},
        "invocation_id": invocation_id,
        "origin": _origin(),
        "session": {"id": _stored_session_id(session), "harness": _harness(harness)},
        "actor": {"type": actor_type, "id": actor_id},
        "source": source,
        "task": {"class": task_class},
        "tags": list(dict.fromkeys(tags or [])),
        "privacy": {"content_included": False, "redacted": False},
        "payload": payload,
    }
    _validate_event(event)
    secret_fields = _likely_secret_fields(event)
    if secret_fields:
        raise FeedbackError(
            "likely secret detected in structured event field(s): "
            + ", ".join(secret_fields)
            + "; store a non-sensitive reference instead"
        )
    return event


def _event_filters(args: argparse.Namespace) -> dict:
    def values(name: str) -> list[str]:
        value = getattr(args, name, None)
        if value is None:
            return []
        return value if isinstance(value, list) else [value]

    sessions = values("session")
    return {
        "event_ids": values("event_id"),
        "skills": values("skill"),
        "invocations": values("invocation"),
        "sessions": [
            stored
            for value in sessions
            if (stored := _stored_session_id(value)) is not None
        ],
        "event_types": values("event_type"),
        "features": values("feature"),
        "before": getattr(args, "before", None),
        "after": getattr(args, "after", None),
    }


def _event_feature_resolver(events: list[dict]):
    """Resolve each event's feature without changing the event schema (task 0033).

    ``invocation.started`` and ``observation.recorded`` carry ``payload.feature``;
    finish events inherit it from their invocation's start, and lifecycle events
    (disposition, verification, tombstone, review) from their observation. An
    event whose feature cannot be resolved has none and never matches --feature.
    """
    by_invocation: dict[str, str | None] = {}
    for event in events:
        if event.get("event_type") == "invocation.started" and event.get(
            "invocation_id"
        ):
            by_invocation[event["invocation_id"]] = (event.get("payload") or {}).get(
                "feature"
            )
    by_feedback: dict[str, str | None] = {}
    for event in events:
        if event.get("event_type") == "observation.recorded":
            payload = event.get("payload") or {}
            by_feedback[payload.get("feedback_id")] = payload.get(
                "feature"
            ) or by_invocation.get(event.get("invocation_id"))

    def feature_of(event: dict) -> str | None:
        payload = event.get("payload") or {}
        if payload.get("feature"):
            return payload["feature"]
        invocation_id = event.get("invocation_id")
        if invocation_id and by_invocation.get(invocation_id):
            return by_invocation[invocation_id]
        feedback_id = payload.get("feedback_id")
        return by_feedback.get(feedback_id) if feedback_id else None

    return feature_of


def _select_events(events: list[dict], filters: dict) -> list[dict]:
    before = (
        _parse_timestamp(filters["before"], "--before") if filters["before"] else None
    )
    after = _parse_timestamp(filters["after"], "--after") if filters["after"] else None
    features = set(filters.get("features") or [])
    feature_of = _event_feature_resolver(events) if features else None
    selected = []
    for event in events:
        if feature_of is not None and feature_of(event) not in features:
            continue
        occurred = _parse_timestamp(event["occurred_at"], "event occurred_at")
        if filters["event_ids"] and event["event_id"] not in filters["event_ids"]:
            continue
        if filters["skills"] and event["skill"]["name"] not in filters["skills"]:
            continue
        if (
            filters["invocations"]
            and event.get("invocation_id") not in filters["invocations"]
        ):
            continue
        if (
            filters["sessions"]
            and (event.get("session") or {}).get("id") not in filters["sessions"]
        ):
            continue
        if filters["event_types"] and event["event_type"] not in filters["event_types"]:
            continue
        if before and occurred >= before:
            continue
        if after and occurred < after:
            continue
        selected.append(event)
    return selected


def _has_event_selector(args: argparse.Namespace) -> bool:
    filters = _event_filters(args)
    return any(
        (
            filters["event_ids"],
            filters["skills"],
            filters["invocations"],
            filters["sessions"],
            filters["event_types"],
            filters["features"],
            filters["before"],
            filters["after"],
        )
    )


def _project_fields(
    items: list[dict], fields: list[str] | None
) -> tuple[list[dict], dict | None]:
    """Keep only the requested keys of each item (task 0049 ``--fields``).

    Returns the projected items and a ``{selected, unknown}`` report; a key no
    item carries is reported as unknown rather than emitted as null.
    """
    if not fields:
        return items, None
    present = {key for item in items for key in item}
    projected = [{key: item[key] for key in fields if key in item} for item in items]
    return projected, {
        "selected": list(fields),
        "unknown": [key for key in fields if items and key not in present],
    }


# Task 0093 AC-2: the one --fields contract, published once by `explain --json`
# (catalog key "conventions") and applied identically by every command that has it.
FIELDS_CONTRACT = (
    "--fields K[,K...] shapes JSON output only (without --json it is a usage error, "
    "exit 2). It keeps the named keys of each record the command returns: every "
    "entry of a list-shaped result (review: entries; review --closable: items), or "
    "the one record of a single-record result (stats: the result object). The "
    "response header is never projected away: list-shaped results keep their "
    "summary keys, a single-record result keeps 'version', and the envelope keys "
    "(ok, cli, envelope_version, command, exit_code, diagnostics, next) always stay. "
    "A 'fields': {selected, unknown} report is added; 'unknown' lists requested keys "
    "that no record carries (empty when there are no records) and those keys are "
    "never emitted as null."
)

FIELDS_SINGLE_RECORD_HEADER = ("version",)


def _require_json_for_fields(args: argparse.Namespace) -> None:
    """--fields shapes JSON only; a text-mode --fields is refused, not ignored."""
    if getattr(args, "fields", None) and not getattr(args, "json", False):
        raise UsageError("--fields shapes JSON output; add --json")


def _project_record(record: dict, fields: list[str] | None) -> dict:
    """Apply --fields to a single-record result, keeping its header (task 0093)."""
    if not fields:
        return record
    [projected], report = _project_fields([record], fields)
    header = {
        key: record[key]
        for key in FIELDS_SINGLE_RECORD_HEADER
        if key in record and key not in projected
    }
    return {**header, **projected, "fields": report}


def _filter_summary(filters: dict) -> dict:
    return {key: value for key, value in filters.items() if value not in (None, [])}
