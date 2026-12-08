"""C5 prospective evaluation: decision strata, readiness, estimators, decision profiles, and the evaluation manifest."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from .model import (
    EVENT_SCHEMA_VERSION,
    FeedbackError,
)
from .storage import (
    LedgerIndex,
)
from .read_common import (
    _build_censoring,
    _reconcile_entries,
    _timestamp,
    _tombstones_in_window,
)


# C5 (ADR 0022 D2): the versioned pre-action stratum contract.
STRATUM_CONTRACT_VERSION = 1
# C5 (ADR 0022 D3): the versioned prospective-evaluation readiness policy.
READINESS_POLICY_VERSION = 2
_MIN_READY_DECISIONS = 3
_MIN_OVERLAP_RATE = 0.5
_MIN_OUTCOME_COVERAGE_RATE = 0.5
# C5 (ADR 0022 D4): the versioned immutable evaluation manifest.
EVALUATION_MANIFEST_VERSION = 1
# C5 (ADR 0022 D5): the versioned estimator-gating policy. Every estimator is
# gated on the decision.logged population; on any unmet gate the output is a
# neutral prediction-audit/abstention that makes NO causal/OPE/regret claim.
DECISION_ESTIMATOR_POLICY_VERSION = 1
# The one predeclared target policy: uniform over the eligible candidate actions.
DEFAULT_TARGET_POLICY = "uniform_eligible"
TARGET_POLICIES = (DEFAULT_TARGET_POLICY,)
# Named-oracle reward map; "unknown" (and an absent outcome) is a MISSING reward,
# never a silent zero.
_OUTCOME_REWARDS = {
    "success": 1.0,
    "partial": 0.5,
    "failure": 0.0,
    "abandoned": 0.0,
}
# Estimator-specific assumptions, surfaced only alongside an actual estimate (never
# asserted as satisfied on abstention).
_ESTIMATOR_ASSUMPTIONS = {
    "ips": (
        "the logged chosen_action_probability is the true behaviour-policy "
        "probability of the chosen action",
        "positivity/support: the target policy places mass only where the logging "
        "policy had positive probability",
        "the pre-action covariates are complete and stable (no post-selection leak)",
        "the named oracle maps each outcome to its reward correctly",
    ),
}
ESTIMATORS = tuple(_ESTIMATOR_ASSUMPTIONS)
_MIN_ESTIMATOR_OUTCOME_COVERAGE = 0.5


def build_estimator_evaluation(
    included: list[dict],
    *,
    estimator: str,
    target_policy: str,
    censored: bool = False,
) -> dict:
    """C5 (ADR 0022 D5): gate a predeclared estimator on the decision.logged
    population and either run ONLY that estimator or emit a neutral prediction
    audit / abstention.

    Gates (all must pass to estimate): at least one logged decision; every included
    decision has a numeric logged assignment probability (propensity_known); every
    included decision is stochastic so the stochastic target has support
    (assignment_overlap); enough decisions carry a measured reward under a named
    oracle (outcome_coverage); and no attached outcome pre-dates its decision
    (no_temporal_leak). On ANY unmet gate the result is a ``prediction_audit`` with
    support diagnostics and a (typically uninformative) worst-case bound, and it
    contains NO causal / off-policy / regret claim or vocabulary. Only when every
    gate passes is an IPS estimate of the predeclared uniform-eligible target
    reported, with an effective sample size, a 95% normal-approximation interval,
    the count of missing outcomes, and the estimator's assumptions."""
    if estimator not in ESTIMATORS:
        raise FeedbackError(
            f"unknown estimator {estimator!r}; predeclared estimators: "
            f"{', '.join(ESTIMATORS)}"
        )
    if target_policy not in TARGET_POLICIES:
        raise FeedbackError(
            f"unknown target_policy {target_policy!r}; predeclared: "
            f"{', '.join(TARGET_POLICIES)}"
        )

    decisions = [
        event for event in included if event["event_type"] == "decision.logged"
    ]
    latest_outcome: dict[str, dict] = {}
    for event in included:
        if event["event_type"] != "decision.outcome":
            continue
        decision_id = event["payload"]["decision_id"]
        prior = latest_outcome.get(decision_id)
        if prior is None or _timestamp(event["occurred_at"]) >= _timestamp(
            prior["occurred_at"]
        ):
            latest_outcome[decision_id] = event

    total = len(decisions)
    known_propensity = 0
    overlapping = 0
    temporal_anomalies = 0
    reward_covered = 0
    missing_outcomes = 0
    samples: list[tuple[float, float]] = []
    for decision in decisions:
        payload = decision["payload"]
        probability = payload.get("chosen_action_probability")
        prob_known = isinstance(probability, (int, float)) and not isinstance(
            probability, bool
        )
        if prob_known:
            known_propensity += 1
        prob_overlap = prob_known and 0 < probability < 1
        if prob_overlap:
            overlapping += 1
        reward: float | None = None
        outcome_event = latest_outcome.get(payload.get("decision_id"))
        if outcome_event is None:
            missing_outcomes += 1
        elif _timestamp(outcome_event["occurred_at"]) <= _timestamp(
            decision["occurred_at"]
        ):
            temporal_anomalies += 1
        else:
            reward = _OUTCOME_REWARDS.get(outcome_event["payload"].get("outcome"))
            if reward is None:  # e.g. "unknown" -- a missing, not zero, reward
                missing_outcomes += 1
            else:
                reward_covered += 1
        if prob_overlap and reward is not None:
            mask = payload.get("eligibility_mask") or {}
            eligible = sum(1 for value in mask.values() if value) or len(
                payload.get("candidate_actions") or []
            )
            target_prob = (1.0 / eligible) if eligible else 0.0
            samples.append((target_prob / probability, reward))

    propensity_coverage = round(known_propensity / total, 3) if total else 0.0
    overlap_rate = round(overlapping / total, 3) if total else 0.0
    outcome_coverage = round(reward_covered / total, 3) if total else 0.0
    weight_sum = sum(weight for weight, _ in samples)
    weight_sq_sum = sum(weight * weight for weight, _ in samples)
    effective_sample_size = (
        round(weight_sum * weight_sum / weight_sq_sum, 3) if weight_sq_sum else 0.0
    )

    gates = [
        {
            "id": "decision_logging",
            "passed": total >= 1,
            "measured": total,
            "required": 1,
            "detail": "at least one logged decision is required",
        },
        {
            "id": "propensity_known",
            "passed": total >= 1 and known_propensity == total,
            "measured": propensity_coverage,
            "required": 1.0,
            "detail": "every included decision needs a numeric logged assignment probability",
        },
        {
            "id": "assignment_overlap",
            "passed": total >= 1 and overlapping == total,
            "measured": overlap_rate,
            "required": 1.0,
            "detail": (
                "every included decision needs a stochastic assignment "
                "(probability strictly between 0 and 1) so the target has support"
            ),
        },
        {
            "id": "outcome_coverage",
            "passed": outcome_coverage >= _MIN_ESTIMATOR_OUTCOME_COVERAGE,
            "measured": outcome_coverage,
            "required": _MIN_ESTIMATOR_OUTCOME_COVERAGE,
            "detail": "enough decisions need a measured outcome under a named oracle",
        },
        {
            "id": "no_temporal_leak",
            "passed": temporal_anomalies == 0,
            "measured": temporal_anomalies,
            "required": 0,
            "detail": "no attached outcome may pre-date its decision (pre-action covariates only)",
        },
        {
            "id": "censored_window",
            "passed": not censored,
            "measured": int(censored),
            "required": 0,
            "detail": "the evaluation window must not contain post-deletion censoring",
        },
    ]
    unmet = [gate["id"] for gate in gates if not gate["passed"]]

    support = {
        "n_decisions": total,
        "propensity_coverage": propensity_coverage,
        "overlap_rate": overlap_rate,
        "outcome_coverage": outcome_coverage,
        "temporal_anomalies": temporal_anomalies,
        "missing_outcomes": missing_outcomes,
        "effective_sample_size": effective_sample_size,
    }
    result: dict[str, Any] = {
        "policy_version": DECISION_ESTIMATOR_POLICY_VERSION,
        "estimator": estimator,
        "target_policy": target_policy,
        "mode": "estimate" if not unmet else "prediction_audit",
        "abstained": bool(unmet),
        "gates": gates,
        "support": support,
    }
    if unmet:
        # A neutral prediction audit: report the diagnostics and a worst-case reward
        # bound only. NO causal / off-policy / regret claim or vocabulary is emitted,
        # and the estimator's assumptions are NOT asserted as satisfied.
        result["unmet_gates"] = unmet
        result["summary"] = (
            "insufficient support to estimate; see unmet_gates and support diagnostics"
        )
        result["partial_identification"] = {
            "lower": 0.0,
            "upper": 1.0,
            "method": "worst-case reward bound over unsupported/unobserved outcomes",
            "informative": False,
        }
        return result

    values = [weight * reward for weight, reward in samples]
    n_samples = len(values)
    mean = sum(values) / n_samples
    if n_samples > 1:
        variance = sum((value - mean) ** 2 for value in values) / (n_samples - 1)
        std_error = (variance / n_samples) ** 0.5
    else:
        std_error = 0.0
    result["assumptions"] = list(_ESTIMATOR_ASSUMPTIONS[estimator])
    result["estimate"] = {
        "method": estimator,
        "value": round(mean, 4),
        "confidence_interval": [
            round(mean - 1.96 * std_error, 4),
            round(mean + 1.96 * std_error, 4),
        ],
        "uncertainty": {
            "std_error": round(std_error, 4),
            "interval_method": "normal-approximation 95%",
        },
        "effective_sample_size": effective_sample_size,
        "samples_used": n_samples,
        "reward_oracle": (
            "outcome->reward map (success=1.0, partial=0.5, failure=0.0, "
            "abandoned=0.0; unknown/absent is a missing reward)"
        ),
    }
    return result


