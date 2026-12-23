"""Finalization of a debate run: aggregate, gate, and the metrics, trace and result records.

Aggregation runs through the selected Aggregator (ADR-0013/0017) and is cached on
(plan_hash, aggregator, arbitrator) (D-2). The deterministic gate and the arbitrator-invention gate
are recomputed on every run, so they are resume-stable even when the aggregate is cache-loaded.
"""

from __future__ import annotations

import time

from debate.backends import Debater, voice_descriptor
from debate.engine import trace as _trace
from debate.engine.assessment import union_findings
from debate.engine.run_state import RunState
from debate.engine.validate import validate_output
from debate.metrics import summarize


def aggregate(s: RunState, arbitrator: Debater, reducer, final_sets: dict) -> tuple[dict, dict]:
    """Reduce the blinded final field; return (final aggregate, blinded final field)."""
    task, store, metrics, log, blind = s.task, s.store, s.metrics, s.log, s.blind
    # The default `arbitrator_select` adapts to the task's own aggregate() so the artifact is
    # byte-identical to the pre-seam loop.
    final_blinded = {blind[d.id]: final_sets[d.id] for d in s.active if d.id in final_sets}
    # D-1 (audit): the arbitrator sees the UNION of every pass's red-team findings, not just the
    # latest — a single-pass run unions to that one dict (byte-identical); see `union_findings`.
    redteam_union = union_findings(s.all_findings)
    # D-2 (audit): key the aggregate cache on (plan_hash, aggregator, arbitrator) — NOT bare
    # existence — so an edited plan / swapped arbitrator RE-FIRES the reduce instead of silently
    # reusing a stale result. A pre-D-2 run (no meta sidecar) is reused as-is: never re-charge a
    # completed run merely because it lacks the new key.
    agg_key = {
        "plan_hash": s.plan.plan_hash,
        "aggregator": reducer.id,
        "arbitrator": voice_descriptor(arbitrator),
    }
    cache_ok = store.has("aggregate") and (
        not store.has("aggregate.meta") or store.read("aggregate.meta") == agg_key
    )
    if cache_ok:
        final = store.read("aggregate")
        metrics.append({"round": "aggregate", "debater": arbitrator.id, "cached": True})
        log.info("aggregate: loaded cached result")
    else:
        t0 = time.perf_counter()
        agg = reducer.reduce(
            final_blinded,
            schema=task.output_schema("aggregate"),
            ballots=task.ballots(final_blinded),
            context={"task": task, "arbitrator": arbitrator, "redteam": redteam_union},
        )
        final = agg.result
        metrics.append(
            {
                "round": "aggregate",
                "debater": arbitrator.id,
                "backend": getattr(arbitrator, "backend", None),  # split real vs notional cost
                "wall_s": round(time.perf_counter() - t0, 2),
                **(getattr(arbitrator, "last_meta", {}) or {}),
            }
        )
        if schema := task.output_schema("aggregate"):
            validate_output(
                final,
                schema,
                context="aggregate",
                dump_to=store.dir / "_invalid" / "aggregate.json",
            )
        store.write("aggregate", None, final)
        store.write_meta("aggregate.meta.json", agg_key)  # D-2: what plan/aggregator/arbitrator ran
    log.info("aggregate complete")
    return final, final_blinded


def gate(s: RunState, final: dict, final_blinded: dict) -> dict:
    """Deterministic gate (task-defined): grounding + exclusivity for generation. Recorded and
    surfaced loudly; high-severity issues set gate.ok=False but do not discard the run (the human
    review is the backstop — crashing would throw away an expensive near-complete debate)."""
    result = s.task.verify_final(final)
    # arbitrator_invention gate (ADR-0014 §7; task-0025): fold in any merged item traceable to no
    # proposal. Run here (not in the reducer) so it is deterministic + resume-stable even when the
    # aggregate is cache-loaded; a HIGH invention finding fails the gate.
    invention = s.task.invention_gate(final, final_blinded)
    if invention:
        result = {
            "ok": result["ok"] and not any(f.get("severity") == "high" for f in invention),
            "issues": [*result.get("issues", []), *invention],
        }
    s.store.write("gate", None, result)
    if not result["ok"]:
        highs = [i for i in result["issues"] if i.get("severity") == "high"]
        s.log.warning("GATE FAILED — %d high-severity issue(s): %s", len(highs), highs)
    elif result["issues"]:
        s.log.info("gate passed with %d low/medium note(s)", len(result["issues"]))
    return result


