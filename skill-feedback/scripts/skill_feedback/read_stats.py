"""Legacy usage statistics and closeout reports built from the event ledger."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timezone
from typing import Any

from .model import (
    ELIGIBILITY_USE_CASES,
    EVIDENCE_ELIGIBILITY_POLICY_VERSION,
    EVIDENCE_RESULTS,
    source_eligible_for,
    _default_status,
)
from .read_common import (
    _build_censoring,
    _latest_dispositions,
    _timestamp,
)


OUTCOMES = ("success", "partial", "failure", "abandoned", "unknown")
OBSERVATION_KINDS = ("praise", "friction", "bug", "wish", "idea", "preserve", "rating")
# Task 0038: note statuses that still ask for action (feature health).
OPEN_NOTE_STATUSES = frozenset({"open", "planned", "fix_candidate"})


def _in_window(event: dict, after: datetime | None, before: datetime | None) -> bool:
    occurred = _timestamp(event["occurred_at"])
    return not ((after and occurred < after) or (before and occurred >= before))


def _one_actual(finishes: list[dict], field: str) -> str | None:
    values = {
        (event.get("payload") or {}).get("backend", {}).get(field) for event in finishes
    }
    values.discard(None)
    return next(iter(values)) if len(values) == 1 else None


def _actual_backend_conflicts(finishes: list[dict]) -> int:
    return sum(
        len(
            {
                event["payload"]["backend"].get(field)
                for event in finishes
                if event["payload"]["backend"].get(field) is not None
            }
        )
        > 1
        for field in ("router", "provider", "model", "effort")
    )


def _start_signature(event: dict) -> tuple[Any, ...]:
    backend = event["payload"]["backend"]
    return (
        event["skill"]["name"],
        event["skill"].get("version"),
        event["payload"].get("feature"),
        (event.get("task") or {}).get("class"),
        backend.get("router"),
        backend.get("provider"),
        backend.get("model"),
        backend.get("effort"),
    )


def _dimensions(start: dict, finishes: list[dict]) -> dict[str, str | None]:
    backend = (start.get("payload") or {}).get("backend") or {}
    return {
        "skill": (start.get("skill") or {}).get("name"),
        # Task 0037: historic events predate origin tagging and read as unknown.
        "origin": start.get("origin") or "unknown",
        "source": start.get("source"),
        "feature": (start.get("payload") or {}).get("feature"),
        "version": (start.get("skill") or {}).get("version"),
        "task-class": (start.get("task") or {}).get("class"),
        "requested-router": backend.get("router"),
        "requested-provider": backend.get("provider"),
        "requested-model": backend.get("model"),
        "requested-effort": backend.get("effort"),
        "actual-router": _one_actual(finishes, "router"),
        "actual-provider": _one_actual(finishes, "provider"),
        "actual-model": _one_actual(finishes, "model"),
        "actual-effort": _one_actual(finishes, "effort"),
        "day": _timestamp(start["occurred_at"]).date().isoformat(),
    }


def _observation_dimensions(
    event: dict,
    invocation_dimensions: dict[str, dict[str, str | None]],
) -> dict[str, str | None]:
    invocation_id = event.get("invocation_id")
    if invocation_id in invocation_dimensions:
        dimensions = dict(invocation_dimensions[invocation_id])
        dimensions["source"] = event.get("source")
        return dimensions
    return {
        "skill": (event.get("skill") or {}).get("name"),
        "origin": event.get("origin") or "unknown",
        "source": event.get("source"),
        "feature": (event.get("payload") or {}).get("feature"),
        "version": (event.get("skill") or {}).get("version"),
        "task-class": (event.get("task") or {}).get("class"),
        "requested-router": None,
        "requested-provider": None,
        "requested-model": None,
        "requested-effort": None,
        "actual-router": None,
        "actual-provider": None,
        "actual-model": None,
        "actual-effort": None,
        "day": _timestamp(event["occurred_at"]).date().isoformat(),
    }


def _count_exit_code(block: dict[str, Any], payload: dict, outcome: str) -> None:
    """Task 0081: tally one finished use's exit code and control state."""
    control = payload.get("control_state") is True
    if outcome == "failure" and not control:
        block["failure_excluding_control"] += 1
    code = payload.get("exit_code")
    if not isinstance(code, int) or isinstance(code, bool):
        block["not_recorded"] += 1
        return
    block["recorded"] += 1
    if control:
        block["control_exits"] += 1
    key = str(code)
    block["by_code"][key] = block["by_code"].get(key, 0) + 1