def build_decision_strata(events: list[dict], skills: set[str]) -> dict:
    """C5 (ADR 0022 D2): report decision/outcome coverage by the pre-action
    stratum, sourcing every policy covariate ONLY from the frozen decision.logged
    event (never from a later decision.outcome). An attached outcome that does not
    strictly post-date its decision is a temporal anomaly (a potential
    covariate/label leak) -- it is flagged and not counted as coverage."""
    decisions = [
        event
        for event in events
        if event["event_type"] == "decision.logged"
        and (not skills or (event.get("skill") or {}).get("name") in skills)
    ]
    latest_outcome: dict[str, dict] = {}
    for event in events:
        if event["event_type"] != "decision.outcome":
            continue
        decision_id = event["payload"]["decision_id"]
        prior = latest_outcome.get(decision_id)
        if prior is None or _timestamp(event["occurred_at"]) >= _timestamp(
            prior["occurred_at"]
        ):
            latest_outcome[decision_id] = event

    strata: dict[str, dict] = {}
    total_anomalies = 0
    for decision in decisions:
        payload = decision["payload"]
        name = payload.get("task_stratum") or "unknown"
        stratum = strata.setdefault(
            name,
            {
                "decisions": 0,
                "outcomes": 0,
                "overlap_decisions": 0,
                "temporal_anomalies": 0,
                "difficulty_proxies": {},
                "assignment_mechanisms": {},
            },
        )
        stratum["decisions"] += 1
        proxy = payload.get("difficulty_proxy") or "unknown"
        stratum["difficulty_proxies"][proxy] = (
            stratum["difficulty_proxies"].get(proxy, 0) + 1
        )
        mechanism = payload.get("assignment_mechanism") or "unknown"
        stratum["assignment_mechanisms"][mechanism] = (
            stratum["assignment_mechanisms"].get(mechanism, 0) + 1
        )
        probability = payload.get("chosen_action_probability")
        if (
            isinstance(probability, (int, float))
            and not isinstance(probability, bool)
            and probability < 1
        ):
            stratum["overlap_decisions"] += 1
        outcome_event = latest_outcome.get(payload.get("decision_id"))
        if outcome_event is not None:
            if _timestamp(outcome_event["occurred_at"]) > _timestamp(
                decision["occurred_at"]
            ):
                stratum["outcomes"] += 1
            else:
                stratum["temporal_anomalies"] += 1
                total_anomalies += 1
    for stratum in strata.values():
        stratum["outcome_coverage_rate"] = (
            round(stratum["outcomes"] / stratum["decisions"], 3)
            if stratum["decisions"]
            else 0.0
        )
    return {
        "contract_version": STRATUM_CONTRACT_VERSION,
        # covariates are read only from the frozen decision.logged event, whose
        # occurred_at IS the decision time -- so every reported covariate was
        # available strictly before action selection.
        "covariate_source": "decision.logged",
        "total_decisions": len(decisions),
        "temporal_anomalies": total_anomalies,
        "strata": dict(sorted(strata.items())),
    }


