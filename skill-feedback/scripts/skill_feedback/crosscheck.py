"""Agent ratings cross-checked against the same session's events (task 0064, ADR 0023 4a).

A rating is one evidence class beside measured facts. It is flagged when the facts of the
same session point the other way: a gain level (code > 0) on a capability whose every
finished invocation in that session failed, or a clear cost or worse (code <= -2) when
every one succeeded. Sessions with no finished invocation of the rated capability, mixed
outcomes, or ratings superseded later are not judged. Pure function over ledger events.
"""

from __future__ import annotations

FAILED_OUTCOMES = frozenset({"failure"})
SUCCEEDED_OUTCOMES = frozenset({"success"})


def _skill(event: dict) -> str | None:
    return (event.get("skill") or {}).get("name")


def _session(event: dict) -> str | None:
    return (event.get("session") or {}).get("id")


def rating_contradictions(events: list[dict]) -> list[dict]:
    """``rating_contradicts_events`` diagnostics, one per contradicted rating."""
    live = [event for event in events if event.get("origin") != "test"]
    outcomes: dict[tuple[str, str], list[str]] = {}
    for event in live:
        if event.get("event_type") != "invocation.finished":
            continue
        skill, session = _skill(event), _session(event)
        if not skill or not session:
            continue
        outcome = (event.get("payload") or {}).get("outcome")
        outcomes.setdefault((skill, session), []).append(str(outcome))
    ratings = [
        event
        for event in live
        if event.get("event_type") == "observation.recorded"
        and (event.get("payload") or {}).get("kind") == "rating"
    ]
    superseded = {
        (event.get("payload") or {}).get("supersedes")
        for event in ratings
        if (event.get("payload") or {}).get("supersedes")
    }
    diagnostics: list[dict] = []
    for event in ratings:
        payload = event.get("payload") or {}
        if payload.get("feedback_id") in superseded:
            continue
        code = (payload.get("utility") or {}).get("code")
        if not isinstance(code, int) or isinstance(code, bool):
            continue
        skill, session = _skill(event), _session(event)
        seen = outcomes.get((skill, session)) if skill and session else None
        if not seen:
            continue
        if code > 0 and all(item in FAILED_OUTCOMES for item in seen):
            direction = "gain rated, every invocation failed"
        elif code <= -2 and all(item in SUCCEEDED_OUTCOMES for item in seen):
            direction = "cost rated, every invocation succeeded"
        else:
            continue
        diagnostics.append(
            {
                "code": "rating_contradicts_events",
                "severity": "warning",
                "message": (
                    f"{skill}: rating {payload.get('feedback_id')} "
                    f"({(payload.get('utility') or {}).get('level')}) disagrees with "
                    f"the session's {len(seen)} finished invocation(s): {direction}"
                ),
                "capability": skill,
                "feedback_id": payload.get("feedback_id"),
                "level": (payload.get("utility") or {}).get("level"),
                "utility_code": code,
                "finished_invocations": len(seen),
                "outcomes": sorted(set(seen)),
            }
        )
    return diagnostics
