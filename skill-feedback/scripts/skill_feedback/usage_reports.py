"""Usage reports: stats, events and features over the ledger, plus collection.

Split out of ``cmd_usage`` by task 0089. Read projections of the event ledger
(the read layer is imported lazily inside ``stats``); ``collection`` shows or
sets the privacy config's automatic-collection switch. Imports nothing from
the exec path in ``usage_run``.
"""

from __future__ import annotations

import argparse
import json
import shlex
import sys
from datetime import datetime

from .features import (
    declaration_path,
    feature_report,
)
from .model import (
    CAPABILITY_PATTERN,
    EVENT_SCHEMA_VERSION,
    PRIVACY_CONFIG_VERSION,
    FeedbackError,
    UsageError,
    _parse_timestamp,
)
from .storage import (
    _event_path,
    _read_events,
    _read_privacy_config,
    _write_privacy_config,
)
from .cmd_common import (
    _event_feature_resolver,
    _event_filters,
    _project_record,
    _require_json_for_fields,
    _select_events,
)
from .usage_onboard import _automatic_coverage


def cmd_features(args: argparse.Namespace) -> int:
    """Declared, derived, and observed features of one capability with use counts."""
    if not CAPABILITY_PATTERN.fullmatch(args.capability):
        raise UsageError(
            "capability must be a skill name or a mcp:/cli:/tool:/plugin: id "
            "(lowercase letters, digits, '.', '-')"
        )
    events, _excluded = _origin_filter(_read_events(), False)
    report = feature_report(args.capability, events)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        declared = report["declaration"] or "no declaration"
        print(f"{report['capability']}: {declared}")
        for feature in report["features"]:
            retired = " (retired)" if feature["retired"] else ""
            if feature.get("counted") is False:
                retired += " (not self-counted)"
            print(
                f"  {feature['name']:<24} {feature['uses']:>6} use(s)  "
                f"{feature['source']}{retired}"
            )
        if report["never_used"]:
            print("never used: " + ", ".join(report["never_used"]))
        if report["undeclared_in_events"]:
            print("undeclared in events: " + ", ".join(report["undeclared_in_events"]))
        for item in report["diagnostics"]:
            print(f"{item['severity']}: {item['message']}", file=sys.stderr)
    return 0 if report["ok"] else 1


def cmd_collection(args: argparse.Namespace) -> int:
    config, configured = _read_privacy_config()
    if args.manifest_opt_in:
        if config["retention"]["mode"] == "unset":
            raise FeedbackError(
                "choose a retention policy before enabling automatic collection"
            )
        config["automatic_collection"] = "manifest_opt_in"
        _write_privacy_config(config)
        configured = True
    elif args.off:
        config["automatic_collection"] = "off"
        _write_privacy_config(config)
        configured = True
    result = {
        "version": PRIVACY_CONFIG_VERSION,
        "configured": configured,
        "automatic_collection": config["automatic_collection"],
        "retention": config["retention"],
    }
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"automatic collection: {config['automatic_collection']}")
    return 0


def _origin_filter(events: list[dict], include_test: bool) -> tuple[list[dict], int]:
    """Task 0037: drop origin=test events unless explicitly included.

    Returns the kept events and how many were excluded so callers can report
    the exclusion explicitly instead of silently shrinking the population.
    """
    if include_test:
        return events, 0
    kept = [event for event in events if event.get("origin") != "test"]
    return kept, len(events) - len(kept)


EVENTS_DEFAULT_LIMIT = 200


def _events_continuation(args: argparse.Namespace, offset: int) -> str:
    """The exact command that fetches the next (older) page."""
    parts = ["skill-feedback", "events"]
    for flag, name in (
        ("--event-id", "event_id"),
        ("--skill", "skill"),
        ("--invocation", "invocation"),
        ("--session", "session"),
        ("--event-type", "event_type"),
        ("--feature", "feature"),
    ):
        for value in getattr(args, name, None) or []:
            parts += [flag, shlex.quote(value)]
    for flag, name in (("--before", "before"), ("--after", "after")):
        if getattr(args, name, None):
            parts += [flag, shlex.quote(getattr(args, name))]
    if args.include_test:
        parts.append("--include-test")
    if args.limit is not None:
        parts += ["--limit", str(args.limit)]
    parts += ["--offset", str(offset)]
    if args.json:
        parts.append("--json")
    return " ".join(parts)


