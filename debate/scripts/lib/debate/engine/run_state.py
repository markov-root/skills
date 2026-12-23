"""The deliberation state one debate run threads through its phase steps.

`RunState` holds what the phases read and write (the current field, critiques, findings, flags,
the ledger and the phase count) and the shared mechanics every phase uses: the guarded per-voice
fan-out, the blinded prompt blocks, the quorum check, the referee injection and the symmetric
scrutiny of newly proposed options. Behaviour is the pre-split loop's (task 0107): the phase steps
read and rebind these attributes exactly where the old closures read and rebound locals.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

from debate.backends import Debater, QuotaExceeded
from debate.engine import escalation as _esc
from debate.engine import plan as _plan
from debate.engine.artifacts import RunStore
from debate.engine.call import produce
from debate.engine.prompting import blocks as _blocks
from debate.engine.prompting import json_block as _json_block
from debate.referees.base import referee_report
from debate.tasks.base import DebateTask

# Quorum for tolerate-a-failing-voice (task-0011): a debate may lose voices to hard errors/refusals
# and still run, but a multi-voice panel that collapses to one voice is no longer a debate. The
# effective quorum is min(QUORUM_MIN, configured voices), so a deliberately-single-voice panel
# (the `consultancy` baseline) still runs while a 3-voice panel must keep >=2.
QUORUM_MIN = 2


def live_output_tokens(metrics: list[dict]) -> int:
    """Output tokens spent by LIVE (non-cached) calls so far — the token-budget guard's meter.

    Counts reasoning tokens for backends that report them SEPARATELY from completion (codex): the
    OpenAI/OpenRouter schema folds reasoning INTO `completion_tokens`, and Claude Code reports none,
    but codex's `reasoning_output_tokens` is disjoint from its `output_tokens` — so ignoring it lets
    a reasoning-heavy voice systematically overshoot the ceiling (audit E-2)."""
    total = 0
    for m in metrics:
        if m.get("cached"):
            continue
        total += int(m.get("output_tokens") or 0)
        if m.get("backend") == "codex_cli":
            total += int(m.get("reasoning_tokens") or 0)
    return total


class RunState:
    """Mutable state of one debate run plus the per-phase mechanics (see the module docstring)."""

    def __init__(
        self,
        *,
        task: DebateTask,
        debaters: list[Debater],
        redteam: Debater | None,
        store: RunStore,
        log: logging.Logger,
        metrics: list[dict],
        blind: dict[str, str],
        plan: _plan.Plan,
        concurrency: int,
    ):
        self.task = task
        self.debaters = debaters
        self.redteam = redteam
        self.store = store
        self.log = log
        self.metrics = metrics
        self.blind = blind
        self.plan = plan
        self.concurrency = concurrency
        self.shared, self.context = task.shared_context(), task.context_text()
        self.quorum = min(QUORUM_MIN, len(debaters))
        # Tolerate a failing/refusing voice (task-0011): a voice that errors after bounded retries
        # (a hard error, a timeout, or an AUP refusal that never validates) is DROPPED from that
        # round with a recorded note and the debate continues — as long as a quorum survives. A
        # QuotaExceeded is NOT a per-voice drop: it is a run-level park (ADR-0016), so it
        # propagates untouched.
        self.active = list(debaters)  # survivors; shrinks after propose to voices with a set
        self.dropped: list[dict] = []  # {debater, round, error} — surfaced in result/metrics
        # Deliberation state threaded across phases: `field` is the current per-voice set
        # (proposals → revised → responded); `reviews` are the critique outputs (the DISCUSSION
        # block); `phase` counts model phases run (floor=3, +2 per adversarial pass).
        self.proposals: dict[str, dict] = {}
        self.field: dict[str, dict] = {}
        self.reviews: list[dict] = []
        self.redteam_findings: dict | None = None
        self.all_findings: list[dict | None] = []  # every pass's findings, for the D-1 union
        self.flags: list[dict] = []  # all referee findings (injected + recorded) → flags.json
        self.scrutiny_block = ""  # task-0014: blinded critique of new options, awaiting respond
        self.pending_flags = ""  # the rendered FLAGS block awaiting the next proposer round
        self.ledger = _esc.RoundLedger()
        self.phase = 0
        self.stop_reason = _esc.STOP_FLOOR

    # --- fan-out ---------------------------------------------------------------------------------

    def _run_one(self, d: Debater, round_name: str, build_user, stage):
        # build_user() is called INSIDE the guard so a voice whose prior-round output is missing
        # (it was dropped earlier) fails cleanly into a drop rather than KeyError-ing the round.
        try:
            return d.id, produce(
                self.task,
                d,
                round_name,
                build_user(d),
                self.store,
                self.metrics,
                stage=stage,
            )
        except QuotaExceeded:
            raise  # a subscription-quota hit parks the whole run — never a single-voice drop
        except Exception as e:  # noqa: BLE001 — degrade gracefully; the surviving voices carry on
            note = f"{type(e).__name__}: {str(e)[:200]}"
            self.log.warning(
                "voice %s failed %s — dropping it from this round: %s",
                d.id,
                round_name,
                note,
            )
            self.dropped.append({"debater": d.id, "round": round_name, "error": note})
            self.metrics.append(
                {"round": round_name, "debater": d.id, "dropped": True, "error": note}
            )
            return d.id, None

    def fan_out(
        self,
        round_name: str,
        build_user: Callable[[Debater], str],
        *,
        stage: str | None = None,
    ) -> dict[str, dict]:
        """Independent within-round calls fan out concurrently (they depend only on PRIOR rounds,
        never on each other — that independence is the anti-anchoring guarantee)."""
        panel = self.active  # read at call time — shrinks to the propose survivors after round 1
        if self.concurrency == 1 or len(panel) == 1:
            pairs = [self._run_one(d, round_name, build_user, stage) for d in panel]
        else:
            with ThreadPoolExecutor(max_workers=min(self.concurrency, len(panel))) as ex:
                futs = [ex.submit(self._run_one, d, round_name, build_user, stage) for d in panel]
                pairs = [f.result() for f in futs]  # QuotaExceeded (park) re-raises here
        return {did: out for did, out in pairs if out is not None}

    # --- prompt blocks (read the live state at call time) -----------------------------------------

    def peers(self, d: Debater) -> str:
        """Blinded peers for `critique`."""
        peers = _blocks(
            *(
                _json_block(f"PEER {self.blind[o.id]}", self.proposals[o.id])
                for o in self.active
                if o.id != d.id
            )
        )
        return _blocks(self.shared, self.context, peers)

    def discussion(self) -> str:
        """The DISCUSSION block for `revise`."""
        return _blocks(*(_json_block(f"DISCUSSION {i + 1}", c) for i, c in enumerate(self.reviews)))

    def field_block(self, label: str) -> str:
        """The blinded current field for the adversary."""
        return _blocks(
            *(
                _json_block(f"{label} {self.blind[d.id]}", self.field[d.id])
                for d in self.active
                if d.id in self.field
            )
        )

    # --- checks -----------------------------------------------------------------------------------

    def assert_quorum(self, survivors: dict, after: str) -> None:
        """C-1 (audit): re-assert quorum after EVERY field-producing fan-out, not just propose.

        `active` freezes to the propose survivors, but a later round can still drop voices to hard
        errors — and if the field collapses below quorum the run must fail LOUDLY, never silently
        aggregate an empty/degenerate field (`aggregate({})`). Raising here is resume-safe: nothing
        downstream of the failing round was written, so a re-run resumes from the cached good calls.
        """
        if len(survivors) < self.quorum:
            raise RuntimeError(
                f"below quorum after {after}: {len(survivors)}/{len(self.debaters)} voices "
                f"survived (need >= {self.quorum}) — not a debate. dropped: {self.dropped}"
            )

    def referee(self, point: str, rt: dict | None = None) -> str:
        """Run the task's deterministic referees at `point`, record every finding to `flags.json`,
        and return the FLAGS block to inject into the next proposer round (task-0013). No model
        call; default (a task with no referees) returns '' and records nothing — runs unaffected.
        """
        # The plan's `referees:` block may NAME which checkers run at this point (config-
        # selectable, task-0013 follow-up); absent → the task's default set for the point. Boundary
        # stays clean: the engine passes names, the task owns which checkers those names mean.
        select = self.plan.referees.get(point) if self.plan.referees else None
        found = self.task.referees(point, self.field, redteam=rt, select=select)
        if not found:
            return ""
        self.flags.extend({**f.to_dict(), "point": point} for f in found)
        self.log.info("referees @%s: %d finding(s)", point, len(found))
        return referee_report(found)

    def scrutinize_new(self, new_opts: list[dict], rname: str) -> str:
        """task-0014: give genuinely-new adversary-proposed options the SAME blinded peer
        critique a floor proposal gets, BEFORE they can reach aggregation — closing the asymmetric-
        scrutiny gap (a late addition otherwise gets only a `respond`, never independent vetting).
        Runs one interleaved critique fan-out (reusing the critique prompt) over the new options
        shown blinded; returns the critiques as a block to feed into the following respond. No-op
        unless a pass proposed a new option, so a run with no new option is byte-identical."""
        proposed = _blocks(
            *(_json_block(f"PROPOSED OPTION P{i + 1}", o) for i, o in enumerate(new_opts))
        )
        note = (
            "SCRUTINY: these options were newly proposed mid-debate and have NOT yet been "
            "peer-reviewed. Critique each on the merits (blinded — you do not know who proposed "
            "it): steelman it first, then give your sharpest, most specific objection."
        )
        shared, context = self.shared, self.context
        crit = self.fan_out(
            rname,
            lambda d, proposed=proposed, note=note: _blocks(shared, context, proposed, note),
            stage="critique",
        )
        scrutinies = [crit[d.id] for d in self.active if d.id in crit]
        self.log.info("scrutiny of %d new option(s): %d critiques", len(new_opts), len(scrutinies))
        return _blocks(
            *(_json_block(f"NEW-OPTION SCRUTINY {i + 1}", c) for i, c in enumerate(scrutinies))
        )