def _learner_acquisition() -> dict[str, dict]:
    """C5 (ADR 0022 D9): actionable evidence-acquisition plans for the
    separately gated 0007/0008 learners. These artifacts authorize acquisition
    work only; emitting them never changes either learner's blocked status."""
    return {
        "0007": {
            "task_ref": "0007",
            "owner": "maintainer",
            "max_acquisition_budget": 200,
            "review_within_days": 7,
            "learner_status": "blocked",
            "unmet_gates": [
                "corpus",
                "holdout",
                "baseline",
                "uncertainty",
                "privacy",
                "workload",
            ],
            "requirements": {
                "stratified_sampling": {
                    "population": "eligible_notes",
                    "strata": ["public", "private"],
                    "method": "privacy-safe",
                },
                "duplicate_related_distinct_pairs": {
                    "labels": ["duplicate", "related", "distinct"],
                    "maintainer_reviewed": True,
                    "self_labels_accepted": False,
                },
                "prechosen_holdout": {
                    "reserved_before_model_work": True,
                    "used_for_selection": False,
                },
                "baseline": {
                    "declared": True,
                    "measures": ["precision", "recall", "abstention"],
                },
                "annotation_workload_budget": {
                    "cap": 200,
                    "unit": "maintainer-minutes",
                },
                "stopping_rule": {
                    "sequential": True,
                    "predeclared": True,
                    "criterion": "useful_uncertainty_bounds",
                },
            },
        },
        "0008": {
            "task_ref": "0008",
            "owner": "maintainer",
            "max_acquisition_budget": 100,
            "review_within_days": 14,
            "learner_status": "blocked",
            "unmet_gates": ["overlap", "full_causal_policy"],
            "requirements": {
                "prospective_decision_logging": {
                    "decision_mechanism": "decision.logged",
                    "outcome_mechanism": "decision.outcome",
                    "decision_before_selection": True,
                },
                "overlap_diagnostics": {
                    "strata": "pre_action",
                    "coverage_reported": True,
                },
                "authorized_shadow_surface": {
                    "authorization": "D8_pilot_record",
                    "low_risk": True,
                },
                "bounded_rollout_kill_rollback": {
                    "owner": "named_human",
                    "kill_switch": "deterministic_outside_policy",
                    "rollback": True,
                },
            },
        },
    }


