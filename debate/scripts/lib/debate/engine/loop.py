"""The debate loop: independent -> cross-critique(steelman) -> revise -> task.aggregate().

Task-agnostic. Owns round sequencing, peer blinding, per-round validation, artifacts and
resume. WHAT each round means is the task's (prompts, schema, context); the final aggregate
step is the task's too (LLM merge for generation, Beta/MC math for scoring).

`run_debate` is the stable facade. `_drive_debate` only sets up a run and sequences its steps
(task 0107): the phase steps live in `phases.py`, the escalation loop and round status in
`escalation_run.py`, aggregation, gate and run records in `finalize.py`, the shared state and
fan-out in `run_state.py`, and blinding and field assessment in `blinding.py` and
`assessment.py`. Traces, artifacts and cache keys are unchanged by that split.
"""

from __future__ import annotations

import logging
import time

from debate.aggregators import select_aggregator
from debate.backends import Debater, QuotaExceeded
from debate.config import get_settings
from debate.engine import escalation as _esc
from debate.engine import finalize as _finalize
from debate.engine import plan as _plan
from debate.engine.artifacts import RunStore
from debate.engine.assessment import assess_atom_field as _assess_atom_field
from debate.engine.assessment import union_findings as _union_findings
from debate.engine.blinding import blind_label as _blind_label
from debate.engine.blinding import blind_labels as _blind_labels
from debate.engine.escalation_run import run_escalation
from debate.engine.phases import run_standard_phases
from debate.engine.run_state import QUORUM_MIN as _QUORUM_MIN
from debate.engine.run_state import RunState
from debate.engine.run_state import live_output_tokens as _live_output_tokens
from debate.logging import run_logger
from debate.tasks.base import DebateTask

_log = logging.getLogger("debate.engine.loop")

# Names kept importable from this module for callers that predate the split (task 0107).
__all__ = [
    "_QUORUM_MIN",
    "_assess_atom_field",
    "_blind_label",
    "_blind_labels",
    "_live_output_tokens",
    "_union_findings",
    "run_debate",
]


def run_debate(
    task: DebateTask,
    debaters: list[Debater],
    arbitrator: Debater,
    *,
    debate_name: str,
    resume: bool = True,
    redteam: Debater | None = None,
    max_rounds: int | None = None,
    token_budget: int | None = None,
    run_dir: str | None = None,
    plan: _plan.Plan | None = None,
    aggregator: str | None = None,
    max_concurrency: int | None = None,
) -> dict:
    """Run the debate, parking (not crashing) on a subscription-quota hit (ADR-0016).

    The deliberation itself lives in `_drive_debate`; this wrapper owns the run store and the park
    boundary. A `QuotaExceeded` from any voice is caught, recorded as a resumable `STOP_LIMIT`
    marker, and re-raised — so a re-run of the same debate resumes from cache without re-charging.
    """
    store = RunStore(task.name, task.subject_id, debate_name, run_dir=run_dir)
    log = run_logger("debate.engine.loop", run_id=debate_name, log_file=store.log_file)
    metrics: list[dict] = []  # per-call timing/cost/tokens, rolled up into metrics.json
    run_t0 = time.perf_counter()
    try:
        return _drive_debate(
            task,
            debaters,
            arbitrator,
            store,
            log,
            metrics,
            run_t0,
            debate_name=debate_name,
            resume=resume,
            redteam=redteam,
            max_rounds=max_rounds,
            token_budget=token_budget,
            plan=plan,
            aggregator=aggregator,
            max_concurrency=max_concurrency,
        )
    except QuotaExceeded as e:
        # Park, don't crash (ADR-0016): a subscription/plan limit is resumable, not a failure. Write
        # a STOP_LIMIT marker (sibling of STOP_BUDGET) with the tokens spent so far, then re-raise
        # so the CLI can print the resume command. A re-run skips cached calls (no re-charge).
        prior = store.read("round_status") if store.has("round_status") else {}
        spent = int(prior.get("tokens_spent", 0)) + _live_output_tokens(metrics)
        store.write(
            "round_status",
            None,
            {
                "stop_reason": _esc.STOP_LIMIT,
                "complete": False,
                "detail": str(e)[:300],
                "tokens_spent": spent,
            },
        )
        log.warning(
            "PARKED on usage limit — re-run the same debate to resume from cache: %s",
            str(e)[:200],
        )
        raise