def cmd_events(args: argparse.Namespace) -> int:
    """Newest-last page of matching events (task 0049: bounded by default).

    The page holds the newest ``limit`` matches after skipping the newest
    ``offset``; ``--limit 0`` returns every match. ``complete`` is true only when
    the page holds every match; otherwise ``continuation`` names the next page.
    """
    events = _read_events()
    events, _excluded = _origin_filter(events, args.include_test)
    feature_of = _event_feature_resolver(events)
    events = _select_events(events, _event_filters(args))
    total = len(events)
    limit = EVENTS_DEFAULT_LIMIT if args.limit is None else args.limit
    offset = getattr(args, "offset", 0) or 0
    end = max(total - offset, 0)
    start = 0 if limit == 0 else max(end - limit, 0)
    page = events[start:end]
    complete = start == 0 and end == total
    next_offset = offset + len(page) if start > 0 else None
    if args.json:
        items = [
            {
                **event,
                "feature": feature_of(event),
                "origin": event.get("origin") or "unknown",
            }
            for event in page
        ]
        print(
            json.dumps(
                {
                    "version": EVENT_SCHEMA_VERSION,
                    "count": len(items),
                    "total_matched": total,
                    "limit": limit,
                    "offset": offset,
                    "complete": complete,
                    "continuation": (
                        {"offset": next_offset} if next_offset is not None else None
                    ),
                    "next": (
                        [_events_continuation(args, next_offset)]
                        if next_offset is not None
                        else []
                    ),
                    "event_file": str(_event_path()),
                    "events": items,
                },
                indent=2,
            )
        )
        return 0
    if not page:
        print("no matching skill feedback events")
        return 0
    for event in page:
        print(
            f"{event['occurred_at']}  {event['event_type']:<22} "
            f"{event['skill']['name']:<22} {event.get('invocation_id') or '-'}"
        )
    if not complete:
        print(
            f"showing {len(page)} of {total} matching event(s); older: "
            + (
                _events_continuation(args, next_offset)
                if next_offset is not None
                else "none"
            )
        )
    return 0


