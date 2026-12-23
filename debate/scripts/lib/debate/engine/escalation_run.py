"""The dynamic escalation loop and the run's round status (ADR-0011, ADR-0014, B-1).

Beyond the standard pass, run extra adversarial passes on the CONTESTED subset — a red-team
LICENSED TO PROPOSE a new option, then respond — stopping on EXHAUSTED SEARCH (a pass adds no new
option/evidence/value/find), never on agreement (ADR-0014). Bounded by the round cap and a graceful
token-budget guard. Only reachable when a red-team is configured, the plan has an `escalate` phase,
and the task opts in (focus is not None).

The stop instruments (`escalation.py`) stay separate: this module only drives the passes, picks the
instrument, records the per-pass stop ledger and writes `round_status`.
"""

from __future__ import annotations

from debate.engine import escalation as _esc
from debate.engine import plan as _plan
from debate.engine.assessment import assess_atom_field
from debate.engine.phases import escalation_pass
from debate.engine.run_state import RunState, live_output_tokens


def run_escalation(s: RunState, *, max_rounds: int, token_budget: int | None) -> tuple[dict, dict]:
    """Drive escalation from the standard field; return (final per-voice sets, round status).

    Writes `round_status` before returning. Rebinds `s.redteam_findings` to the LATEST findings
    (with any new option) for arbitration and appends every pass's findings to `s.all_findings`.
    """
    task, redteam, metrics, log = s.task, s.redteam, s.metrics, s.log
    final_sets = s.field
    plan_has_escalation = any(p.stage == _plan.ESCALATE for p in s.plan.phases)

    prior = s.store.read("round_status") if s.store.has("round_status") else {}
    spent = int(prior.get("tokens_spent", 0))  # cumulative across resumes (the budget is a ceiling)
    prior_ledger = _esc.StopLedger.load(prior)  # B-1: the persisted per-pass stop decisions, if any
    escalates = redteam is not None and plan_has_escalation
    # B-1 (audit): if a prior run recorded a COMPLETE escalation, REPLAY its recorded passes from
    # the ledger (every call is cached — no re-charge) and adopt the recorded stop_reason, rather
    # than RE-DERIVING the stop by re-calling the task's escalation_focus/extract_atoms/
    # search_signature hooks over the cached field. This makes resume deterministic even if a hook
    # is impure. An INCOMPLETE (parked/budget) escalation has no complete ledger, so it goes live
    # and continues where it left off (the accumulator state is not persisted — a carry-forward).
    replaying = escalates and prior_ledger.escalation_complete()

    focus: list[str] | None = None
    if replaying:
        focus = ["<replay>"]  # non-None sentinel to enter the loop; per-pass focus comes from disk
    elif escalates:
        focus = task.escalation_focus(final_sets)
        if focus is None:
            s.stop_reason = _esc.STOP_NO_FOCUS
    # Exhausted-search instrument: the MARGINAL-VALUE atom path (ADR-0011) when the task implements
    # `extract_atoms`, else the `search_signature` fallback. The atom ledger is seeded with the
    # standard field as baseline coverage, so escalation passes are scored on what they ADD (rebuilt
    # on replay for the recorded marginal_value, but never gating there). Both read only coverage.
    coverage = _esc.CoverageLedger()
    merge = _esc.MergeForest()
    marginal_passes: list[dict] = []
    # task-0015: the NOVELTY regime (opt-in) takes precedence — the loop continues only while a pass
    # mints a genuinely-new unique option, so it supersedes both the atom and signature instruments.
    novelty_regime = escalates and task.escalation_stop_regime() == "novelty"
    atom_path = (
        not novelty_regime
        and redteam is not None
        and focus is not None
        and task.extract_atoms(final_sets) is not None
    )
    if atom_path:
        assess_atom_field(task, coverage, merge, final_sets)  # commit baseline coverage
    seen_sig = (
        task.search_signature(final_sets, s.redteam_findings)
        if (
            not replaying
            and not novelty_regime
            and redteam is not None
            and focus is not None
            and not atom_path
        )
        else set()
    )
    stop_ledger = _esc.StopLedger()
    escalation_passes = 0
    complete = True
    while redteam is not None and focus is not None:
        k = escalation_passes + 1
        rec = prior_ledger.decision_for(k) if replaying else None
        if replaying:
            if rec is None:  # every recorded pass replayed → adopt the recorded terminal stop
                s.stop_reason = prior_ledger.stop_reason
                break
            pass_focus = rec["focus"]
        else:
            if s.phase + 2 > max_rounds:  # CAP — escalation can't run away
                # Cap with zero escalation passes just means the default config had no room to
                # escalate (the standard pass WAS the whole debate); reserve CAP for a real cut-off.
                s.stop_reason = _esc.STOP_CAP if escalation_passes else _esc.STOP_STANDARD
                break
            focus = task.escalation_focus(final_sets)
            if not focus:  # nothing contested left to deepen (NOT an agreement-stop)
                s.stop_reason = _esc.STOP_NO_CONTESTED
                break
            spent_now = spent + live_output_tokens(metrics)
            if token_budget is not None and spent_now >= token_budget:
                # Graceful stop at the ceiling: mark ongoing-incomplete + resumable, re-pay nothing.
                s.stop_reason = _esc.STOP_BUDGET
                complete = False
                log.warning(
                    "token budget %d reached (spent ~%d) — stopping escalation, resumable",
                    token_budget,
                    spent_now,
                )
                break
            pass_focus = focus
        escalation_passes = k
        current = dict(final_sets)  # snapshot: final_sets is rebound to `responded` below
        log.info(
            "escalation pass %d on %d contested item(s): %s",
            k,
            len(pass_focus),
            pass_focus,
        )
        final_sets, esc_findings = escalation_pass(s, k, pass_focus, current)
        s.assert_quorum(final_sets, f"escalate-{k}")  # C-1: never collapse the field mid-escalation
        s.all_findings.append(esc_findings)  # D-1: accumulate for the arbitrator union
        s.redteam_findings = esc_findings  # the LATEST findings (with any new option) → arbitration
        s.phase += 2
        s.ledger.record(f"escalate-{k}", pass_focus)
        s.ledger.record(f"respond-{k + 1}", pass_focus)
        # Stop diagnostics — deterministic; rebuilt on replay for the record but never gating there
        # (the ledger's recorded decision wins on replay; live passes compute + record it).
        stopped = False
        stop_extra: dict = {}
        pass_stop_reason = _esc.STOP_EXHAUSTED  # the reason recorded when THIS regime says stop
        if novelty_regime:
            # NOVELTY gate (task-0015; ADR-0014 §6): continue only while the pass minted a
            # genuinely-new unique option (reuses `new_options` → the `near_duplicate` primitive).
            # A pass that adds none stops the loop — the owner's legible steelman rule.
            minted = task.new_options(esc_findings, current)
            stopped = not minted
            pass_stop_reason = _esc.STOP_NOVELTY
            stop_extra = {
                "new_options": [o.get("id") for o in minted],
                "novel": bool(minted),
            }
            log.info("escalation pass %d: %d new-unique option(s)", k, len(minted))
        elif atom_path:
            # MARGINAL-VALUE gate (ADR-0011): classify the pass's atoms, gate on coverage.
            pa = assess_atom_field(task, coverage, merge, final_sets)
            marginal_passes.append({"pass": k, **pa})
            log.info(
                "escalation pass %d: %d productive, coverage_gain=%.2f, missing_mass=%.2f",
                k,
                pa["productive_items"],
                pa["coverage_gain"],
                pa["missing_mass"],
            )
            stopped = coverage.exhausted(k_unproductive=_esc.UNPRODUCTIVE_STOP_K)
            stop_extra = {
                "missing_mass": pa["missing_mass"],
                "unproductive_streak": pa["unproductive_streak"],
            }
        elif not replaying:  # signature fallback — skipped on replay (not needed for the record)
            new_sig = task.search_signature(final_sets, esc_findings)
            stopped = not _esc.progressed(seen_sig, new_sig)  # the SEARCH is mined out → stop (I)
            stop_extra = {"signature": sorted(str(x) for x in new_sig)}
            if not stopped:
                seen_sig |= new_sig
        if replaying:
            if rec["stop"]:  # the recorded terminal pass
                s.stop_reason = rec["stop_reason"]
                break
            continue  # a recorded non-terminal pass → replay the next one
        stop_ledger.record(
            k,
            pass_focus,
            stop=stopped,
            stop_reason=pass_stop_reason if stopped else None,
            spent=spent + live_output_tokens(metrics),
            **stop_extra,
        )
        if stopped:
            s.stop_reason = pass_stop_reason  # no new option (novelty) / no new search (exhausted)
            break

    if replaying:
        stop_ledger = prior_ledger  # persist the disk ledger unchanged (its decisions were adopted)
    else:
        stop_ledger.finalize(s.stop_reason, complete and _esc.is_complete(s.stop_reason))

    s.assert_quorum(final_sets, "final")  # C-1: never aggregate an empty/degenerate field
    spent += live_output_tokens(metrics)
    dynamic_status = {
        "stop_reason": s.stop_reason,
        "complete": complete and _esc.is_complete(s.stop_reason),
        "floor": list(_esc.FLOOR_ROUNDS),
        "cap_rounds": max_rounds,
        "phases_run": s.phase,
        "escalation_passes": escalation_passes,
        "token_budget": token_budget,
        "tokens_spent": spent,
        "per_item_rounds": s.ledger.dump(),
    }
    if redteam is not None:  # B-1: persist the escalation stop ledger (empty if no pass ran) so a
        dynamic_status["stop_ledger"] = stop_ledger.serialize()  # resume replays it, not the hooks
    if atom_path:  # ADR-0011: marginal-value instrumentation + reversible merge clusters
        dynamic_status["marginal_value"] = {
            "gate": "atom_coverage",
            "passes": marginal_passes,
            "covered_atoms": len(coverage.covered),
            "merge": merge.dump(),
        }
    s.store.write("round_status", None, dynamic_status)
    log.info(
        "rounds: %d phase(s), %d escalation pass(es), stop=%s, complete=%s",
        s.phase,
        escalation_passes,
        s.stop_reason,
        dynamic_status["complete"],
    )
    return final_sets, dynamic_status