def build_readiness(
    events: list[dict],
    skills: set[str],
    *,
    abandoned: dict[str, str] | None = None,
) -> dict:
    """C5 (ADR 0022 D3): a computable prospective-evaluation readiness state
    machine, separate from any learner. Each gate records its population,
    calculation, owner, review window, and acquisition budget, and returns one of
    `insufficient` / `proceed` / `abandon`. An `insufficient` gate deterministically
    LINKS a bounded acquisition task (stable id derived from the gate) with a
    scheduled review -- it is never a resting stall. `abandon` (an operator
    override) requires a rationale and preserves descriptive-only operation.
    D9 adds owned acquisition plans for the separately gated 0007/0008 learners;
    they remain blocked regardless of this evaluation-readiness verdict."""
    abandoned = abandoned or {}
    strata = build_decision_strata(events, skills)
    total = strata["total_decisions"]
    overlap = sum(s["overlap_decisions"] for s in strata["strata"].values())
    outcomes = sum(s["outcomes"] for s in strata["strata"].values())
    overlap_rate = round(overlap / total, 3) if total else 0.0
    outcome_rate = round(outcomes / total, 3) if total else 0.0

    gates: list[dict] = []

    def add_gate(
        gate_id: str,
        population: str,
        measured: float,
        required: float,
        budget: int,
        review_within_days: int,
        scope: str,
    ) -> None:
        gate = {
            "id": gate_id,
            "owner": "maintainer",
            "population": population,
            "calculation": {"measured": measured, "required": required},
            "max_acquisition_budget": budget,
            "review_within_days": review_within_days,
        }
        if gate_id in abandoned:
            gate["decision"] = "abandon"
            gate["rationale"] = abandoned[gate_id]
        elif measured >= required:
            gate["decision"] = "proceed"
        else:
            gate["decision"] = "insufficient"
            gate["acquisition_task"] = {
                "id": f"acquisition:{gate_id}",
                "scope": scope,
                "owner": "maintainer",
                "max_acquisition_budget": budget,
                "review_within_days": review_within_days,
            }
        gates.append(gate)

    add_gate(
        "decision_logging",
        f"{total} decisions logged",
        total,
        _MIN_READY_DECISIONS,
        50,
        7,
        "log prospective decisions with full policy context before evaluation",
    )
    add_gate(
        "assignment_overlap",
        f"{overlap}/{total} decisions with assignment overlap (probability < 1)",
        overlap_rate,
        _MIN_OVERLAP_RATE,
        100,
        14,
        "run an authorized randomized/interleaved pilot to create overlap",
    )
    add_gate(
        "outcome_coverage",
        f"{outcomes}/{total} decisions with a valid attached outcome",
        outcome_rate,
        _MIN_OUTCOME_COVERAGE_RATE,
        100,
        14,
        "attach measured task-level outcomes under a named oracle",
    )

    decisions_made = {gate["decision"] for gate in gates}
    if decisions_made == {"proceed"}:
        overall = "proceed"
    elif "insufficient" in decisions_made:
        overall = "insufficient"
    else:  # only proceed/abandon, at least one abandon
        overall = "abandon"
    return {
        "policy_version": READINESS_POLICY_VERSION,
        "overall": overall,
        "gates": gates,
        "learner_acquisition": _learner_acquisition(),
    }