def panel_record(s: RunState, arbitrator: Debater) -> dict:
    """Panel roster (ADR-0004 provenance): every voice + its backend/model/vendor, plus a
    `monovendor` flag, so the generated set records WHICH models deliberated. De-blind per-item
    support via `result.blinding` (id→label) against each item's `support`."""
    proposer_descriptors = [voice_descriptor(d) for d in s.debaters]
    proposer_vendors = sorted({p["vendor"] for p in proposer_descriptors})
    return {
        "proposers": proposer_descriptors,
        "redteam": voice_descriptor(s.redteam) if s.redteam is not None else None,
        "arbitrator": voice_descriptor(arbitrator),
        "vendors": proposer_vendors,
        "monovendor": len(proposer_vendors) == 1,
        # Voices dropped mid-run (task-0011): a degraded run is VISIBLY degraded, never silent. The
        # per-round detail (which round, why) is in metrics.json `calls` (dropped=True entries).
        "dropped": sorted({r["debater"] for r in s.dropped}),
    }


def write_records(
    s: RunState,
    *,
    arbitrator: Debater,
    reducer,
    final_sets: dict,
    dynamic_status: dict,
    panel: dict,
    debate_name: str,
    run_t0: float,
) -> None:
    """Write metrics.json, the L0/L1 trace streams, flags.json and run.json (ADR-0019/0020)."""
    task, store, metrics, log = s.task, s.store, s.metrics, s.log
    summary = summarize(metrics)
    # Real elapsed wall-clock for the whole run. With concurrency it is LESS than summary.wall_s
    # (the sum of per-call latencies), so both are reported: elapsed = what you waited, wall_s =
    # cumulative model time.
    summary["elapsed_s"] = round(time.perf_counter() - run_t0, 2)
    # Per-run reliability/bias dashboard (ADR-0012/0014), computed by the task from the recorded
    # pre-debate (propose) and post-debate (final) per-rater sets. The engine stays task-agnostic:
    # it supplies the rounds + rater models and stores whatever opaque dict the task returns.
    raters_meta = [{"id": d.id, "model": getattr(d, "model", None)} for d in s.debaters]
    diagnostics = task.panel_diagnostics({"propose": s.proposals, "final": final_sets}, raters_meta)
    metrics_doc = {
        "task": task.name,
        "subject": task.subject_id,
        "debate": debate_name,
        "panel": panel,
        "summary": summary,
        "calls": metrics,
    }
    if diagnostics is not None:
        metrics_doc["panel_diagnostics"] = diagnostics
    metrics_doc["dynamic_rounds"] = dynamic_status  # ADR-0011: stop reason + per-item rounds
    store.write_meta("metrics.json", metrics_doc)
    # L0 trace (ADR-0019/0020): fold every per-call CallRecord sidecar into one `calls.jsonl`. Built
    # by globbing the durable sidecars, so it is resume-stable — metrics.json is an L2/L3 rollup
    # VIEW over these rows. (The task-defined aggregate call doesn't flow through `produce`, so it
    # is not an L0 row yet — captured when the aggregator seam lands, Phase E / task-0031.)
    store.write_call_log()
    # L1 (ADR-0020/task-0031): a role + capability-class (G/D/C) VIEW over the L0 stream — no new
    # model calls, so it never perturbs L0 or resume. L3: the run-level facts + an optional-typed
    # ground-truth slot (label-free runs stay valid + analyzable; the harness fills GT via the L4
    # label store, task-0026). Labels live in a SEPARATE append-only store, never mutating these.
    store.write_jsonl("roleoutputs.jsonl", _trace.build_role_outputs(store.collect_call_records()))
    store.write_meta("flags.json", {"findings": s.flags})  # task-0013: all referee findings
    task_spec = getattr(task, "spec", None)
    store.write_meta(
        "run.json",
        {
            "schema_version": _trace.TRACE_SCHEMA_VERSION,
            "task": task.name,
            "subject_id": task.subject_id,
            "debate": debate_name,
            "plan_hash": s.plan.plan_hash,
            "aggregator": reducer.id,
            "cast_pools": {
                "proposers": [d.id for d in s.debaters],
                "adversaries": [s.redteam.id] if s.redteam is not None else [],
                "aggregators": [arbitrator.id],
            },
            "materials_mode": (
                task_spec.get("materials_mode") if isinstance(task_spec, dict) else None
            ),
            # task-0027: the frozen evidence-universe id — the artifact states which corpus it used.
            "corpus_version": (
                task_spec.get("corpus_version") if isinstance(task_spec, dict) else None
            ),
            "seeds": {"blinding": debate_name},  # the blinding permutation is seeded by the name
            "ground_truth": {"provenance": "none"},  # optional-typed slot; labels are L4 (0026)
        },
    )
    log.info(
        "metrics: %d live calls (%d cached), %.0fs wall, $%.4f real (+$%.4f notional), "
        "%d->%d tok in/out",
        summary["n_calls"],
        summary["n_cached"],
        summary["wall_s"],
        summary["cost_usd"],
        summary["notional_cost_usd"],
        summary["input_tokens"],
        summary["output_tokens"],
    )
