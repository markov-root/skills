"""Harness hook handlers: record uses and ask for ratings (tasks 0059, 0061; ADR 0023 4).

``skill-feedback hook claude-code EVENT`` reads one Claude Code hook payload from stdin.
The mapping from payload to capability lives in the pure :mod:`hooks` module; this
module does the IO. Every path is fail-open: a hook never breaks the session, so any
error exits 0 silently (one stderr line when ``SKILL_FEEDBACK_DEBUG`` is set).

- ``post-tool-use`` / ``post-tool-use-failure``: a Skill activation or an
  ``mcp__server__tool`` call appends one ``invocation.started`` and one
  ``invocation.finished`` under one lock and one fsync. Nothing is printed.
- ``stop``: the capabilities used this session (hook-recorded and ``run``-wrapped)
  without a rating this session are named once, as a blocking Stop decision.
- ``session-start``: earlier sessions that ended with unrated capabilities, notes
  resolved since the last session start for capabilities used, and how many of those
  capabilities' notes are closable (task done, note still open; task 0083) are named
  once as ``additionalContext``.

Per-session state lives in ``$SKILL_FEEDBACK_HOME/hook-state/`` (content-free: hashed
session ids, capability ids, timestamps).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .hooks import capability_for_tool, rating_request, tool_call_failed, unrated
from .model import _new_id, _utc_now
from .storage import (
    FEEDBACK_HOME,
    _append_fresh_events,
    _ensure_private_directory,
    _file_lock,
    _scan_events,
    _write_json_atomic,
)
from .cmd_common import (
    _automatic_collection_enabled,
    _build_event,
    _origin,
    _stored_session_id,
)
from .cli_options import (
    ParserSpec,
)

HARNESSES = ("claude-code",)
HOOK_EVENTS = ("post-tool-use", "post-tool-use-failure", "stop", "session-start")
HOOK_ACTOR = "skill-feedback-hook"
# Rating the rater is noise: a session that only records feedback is not asked to rate it.
NOT_RATED = frozenset({"skill-feedback"})
MARKER_SCHEMA = 1
MAX_LISTED_IDS = 5
_NULL_BACKEND = {"router": None, "provider": None, "model": None, "effort": None}


def build_hook_parser(prog: str) -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog=prog,
        description="Handle one harness hook payload read from stdin (fail-open: always "
        "exits 0). post-tool-use records Skill activations and MCP tool calls; stop "
        "asks once per session for ratings still missing; session-start recovers "
        "ratings missed by earlier sessions. Settings snippet: "
        "assets/claude-code-hooks.json.",
    )
    p.add_argument("harness", choices=HARNESSES)
    p.add_argument("event", choices=HOOK_EVENTS)
    return p


def _debug(message: str) -> None:
    if os.environ.get("SKILL_FEEDBACK_DEBUG"):
        print(f"skill-feedback hook: {message}", file=sys.stderr)


def _disabled() -> bool:
    return os.environ.get("SKILL_FEEDBACK_DISABLE", "").lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _read_payload() -> dict:
    payload = json.loads(sys.stdin.read())
    if not isinstance(payload, dict):
        raise ValueError("hook payload must be a JSON object")
    return payload


def _state_dir() -> Path:
    return FEEDBACK_HOME / "hook-state"


def _marker_path(session_hash: str) -> Path:
    return _state_dir() / f"{session_hash.rpartition(':')[2]}.json"


def _harness_state_path(harness: str) -> Path:
    return _state_dir() / f"_harness-{harness}.json"


def _read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _write_state(path: Path, value: dict) -> None:
    _ensure_private_directory(path.parent)
    _write_json_atomic(path, value, mode=0o600)


def _session_of(event: dict) -> str | None:
    return (event.get("session") or {}).get("id")


def _post_tool_use(harness: str, event_name: str, payload: dict) -> int:
    mapped = capability_for_tool(
        str(payload.get("tool_name") or ""), payload.get("tool_input")
    )
    if mapped is None:
        return 0
    capability, feature = mapped
    if not _automatic_collection_enabled(capability):
        return 0
    failed = (
        event_name == "post-tool-use-failure"
        or payload.get("hook_event_name") == "PostToolUseFailure"
        or tool_call_failed(payload.get("tool_response"))
    )
    duration = payload.get("duration_ms")
    if not isinstance(duration, int) or isinstance(duration, bool) or duration < 0:
        duration = None
    session = payload.get("session_id") or None
    invocation_id = _new_id("use")
    common = {
        "skill": capability,
        "invocation_id": invocation_id,
        "session": session,
        "harness": harness,
        "actor_type": "automation",
        "actor_id": HOOK_ACTOR,
        "source": "automation",
        "tags": ["automatic", "hook"],
    }
    started = _build_event(
        event_type="invocation.started",
        payload={"feature": feature, "backend": dict(_NULL_BACKEND)},
        **common,
    )
    finished = _build_event(
        event_type="invocation.finished",
        payload={
            "outcome": "failure" if failed else "success",
            "backend": dict(_NULL_BACKEND),
            "metrics": {
                "duration_ms": duration,
                "cost_usd": None,
                "input_tokens": None,
                "output_tokens": None,
                "retries": None,
            },
            "evidence": [],
        },
        **common,
    )
    _append_fresh_events([started, finished])
    return 0


def _session_usage(session_hash: str) -> tuple[dict[str, set[str]], set[str]]:
    """(capability -> features used, capabilities rated) for one session."""
    used: dict[str, set[str]] = {}
    rated: set[str] = set()
    for event in _scan_events(session_hash, lambda e: _session_of(e) == session_hash):
        name = (event.get("skill") or {}).get("name")
        if not isinstance(name, str) or name in NOT_RATED:
            continue
        event_payload = event.get("payload") or {}
        if event.get("event_type") == "invocation.started":
            features = used.setdefault(name, set())
            feature = event_payload.get("feature")
            if isinstance(feature, str) and feature:
                features.add(feature)
        elif (
            event.get("event_type") == "observation.recorded"
            and event_payload.get("kind") == "rating"
        ):
            rated.add(name)
    return used, rated


def _stop(harness: str, payload: dict) -> int:
    if _origin() == "test":
        return 0
    session_hash = _stored_session_id(payload.get("session_id") or None)
    if not session_hash:
        return 0
    used, rated = _session_usage(session_hash)
    missing = unrated(used, rated)
    marker = _marker_path(session_hash)
    _ensure_private_directory(marker.parent)
    with _file_lock(_state_dir() / ".hook-state.lock", private=True):
        state = _read_json(marker)
        if not used and not state:
            return 0
        block = (
            bool(missing)
            and not payload.get("stop_hook_active")
            and not state.get("asked")
        )
        _write_state(
            marker,
            {
                "schema": MARKER_SCHEMA,
                "harness": harness,
                "session": session_hash,
                "updated_at": _utc_now(),
                "asked": bool(state.get("asked")) or block,
                "used": sorted(used),
                "unrated": missing,
                "recovered": bool(state.get("recovered")),
            },
        )
    if block:
        print(json.dumps({"decision": "block", "reason": rating_request(missing)}))
    return 0


def _resolved_since(since: str, capabilities: set[str]) -> list[str]:
    ids = []
    for event in _scan_events(
        "disposition.changed",
        lambda e: (
            e.get("event_type") == "disposition.changed"
            and (e.get("payload") or {}).get("status") == "resolved"
            and str(e.get("occurred_at") or "") > since
            and (e.get("skill") or {}).get("name") in capabilities
        ),
    ):
        feedback_id = (event.get("payload") or {}).get("feedback_id")
        if isinstance(feedback_id, str) and feedback_id not in ids:
            ids.append(feedback_id)
    return ids


def _closable_count(capabilities: set[str]) -> int:
    """Closable notes (task done, note still open) for the capabilities used (task 0083).

    Imported lazily so the hook's fast path stays off the read model; any failure
    counts zero rather than costing the rest of the session-start context.
    """
    try:
        from .closable import closable_count

        return closable_count(sorted(capabilities))
    except Exception as exc:  # noqa: BLE001 - fail-open like every hook path
        _debug(f"closable: {type(exc).__name__}: {exc}")
        return 0


def _session_start(harness: str, payload: dict) -> int:
    if _origin() == "test":
        return 0
    current = _stored_session_id(payload.get("session_id") or None)
    state_dir = _state_dir()
    if not state_dir.is_dir():
        _write_state(_harness_state_path(harness), {"last_session_start": _utc_now()})
        return 0
    lines: list[str] = []
    with _file_lock(state_dir / ".hook-state.lock", private=True):
        harness_state = _read_json(_harness_state_path(harness))
        since = harness_state.get("last_session_start")
        pending: dict[str, tuple[Path, dict]] = {}
        used_since: set[str] = set()
        for path in sorted(state_dir.glob("*.json")):
            if path.name.startswith("_"):
                continue
            marker = _read_json(path)
            session = marker.get("session")
            if marker.get("harness") != harness or not session or session == current:
                continue
            if isinstance(since, str) and str(marker.get("updated_at") or "") > since:
                used_since.update(marker.get("used") or [])
            if marker.get("unrated") and not marker.get("recovered"):
                pending[session] = (path, marker)
        if pending:
            # A rating recorded after the session's last Stop still counts.
            rated = {
                (_session_of(e), (e.get("skill") or {}).get("name"))
                for e in _scan_events(
                    "rating",
                    lambda e: (
                        e.get("event_type") == "observation.recorded"
                        and (e.get("payload") or {}).get("kind") == "rating"
                        and _session_of(e) in pending
                    ),
                )
            }
            missing: dict[str, set[str]] = {}
            for session, (path, marker) in pending.items():
                for capability, features in (marker.get("unrated") or {}).items():
                    if (session, capability) not in rated:
                        missing.setdefault(capability, set()).update(features or [])
                _write_state(
                    path, {**marker, "recovered": True, "recovered_at": _utc_now()}
                )
            if missing:
                request = rating_request(
                    {
                        name: sorted(features)
                        for name, features in sorted(missing.items())
                    }
                )
                lines.append(
                    f"skill-feedback: {len(pending)} earlier session(s) ended without "
                    "rating these capabilities; rate any whose use you can still judge "
                    "(otherwise skip)."
                )
                lines.extend(request.splitlines()[1:])
        if isinstance(since, str) and used_since:
            resolved = _resolved_since(since, used_since)
            if resolved:
                shown = ", ".join(resolved[:MAX_LISTED_IDS])
                more = (
                    f" and {len(resolved) - MAX_LISTED_IDS} more"
                    if len(resolved) > MAX_LISTED_IDS
                    else ""
                )
                lines.append(
                    f"skill-feedback: {len(resolved)} note(s) resolved since the last "
                    f"session for capabilities you used: {shown}{more}."
                )
            closable = _closable_count(used_since)
            if closable:
                lines.append(
                    f"skill-feedback: {closable} notes closable "
                    "(skill-feedback review --closable)"
                )
        _write_state(
            _harness_state_path(harness),
            {**harness_state, "last_session_start": _utc_now()},
        )
    if lines:
        print(
            json.dumps(
                {
                    "hookSpecificOutput": {
                        "hookEventName": "SessionStart",
                        "additionalContext": "\n".join(lines),
                    }
                }
            )
        )
    return 0


def cmd_hook(args: argparse.Namespace) -> int:
    """Run one hook event; fail-open (always 0, nothing on stdout on error)."""
    if _disabled():
        return 0
    try:
        payload = _read_payload()
        if args.event in ("post-tool-use", "post-tool-use-failure"):
            return _post_tool_use(args.harness, args.event, payload)
        if not _automatic_collection_enabled("skill-feedback"):
            return 0
        if args.event == "stop":
            return _stop(args.harness, payload)
        return _session_start(args.harness, payload)
    except Exception as exc:  # noqa: BLE001 - a hook must never break the session
        _debug(f"{args.event}: {type(exc).__name__}: {exc}")
        return 0


def hook_main(rest: list[str]) -> int:
    """The shim's fast path for ``skill-feedback hook``: no full CLI import graph."""
    try:
        args = build_hook_parser("skill-feedback hook").parse_args(rest)
    except SystemExit as exc:
        # --help exits 0; a malformed hook command is a settings bug, still fail-open.
        if exc.code not in (0, None):
            _debug(f"bad arguments: {rest!r}")
        return 0
    return cmd_hook(args)


# ---------------------------------------------------------------------------
# Parser specs (task 0087): this family's parsers live beside its handlers;
# `commands` collects PARSER_SPECS into the one command registry.
# ---------------------------------------------------------------------------


def _build_hook(prog: str) -> argparse.ArgumentParser:
    return build_hook_parser(prog)


def _invoke_hook(command, rest: list[str]) -> int:
    return hook_main(rest)


PARSER_SPECS: dict[str, ParserSpec] = {
    "hook": ParserSpec(_build_hook, _invoke_hook),
}