# C5 (ADR 0022 D6): the versioned decision-profile contract. A profile is
# task-specific and lexicographic; a universal weighted scalar is inadmissible.
DECISION_PROFILE_VERSION = 1
_PROFILE_RULES = ("superiority", "non_inferiority")
_COMPARE_OPS = {
    "==": lambda value, threshold: value == threshold,
    "!=": lambda value, threshold: value != threshold,
    "<=": lambda value, threshold: value <= threshold,
    ">=": lambda value, threshold: value >= threshold,
    "<": lambda value, threshold: value < threshold,
    ">": lambda value, threshold: value > threshold,
}


def load_decision_profile(profile: dict) -> dict:
    """C5 (ADR 0022 D6): validate and freeze a versioned decision profile.

    A profile encodes lexicographic hard safety/privacy/budget constraints, ONE
    primary outcome with a superiority/non-inferiority rule + margin, secondary
    thresholds, an abstention policy, a NAMED human tie-break authority, and a
    requirement to report a Pareto frontier + sensitivity. A universal weighted
    scalar (a global leaderboard) is inadmissible, as is a profile without a named
    tie-break or a well-formed primary rule. The returned block carries a
    ``sha256`` over the canonical profile so it can be frozen into the manifest
    before any candidate is evaluated (a post-hoc weight change re-freezes a
    different manifest, never mutates the pinned one)."""
    if not isinstance(profile, dict):
        raise FeedbackError("decision profile must be a JSON object")
    if profile.get("scalar_weights") is not None or profile.get("type") == (
        "universal_scalar"
    ):
        raise FeedbackError(
            "a universal weighted-scalar leaderboard is not an admissible decision "
            "profile; declare lexicographic hard constraints + one primary rule"
        )
    primary = profile.get("primary_outcome")
    if not isinstance(primary, dict) or not primary.get("metric"):
        raise FeedbackError("decision profile requires a primary_outcome with a metric")
    if primary.get("rule") not in _PROFILE_RULES:
        raise FeedbackError(
            f"decision profile primary_outcome.rule must be one of {_PROFILE_RULES}"
        )
    if not isinstance(primary.get("margin"), (int, float)) or isinstance(
        primary.get("margin"), bool
    ):
        raise FeedbackError("decision profile primary_outcome.margin must be numeric")
    tie_break = profile.get("tie_break")
    if not isinstance(tie_break, dict) or not tie_break.get("authority"):
        raise FeedbackError(
            "decision profile requires a named human tie_break.authority"
        )
    requires = profile.get("requires") or {}
    if not (requires.get("pareto") and requires.get("sensitivity")):
        raise FeedbackError(
            "decision profile must require both a Pareto frontier and a sensitivity "
            "analysis (requires.pareto and requires.sensitivity)"
        )
    if not isinstance(profile.get("id"), str) or not isinstance(
        profile.get("version"), int
    ):
        raise FeedbackError("decision profile requires a string id and an int version")
    digest = hashlib.sha256(
        json.dumps(profile, sort_keys=True).encode("utf-8")
    ).hexdigest()
    frozen = dict(profile)
    frozen["policy_version"] = DECISION_PROFILE_VERSION
    frozen["sha256"] = digest
    return frozen