def cmd_stats(args: argparse.Namespace) -> int:
    after = _parse_timestamp(args.after, "--after") if args.after else None
    before = _parse_timestamp(args.before, "--before") if args.before else None
    if after and before and after >= before:
        raise FeedbackError("--after must be earlier than --before")
    _require_json_for_fields(args)
    by = getattr(args, "by", None)
    if by and args.group_by:
        raise UsageError("--by and --group-by are alternatives; give one")
    # Deferred (task 0034): the read layer is not needed by the run hot path.
    from .read_metrics import BY_GROUP_BY, legacy_praise_report, split_legacy_praise
    from .read_model import build_stats

    group_by = BY_GROUP_BY[by] if by else tuple(args.group_by or ("skill",))
    if len(group_by) != len(set(group_by)):
        raise FeedbackError("--group-by dimensions cannot be repeated")

    events, excluded_test = _origin_filter(_read_events(), args.include_test)
    features = getattr(args, "feature", None)
    if features:
        events = _select_events(
            events,
            {
                "features": features,
                "before": None,
                "after": None,
                "event_ids": [],
                "skills": [],
                "invocations": [],
                "sessions": [],
                "event_types": [],
            },
        )
    # Task 0085: pre-ADR-0023 praise stays out of default aggregates.
    include_legacy = getattr(args, "include_legacy_praise", False)
    kept, legacy = split_legacy_praise(events)
    if not include_legacy:
        events = kept
    result = build_stats(
        events,
        after=after,
        before=before,
        skills=set(args.skill or []),
        group_by=group_by,
        allow_partial=getattr(args, "allow_partial_descriptive", False),
    )
    result["excluded"] = {
        "origin": {"test": excluded_test},
        "legacy_praise": legacy_praise_report(
            legacy,
            included=include_legacy,
            skills=set(args.skill or []),
            after=after,
            before=before,
        ),
    }
    coverage = _automatic_coverage()
    coverage_by_skill = {
        entry["skill"]: {
            "status": entry["status"],
            "automatic": entry["automatic"],
        }
        for entry in coverage["entries"]
    }
    result["coverage"] = {
        "inventory": coverage["inventory"],
        "portfolio_complete": coverage["portfolio_complete"],
        "reliable_cli_complete": coverage["reliable_cli_complete"],
        "counts": coverage["counts"],
        "by_skill": coverage_by_skill,
    }
    for group in result["groups"]:
        skill = group["dimensions"].get("skill")
        group["coverage"] = (
            coverage_by_skill.get(
                skill,
                {"status": "not_in_inventory", "automatic": False},
            )
            if skill is not None
            else {
                "status": "portfolio",
                "automatic": coverage["portfolio_complete"],
            }
        )
    if not coverage["inventory"]["ready"] or not coverage["portfolio_complete"]:
        result["limitations"].append(
            "usage denominators are incomplete where automatic coverage is absent"
        )
    result["population"]["features"] = sorted(features) if features else None
    if by:
        _utility_view(
            result,
            events,
            by=by,
            skills=set(args.skill or []),
            after=after,
            before=before,
        )
    if args.json:
        # The one --fields contract (task 0093): stats is a single-record result,
        # so --fields groups,population drops the large negative_after_praise list
        # (task 0049) while the header key version stays.
        result = _project_record(result, getattr(args, "fields", None))
        print(json.dumps(result, indent=2))
        return 0
    if by:
        _print_utility_view(result)
        return 0
    inventory = coverage["inventory"]
    print(
        "coverage: "
        f"inventory={'ready' if inventory['ready'] else 'unavailable'} "
        f"portfolio={'complete' if coverage['portfolio_complete'] else 'incomplete'} "
        f"declared-cli={'complete' if coverage['reliable_cli_complete'] else 'incomplete'}"
    )
    print(
        "population: invocation starts in window; matching finishes joined "
        "across the full ledger"
    )
    for group in result["groups"]:
        label = ", ".join(
            f"{name}={value if value is not None else 'unknown'}"
            for name, value in group["dimensions"].items()
        )
        population = group["population"]
        observations = group["observations"]
        preservation = group["preservation"]
        print(
            f"{label}: uses={population['uses']} finished={population['finished']} "
            f"incomplete={population['incomplete']} success={group['outcomes']['success']} "
            f"failure={group['outcomes']['failure']} praise={observations['praise']} "
            f"friction={observations['friction']} bugs={observations['bug']} "
            f"preserved={preservation['preserved']} "
            f"declared_with_test={preservation['declared_with_test']} "
            f"verified_with_test={preservation['verified_with_test']} "
            f"coverage={group['coverage']['status']}"
        )
        exits = group["exit_codes"]
        if exits["recorded"] or exits["not_recorded"]:
            top = " ".join(
                f"{code}:{count}" for code, count in list(exits["by_code"].items())[:5]
            )
            print(
                f"  exit codes: failure_excluding_control="
                f"{exits['failure_excluding_control']} "
                f"control_exits={exits['control_exits']} recorded={exits['recorded']} "
                f"not_recorded={exits['not_recorded']}" + (f" top={top}" if top else "")
            )
        if "feature" in group_by:
            health = group["health"]
            print(
                f"  health: uses={health['uses']} non_success={health['non_success']} "
                f"linked_open_notes={health['linked_open_notes']}"
            )
        # C4 (ADR 0021 D8): a source-stratified block so the raw-vs-eligible
        # distinction is visible without parsing JSON.
        distribution = group.get("source_distribution", {})
        if distribution.get("raw_total"):
            print(
                f"  source-stratified ({distribution['raw_total']} obs, "
                f"{distribution['eligible_total']} downstream-eligible):"
            )
            for source, source_stats in distribution["by_source"].items():
                print(
                    f"    {source}: count={source_stats['count']} "
                    f"({source_stats['rate_pct']}%) "
                    f"eligible={source_stats['eligible']}"
                )
    if result["negative_after_praise"]:
        print(
            "warning: "
            f"{len(result['negative_after_praise'])} praised behavior(s) have later "
            "negative evidence"
        )
    _print_legacy_praise(result)
    print("interpretation: descriptive evidence, not a scalar or causal ranking")
    return 0


def _print_legacy_praise(result: dict) -> None:
    legacy = result["excluded"]["legacy_praise"]
    if legacy["count"]:
        print(
            f"excluded: {legacy['count']} legacy praise note(s) recorded before "
            f"{legacy['cutoff_exclusive']} (--include-legacy-praise restores them)"
        )


