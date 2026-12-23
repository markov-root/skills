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

from datetime import datetime, timedelta, timezone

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


# Task 0085: ADR 0023 (accepted 2026-11-21) introduced ratings. Praise recorded
# before then is mostly agent self-praise from before any rating existed; it is
# left out of default aggregates and counted under ``excluded.legacy_praise``.
LEGACY_PRAISE_CUTOFF = datetime(2026, 11, 21, tzinfo=timezone.utc)
LEGACY_PRAISE_REASON = (
    "praise recorded before ADR 0023 was accepted (2026-11-21), when ratings did "
    "not exist yet; --include-legacy-praise restores it"
)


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


# Praise from the user is real signal and is never retired as legacy noise.
USER_PRAISE_SOURCES = frozenset({"explicit_user", "observed_user"})


def is_legacy_praise(event: dict) -> bool:
    """Agent or automated praise recorded before :data:`LEGACY_PRAISE_CUTOFF`.

    Pre-ADR-0023 praise was mostly agents praising their own work; praise whose source is
    the user (:data:`USER_PRAISE_SOURCES`) stays in every aggregate.
    """
    return (
        event.get("event_type") == "observation.recorded"
        and _payload(event).get("kind") == "praise"
        and event.get("source") not in USER_PRAISE_SOURCES
        and _timestamp(event["occurred_at"]) < LEGACY_PRAISE_CUTOFF
    )


def split_legacy_praise(events: list[dict]) -> tuple[list[dict], list[dict]]:
    """``(kept, legacy_praise)``: the events without and with pre-ADR-0023 praise."""
    kept: list[dict] = []
    legacy: list[dict] = []
    for event in events:
        (legacy if is_legacy_praise(event) else kept).append(event)
    return kept, legacy


def legacy_praise_report(
    legacy: list[dict],
    *,
    included: bool,
    skills: set[str],
    after: datetime | None,
    before: datetime | None,
) -> dict:
    """The ``excluded.legacy_praise`` block: what was left out, why, and by whom.

    Counts only the praise the selection (skills and window) would otherwise hold.
    With ``included`` nothing is excluded; ``count`` is 0 and ``included`` says so.
    """
    selected = [
        event
        for event in legacy
        if (not skills or _skill(event) in skills) and _in_window(event, after, before)
    ]
    by_skill: dict[str, int] = {}
    by_source: dict[str, int] = {}
    for event in selected:
        name = _skill(event) or "unknown"
        by_skill[name] = by_skill.get(name, 0) + 1
        source = rating_source(event)
        by_source[source] = by_source.get(source, 0) + 1
    return {
        "count": 0 if included else len(selected),
        "included": included,
        "matching": len(selected),
        "cutoff_exclusive": LEGACY_PRAISE_CUTOFF.date().isoformat(),
        "reason": LEGACY_PRAISE_REASON,
        "by_skill": dict(sorted(by_skill.items())),
        "by_source": dict(sorted(by_source.items())),
    }


def rating_source(event: dict) -> str:
    """The event's ``source`` tier (``unknown`` when absent)."""
    source = event.get("source")
    return source if isinstance(source, str) and source else "unknown"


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


def rating_summary(events: list[dict]) -> dict:
    """A distribution plus ``by_source`` (task 0085).

    Each source gets its own distribution and median. When more than one source
    is present the blended ``median`` is withheld (``median_withheld:
    mixed_sources``): an owner's judgement and an agent's self-assessment never
    collapse into one number. Blended counts stay, since counts add up honestly.
    """
    per_source: dict[str, list[int | None]] = {}
    for event in events:
        per_source.setdefault(rating_source(event), []).append(rating_code(event))
    summary = distribution([rating_code(event) for event in events])
    summary["by_source"] = {
        source: distribution(codes) for source, codes in sorted(per_source.items())
    }
    summary["median_withheld"] = None
    if len(per_source) > 1:
        summary["median"] = None
        summary["median_code"] = None
        summary["median_withheld"] = "mixed_sources"
    return summary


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
) -> dict[tuple, list[dict]]:
    """Rating events per group key (the key order of :data:`BY_GROUP_BY`)."""
    groups: dict[tuple, list[dict]] = {}
    for event in ratings:
        if skills and _skill(event) not in skills:
            continue
        if not _in_window(event, after, before):
            continue
        for key in _rating_key(event, by):
            groups.setdefault(key, []).append(event)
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
