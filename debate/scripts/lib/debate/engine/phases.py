"""The phase steps of one debate: propose, critique, revise, red-team, respond and one escalation
pass. Each step reads and updates a `RunState`; `run_standard_phases` walks the plan's non-dynamic
phases in order (task-0017: a debate's SHAPE is config, not control flow).
"""

from __future__ import annotations

from debate.engine import escalation as _esc
from debate.engine import plan as _plan
from debate.engine.call import produce
from debate.engine.prompting import blocks as _blocks
from debate.engine.prompting import json_block as _json_block
from debate.engine.run_state import RunState


def propose(s: RunState, rname: str, st: str) -> None:
    """Independent proposals; no peeking (anti-sycophancy). Quorum must survive (task-0011)."""
    s.proposals = s.fan_out(rname, lambda d: _blocks(s.shared, s.context), stage=st)
    s.active = [d for d in s.debaters if d.id in s.proposals]
    if len(s.active) < s.quorum:
        raise RuntimeError(
            f"below quorum: {len(s.active)}/{len(s.debaters)} voices produced a valid proposal "
            f"(need >= {s.quorum}) — not a debate. dropped: {s.dropped}"
        )
    s.field = dict(s.proposals)
    s.ledger.record(rname, s.task.item_ids(s.field))
    s.phase += 1
    s.log.info(
        "propose: %d/%d proposals (%d dropped)",
        len(s.active),
        len(s.debaters),
        len(s.debaters) - len(s.active),
    )


def critique(s: RunState, rname: str, st: str) -> None:
    """Each voice sees its peers, blinded, and steelmans the strongest disagreement."""
    crit_by_id = s.fan_out(rname, s.peers, stage=st)
    s.reviews = [crit_by_id[d.id] for d in s.active if d.id in crit_by_id]
    s.ledger.record(rname, s.task.item_ids(s.field))
    s.phase += 1
    s.log.info("critique: %d critiques", len(s.reviews))
    # Referee injection point 1 (task-0013): deterministic checks on the proposals, flagged into
    # the revise prompt so the panel fixes them without spending reasoning re-deriving them.
    s.pending_flags = s.referee("before_revise")


def revise(s: RunState, rname: str, st: str) -> None:
    """Each voice refines its OWN current set given the full discussion and any FLAGS."""
    disc = s.discussion()
    shared, context = s.shared, s.context
    s.field = s.fan_out(
        rname,
        # bind `field` (the pre-revise set) as a default — fan_out invokes this synchronously
        # before the reassignment; binding is explicit and silences B023.
        lambda d, disc=disc, field=s.field, fl=s.pending_flags: _blocks(
            shared, context, _json_block("YOUR PROPOSAL", field[d.id]), disc, fl
        ),
        stage=st,
    )
    s.pending_flags = ""  # consumed
    s.assert_quorum(s.field, rname)  # C-1: the field must survive a revise collapse
    s.ledger.record(rname, s.task.item_ids(s.field))
    s.phase += 1
    s.log.info("revise: %d revised", len(s.field))


def redteam(s: RunState, rname: str, st: str, occurrence: int) -> None:
    """Standard red-team: the adversary attacks the near-final field (single voice)."""
    s.redteam_findings = produce(
        s.task,
        s.redteam,
        rname,
        _blocks(s.shared, s.context, s.field_block("REVISED")),
        s.store,
        s.metrics,
        stage=st,
    )
    s.all_findings.append(s.redteam_findings)  # D-1: accumulate for the arbitrator union
    s.ledger.record(rname, s.task.item_ids(s.field))
    s.phase += 1
    s.log.info("red-team: %d findings", len(s.redteam_findings.get("findings", [])))
    # Referee injection point 2 (task-0013): checks on the revised field WITH the red-team findings
    # in hand (so `unaddressed` can fire), flagged into the respond prompt.
    s.pending_flags = s.referee("before_respond", rt=s.redteam_findings)
    # Symmetric scrutiny (task-0014): if the red-team PROPOSED a genuinely new option, give it one
    # blinded peer critique before it reaches aggregation. No new option → no step.
    new_opts = s.task.new_options(s.redteam_findings, s.field)
    if new_opts:
        scrutiny_name = "scrutinize" if occurrence == 1 else f"scrutinize-{occurrence}"
        s.scrutiny_block = s.scrutinize_new(new_opts, scrutiny_name)
        s.phase += 1


