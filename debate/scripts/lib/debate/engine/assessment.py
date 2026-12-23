"""Field assessment between passes: atom marginal value (ADR-0011) and the findings union (D-1)."""

from __future__ import annotations

from debate.engine import escalation as _esc
from debate.tasks.base import DebateTask


def assess_atom_field(task: DebateTask, coverage, merge, sets: dict[str, dict]) -> dict | None:
    """ADR-0011 marginal-value assessment of the current field, or None if the task does
    not implement `extract_atoms` (then the engine uses the `search_signature` fallback instead).

    Classifies each item's requirement-atoms against the covered set (orthogonal / decomposes /
    refinement / redundant / contradicts), attaches redundant/refinement items to a canonical
    in the reversible merge forest, flags low-discrimination atoms via the archetype
    panel (RANK/FLAG ONLY — never gates), commits the atoms, and returns the pass-level coverage
    signal. Discrimination is structurally excluded from the productivity/stop logic.
    """
    atoms_by_ind = task.extract_atoms(sets)
    if atoms_by_ind is None:
        return None
    lookup = task.items(sets)
    classifications: list[dict] = []
    flags: list[dict] = []
    for iid, atoms in atoms_by_ind.items():
        keys = [a["key"] for a in atoms]
        novel = [k for k in keys if k not in coverage.covered]
        relation = None
        if not novel and keys:  # collision — ask the task's verb hook (default None → redundant)
            owner = coverage.covered.get(keys[0])
            relation = task.arbitrate_collision(lookup.get(iid, {}), lookup.get(owner, {}))
        c = coverage.classify(iid, atoms, contradicts=(relation == "contradicts"))
        if relation == "refines" and c["class"] == _esc.CLS_REDUNDANT:
            c["class"] = _esc.CLS_REFINEMENT
        classifications.append(c)
        # discrimination prior on NEW atoms — rank/flag only (variance across archetypes)
        for a in atoms:
            if a["key"] in novel:
                vec = task.archetype_panel(a["key"], a.get("span"))
                if vec:
                    mean = sum(vec) / len(vec)
                    var = sum((v - mean) ** 2 for v in vec) / len(vec)
                    if (
                        var < 0.04
                    ):  # low spread → everyone passes/fails alike (or gaming-susceptible)
                        flags.append(
                            {
                                "item": iid,
                                "atom": a["key"],
                                "pass_variance": round(var, 4),
                                "flag": "low_discrimination",
                            }
                        )
        coverage.commit(iid, atoms)
        if c["class"] in (_esc.CLS_REDUNDANT, _esc.CLS_REFINEMENT) and keys:
            owner = coverage.covered.get(keys[0])
            if owner and owner != iid:
                merge.attach(iid, owner, relation or "duplicates")
    pa = coverage.assess_pass(classifications)
    pa["low_discrimination_flags"] = flags
    return pa


def union_findings(all_findings: list[dict | None]) -> dict | None:
    """Union of every pass's red-team findings for the arbitrator (D-1; ADR-0014 union-then-
    arbitrate). A single set passes through UNCHANGED (byte-identical to the pre-union loop); many
    passes concatenate their `findings` and keep each full pass dict under `passes`, so a finding
    raised in the standard pass or an earlier escalation — and a pass's `new_option` — stays visible
    to the arbitrator (the pre-D-1 loop passed only the LATEST pass's findings)."""
    fds = [f for f in all_findings if f]
    if not fds:
        return None
    if len(fds) == 1:
        return fds[0]
    merged = [f for fd in fds for f in (fd.get("findings") or [])]
    return {"findings": merged, "passes": fds}
