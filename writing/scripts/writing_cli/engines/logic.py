"""Diagnostic inference checks with located premises and a separate verifier."""

from __future__ import annotations

import json

from ..signal_gate import GatePolicy, evidence_id, served_model_group
from .base import Availability, Engine, Outcome
from .editorial_evidence import (
    Capture,
    aliases,
    bounds,
    locate_quote,
    review,
    selected_chunks,
    parallel_results,
)
from .quality_policy import catalogue_entry

KEY = "logic"
VERSION = "1.0.0"
LOCAL = "logic-local"
POLICY = GatePolicy("logic.inference", version="1.1.0")
LOGIC_CATALOGUE = {
    KEY: catalogue_entry(
        KEY,
        "Inference check",
        "Identify a located premise and conclusion and verify the missing warrant or actual conflict.",
        group="truth",
        unit="sentence",
        policy=POLICY,
        evidence_refs=("task:0092",),
    )
}


def _nomination(response, eligible):
    nominations, duplicates = {}, set()
    for row in response.get("judgments", []):
        target = row["unit_id"]
        if target in eligible:
            if target in nominations:
                duplicates.add(target)
            nominations[target] = row
    order = list(eligible)
    rejected = response.get("rejected", [])
    if isinstance(rejected, list):
        for index in rejected:
            if type(index) is not int or not 0 <= index < len(order):
                continue
            unit_id = order[index]
            if unit_id in nominations:
                duplicates.add(unit_id)
            else:
                nominations[unit_id] = {
                    "verdict": "rejects",
                    "reason": "Model explicitly rejected the requested sentence",
                }
    return {key: value for key, value in nominations.items() if key not in duplicates}


def _argument(capture, row, unit, eligible):
    premise = eligible.get(row["premise_unit_id"])
    if not premise or bounds(premise)[0] > bounds(unit)[0]:
        return []
    a = locate_quote(capture.document_map, premise, row["premise_quote"])
    b = locate_quote(capture.document_map, unit, row["conclusion_quote"])
    if not a or not b or not row["warrant"].strip():
        return []
    a_start, a_end = a["spans"]["prose"][0]["chars"]
    b_start, b_end = b["spans"]["prose"][0]["chars"]
    if max(a_start, b_start) < min(a_end, b_end):
        return []
    return [a, b]


def _verify(capture, span, alias, proposals):
    # No nominator verdict, score, or model identity is included.
    verification = [
        {
            "proposition_id": item["id"],
            "type": item["row"]["type"],
            "premise_quote": item["row"]["premise_quote"],
            "premise_unit_id": item["row"]["premise_unit_id"],
            "conclusion_quote": item["row"]["conclusion_quote"],
            "unit_id": item["row"]["unit_id"],
            "warrant": item["row"]["warrant"],
        }
        for item in proposals.values()
    ]
    result = review(
        capture,
        span,
        "logic-verify",
        alias,
        "logic-verify",
        json.dumps({"verify": verification}, ensure_ascii=False),
    )
    rows, duplicates = {}, set()
    payload = (
        result.payload
        if result.state == "ran" and isinstance(result.payload, dict)
        else {}
    )
    for row in payload.get("judgments", []):
        proposition = row["proposition_id"]
        if proposition in rows:
            duplicates.add(proposition)
        rows[proposition] = row
    return result, {key: value for key, value in rows.items() if key not in duplicates}


