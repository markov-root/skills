"""Evaluation command handlers: decision, pilot, evaluate, readiness."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

from .model import (
    PILOT_REQUIRED_FIELDS,
    FeedbackError,
    NotFound,
    _new_id,
    _validate_skill_name,
)
from .read_model import (
    _parse_entries,
    build_decision_strata,
    build_evaluation_manifest,
    build_readiness,
)
from .storage import (
    _append_event,
    _read_events,
)
from .cmd_common import (
    _build_event,
)
from .cli_options import (
    ParserSpec,
    _parser,
)
from .model import (
    OUTCOMES,
)
from .read_model import (
    DEFAULT_TARGET_POLICY,
    ESTIMATORS,
    TARGET_POLICIES,
)


def cmd_decision(args: argparse.Namespace) -> int:
    """C5 (ADR 0022 D1): record a prospective decision or attach its later outcome.

    `log` freezes the full policy context in one content-free `decision.logged`
    event (validated by the model schema). `outcome` appends a separate
    `decision.outcome` event that references an existing decision by id and carries
    only the measured outcome/oracle/cost -- it can never backfill policy context.
    """
    if args.action == "strata":
        skills = {args.skill} if args.skill else set()
        report = build_decision_strata(_read_events(), skills)
        if args.json:
            print(json.dumps(report, indent=2))
        else:
            print(
                f"decision strata (contract v{report['contract_version']}; "
                f"covariates from {report['covariate_source']}): "
                f"{report['total_decisions']} decisions, "
                f"{report['temporal_anomalies']} temporal anomalies"
            )
            for name, stratum in report["strata"].items():
                print(
                    f"  {name}: decisions={stratum['decisions']} "
                    f"outcomes={stratum['outcomes']} "
                    f"coverage={stratum['outcome_coverage_rate']} "
                    f"overlap={stratum['overlap_decisions']} "
                    f"anomalies={stratum['temporal_anomalies']}"
                )
        return 0
    _validate_skill_name(args.skill)
    if args.action == "log":
        raw = args.payload
        if raw == "-":
            raw = sys.stdin.read()
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise FeedbackError(f"decision log payload is not valid JSON: {exc}")
        if not isinstance(payload, dict):
            raise FeedbackError("decision log payload must be a JSON object")
        payload.setdefault("decision_id", _new_id("dec"))
        event = _build_event(
            event_type="decision.logged",
            skill=args.skill,
            invocation_id=args.invocation,
            actor_type="automation",
            source="automation",
            payload=payload,
        )
        event_path = _append_event(event)
        result = {
            "version": 1,
            "ok": True,
            "skill": args.skill,
            "decision_id": payload["decision_id"],
            "event_id": event["event_id"],
            "event_file": str(event_path),
        }
    else:  # outcome
        known = any(
            event["event_type"] == "decision.logged"
            and event["payload"].get("decision_id") == args.decision_id
            and (event.get("skill") or {}).get("name") == args.skill
            for event in _read_events()
        )
        if not known:
            raise NotFound(
                f"unknown decision_id {args.decision_id!r} for {args.skill}; log the "
                "decision before attaching an outcome"
            )
        payload = {
            "decision_id": args.decision_id,
            "outcome": args.outcome,
            "oracle": args.oracle,
        }
        if args.cost is not None:
            payload["cost"] = args.cost
        event = _build_event(
            event_type="decision.outcome",
            skill=args.skill,
            invocation_id=None,
            actor_type="automation",
            source="deterministic",
            payload=payload,
        )
        event_path = _append_event(event)
        result = {
            "version": 1,
            "ok": True,
            "skill": args.skill,
            "decision_id": args.decision_id,
            "outcome": args.outcome,
            "event_id": event["event_id"],
            "event_file": str(event_path),
        }
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"{result['decision_id']}: decision {args.action} recorded")
    return 0


def _read_json_payload(raw: str, label: str) -> dict:
    if raw == "-":
        raw = sys.stdin.read()
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise FeedbackError(f"{label} payload is not valid JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise FeedbackError(f"{label} payload must be a JSON object")
    return payload


def _pilot_assignment(
    pilot_id: str,
    seed: int,
    sequence: int,
    mechanism: str,
    actions: list[str],
) -> str:
    if mechanism == "deterministic":
        return actions[0]
    if mechanism == "interleaved":
        return actions[(seed + sequence) % len(actions)]
    digest = hashlib.sha256(f"{pilot_id}:{seed}:{sequence}".encode()).digest()
    return actions[int.from_bytes(digest[:8], "big") % len(actions)]


def cmd_pilot(args: argparse.Namespace) -> int:
    """Authorize a bounded pilot or validate its mechanics without appending use data."""
    _validate_skill_name(args.skill)
    if args.action == "authorize":
        payload = _read_json_payload(args.payload, "pilot authorization")
        missing = PILOT_REQUIRED_FIELDS - payload.keys()
        if missing:
            raise FeedbackError(
                "pilot authorization payload missing: " + ", ".join(sorted(missing))
            )
        unknown = set(payload) - PILOT_REQUIRED_FIELDS
        if unknown:
            raise FeedbackError(
                "pilot authorization payload has unknown fields: "
                + ", ".join(sorted(unknown))
            )
        payload = {**payload, "pilot_id": _new_id("pilot")}
        event = _build_event(
            event_type="pilot.authorized",
            skill=args.skill,
            invocation_id=None,
            actor_type="user",
            actor_id=payload["owner"],
            source="explicit_user",
            payload=payload,
        )
        event_path = _append_event(event)
        result = {
            "version": 1,
            "ok": True,
            "skill": args.skill,
            "pilot_id": payload["pilot_id"],
            "event_id": event["event_id"],
            "event_file": str(event_path),
        }
    else:
        event = next(
            (
                item
                for item in reversed(_read_events())
                if item.get("event_type") == "pilot.authorized"
                and (item.get("skill") or {}).get("name") == args.skill
                and (item.get("payload") or {}).get("pilot_id") == args.pilot_id
            ),
            None,
        )
        if event is None:
            raise NotFound(f"unknown pilot_id {args.pilot_id!r} for {args.skill}")
        plan = event["payload"]
        actions = list(
            (plan.get("population") or {}).get(
                "candidate_actions", ["control", "treatment"]
            )
        )
        budget_limit = plan["budget"]["max_assignments"]
        stop_limit = plan["stop_criteria"]["max_assignments"]
        assignment_count = min(budget_limit, stop_limit)
        assignments = [
            {
                "sequence": sequence + 1,
                "assignment": _pilot_assignment(
                    args.pilot_id,
                    args.seed,
                    sequence,
                    plan["assignment_mechanism"],
                    actions,
                ),
            }
            for sequence in range(assignment_count)
        ]
        result = {
            "version": 1,
            "pilot_id": args.pilot_id,
            "seed": args.seed,
            "assignment_mechanism": plan["assignment_mechanism"],
            "assignments": assignments,
            "reproducible": True,
            "budget": {
                "max_assignments": budget_limit,
                "assignments_used": assignment_count,
                "enforced": assignment_count <= budget_limit,
                "exhausted": budget_limit <= stop_limit,
            },
            "monitoring_cadence": plan["monitoring_cadence"],
            "stop": {
                "criteria": plan["stop_criteria"],
                "triggered": stop_limit <= budget_limit,
                "at_assignment": stop_limit if stop_limit <= budget_limit else None,
            },
            "counts_as_causal_evidence": False,
            "evidence_class": "mechanics_only",
            "event_appended": False,
        }
    if args.json:
        print(json.dumps(result, indent=2))
    elif args.action == "authorize":
        print(f"{result['pilot_id']}: pilot authorization recorded")
    else:
        print(
            f"{result['pilot_id']}: dry-run generated "
            f"{len(result['assignments'])} mechanics-only assignment(s)"
        )
    return 0


def cmd_evaluate(args: argparse.Namespace) -> int:
    """C5 (ADR 0022 D4): emit a byte-stable immutable evaluation manifest for an
    `--as-of` cutoff. `--pin PATH` persists it and refuses to overwrite an existing
    manifest with different content (immutability; a new cutoff is a new version).

    C5 (ADR 0022 D5): with `--estimator`, a gated `estimator_evaluation` section is
    added. Every gate must pass to report an estimate; otherwise the output is a
    neutral prediction audit / abstention that makes no causal/OPE/regret claim."""
    if args.skill:
        _validate_skill_name(args.skill)

    def _load_json_arg(path: str | None, label: str) -> dict | None:
        if not path:
            return None
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise FeedbackError(f"{label} {path} could not be read as JSON: {exc}")
        if not isinstance(data, dict):
            raise FeedbackError(f"{label} {path} must be a JSON object")
        return data

    decision_profile = _load_json_arg(args.profile, "decision profile")
    candidates = _load_json_arg(args.candidates, "candidates document")
    if candidates is not None and decision_profile is None:
        raise FeedbackError("--candidates requires --profile (the rule to apply)")
    events = _read_events()
    selected_skills = (
        {args.skill}
        if args.skill
        else {
            (event.get("skill") or {}).get("name")
            for event in events
            if (event.get("skill") or {}).get("name")
        }
    )
    note_entries = []
    for skill in sorted(selected_skills):
        try:
            note_entries.extend(_parse_entries(skill))
        except (FeedbackError, OSError):
            # An unavailable projection cannot authenticate a ledger observation;
            # the manifest's event-orphan reconciliation will keep it ineligible.
            continue
    manifest = build_evaluation_manifest(
        events,
        as_of=args.as_of,
        skills={args.skill} if args.skill else set(),
        estimator=args.estimator,
        target_policy=args.target_policy,
        decision_profile=decision_profile,
        candidates=candidates,
        note_entries=note_entries,
    )
    serialized = json.dumps(manifest, indent=2, sort_keys=True)
    if args.pin:
        pin_path = Path(args.pin)
        if pin_path.exists():
            existing = pin_path.read_text(encoding="utf-8")
            if existing != serialized:
                raise FeedbackError(
                    f"pinned manifest {args.pin} already exists with different "
                    "content; an evaluation manifest is immutable -- use a new "
                    "--as-of (a new version) rather than overwriting"
                )
        else:
            pin_path.write_text(serialized, encoding="utf-8")
    if args.json:
        print(serialized)
    else:
        print(
            f"evaluation manifest (v{manifest['manifest_version']}) as-of "
            f"{manifest['as_of']}: version_key={manifest['version_key']} "
            f"({manifest['population']['total_events']} events, "
            f"digest={manifest['ledger_digest']['sha256'][:12]})"
        )
        section = manifest.get("estimator_evaluation")
        if section:
            if section["abstained"]:
                print(
                    f"  estimator {section['estimator']}: {section['mode']} "
                    f"(unmet gates: {', '.join(section['unmet_gates'])})"
                )
            else:
                estimate = section["estimate"]
                print(
                    f"  estimator {section['estimator']}: value={estimate['value']} "
                    f"ci={estimate['confidence_interval']} "
                    f"ess={section['support']['effective_sample_size']}"
                )
        profile = manifest.get("decision_profile")
        if profile:
            print(f"  decision_profile {profile['id']} v{profile['version']} frozen")
        promotion = manifest.get("promotion_decision")
        if promotion:
            print(
                f"  promotion: {promotion['decision']}"
                + (f" -> {promotion['winner']}" if promotion["winner"] else "")
            )
    return 0


def cmd_readiness(args: argparse.Namespace) -> int:
    """C5 (ADR 0022 D3): report the prospective-evaluation readiness state machine.
    `insufficient` gates carry a bounded acquisition task; `--abandon-gate` records
    an operator abandon (with rationale)."""
    if args.skill:
        _validate_skill_name(args.skill)
    if bool(args.abandon_gate) != bool(args.abandon_rationale):
        raise FeedbackError(
            "--abandon-gate and --abandon-rationale must be given together"
        )
    abandoned = {args.abandon_gate: args.abandon_rationale} if args.abandon_gate else {}
    report = build_readiness(
        _read_events(), {args.skill} if args.skill else set(), abandoned=abandoned
    )
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(
            f"readiness (policy v{report['policy_version']}): overall={report['overall']}"
        )
        for gate in report["gates"]:
            line = (
                f"  {gate['id']}: {gate['decision']} "
                f"(measured={gate['calculation']['measured']}, "
                f"required={gate['calculation']['required']})"
            )
            if "acquisition_task" in gate:
                line += f" -> acquire {gate['acquisition_task']['id']}"
            print(line)
    return 0


# ---------------------------------------------------------------------------
# Parser specs (task 0087): this family's parsers live beside its handlers;
# `commands` collects PARSER_SPECS into the one command registry.
# ---------------------------------------------------------------------------


def _build_evaluate(prog: str) -> argparse.ArgumentParser:
    p = _parser(prog, "Build the immutable as-of evaluation manifest (C5).")
    p.add_argument("skill", nargs="?")
    p.add_argument(
        "--as-of",
        dest="as_of",
        required=True,
        help="RFC3339 cutoff; only events at/before it enter the evaluand",
    )
    p.add_argument("--pin", help="persist the immutable manifest to PATH")
    p.add_argument(
        "--estimator",
        choices=ESTIMATORS,
        help="gate and run a predeclared estimator over the cutoff population",
    )
    p.add_argument(
        "--target-policy",
        dest="target_policy",
        choices=TARGET_POLICIES,
        default=DEFAULT_TARGET_POLICY,
        help="the predeclared counterfactual target the estimator evaluates",
    )
    p.add_argument(
        "--profile",
        help="path to a versioned decision profile to freeze into the manifest",
    )
    p.add_argument(
        "--candidates",
        help="path to candidate metric bundles to score against --profile",
    )
    p.add_argument("--json", action="store_true")
    return p


def _build_readiness(prog: str) -> argparse.ArgumentParser:
    p = _parser(prog, "Report evaluation readiness gates (C5).")
    p.add_argument("skill", nargs="?")
    p.add_argument("--abandon-gate", dest="abandon_gate")
    p.add_argument("--abandon-rationale", dest="abandon_rationale")
    p.add_argument("--json", action="store_true")
    return p


def _build_pilot(prog: str) -> argparse.ArgumentParser:
    p = _parser(prog, "Authorize or dry-run a bounded pilot (C5 D8).")
    sub = p.add_subparsers(dest="action", required=True)
    authorize_p = sub.add_parser(
        "authorize", help="record a bounded maintainer-authorized pilot plan"
    )
    authorize_p.add_argument("skill")
    authorize_p.add_argument(
        "--payload",
        required=True,
        help="pilot authorization plan as JSON ('-' reads stdin)",
    )
    authorize_p.add_argument("--json", action="store_true")
    dry_run_p = sub.add_parser(
        "dry-run", help="validate deterministic pilot mechanics only"
    )
    dry_run_p.add_argument("skill")
    dry_run_p.add_argument("pilot_id")
    dry_run_p.add_argument("--seed", type=int, required=True)
    dry_run_p.add_argument("--json", action="store_true")
    return p


def _build_decision(prog: str) -> argparse.ArgumentParser:
    p = _parser(prog, "Log decisions and their later outcomes (C5).")
    sub = p.add_subparsers(dest="action", required=True)
    log_p = sub.add_parser("log", help="record a decision.logged policy context")
    log_p.add_argument("skill")
    log_p.add_argument(
        "--payload",
        required=True,
        help="decision.logged payload as JSON ('-' reads stdin)",
    )
    log_p.add_argument("--invocation")
    log_p.add_argument("--json", action="store_true")
    out_p = sub.add_parser("outcome", help="attach a later decision.outcome")
    out_p.add_argument("skill")
    out_p.add_argument("decision_id")
    out_p.add_argument("--outcome", required=True, choices=OUTCOMES)
    out_p.add_argument("--oracle", required=True)
    out_p.add_argument("--cost", type=float)
    out_p.add_argument("--json", action="store_true")
    strata_p = sub.add_parser(
        "strata", help="report decision/outcome coverage by pre-action stratum"
    )
    strata_p.add_argument("skill", nargs="?")
    strata_p.add_argument("--json", action="store_true")
    return p


PARSER_SPECS: dict[str, ParserSpec] = {
    "decision": ParserSpec(_build_decision),
    "readiness": ParserSpec(_build_readiness),
    "evaluate": ParserSpec(_build_evaluate),
    "pilot": ParserSpec(_build_pilot),
}