def _utility_view(
    result: dict,
    events: list[dict],
    *,
    by: str,
    skills: set[str],
    after: datetime | None,
    before: datetime | None,
) -> None:
    """Task 0060: add ``by``, ``metrics``, ``version_comparison`` and
    ``never_used_features`` to a stats result. Numbers only (ADR 0023 D5)."""
    from .read_metrics import (
        BY_GROUP_BY,
        latest_ratings,
        rating_summary,
        utility_groups,
        version_comparison,
    )
    from .read_model import OUTCOMES

    names = BY_GROUP_BY[by]
    ratings = latest_ratings(events)
    rated = utility_groups(ratings, by=by, skills=skills, after=after, before=before)
    stats_groups = {
        tuple(group["dimensions"][name] for name in names): group
        for group in result["groups"]
    }
    metrics = []
    for key in sorted(
        set(stats_groups) | set(rated),
        key=lambda item: tuple("" if v is None else str(v) for v in item),
    ):
        group = stats_groups.get(key)
        outcomes = dict(group["outcomes"]) if group else {name: 0 for name in OUTCOMES}
        uses = group["population"]["uses"] if group else 0
        finished = group["population"]["finished"] if group else 0
        metrics.append(
            {
                "dimensions": dict(zip(names, key, strict=True)),
                "uses": uses,
                "finished": finished,
                "outcomes": outcomes,
                "outcome_share_of_finished": {
                    name: round(count / finished, 3) for name, count in outcomes.items()
                }
                if finished
                else None,
                "ratings": rating_summary(rated.get(key, [])),
            }
        )
    never_used: dict[str, list[str]] = {}
    for capability in sorted(
        {entry["dimensions"]["skill"] for entry in metrics} - {None}
    ):
        if declaration_path(capability)[0] is None:
            continue
        never_used[capability] = feature_report(capability, events)["never_used"]
    result["by"] = by
    result["metrics"] = metrics
    result["version_comparison"] = version_comparison(
        ratings, skills=skills, after=after, before=before
    )
    result["never_used_features"] = never_used
    result["rating_rules"] = {
        "superseded": "only the latest rating of a session counts (payload.supersedes)",
        "median": "lower median of the level codes; unknown is counted apart, never 0",
        "feature": "a rating counts once for every feature it lists",
        "origin": "test-origin events are excluded unless --include-test",
        "source": "ratings.by_source holds a distribution and median per source; "
        "the blended median is withheld (median_withheld: mixed_sources) when "
        "more than one source rated the group",
    }


def _levels_line(dist: dict) -> str:
    from .read_metrics import LEVELS

    return " ".join(f"{level.signed}:{dist['levels'][level.slug]}" for level in LEVELS)


def _print_utility_view(result: dict) -> None:
    from .read_metrics import LEVEL_BY_CODE, LEVELS

    print(f"utility by {result['by']} (test origin excluded unless --include-test)")
    for entry in result["metrics"]:
        label = ", ".join(
            f"{name}={value if value is not None else 'unknown'}"
            for name, value in entry["dimensions"].items()
        )
        dist = entry["ratings"]
        median = (
            f"{dist['median']} ({LEVEL_BY_CODE[dist['median_code']].signed})"
            if dist["median"]
            else "-"
        )
        print(
            f"{label}: uses={entry['uses']} finished={entry['finished']} "
            f"success={entry['outcomes']['success']} "
            f"failure={entry['outcomes']['failure']} ratings={dist['ratings']} "
            f"unknown={dist['unknown']} median={median}"
        )
        if dist["median_withheld"]:
            print(f"  median withheld: {dist['median_withheld']}")
        if dist["rated"]:
            print(f"  levels {_levels_line(dist)}")
        for source, part in dist["by_source"].items():
            part_median = (
                f"{part['median']} ({LEVEL_BY_CODE[part['median_code']].signed})"
                if part["median"]
                else "-"
            )
            print(
                f"  source {source}: ratings={part['ratings']} "
                f"unknown={part['unknown']} median={part_median}"
            )
    for comparison in result["version_comparison"]:
        before, after = comparison["before"], comparison["after"]
        width = max(len(before["version"]), len(after["version"]), 13)
        print(
            f"version comparison {comparison['capability']}: "
            f"{before['version']} -> {after['version']}"
        )
        print(
            f"  {'level':<18} {before['version']:>{width}} {after['version']:>{width}}"
        )
        for level in LEVELS:
            print(
                f"  {level.signed:>3} {level.slug:<14} "
                f"{before['levels'][level.slug]:>{width}} "
                f"{after['levels'][level.slug]:>{width}}"
            )
        print(
            f"  {'unknown':<18} {before['unknown']:>{width}} {after['unknown']:>{width}}"
        )
        print(
            f"  {'median':<18} {before['median'] or '-':>{width}} "
            f"{after['median'] or '-':>{width}}"
        )
    for capability, names in result["never_used_features"].items():
        print(
            f"never-used declared features of {capability}: "
            + (", ".join(names) if names else "none")
        )
    _print_legacy_praise(result)
