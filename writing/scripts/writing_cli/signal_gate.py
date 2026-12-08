"""Combine independent, scoped evidence for one candidate (ADR 0011)."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass


UNVERIFIED_MODEL_GROUP = "model:unverified"


def served_model_group(receipt):
    """Use the verified model namespace and family, independent of route or alias."""
    model = receipt.get("served_model")
    if not isinstance(model, str) or not model.strip():
        return UNVERIFIED_MODEL_GROUP
    vendor, separator, family_id = model.strip().lower().partition("/")
    if not separator:
        family_id = vendor
        vendor = receipt.get("vendor") or (
            "openai" if receipt.get("route") == "openai-codex" else ""
        )
    if not isinstance(vendor, str) or not re.fullmatch(
        r"[a-z0-9][a-z0-9.-]*", vendor.lower()
    ):
        return UNVERIFIED_MODEL_GROUP
    family = re.match(r"[a-z]+", family_id)
    if not family:
        return UNVERIFIED_MODEL_GROUP
    return f"model:{vendor.lower()}/{family.group()}"


def supporting_groups(signals):
    return {
        signal["independence_group"]
        for signal in signals
        if signal["verdict"] == "supports"
        and signal["evidence"]
        and signal["independence_group"] != UNVERIFIED_MODEL_GROUP
    }


@dataclass(frozen=True)
class GatePolicy:
    policy_id: str
    required_independent: int = 2
    required_groups: frozenset[str] = frozenset()
    promoted: bool = False
    version: str = "1.0.0"
    require_model: bool = False

    def __post_init__(self):
        if self.required_independent < 1:
            raise ValueError("An editorial gate must require evidence")


def evidence_id(prefix, *parts):
    digest = hashlib.sha256(json.dumps(parts, ensure_ascii=False).encode()).hexdigest()
    return f"{prefix}_{digest[:32]}"


def make_signal(
    *,
    key,
    document_id,
    unit_id,
    run_id,
    technique,
    producer_id,
    independence_group,
    verdict,
    evidence=(),
    proposition_id=None,
    reason="",
    measurements=(),
):
    evidence = list(evidence)
    if verdict not in {"supports", "rejects", "abstains", "unavailable"}:
        raise ValueError(f"Unknown signal verdict {verdict!r}")
    if verdict == "supports" and not evidence:
        raise ValueError("Supporting evidence must be attached")
    signal = dict(
        id=evidence_id(
            "sig",
            run_id,
            document_id,
            unit_id,
            key,
            proposition_id,
            technique,
            producer_id,
            independence_group,
        ),
        key=key,
        document_id=document_id,
        unit_id=unit_id,
        run_id=run_id,
        technique=technique,
        producer_id=producer_id,
        independence_group=independence_group,
        verdict=verdict,
        evidence=evidence,
    )
    if proposition_id is not None:
        signal["proposition_id"] = proposition_id
    if reason:
        signal["reason"] = reason
    if measurements:
        signal["measurements"] = list(measurements)
    return signal


def gate_signals(
    policy,
    signals,
    *,
    key,
    document_id,
    unit_id,
    run_id,
    proposition_id=None,
):
    """Vote only on the exact candidate and capture run.

    Imported evidence may be admitted by a producer after validating its input,
    view and policy, and making a current-run receipt that references the origin.
    A raw signal from a prior run cannot vote directly.
    """
    scope = (key, document_id, unit_id, run_id, proposition_id)
    matching = [
        signal
        for signal in signals
        if tuple(
            signal.get(field)
            for field in (
                "key",
                "document_id",
                "unit_id",
                "run_id",
                "proposition_id",
            )
        )
        == scope
    ]
    supporters = supporting_groups(matching)
    rejecting = any(signal["verdict"] == "rejects" for signal in matching)
    unavailable = {
        signal["independence_group"]
        for signal in matching
        if signal["verdict"] == "unavailable"
    }
    required = max(
        policy.required_independent, len(policy.required_groups) + policy.require_model
    )
    has_model = any(group.startswith("model:") for group in supporters)
    enough = (
        len(supporters) >= required
        and policy.required_groups <= supporters
        and (not policy.require_model or has_model)
    )
    if rejecting:
        disposition = "disputed" if supporters else "withheld"
        reason = (
            "The candidate has contradictory evidence"
            if supporters
            else "The candidate was rejected"
        )
    elif unavailable & policy.required_groups or (unavailable and not enough):
        disposition, reason = "withheld", "Required evidence is unavailable"
    elif not enough:
        disposition = "candidate"
        reason = (
            "Independent confirmation is missing"
            if supporters
            else "No supporting evidence"
        )
    elif not policy.promoted:
        disposition, reason = "candidate", "The check is awaiting calibration"
    else:
        disposition, reason = (
            "reportable",
            "Independent evidence meets the promoted policy",
        )
    return (
        dict(
            policy_id=policy.policy_id,
            policy_version=policy.version,
            required_independent=required,
            observed_independent=len(supporters),
            disposition=disposition,
            reason=reason,
        ),
        list(dict.fromkeys(signal["id"] for signal in matching)),
    )
