"""Peer blinding: the stable, per-run label each voice is shown under (ADR-0020)."""

from __future__ import annotations

import hashlib
import random
import string

from debate.backends import Debater


def blind_label(n: int) -> str:
    """Bijective base-26 label: 0→A … 25→Z, 26→AA, 27→AB … — so blinding survives a panel of >26
    voices (audit E-3). Identical to `ascii_uppercase[n]` for n<26, so ≤26-voice runs are unchanged.
    """
    s = ""
    n += 1
    while n:
        n, r = divmod(n - 1, 26)
        s = string.ascii_uppercase[r] + s
    return s


def blind_labels(debaters: list[Debater], debate_name: str) -> dict[str, str]:
    """Assign blind labels (A/B/C…) under a per-run permutation seeded by the debate name.

    Blinding hides model identity, but a FIXED label order (config index) would still present the
    same model first to the arbitrator on every run/measure — a position/primacy bias confounded
    with model identity (ADR-0020). Permuting the label→model map per debate (deterministically, so
    resume is stable) decorrelates presentation order from identity across the dataset.
    """
    seed = int.from_bytes(hashlib.sha256(debate_name.encode()).digest()[:8], "big")
    order = list(range(len(debaters)))
    random.Random(seed).shuffle(order)
    return {d.id: blind_label(order[i]) for i, d in enumerate(debaters)}