def _sorted_exit_codes(block: dict[str, Any]) -> None:
    """Most frequent code first; ties by numeric code."""
    block["by_code"] = dict(
        sorted(block["by_code"].items(), key=lambda item: (-item[1], int(item[0])))
    )


def _key(
    dimensions: dict[str, str | None], group_by: tuple[str, ...]
) -> tuple[str | None, ...]:
    return tuple(dimensions[name] for name in group_by)


def _new_group(
    key: tuple[str | None, ...], group_by: tuple[str, ...]
) -> dict[str, Any]:
    return {
        "dimensions": dict(zip(group_by, key, strict=True)),
        "population": {
            "uses": 0,
            "capability_executions": 0,
            "finished": 0,
            "incomplete": 0,
            "conflicting_finishes": 0,
            "unknown_outcomes": 0,
            "duplicate_start_events": 0,
            "conflicting_start_events": 0,
            "duplicate_finish_events": 0,
            "mismatched_finish_events": 0,
            "conflicting_actual_backend_fields": 0,
            "orphan_finish_events": 0,
        },
        "outcomes": {outcome: 0 for outcome in OUTCOMES},
        # Task 0081: per finished use; events written before task 0081 carry no
        # exit_code and are counted as not_recorded, never guessed.
        "exit_codes": {
            "recorded": 0,
            "not_recorded": 0,
            "control_exits": 0,
            "failure_excluding_control": 0,
            "by_code": {},
        },
        "observations": {
            **{kind: 0 for kind in OBSERVATION_KINDS},
            "positive": 0,
            "negative": 0,
            "mixed": 0,
            "linked_to_invocation": 0,
            "unlinked_to_invocation": 0,
        },
        "capture_mechanisms": {
            "automatic": 0,
            "manual-start": 0,
            "note-only": 0,
            "unknown": 0,
        },
        "preservation": {
            "praise": 0,
            "preserved": 0,
            "declared_with_test": 0,
            "verified_with_test": 0,
        },
        "rates_per_100_uses": {},
        # C4 (ADR 0021 D4): downstream-eligible counts, kept visibly distinct
        # from the raw observation/preservation counters above.
        "eligible_aggregates": {use_case: 0 for use_case in ELIGIBILITY_USE_CASES},
        # C4 (ADR 0021 D5): record-time evidence-verification result tally.
        "evidence_verification": {
            **{result: 0 for result in EVIDENCE_RESULTS},
            "observations_with_evidence": 0,
            "total_references": 0,
        },
        # Private accumulators; removed before serialization.
        "_decision_episode_ids": set(),  # C3 ADR 0020 D3
        "_source_counts": {},  # C4 ADR 0021 D3: source -> raw observation count
        "_source_eligible": {},  # C4 ADR 0021 D3: source -> eligible-for-any count
        "_privacy_strata": {},  # C4 ADR 0021 D6: task_class -> coverage accumulator
        "_linked_open_notes": 0,  # task 0038: feature health
    }


COMPARISON_READINESS_POLICY_VERSION = 1
_MIN_OBSERVATION_LINK_RATE = 0.8
_MIN_ACTIVATION_COVERAGE = 0.8
# C4 (ADR 0021 D6): a privacy stratum whose label coverage falls below this
# abstains rather than borrowing a better-observed stratum's result.
_MIN_LABEL_COVERAGE = 0.8


def _comparison_readiness(group: dict) -> dict:
    """C3 (ADR 0020 D4): versioned gate on whether a group's per-use rates are
    comparable. Both observation-link coverage and activation coverage must meet
    the policy; otherwise the failed dimensions are named so callers know why
    per-use rates and cross-skill ordering are suppressed."""
    failed: list[str] = []
    if group["observation_link_rate"] < _MIN_OBSERVATION_LINK_RATE:
        failed.append("observation_link_rate")
    mechanisms = group["capture_mechanisms"]
    total = sum(mechanisms.values())
    captured = sum(count for name, count in mechanisms.items() if name != "unknown")
    activation_coverage = (captured / total) if total else 0.0
    if activation_coverage < _MIN_ACTIVATION_COVERAGE:
        failed.append("activation_coverage")
    return {
        "policy_version": COMPARISON_READINESS_POLICY_VERSION,
        "eligible": not failed,
        "failed_dimensions": failed,
        "activation_coverage": round(activation_coverage, 3),
        "observation_link_rate": group["observation_link_rate"],
    }