def respond(s: RunState, rname: str, st: str) -> None:
    """The panel concedes or defends; an in-loop grounding referee (ADR-0011) is fed back like a
    finding so raters fix drifted quotes before the gate, plus any FLAGS."""
    rt_block = _json_block("RED-TEAM FINDINGS", s.redteam_findings)
    grounding = s.task.grounding_referee(s.field)
    gnd_block = _json_block("GROUNDING REFEREE", grounding) if grounding else ""
    if grounding:
        s.log.info("grounding referee: %d quote(s) flagged", len(grounding["findings"]))
    shared, context = s.shared, s.context

    def _respond_user(
        d,
        rt=rt_block,
        gnd=gnd_block,
        field=s.field,
        fl=s.pending_flags,
        sc=s.scrutiny_block,
    ):
        return _blocks(
            shared,
            context,
            _json_block("YOUR REVISED SET", field[d.id]),
            rt,
            gnd,
            sc,
            fl,
        )

    s.field = s.fan_out(rname, _respond_user, stage=st)
    s.pending_flags = ""  # consumed
    s.scrutiny_block = ""  # consumed (task-0014)
    s.assert_quorum(s.field, rname)  # C-1: the field must survive a respond collapse
    s.stop_reason = _esc.STOP_STANDARD
    s.ledger.record(rname, s.task.item_ids(s.field))
    s.phase += 1
    s.log.info("respond: %d responses", len(s.field))


def run_standard_phases(s: RunState) -> None:
    """Run the plan's NON-DYNAMIC phases in order (floor plus any standard adversarial passes).

    The dynamic escalation pass is driven by `escalation_run`; `aggregate` is the finalization
    step. A repeated stage gets a unique storage key ("revise", then "revise-2", …) so it does not
    collide on one directory; `stage=st` keeps prompt and schema keyed on the semantics (F-2).
    """
    seen: dict[str, int] = {}  # per-stage occurrence count → unique storage key
    for ph in s.plan.phases:
        if ph.dynamic or ph.stage == _plan.AGGREGATE:
            continue
        st = ph.stage
        seen[st] = seen.get(st, 0) + 1
        rname = st if seen[st] == 1 else f"{st}-{seen[st]}"
        if st == _plan.PROPOSE:
            propose(s, rname, st)
        elif st == _plan.CRITIQUE:
            critique(s, rname, st)
        elif st == _plan.REVISE:
            revise(s, rname, st)
        elif st == _plan.REDTEAM:
            redteam(s, rname, st, seen[st])
        elif st == _plan.RESPOND:
            respond(s, rname, st)


def escalation_pass(
    s: RunState, k: int, pass_focus: list[str], current_field: dict
) -> tuple[dict, dict]:
    """Run ONE escalation pass (adversary licensed to propose → panel responds) on a snapshot of
    the current field. Storage keys `escalate-{k}`/`respond-{k+1}`; the `escalate`/`respond`
    stages drive prompt+schema. Reused verbatim by the live loop AND the B-1 ledger replay, so a
    resumed run rebuilds the exact same (cached) calls."""
    esc_name, resp_name = f"escalate-{k}", f"respond-{k + 1}"
    esc_field = _blocks(
        *(
            _json_block(f"CURRENT {s.blind[d.id]}", current_field[d.id])
            for d in s.active
            if d.id in current_field
        )
    )
    focus_block = (
        "ESCALATION FOCUS — concentrate on these contested items, and you MAY PROPOSE A "
        "NEW OPTION (a new item / clause / value / interpretation), not merely attack the "
        "existing set: " + ", ".join(pass_focus)
    )
    findings = produce(
        s.task,
        s.redteam,
        esc_name,
        _blocks(s.shared, s.context, esc_field, focus_block),
        s.store,
        s.metrics,
        stage="escalate",
    )
    esc_block = _json_block("RED-TEAM FINDINGS", findings)
    grounding = s.task.grounding_referee(current_field)  # in-loop verbatim referee (ADR-0011)
    gnd_block = _json_block("GROUNDING REFEREE", grounding) if grounding else ""
    # Symmetric scrutiny (task-0014): a new option minted by THIS pass gets one blinded peer
    # critique (storage `scrutinize-{k}`) before the panel responds. No-op unless one was made.
    new_opts = s.task.new_options(findings, current_field)
    sc_block = s.scrutinize_new(new_opts, f"scrutinize-{k}") if new_opts else ""
    shared, context = s.shared, s.context
    responded = s.fan_out(
        resp_name,
        # bind loop vars as defaults (invoked synchronously inside fan_out; keeps each pass's
        # field/findings explicit and silences the closure lint).
        lambda d, current=current_field, esc=esc_block, gnd=gnd_block, sc=sc_block: _blocks(
            shared,
            context,
            _json_block("YOUR CURRENT SET", current[d.id]),
            esc,
            gnd,
            sc,
        ),
        stage="respond",
    )
    return responded, findings