def _metric_directions(profile: dict) -> dict[str, str]:
    """Objective directions used for dominance/Pareto: the primary metric's declared
    direction (default max), and each secondary metric inferred from its comparison
    op (``<=``/``<`` minimise; ``>=``/``>`` maximise). ``==`` metrics are hard
    equality constraints, not objectives, so they are excluded."""
    directions: dict[str, str] = {}
    primary = profile["primary_outcome"]
    directions[primary["metric"]] = primary.get("direction", "max")
    for threshold in profile.get("secondary_thresholds") or []:
        op = threshold.get("op")
        if op in ("<=", "<"):
            directions.setdefault(threshold["metric"], "min")
        elif op in (">=", ">"):
            directions.setdefault(threshold["metric"], "max")
    return directions


def _dominates(a: dict, b: dict, directions: dict[str, str]) -> bool:
    """True if candidate ``a`` weakly dominates ``b`` on every objective and strictly
    beats it on at least one."""
    strictly_better = False
    for metric, direction in directions.items():
        av, bv = a["metrics"].get(metric), b["metrics"].get(metric)
        if av is None or bv is None:
            return False
        if direction == "max":
            if av < bv:
                return False
            if av > bv:
                strictly_better = True
        else:
            if av > bv:
                return False
            if av < bv:
                strictly_better = True
    return strictly_better


def _primary_passes(candidate: dict, baseline: dict, primary: dict) -> bool:
    metric, rule, margin = primary["metric"], primary["rule"], primary["margin"]
    direction = primary.get("direction", "max")
    value = candidate["metrics"].get(metric)
    base = baseline["metrics"].get(metric)
    if value is None or base is None:
        return False
    if direction == "max":
        return (
            value > base + margin if rule == "superiority" else value >= base - margin
        )
    return value < base - margin if rule == "superiority" else value <= base + margin