def _review_chunk(capture, units, span, configured):
    eligible = {unit["id"]: unit for unit in units}
    result = None
    if configured and span:
        references = {unit["id"]: [p - span[0] for p in bounds(unit)] for unit in units}
        result = review(
            capture,
            span,
            "logic-nominate",
            configured[0],
            "logic-nominate",
            json.dumps({"units": references, "unit_order": list(references)}),
        )
    computed = result is not None and result.state == "ran"
    payload = result.payload if computed and isinstance(result.payload, dict) else {}
    nominations = _nomination(payload, eligible)
    proposals = {}
    producer = result.receipt["id"] if result else LOCAL
    missing = 0
    for unit_id, unit in eligible.items():
        row = nominations.get(unit_id)
        evidence, reason = [], ""
        if not computed:
            verdict = "unavailable"
            reason = (
                result.reason
                if result
                else "No logic model configured or excerpt exceeds the projection bound"
            )
            missing += 1
        elif not row:
            verdict, reason = (
                "abstains",
                "No unique judgment returned for the requested sentence",
            )
        else:
            verdict = row["verdict"]
            reason = row["reason"].strip()[:500]
            if verdict == "supports":
                evidence = _argument(capture, row, unit, eligible)
                if not evidence:
                    verdict, reason = (
                        "abstains",
                        "Premise, conclusion, or warrant was not established within the excerpt",
                    )
        proposition = (
            evidence_id(
                "argument",
                unit_id,
                row["premise_unit_id"],
                row["type"],
                row["premise_quote"],
                row["conclusion_quote"],
            )
            if evidence
            else None
        )
        signal = capture.signal(
            KEY,
            unit,
            "logic-nomination",
            served_model_group(result.receipt if result else {}),
            verdict,
            producer_id=producer,
            evidence=evidence,
            reason=reason,
            proposition_id=proposition,
        )
        if proposition:
            signal["argument"] = {
                "type": row["type"],
                "warrant": row["warrant"].strip()[:500],
                "premise_unit_id": row["premise_unit_id"],
            }
            proposals[unit_id] = dict(
                id=proposition, row=row, signal=signal, evidence=evidence
            )

    if not proposals:
        return len(units) - missing, missing
    verified = len(configured) > 1
    verification, rows = (
        _verify(capture, span, configured[1], proposals) if verified else (None, {})
    )
    for unit_id, proposal in proposals.items():
        unit = eligible[unit_id]
        other = rows.get(proposal["id"])
        if verification is None or verification.state != "ran":
            verdict = "unavailable"
            reason = (
                verification.reason
                if verification
                else "No separate verifier configured"
            )
            missing += 1
        elif not other or not other["reason"].strip():
            verdict, reason = (
                "abstains",
                "Verifier did not give a unique reasoned judgment",
            )
        else:
            verdict, reason = other["verdict"], other["reason"].strip()[:500]
        vote = capture.signal(
            KEY,
            unit,
            "logic-verification",
            served_model_group(verification.receipt if verification else {}),
            verdict,
            producer_id=verification.receipt["id"] if verification else LOCAL,
            evidence=proposal["evidence"] if verdict in {"supports", "rejects"} else (),
            reason=reason,
            proposition_id=proposal["id"],
        )
        capture.candidate(
            KEY,
            unit,
            LOGIC_CATALOGUE[KEY],
            POLICY,
            [proposal["signal"], vote],
            message=proposal["row"]["reason"].strip()[:500]
            or LOGIC_CATALOGUE[KEY]["definition"],
            evidence=proposal["evidence"][1],
            proposition_id=proposal["id"],
        )
    # A missing second stage leaves partial evidence even if nomination ran.
    return len(units), missing


class Logic(Engine):
    check = "logic"
    engine = "logic-signals"
    summary = (
        "Provisional inference candidates with exact premise and conclusion evidence"
    )

    def availability(self, ctx):
        return Availability(True, VERSION)

    def run(self, docs, ctx, out):
        if ctx["only_keys"] and KEY not in ctx["only_keys"]:
            return
        out.emissions.catalogue.update(LOGIC_CATALOGUE)
        configured = aliases(ctx, self.check)
        measured = missing = 0
        for doc in docs:
            document = ctx["document_maps"][doc.path]

            def review_window(window):
                units, span = window
                results = Outcome(self.check, self.engine)
                capture = Capture(self, doc, document, ctx, results)
                checked, unavailable = _review_chunk(capture, units, span, configured)
                covered = (
                    sum(len(document.unit_text(unit)) for unit in units)
                    if checked
                    else 0
                )
                return results, checked, unavailable, covered

            for results, checked, unavailable, covered in parallel_results(
                ctx, review_window, selected_chunks(document)
            ):
                out.emissions.signals.extend(results.emissions.signals)
                out.findings.extend(results.findings)
                measured += checked
                missing += unavailable
                out.checked_chars += covered
        if docs:
            capture = Capture(self, doc, document, ctx, out)
            capture.local_receipt(
                LOCAL, VERSION, sum(doc.prose_chars() for doc in docs)
            )
        state = ("partial" if measured else "unavailable") if missing else "ran"
        out.emissions.key_states[KEY] = state
        if missing:
            out.status, out.reason = (
                state,
                "Some logic nominations or verifications have no model evidence",
            )
        elif state == "ran":
            # Sentence checks cover the mapped selection. Non-prose characters
            # and separators are not model input.
            out.checked_chars = sum(doc.prose_chars() for doc in docs)