def build_activation_receipts(events: list[dict], skills: set[str]) -> dict:
    """C3 (ADR 0020 D6): activation-receipt completion vs MNAR dropout, by harness
    and closeout. A receipt with a matching activation.closeout is closed; one with
    none is preserved as dropout (never imputed as success or no-feedback), so
    outcome-correlated dropout stays visible."""
    receipts = [
        event
        for event in events
        if event["event_type"] == "activation.receipt"
        and (not skills or (event.get("skill") or {}).get("name") in skills)
    ]
    closeouts = {
        event["payload"]["receipt_id"]: event["payload"]["closeout"]
        for event in events
        if event["event_type"] == "activation.closeout"
    }
    total = len(receipts)
    closed = 0
    by_closeout: dict[str, int] = {"dropout": 0}
    by_harness: dict[str, dict[str, int]] = {}
    for receipt in receipts:
        harness = (receipt.get("session") or {}).get("harness") or "unknown"
        harness_stats = by_harness.setdefault(
            harness, {"total": 0, "closed": 0, "dropout": 0}
        )
        harness_stats["total"] += 1
        receipt_id = receipt["payload"]["receipt_id"]
        if receipt_id in closeouts:
            closed += 1
            harness_stats["closed"] += 1
            label = closeouts[receipt_id]
            by_closeout[label] = by_closeout.get(label, 0) + 1
        else:
            harness_stats["dropout"] += 1
            by_closeout["dropout"] += 1
    dropout = total - closed
    return {
        "total": total,
        "closed": closed,
        "dropout": dropout,
        "completion_rate": round(closed / total, 3) if total else 0.0,
        "dropout_rate": round(dropout / total, 3) if total else 0.0,
        "by_closeout": by_closeout,
        "by_harness": by_harness,
    }