def evaluate_promotion(profile: dict, candidates_doc: dict) -> dict:
    """C5 (ADR 0022 D6): apply the frozen lexicographic decision profile to the
    provided candidate metric bundles and return a computable, auditable promotion
    verdict. Hard constraints eliminate first; then the primary rule/margin vs the
    baseline; then the secondary thresholds. A single eligible (or single Pareto-
    dominant) candidate is ``promote``; multiple incomparable eligibles route to the
    named human ``tie_break``; none eligible is ``abstain``. This only applies a
    frozen rule to given summaries -- it computes NO causal effect and invents no
    counterfactual."""
    if not isinstance(candidates_doc, dict):
        raise FeedbackError("candidates document must be a JSON object")
    by_name = {c["name"]: c for c in candidates_doc.get("candidates") or []}
    baseline_name = candidates_doc.get("baseline")
    if baseline_name not in by_name:
        raise FeedbackError("candidates.baseline must name one of the candidates")
    baseline = by_name[baseline_name]
    primary = profile["primary_outcome"]
    directions = _metric_directions(profile)

    def hard_violations(candidate: dict) -> list[str]:
        failed = []
        for constraint in profile.get("hard_constraints") or []:
            metric, op, threshold = (
                constraint["metric"],
                constraint["op"],
                constraint["threshold"],
            )
            value = candidate["metrics"].get(metric)
            if value is None or not _COMPARE_OPS[op](value, threshold):
                failed.append(metric)
        return failed

    contenders = [name for name in by_name if name != baseline_name]
    eliminated = [name for name in contenders if hard_violations(by_name[name])]
    survivors = [name for name in contenders if name not in eliminated]

    def secondary_ok(candidate: dict) -> bool:
        for threshold in profile.get("secondary_thresholds") or []:
            value = candidate["metrics"].get(threshold["metric"])
            if value is None or not _COMPARE_OPS[threshold["op"]](
                value, threshold["threshold"]
            ):
                return False
        return True

    def eligible_names(margin: float) -> list[str]:
        scoped = dict(primary)
        scoped["margin"] = margin
        return [
            name
            for name in survivors
            if _primary_passes(by_name[name], baseline, scoped)
            and secondary_ok(by_name[name])
        ]

    eligible = eligible_names(primary["margin"])
    if not eligible:
        decision, winner = "abstain", None
    elif len(eligible) == 1:
        decision, winner = "promote", eligible[0]
    else:
        non_dominated = [
            name
            for name in eligible
            if not any(
                other != name and _dominates(by_name[other], by_name[name], directions)
                for other in eligible
            )
        ]
        if len(non_dominated) == 1:
            decision, winner = "promote", non_dominated[0]
        else:
            decision, winner = "tie_break", None

    # Pareto frontier over all candidates (incl. baseline) on the declared objectives.
    all_names = list(by_name)
    pareto = [
        name
        for name in all_names
        if not any(
            other != name and _dominates(by_name[other], by_name[name], directions)
            for other in all_names
        )
    ]

    # Sensitivity: does the eligible set (hence the winner) survive halving/doubling
    # the primary margin? A decision that flips under a small margin change is fragile.
    margin = primary["margin"]
    perturbations = {
        "margin_x0.5": sorted(eligible_names(margin * 0.5)),
        "margin_x2": sorted(eligible_names(margin * 2)),
    }
    stable = all(set(names) == set(eligible) for names in perturbations.values())

    result = {
        "policy_version": DECISION_PROFILE_VERSION,
        "profile_sha256": profile["sha256"],
        "baseline": baseline_name,
        "decision": decision,
        "winner": winner,
        "eliminated": eliminated,
        "eligible": sorted(eligible),
        "pareto_frontier": sorted(pareto),
        "sensitivity": {"stable": stable, "eligible_at": perturbations},
    }
    if decision == "tie_break":
        result["tie_break_authority"] = profile["tie_break"]["authority"]
    return result


