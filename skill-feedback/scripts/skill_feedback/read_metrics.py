"""Utility metrics per capability, feature and version (tasks 0060/0062, ADR 0023 D5-D7).

Pure functions over ledger events: no I/O, numbers only. A rating is an
``observation.recorded`` event of kind ``rating``; its level is ``payload.utility``
(``code`` -4..+4, or ``unknown``). A rating named in a later rating's
``payload.supersedes`` is dropped, so each session counts only its latest rating.
Levels are ordinal: a distribution is a count per level plus the lower median level
(:func:`observation.median_level`), never a mean. ``unknown`` is counted apart and
never enters the median.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from .inventory import _version_order
from .observation import LEVEL_BY_CODE as LEVEL_BY_CODE, LEVELS as LEVELS, median_level
from .read_common import _timestamp

# Task 0062: a lesson's effect is "not yet measurable" until each side of the
# change has at least this many known-level ratings.
EFFECT_MINIMUM_RATINGS = 5
# Task 0060 digest: a feature "collapsed" when it has no use in this many days
# before the digest's end while it had uses earlier.
COLLAPSE_WINDOW_DAYS = 7
BY_CHOICES = ("capability", "feature", "version")
# `stats --by X` is the utility view over these `--group-by` dimensions.
BY_GROUP_BY = {
    "capability": ("skill",),
    "feature": ("skill", "feature"),
    "version": ("skill", "version"),
}


def _payload(event: dict) -> dict:
    return event.get("payload") or {}


def _skill(event: dict) -> str | None:
    return (event.get("skill") or {}).get("name")


def _in_window(event: dict, after: datetime | None, before: datetime | None) -> bool:
    occurred = _timestamp(event["occurred_at"])
    return not ((after and occurred < after) or (before and occurred >= before))


def latest_ratings(events: list[dict]) -> list[dict]:
    """Rating events that no later rating supersedes (pass the whole ledger)."""
    ratings = [
        event
        for event in events
        if event.get("event_type") == "observation.recorded"
        and _payload(event).get("kind") == "rating"
    ]
    superseded = {
        _payload(event).get("supersedes")
        for event in ratings
        if _payload(event).get("supersedes")
    }
    return [
        event
        for event in ratings
        if _payload(event).get("feedback_id") not in superseded
    ]


def rating_code(event: dict) -> int | None:
    """The level code of one rating, or None for ``unknown`` (or no utility)."""
    code = (_payload(event).get("utility") or {}).get("code")
    if isinstance(code, bool) or not isinstance(code, int) or code not in LEVEL_BY_CODE:
        return None
    return code


def rating_features(event: dict) -> list[str | None]:
    """Every feature a rating names (``features``, else ``feature``, else none)."""
    payload = _payload(event)
    features = [f for f in (payload.get("features") or []) if isinstance(f, str) and f]
    if features:
        return list(dict.fromkeys(features))
    feature = payload.get("feature")
    return [feature] if isinstance(feature, str) and feature else [None]


def distribution(codes: list[int | None]) -> dict:
    """Counts per level (+4 first), ``unknown`` apart, and the lower median level."""
    known = [code for code in codes if code is not None]
    median = median_level(known)
    return {
        "ratings": len(codes),
        "rated": len(known),
        "unknown": len(codes) - len(known),
        "levels": {level.slug: known.count(level.code) for level in LEVELS},
        "median": LEVEL_BY_CODE[median].slug if median is not None else None,
        "median_code": median,
    }


def _rating_key(event: dict, by: str) -> list[tuple]:
    skill = _skill(event)
    if by == "feature":
        return [(skill, feature) for feature in rating_features(event)]
    if by == "version":
        return [(skill, (event.get("skill") or {}).get("version"))]
    return [(skill,)]


def utility_groups(
    ratings: list[dict],
    *,
    by: str,
    skills: set[str],
    after: datetime | None,
    before: datetime | None,
) -> dict[tuple, list[int | None]]:
    """Level codes per group key (the key order of :data:`BY_GROUP_BY`)."""
    groups: dict[tuple, list[int | None]] = {}
    for event in ratings:
        if skills and _skill(event) not in skills:
            continue
        if not _in_window(event, after, before):
            continue
        for key in _rating_key(event, by):
            groups.setdefault(key, []).append(rating_code(event))
    return groups


def _version_sort_key(versions: list[str], first_seen: dict[str, datetime]):
    if all(_version_order(version) is not None for version in versions):
        return lambda version: (_version_order(version), first_seen[version])
    return lambda version: (first_seen[version], version)


def version_comparison(
    ratings: list[dict],
    *,
    skills: set[str],
    after: datetime | None,
    before: datetime | None,
) -> list[dict]:
    """For each capability rated in two or more versions, the newest two side by side.

    Versions order by their dotted numbers when every one parses, else by the first
    rating seen in each. Ratings without a version are left out of the comparison.
    """
    by_capability: dict[str, dict[str, list[int | None]]] = {}
    first_seen: dict[str, dict[str, datetime]] = {}
    for event in ratings:
        skill = _skill(event)
        version = (event.get("skill") or {}).get("version")
        if not skill or not version:
            continue
        if skills and skill not in skills:
            continue
        if not _in_window(event, after, before):
            continue
        by_capability.setdefault(skill, {}).setdefault(version, []).append(
            rating_code(event)
        )
        seen = first_seen.setdefault(skill, {})
        occurred = _timestamp(event["occurred_at"])
        if version not in seen or occurred < seen[version]:
            seen[version] = occurred
    comparisons = []
    for skill in sorted(by_capability):
        versions = list(by_capability[skill])
        if len(versions) < 2:
            continue
        ordered = sorted(versions, key=_version_sort_key(versions, first_seen[skill]))
        older, newer = ordered[-2], ordered[-1]
        comparisons.append(
            {
                "capability": skill,
                "versions_rated": ordered,
                "before": {
                    "version": older,
                    **distribution(by_capability[skill][older]),
                },
                "after": {
                    "version": newer,
                    **distribution(by_capability[skill][newer]),
                },
            }
        )
    return comparisons


def rating_effect(
    ratings: list[dict],
    *,
    capability: str,
    at: datetime,
    minimum: int = EFFECT_MINIMUM_RATINGS,
) -> dict:
    """Ratings of *capability* before and after *at* (task 0062 measured effect).

    ``state`` is ``measured`` when both sides hold at least *minimum* known-level
    ratings, else ``not_yet_measurable``. Distributions are reported either way.
    """
    before: list[int | None] = []
    after: list[int | None] = []
    for event in ratings:
        if _skill(event) != capability:
            continue
        side = before if _timestamp(event["occurred_at"]) < at else after
        side.append(rating_code(event))
    before_dist, after_dist = distribution(before), distribution(after)
    measurable = before_dist["rated"] >= minimum and after_dist["rated"] >= minimum
    return {
        "state": "measured" if measurable else "not_yet_measurable",
        "minimum_ratings_per_side": minimum,
        "before": before_dist,
        "after": after_dist,
    }


def new_note_counts(
    events: list[dict], *, after: datetime, before: datetime | None
) -> dict[str, dict[str, int]]:
    """Per skill: observations recorded in the window, counted by kind."""
    counts: dict[str, dict[str, int]] = {}
    for event in events:
        if event.get("event_type") != "observation.recorded":
            continue
        if not _in_window(event, after, before):
            continue
        skill = _skill(event)
        if not skill:
            continue
        kind = _payload(event).get("kind") or "unknown"
        per_skill = counts.setdefault(skill, {})
        per_skill[kind] = per_skill.get(kind, 0) + 1
    return counts


def usage_collapse(
    events: list[dict], *, until: datetime, days: int = COLLAPSE_WINDOW_DAYS
) -> dict[str, list[dict]]:
    """Per skill: features with uses before ``until - days`` and none since.

    Uses are ``invocation.started`` events naming ``payload.feature`` (note
    fb-f54486e5: a feature whose use stopped is otherwise silent).
    """
    cutoff = until - timedelta(days=days)
    earlier: dict[tuple[str, str], int] = {}
    last: dict[tuple[str, str], datetime] = {}
    recent: set[tuple[str, str]] = set()
    for event in events:
        if event.get("event_type") != "invocation.started":
            continue
        feature = _payload(event).get("feature")
        skill = _skill(event)
        if not skill or not isinstance(feature, str) or not feature:
            continue
        occurred = _timestamp(event["occurred_at"])
        if occurred >= until:
            continue
        key = (skill, feature)
        if occurred >= cutoff:
            recent.add(key)
            continue
        earlier[key] = earlier.get(key, 0) + 1
        if key not in last or occurred > last[key]:
            last[key] = occurred
    collapsed: dict[str, list[dict]] = {}
    for key in sorted(earlier):
        if key in recent:
            continue
        skill, feature = key
        collapsed.setdefault(skill, []).append(
            {
                "feature": feature,
                "uses_before": earlier[key],
                "last_used": last[key].date().isoformat(),
                "days_since_last_use": (until - last[key]).days,
            }
        )
    return collapsed