def build_stats(
    events: list[dict],
    *,
    after: datetime | None,
    before: datetime | None,
    skills: set[str],
    group_by: tuple[str, ...],
    allow_partial: bool = False,
) -> dict:
    """Aggregate an invocation-start cohort and time-windowed observations.

    When a group fails the comparison-readiness policy (ADR 0020 D4) its per-use
    rates are suppressed and cross-skill ordering is withheld, unless
    ``allow_partial`` opts into an explicitly non-comparable descriptive view.
    """
    starts: dict[str, list[dict]] = defaultdict(list)
    finishes: dict[str, list[dict]] = defaultdict(list)
    for event in events:
        invocation_id = event.get("invocation_id")
        if event["event_type"] == "invocation.started" and invocation_id:
            starts[invocation_id].append(event)
        elif event["event_type"] == "invocation.finished" and invocation_id:
            finishes[invocation_id].append(event)

    groups: dict[tuple[str | None, ...], dict[str, Any]] = {}

    def group_for(dimensions: dict[str, str | None]) -> dict[str, Any]:
        key = _key(dimensions, group_by)
        if key not in groups:
            groups[key] = _new_group(key, group_by)
        return groups[key]

    selected_invocations: dict[str, dict[str, str | None]] = {}
    selected_start_ids = set()
    for invocation_id, invocation_starts in starts.items():
        ordered_starts = sorted(
            invocation_starts, key=lambda item: _timestamp(item["occurred_at"])
        )
        start = ordered_starts[0]
        if skills and start["skill"]["name"] not in skills:
            continue
        if not _in_window(start, after, before):
            continue
        selected_start_ids.add(invocation_id)
        all_invocation_finishes = sorted(
            finishes.get(invocation_id, []),
            key=lambda item: _timestamp(item["occurred_at"]),
        )
        invocation_finishes = [
            event
            for event in all_invocation_finishes
            if event["skill"]["name"] == start["skill"]["name"]
        ]
        dimensions = _dimensions(start, invocation_finishes)
        selected_invocations[invocation_id] = dimensions
        group = group_for(dimensions)
        population = group["population"]
        population["uses"] += 1
        # C3 (ADR 0020 D3/D5): count this selected invocation as one
        # capability.execution, stratify by harness capture mechanism, and record
        # its decision episode (if any) for the executions-per-episode ratio.
        population["capability_executions"] += 1
        mechanism = start["payload"].get("capture_mechanism") or "unknown"
        if mechanism not in group["capture_mechanisms"]:
            mechanism = "unknown"
        group["capture_mechanisms"][mechanism] += 1
        episode_id = start["payload"].get("decision_episode_id")
        if episode_id:
            group["_decision_episode_ids"].add(episode_id)
        population["duplicate_start_events"] += len(ordered_starts) - 1
        population["conflicting_start_events"] += sum(
            _start_signature(event) != _start_signature(start)
            for event in ordered_starts[1:]
        )
        population["duplicate_finish_events"] += max(0, len(invocation_finishes) - 1)
        population["mismatched_finish_events"] += len(all_invocation_finishes) - len(
            invocation_finishes
        )
        population["conflicting_actual_backend_fields"] += _actual_backend_conflicts(
            invocation_finishes
        )
        if not invocation_finishes:
            population["incomplete"] += 1
            population["unknown_outcomes"] += 1
            continue
        outcomes = {event["payload"]["outcome"] for event in invocation_finishes}
        if len(outcomes) != 1:
            population["conflicting_finishes"] += 1
            population["unknown_outcomes"] += 1
            continue
        outcome = next(iter(outcomes))
        population["finished"] += 1
        group["outcomes"][outcome] += 1
        _count_exit_code(group["exit_codes"], invocation_finishes[0]["payload"], outcome)
        if outcome == "unknown":
            population["unknown_outcomes"] += 1

    for invocation_id, invocation_finishes in finishes.items():
        if invocation_id in starts or invocation_id in selected_start_ids:
            continue
        for finish in invocation_finishes:
            if skills and finish["skill"]["name"] not in skills:
                continue
            if not _in_window(finish, after, before):
                continue
            dimensions = {
                "skill": finish["skill"]["name"],
                "origin": finish.get("origin") or "unknown",
                "feature": None,
                "version": finish["skill"].get("version"),
                "task-class": (finish.get("task") or {}).get("class"),
                "requested-router": None,
                "requested-provider": None,
                "requested-model": None,
                "requested-effort": None,
                "actual-router": (finish["payload"].get("backend") or {}).get("router"),
                "actual-provider": (finish["payload"].get("backend") or {}).get(
                    "provider"
                ),
                "actual-model": (finish["payload"].get("backend") or {}).get("model"),
                "actual-effort": (finish["payload"].get("backend") or {}).get("effort"),
                "day": _timestamp(finish["occurred_at"]).date().isoformat(),
            }
            group_for(dimensions)["population"]["orphan_finish_events"] += 1

    dispositions = _latest_dispositions(events)
    observations = [
        event
        for event in events
        if event["event_type"] == "observation.recorded"
        and (not skills or event["skill"]["name"] in skills)
        and _in_window(event, after, before)
    ]
    declared_test_ids = {
        event["payload"]["feedback_id"]
        for event in events
        if event["event_type"] == "preservation.declared"
    }
    verified_preservation_ids = {
        event["payload"]["feedback_id"]
        for event in events
        if event["event_type"] == "verification.recorded"
        and event["payload"].get("purpose") == "preservation"
        and event["payload"].get("verification_state") == "verified"
    }
    for event in observations:
        dimensions = _observation_dimensions(event, selected_invocations)
        group = group_for(dimensions)
        payload = event["payload"]
        observed = group["observations"]
        # Kinds outside OBSERVATION_KINDS (preserve, rating) and a null signal
        # must count, not crash: the real ledger holds rating notes.
        observed[payload["kind"]] = observed.get(payload["kind"], 0) + 1
        if payload.get("signal"):
            observed[payload["signal"]] = observed.get(payload["signal"], 0) + 1
        if event.get("invocation_id"):
            group["observations"]["linked_to_invocation"] += 1
        else:
            group["observations"]["unlinked_to_invocation"] += 1
        feedback_id = payload["feedback_id"]
        disposition = dispositions.get(feedback_id)
        if event.get("invocation_id"):
            status = (
                disposition["payload"].get("status")
                if disposition
                else _default_status(payload["kind"])
            )
            if status in OPEN_NOTE_STATUSES:
                group["_linked_open_notes"] += 1
        is_preserved = bool(
            disposition and disposition["payload"].get("status") == "preserve"
        )
        preservation = group["preservation"]
        if payload["kind"] == "praise":
            preservation["praise"] += 1
            if is_preserved:
                preservation["preserved"] += 1
        # C2 (ADR 0018 R4): a declared test link counts as declared_with_test for
        # any kind; only a passing preservation receipt counts as verified.
        if feedback_id in verified_preservation_ids:
            preservation["verified_with_test"] += 1
        elif feedback_id in declared_test_ids:
            preservation["declared_with_test"] += 1
        # C4 (ADR 0021 D1/D3/D4): stratify by source tier and decide per-use-case
        # downstream eligibility. A source tier alone never scores -- the
        # observation must ALSO carry >=1 verified evidence receipt (D2) and meet
        # the use-case condition. agent_judgment/automation are raw-only.
        source = event.get("source")
        group["_source_counts"][source] = group["_source_counts"].get(source, 0) + 1
        receipts = payload.get("evidence_verification") or []
        has_verified_evidence = any(
            receipt.get("result") == "verified" for receipt in receipts
        )
        # C4 (ADR 0021 D5): tally record-time verification results for the group.
        evidence_tally = group["evidence_verification"]
        if receipts:
            evidence_tally["observations_with_evidence"] += 1
        for receipt in receipts:
            evidence_tally["total_references"] += 1
            result = receipt.get("result")
            if result in EVIDENCE_RESULTS:
                evidence_tally[result] += 1
        # C4 (ADR 0021 D6): accumulate non-ignorable, privacy-correlated label
        # missingness by the privacy-safe task-class stratum. Only content-free
        # fields (screening outcome, label availability) are read.
        stratum = (event.get("task") or {}).get("class") or "unknown"
        privacy_stratum = group["_privacy_strata"].setdefault(
            stratum, {"total": 0, "labeled": 0, "screening_outcomes": {}}
        )
        privacy_stratum["total"] += 1
        if payload.get("label_available"):
            privacy_stratum["labeled"] += 1
        screening_outcome = (event.get("privacy") or {}).get("screening_outcome")
        if screening_outcome:
            privacy_stratum["screening_outcomes"][screening_outcome] = (
                privacy_stratum["screening_outcomes"].get(screening_outcome, 0) + 1
            )
        outcome = payload.get("outcome")
        use_case_condition = {
            "preservation": is_preserved,
            "recommendation": payload.get("signal") == "positive",
            "user_preference": True,
            "outcome": outcome not in (None, "unknown"),
            "failure_prediction": outcome == "failure",
        }
        eligible_for_any = False
        for use_case in ELIGIBILITY_USE_CASES:
            if (
                source_eligible_for(source, use_case)
                and has_verified_evidence
                and use_case_condition[use_case]
            ):
                group["eligible_aggregates"][use_case] += 1
                eligible_for_any = True
        if eligible_for_any:
            group["_source_eligible"][source] = (
                group["_source_eligible"].get(source, 0) + 1
            )

    negative_after_praise = []
    praise_events = [
        event
        for event in observations
        if event["payload"]["kind"] == "praise" and event["payload"]["feature"]
    ]
    negative_events = [
        event
        for event in observations
        if event["payload"]["signal"] == "negative" and event["payload"]["feature"]
    ]
    for praise in praise_events:
        later = [
            event
            for event in negative_events
            if event["skill"]["name"] == praise["skill"]["name"]
            and event["payload"]["feature"] == praise["payload"]["feature"]
            and _timestamp(event["occurred_at"]) > _timestamp(praise["occurred_at"])
        ]
        if later:
            negative_after_praise.append(
                {
                    "skill": praise["skill"]["name"],
                    "feature": praise["payload"]["feature"],
                    "praise_feedback_id": praise["payload"]["feedback_id"],
                    "negative_feedback_ids": [
                        event["payload"]["feedback_id"] for event in later
                    ],
                }
            )

    for group in groups.values():
        _sorted_exit_codes(group["exit_codes"])
        uses = group["population"]["uses"]
        for name in (*OUTCOMES, *OBSERVATION_KINDS):
            numerator = (
                group["outcomes"].get(name)
                if name in OUTCOMES
                else group["observations"].get(name)
            )
            group["rates_per_100_uses"][name] = (
                round(100 * numerator / uses, 3) if uses else None
            )
        # Task 0038: per-group health, numbers only. non_success counts every
        # selected use without a success finish (failure, partial, abandoned,
        # unknown, conflicting, or incomplete/interrupted).
        group["health"] = {
            "uses": uses,
            "non_success": uses - group["outcomes"]["success"],
            "linked_open_notes": group.pop("_linked_open_notes"),
        }
        # C3 (ADR 0020 D3/D5): observation link rate and the decision-episode ratio.
        obs = group["observations"]
        linked = obs["linked_to_invocation"]
        total_obs = linked + obs["unlinked_to_invocation"]
        group["observation_link_rate"] = (
            round(linked / total_obs, 3) if total_obs else 0.0
        )
        episodes = group.pop("_decision_episode_ids")
        executions = group["population"]["capability_executions"]
        group["population"]["decision_episodes"] = len(episodes)
        group["population"]["executions_per_episode"] = (
            round(executions / len(episodes), 3) if episodes else 0.0
        )
        # C4 (ADR 0021 D3): source-stratified population, raw counts always
        # visible and per-source eligible counts distinct from them.
        source_counts = group.pop("_source_counts")
        source_eligible = group.pop("_source_eligible")
        raw_total = sum(source_counts.values())
        group["source_distribution"] = {
            "policy_version": EVIDENCE_ELIGIBILITY_POLICY_VERSION,
            "raw_total": raw_total,
            "by_source": {
                source: {
                    "count": count,
                    "rate_pct": round(100 * count / raw_total, 3) if raw_total else 0.0,
                    "eligible": source_eligible.get(source, 0),
                    "classified_as": source,
                }
                for source, count in sorted(source_counts.items())
            },
            "eligible_total": sum(source_eligible.values()),
        }
        # C4 (ADR 0021 D6): per-stratum label coverage; a censored stratum
        # abstains and never borrows a better-observed stratum's result.
        privacy_strata = group.pop("_privacy_strata")
        group["privacy_missingness"] = {
            "policy_version": EVIDENCE_ELIGIBILITY_POLICY_VERSION,
            "min_label_coverage": _MIN_LABEL_COVERAGE,
            "strata": {
                name: {
                    "total": accumulator["total"],
                    "labeled": accumulator["labeled"],
                    "label_coverage_rate": (
                        round(accumulator["labeled"] / accumulator["total"], 3)
                        if accumulator["total"]
                        else 0.0
                    ),
                    "abstain": (
                        (accumulator["labeled"] / accumulator["total"])
                        if accumulator["total"]
                        else 0.0
                    )
                    < _MIN_LABEL_COVERAGE,
                    "screening_outcomes": accumulator["screening_outcomes"],
                    "borrowed_result": None,
                }
                for name, accumulator in sorted(privacy_strata.items())
            },
        }
        # C3 (ADR 0020 D4): suppress non-comparable per-use rates unless the caller
        # explicitly opts into a partial-descriptive view.
        readiness = _comparison_readiness(group)
        group["comparison_readiness"] = readiness
        if not readiness["eligible"] and not allow_partial:
            group.pop("rates_per_100_uses", None)

    ordered_groups = sorted(
        groups.values(),
        key=lambda group: tuple(
            "" if value is None else str(value)
            for value in group["dimensions"].values()
        ),
    )
    # C3 (ADR 0020 D4): cross-skill ordering is withheld unless every group is
    # comparison-ready; --allow-partial-descriptive emits a labelled non-comparable
    # view instead. No `ranking` key is emitted while ordering is not ready.
    all_eligible = all(
        group["comparison_readiness"]["eligible"] for group in ordered_groups
    )
    if allow_partial:
        cross_skill_ordering = {"status": "partial_descriptive"}
        non_comparable = True
    elif all_eligible and ordered_groups:
        cross_skill_ordering = {"status": "ready"}
        non_comparable = False
    else:
        cross_skill_ordering = {"status": "suppressed"}
        non_comparable = True
    return {
        "version": 1,
        "cross_skill_ordering": cross_skill_ordering,
        "non_comparable": non_comparable,
        "activation_receipts": build_activation_receipts(events, skills),
        "censoring": _build_censoring(
            events, after=after, before=before, skills=skills
        ),
        "population": {
            "invocation_cohort": "earliest invocation.started in the selected window",
            "observation_cohort": "observation.recorded in the selected window",
            "finish_join": "all matching finishes, including outside the selected window",
            "disposition_scope": "latest disposition in the full ledger",
            "after_inclusive": after.isoformat().replace("+00:00", "Z")
            if after
            else None,
            "before_exclusive": before.isoformat().replace("+00:00", "Z")
            if before
            else None,
            "skills": sorted(skills) if skills else None,
        },
        "group_by": list(group_by),
        "group_count": len(ordered_groups),
        "groups": ordered_groups,
        "negative_after_praise": negative_after_praise,
        "limitations": [
            "rates are descriptive associations, not causal skill rankings",
            "unlinked observations cannot inherit backend dimensions",
            "missing finishes remain unknown rather than failures",
            "agent and automation judgments are not user preference labels",
        ],
    }