def _drive_debate(
    task: DebateTask,
    debaters: list[Debater],
    arbitrator: Debater,
    store: RunStore,
    log: logging.Logger,
    metrics: list[dict],
    run_t0: float,
    *,
    debate_name: str,
    resume: bool,
    redteam: Debater | None,
    max_rounds: int | None,
    token_budget: int | None,
    plan: _plan.Plan | None = None,
    aggregator: str | None = None,
    max_concurrency: int | None = None,
) -> dict:
    """Set up one run, then sequence its steps: standard phases, escalation, finalization."""
    settings = get_settings() if plan is None or max_concurrency is None else None
    # Select the reducer NOW (fail fast before any spend): the task's default aggregator unless the
    # caller overrides, validated against the task's field type — e.g. `vote` on a generative task
    # raises here, not after an hour of debate (ADR-0013; task-0025).
    reducer = select_aggregator(aggregator or task.default_aggregator, task)
    # CAP on total phases (ADR-0011): floor=3; each adversarial pass=2. Default 5 = exactly today's
    # full config (floor + one standard red-team pass), so behaviour is unchanged until raised.
    if max_rounds is None:
        max_rounds = settings.max_debate_rounds if settings is not None else plan.max
    if token_budget is None:
        token_budget = settings.debate_token_budget if settings is not None else plan.token_budget
    blind = _blind_labels(debaters, debate_name)
    store.write_meta("blinding.json", blind)
    if not resume:
        log.info("resume disabled — completed steps will be recomputed if re-run")
    # Independent within-round calls fan out concurrently, bounded by this concurrency.
    concurrency = max(
        1,
        max_concurrency if max_concurrency is not None else settings.max_concurrency,
    )
    # The round PLAN (task-0017): `default_plan` reproduces the historical sequence (floor +
    # optional standard adversarial pass + a dynamic escalation pass).
    if plan is None:
        plan = _plan.default_plan(
            has_redteam=redteam is not None,
            dynamic=True,
            max_rounds=max_rounds,
            token_budget=token_budget,
        )
    state = RunState(
        task=task,
        debaters=debaters,
        redteam=redteam,
        store=store,
        log=log,
        metrics=metrics,
        blind=blind,
        plan=plan,
        concurrency=concurrency,
    )
    log.info(
        "debate '%s' task=%s subject=%s debaters=%s",
        debate_name,
        task.name,
        task.subject_id,
        blind,
    )
    # The plan loader validates injection-point shape without importing a concrete task. Checker
    # names become knowable only here; validate them before the first model call so a typo cannot
    # silently disable an intended safeguard. Older/custom tasks without a named registry retain
    # their existing behavior rather than acquiring an undocumented new seam requirement.
    referee_registry = getattr(task, "available_referees", None)
    if referee_registry is not None:
        _plan.validate_referee_names(plan, referee_registry())
    # A caller-supplied plan owns the caps. A plan without an `escalate` phase never escalates,
    # even with a red-team voice present — the plan, not the voice, decides the shape (task-0017).
    max_rounds = plan.max
    token_budget = plan.token_budget
    store.write_meta("plan.json", plan.as_dict())

    run_standard_phases(state)
    final_sets, dynamic_status = run_escalation(
        state, max_rounds=max_rounds, token_budget=token_budget
    )
    final, final_blinded = _finalize.aggregate(state, arbitrator, reducer, final_sets)
    gate = _finalize.gate(state, final, final_blinded)
    panel = _finalize.panel_record(state, arbitrator)
    _finalize.write_records(
        state,
        arbitrator=arbitrator,
        reducer=reducer,
        final_sets=final_sets,
        dynamic_status=dynamic_status,
        panel=panel,
        debate_name=debate_name,
        run_t0=run_t0,
    )
    result = {
        "task": task.name,
        "subject_id": task.subject_id,
        "debate": debate_name,
        "panel": panel,
        "blinding": blind,
        "gate": gate,
        "dynamic_rounds": dynamic_status,
        **final,
    }
    store.write("result", None, result)
    log.info("done -> %s/result.json", store.rel())
    return result