def build_evaluation_manifest(
    events: list[dict],
    *,
    as_of: str,
    skills: set[str],
    estimator: str | None = None,
    target_policy: str = DEFAULT_TARGET_POLICY,
    decision_profile: dict | None = None,
    candidates: dict | None = None,
    note_entries: list[dict] | None = None,
) -> dict:
    """C5 (ADR 0022 D4): a byte-stable immutable evaluation manifest.

    A true ``as_of`` cutoff is applied CONSISTENTLY to every event class: only
    events whose ``occurred_at`` is at or before the cutoff enter the evaluand, so
    a later finish/label/disposition (which necessarily has a later timestamp) is
    excluded and re-running the same ``as_of`` is byte-stable as the ledger grows.
    A different ``as_of`` yields a distinct version_key -- a new version is produced
    only by an explicit later cutoff, never by rewriting an old one. The ledger
    digest is over the canonical, deterministically ordered included events.

    When ``estimator`` is given (D5), a gated ``estimator_evaluation`` section is
    added over the same cutoff population; when it is ``None`` the manifest is
    byte-identical to the CP-4 manifest (the estimator layers on, never mutates)."""
    cutoff = _timestamp(as_of)
    normalized_as_of = cutoff.isoformat().replace("+00:00", "Z")
    included = [
        event
        for event in events
        if _timestamp(event["occurred_at"]) <= cutoff
        and (not skills or (event.get("skill") or {}).get("name") in skills)
    ]
    # Tombstones live outside the evaluand, but a later deletion of an event whose
    # prior timestamp falls inside this historical cutoff must still invalidate the
    # manifest. Include that content-free evidence in the digest/version key even
    # when the deletion itself happened after ``as_of``.
    affecting_tombstones = [
        event
        for event, _ in _tombstones_in_window(
            events,
            after=None,
            before=cutoff,
            skills=skills,
            before_inclusive=True,
        )
    ]
    manifest_events = {event["event_id"]: event for event in included}
    manifest_events.update({event["event_id"]: event for event in affecting_tombstones})
    ordered = sorted(
        manifest_events.values(),
        key=lambda event: (event["occurred_at"], event["event_id"]),
    )
    canonical = "\n".join(json.dumps(event, sort_keys=True) for event in ordered)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    censoring = _build_censoring(
        events,
        after=None,
        before=cutoff,
        skills=skills,
        before_inclusive=True,
    )
    ineligible_ids: set[str] = set()
    if note_entries is not None:
        effective, conflicts, orphans, _ = _reconcile_entries(
            note_entries,
            index=LedgerIndex.from_events(included),
            include_event_orphans=True,
        )
        ineligible_ids.update(item["id"] for item in conflicts)
        ineligible_ids.update(item["id"] for item in orphans)
        ineligible_ids.update(
            item["id"]
            for item in effective
            if item.get("_integrity", "unverified") != "verified"
        )
    ineligible_observation_ids = {
        (event.get("payload") or {}).get("feedback_id")
        for event in included
        if event.get("event_type") == "observation.recorded"
        and (event.get("payload") or {}).get("feedback_id") in ineligible_ids
    }
    evaluand = [
        event
        for event in included
        if event.get("event_type") != "observation.tombstoned"
        and not (
            event.get("event_type") == "observation.recorded"
            and (event.get("payload") or {}).get("feedback_id")
            in ineligible_observation_ids
        )
    ]
    event_counts: dict[str, int] = {}
    for event in evaluand:
        event_counts[event["event_type"]] = event_counts.get(event["event_type"], 0) + 1
    manifest: dict[str, Any] = {
        "manifest_version": EVALUATION_MANIFEST_VERSION,
        "as_of": normalized_as_of,
        "version_key": f"{normalized_as_of}:{digest[:12]}",
        "maturation_rule": (
            "events with occurred_at <= as_of enter the evaluand; later tombstones "
            "whose deleted record falls inside the cutoff remain outside the "
            "evaluand but invalidate its history. Origin-ineligible observations and "
            "tombstones are excluded from population counts."
        ),
        "population": {
            "skills": sorted(skills) if skills else None,
            "total_events": len(evaluand),
            "event_counts": dict(sorted(event_counts.items())),
            "origin_ineligible": len(ineligible_observation_ids),
        },
        "ledger_digest": {
            "algorithm": "sha256",
            "canonicalization": "event-sorted-v1",
            "sha256": digest,
        },
        "schema_versions": {
            "event": EVENT_SCHEMA_VERSION,
            "stratum": STRATUM_CONTRACT_VERSION,
            "readiness": READINESS_POLICY_VERSION,
        },
        "censoring": censoring,
        "origin_integrity": {
            "status": "conflict"
            if ineligible_observation_ids
            else ("verified" if note_entries is not None else "unverified"),
            "checked": note_entries is not None,
            "ineligible_records": len(ineligible_observation_ids),
        },
        "decision_strata": build_decision_strata(evaluand, skills),
    }
    if estimator is not None:
        manifest["estimator_evaluation"] = build_estimator_evaluation(
            evaluand,
            estimator=estimator,
            target_policy=target_policy,
            censored=censoring["post_deletion"],
        )
    if decision_profile is not None:
        frozen = load_decision_profile(decision_profile)
        manifest["decision_profile"] = frozen
        manifest["schema_versions"]["decision_profile"] = DECISION_PROFILE_VERSION
        if candidates is not None:
            manifest["promotion_decision"] = evaluate_promotion(frozen, candidates)
    return manifest