def _median(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2 == 1:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2.0


def build_closeout(events: list[dict], skill: str) -> dict:
    """Project a per-skill verified-closure and reopen closeout report (ADR 0018
    R5) from the append-only event ledger.

    Pure projection: consumes raw events, returns the report dict. All metrics are
    derived from observation.recorded and disposition.changed events scoped to the
    given skill, and are HISTORICAL (an item verified then reopened still counts as
    a verified closeout for the outflow and reopen denominators).
    """
    observations = [
        event
        for event in events
        if event["event_type"] == "observation.recorded"
        and (event.get("skill") or {}).get("name") == skill
    ]
    dispositions = [
        event
        for event in events
        if event["event_type"] == "disposition.changed"
        and (event.get("skill") or {}).get("name") == skill
    ]
    ordered_dispositions = sorted(
        dispositions, key=lambda event: _timestamp(event["occurred_at"])
    )
    ordered_observations = sorted(
        observations, key=lambda event: _timestamp(event["occurred_at"])
    )

    # Earliest observation per feedback id (for inflow-age and time-to-verification).
    earliest_observation: dict[str, dict] = {}
    for event in ordered_observations:
        earliest_observation.setdefault(event["payload"]["feedback_id"], event)
    observation_time = {
        feedback_id: _timestamp(event["occurred_at"])
        for feedback_id, event in earliest_observation.items()
    }

    # Latest disposition per feedback id.
    latest_disposition: dict[str, dict] = {}
    for event in ordered_dispositions:
        latest_disposition[event["payload"]["feedback_id"]] = event

    inflow = len(observations)

    # Verified receipts for this skill, keyed by (feedback_id, receipt_id) -> purpose
    # (ADR 0019 D2): a closing disposition counts as verified outflow only if its
    # links.receipt references a verified receipt of the matching purpose. Legacy
    # pre-C2 prose-only resolves (no receipt link, or a link with no backing verified
    # receipt) are excluded and reported separately rather than silently dropped.
    verified_receipts = {
        (event["payload"]["feedback_id"], event["payload"]["receipt_id"]): event[
            "payload"
        ].get("purpose")
        for event in events
        if event["event_type"] == "verification.recorded"
        and (event.get("skill") or {}).get("name") == skill
        and event["payload"].get("verification_state") == "verified"
    }

    # C4 (ADR 0021 D7): receipts whose verified check is artifact-bound (digest
    # match). Only this subset is artifact-attested; the remainder is advisory.
    bound_receipt_keys = {
        (event["payload"]["feedback_id"], event["payload"]["receipt_id"])
        for event in events
        if event["event_type"] == "verification.recorded"
        and (event.get("skill") or {}).get("name") == skill
        and event["payload"].get("verification_state") == "verified"
        and event["payload"].get("artifact_binding") == "bound"
    }

    def _receipt_backed(disposition: dict, purpose: str) -> bool:
        payload = disposition["payload"]
        receipt_id = (payload.get("links") or {}).get("receipt")
        if not receipt_id:
            return False
        return verified_receipts.get((payload["feedback_id"], receipt_id)) == purpose

    def _receipt_bound(disposition: dict) -> bool:
        payload = disposition["payload"]
        receipt_id = (payload.get("links") or {}).get("receipt")
        return bool(
            receipt_id and (payload["feedback_id"], receipt_id) in bound_receipt_keys
        )

    # Historic verified closes (ADR 0019 D2/D5): a resolved disposition backed by a
    # verified resolution receipt, OR a preserve disposition backed by a verified
    # preservation receipt (`observed -> preserve` is itself a verified closure).
    verified_resolved_ids = {
        event["payload"]["feedback_id"]
        for event in dispositions
        if event["payload"].get("status") == "resolved"
        and _receipt_backed(event, "resolution")
    }
    verified_preserved_ids = {
        event["payload"]["feedback_id"]
        for event in dispositions
        if event["payload"].get("status") == "preserve"
        and _receipt_backed(event, "preservation")
    }
    verified_ids = verified_resolved_ids | verified_preserved_ids
    verified_outflow = len(verified_ids)
    # C4 (ADR 0021 D7): the artifact-bound subset of verified closes. verified_outflow
    # still counts every verified close (legacy-compatible), but a consumer that
    # requires artifact attestation reads verified_and_bound_outflow -- the unbound
    # remainder trusts a check not bound to the artifact (the R3-1 residual).
    verified_and_bound_ids = {
        event["payload"]["feedback_id"]
        for event in dispositions
        if (
            (
                event["payload"].get("status") == "resolved"
                and _receipt_backed(event, "resolution")
            )
            or (
                event["payload"].get("status") == "preserve"
                and _receipt_backed(event, "preservation")
            )
        )
        and _receipt_bound(event)
    }
    verified_and_bound_outflow = len(verified_and_bound_ids)
    # A closing disposition (resolved or preserve) not backed by a verified receipt
    # of the matching purpose is a legacy/unverified close -- surfaced symmetrically
    # for both statuses rather than silently dropped (re-verify R3-2).
    legacy_unverified_ids = {
        event["payload"]["feedback_id"]
        for event in dispositions
        if (
            event["payload"].get("status") == "resolved"
            and not _receipt_backed(event, "resolution")
        )
        or (
            event["payload"].get("status") == "preserve"
            and not _receipt_backed(event, "preservation")
        )
    } - verified_ids
    legacy_unverified_outflow = len(legacy_unverified_ids)

    # Reopened: LATEST disposition is open AND carries a superseded_receipt link.
    reopened_ids = {
        feedback_id
        for feedback_id, event in latest_disposition.items()
        if event["payload"].get("status") == "open"
        and "superseded_receipt" in (event["payload"].get("links") or {})
    }
    reopened_feedback_ids = sorted(reopened_ids)

    # Actionably-open: latest disposition is open WITHOUT superseded_receipt, or no
    # disposition at all (a freshly recorded note defaults to open for non-praise;
    # praise defaults to "observed").
    open_ids = set()
    for feedback_id, event in earliest_observation.items():
        kind = event["payload"].get("kind")
        disposition = latest_disposition.get(feedback_id)
        if disposition is None:
            if _default_status(kind) == "open":
                open_ids.add(feedback_id)
        elif disposition["payload"].get(
            "status"
        ) == "open" and "superseded_receipt" not in (
            disposition["payload"].get("links") or {}
        ):
            open_ids.add(feedback_id)
    open_ids -= reopened_ids
    open_feedback_ids = sorted(open_ids)

    # Task 0068: the current non-closing dispositions, counted apart so an honest
    # "real, no action now" (observed) never reads as a refusal (declined). A note
    # with no disposition takes its kind's default (praise and rating: observed).
    current_status = {
        feedback_id: (
            latest_disposition[feedback_id]["payload"].get("status")
            if feedback_id in latest_disposition
            else _default_status(event["payload"].get("kind"))
        )
        for feedback_id, event in earliest_observation.items()
    }
    observed_ids = sorted(i for i, s in current_status.items() if s == "observed")
    declined_ids = sorted(i for i, s in current_status.items() if s == "declined")

    verified_close_rate = verified_outflow / inflow if inflow else 0.0
    reopen_rate = len(reopened_ids) / verified_outflow if verified_outflow else 0.0

    if open_ids:
        earliest_open = min(observation_time[feedback_id] for feedback_id in open_ids)
        oldest_open_age_seconds = max(
            0.0, (datetime.now(timezone.utc) - earliest_open).total_seconds()
        )
    else:
        oldest_open_age_seconds = 0.0

    # Time from a feedback item's first observation to its first verified closure
    # (a resolved or preserve disposition; ADR 0019 D5).
    durations: list[float] = []
    for feedback_id in sorted(verified_ids):
        if feedback_id not in observation_time:
            continue
        first_resolved = next(
            (
                _timestamp(event["occurred_at"])
                for event in ordered_dispositions
                if event["payload"]["feedback_id"] == feedback_id
                and event["payload"].get("status") in ("resolved", "preserve")
            ),
            None,
        )
        if first_resolved is not None:
            durations.append(
                max(
                    0.0,
                    (first_resolved - observation_time[feedback_id]).total_seconds(),
                )
            )

    return {
        "skill": skill,
        "population": {
            "inflow": inflow,
            "verified_outflow": verified_outflow,
            "verified_and_bound_outflow": verified_and_bound_outflow,
            "verified_resolved": len(verified_resolved_ids),
            "verified_preserved": len(verified_preserved_ids),
            "legacy_unverified_outflow": legacy_unverified_outflow,
            "observed": len(observed_ids),
            "declined": len(declined_ids),
        },
        "rates": {
            "verified_close_rate": verified_close_rate,
            "reopen_rate": reopen_rate,
        },
        "oldest_open_age_seconds": oldest_open_age_seconds,
        "time_to_verification_seconds": {
            "count": len(durations),
            "median": _median(durations),
        },
        "open_feedback_ids": open_feedback_ids,
        "reopened_feedback_ids": reopened_feedback_ids,
        "observed_feedback_ids": observed_ids,
        "declined_feedback_ids": declined_ids,
    }
