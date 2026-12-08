"""Anchoring, candidate rows and bounded model input for quality and logic."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from dataclasses import dataclass
from pathlib import Path

from .. import team_gateway
from ..signal_gate import gate_signals, make_signal
from .base import finding

PROMPTS = Path(__file__).resolve().parents[1] / "prompts"
MAX_CHARS = 12_000


def measurements(values):
    return [
        {"metric": metric, "value": value, "unit": unit}
        for metric, value, unit in values
    ]


def evidence_at(document_map, start, end):
    return dict(
        document_id=document_map.document_id,
        spans=document_map.spans(start, end, "prose"),
        quote=document_map.views["prose"][start:end],
    )


def bounds(unit, view="prose"):
    spans = unit["spans"][view]
    return spans[0]["chars"][0], spans[-1]["chars"][1]


def locate_quote(document_map, unit, quote):
    """Reject ambiguous, invented, or unmappable quotations."""
    if not isinstance(quote, str) or not quote.strip() or len(quote.split()) > 25:
        return None
    start, end = bounds(unit)
    whole = document_map.views["prose"]
    position = whole.find(quote, start, end)
    if position < 0 or whole.find(quote, position + 1, end) >= 0:
        return None
    evidence = evidence_at(document_map, position, position + len(quote))
    return evidence if evidence["spans"]["original"] else None


@dataclass
class Capture:
    engine: object
    doc: object
    document_map: object
    ctx: dict
    out: object

    def scope(self, key, unit, proposition_id=None):
        return dict(
            key=key,
            document_id=self.document_map.document_id,
            unit_id=unit["id"],
            run_id=self.ctx["run_id"],
            proposition_id=proposition_id,
        )

    def signal(
        self,
        key,
        unit,
        technique,
        group,
        verdict,
        *,
        producer_id,
        evidence=(),
        observed=(),
        reason="",
        proposition_id=None,
    ):
        signal = make_signal(
            **self.scope(key, unit, proposition_id),
            technique=technique,
            producer_id=producer_id,
            independence_group=group,
            verdict=verdict,
            evidence=evidence,
            measurements=observed,
            reason=reason,
        )
        self.out.emissions.signals.append(signal)
        return signal

    def local_receipt(self, producer_id, version, chars):
        self.out.emissions.receipts.append(
            dict(
                id=producer_id,
                engine=self.engine.engine,
                version=version,
                run_ids=[self.ctx["run_id"]],
                cost_usd=0.0,
                coverage={
                    "checked": chars,
                    "eligible": chars,
                    "unit": "prose character",
                },
            )
        )

    def candidate(
        self,
        key,
        unit,
        entry,
        policy,
        votes,
        *,
        message,
        evidence=None,
        observed=(),
        proposition_id=None,
    ):
        gate, ids = gate_signals(policy, votes, **self.scope(key, unit, proposition_id))
        if not gate["observed_independent"]:
            return
        spans = evidence["spans"] if evidence else None
        original = spans["original"] if spans else []
        if len(original) == 1:
            start, end = original[0]["chars"]
        else:
            start, _ = bounds(unit, "original")
            end = start
        row = finding(
            self.engine,
            self.doc,
            start,
            end - start,
            key,
            entry["group"],
            "warning" if gate["disposition"] == "reportable" else "info",
            message,
        )
        row.emission = dict(
            key=key,
            document_id=self.document_map.document_id,
            unit_id=unit["id"],
            unit_kind=unit["kind"],
            spans=spans,
            signal_ids=ids,
            gate=gate,
        )
        if observed:
            row.emission["measurements"] = observed
        if entry["threshold"]:
            row.emission["threshold_text"] = entry["threshold"]["display"]
        self.out.findings.append(row)


def aliases(ctx, family, *, default=()):
    cfg = ctx.get("cfg")
    approved = (
        cfg.get("checks", family, "models", default=default)
        if cfg is not None
        else default
    )
    pinned = getattr(ctx.get("args"), "model", None)
    if pinned:
        return [pinned]
    if not isinstance(approved, (list, tuple)):
        return []
    return list(
        dict.fromkeys(alias for alias in approved if isinstance(alias, str) and alias)
    )


def parallel_results(ctx, function, items):
    """Run independent provider jobs concurrently and return them in source order."""
    budget = ctx.get("call_budget")
    parallelism = budget.parallelism if budget else 1
    if parallelism == 1:
        return list(map(function, items))
    with ThreadPoolExecutor(max_workers=parallelism) as pool:
        return list(pool.map(function, items))


def selected_chunks(document_map, *, max_paragraphs=5, max_sentences=24):
    """Yield ordered selected sentence groups bounded by paragraph count and size."""
    chunk, end = [], 0
    paragraphs = set()
    sections = {p["id"]: p["parent_id"] for p in document_map.paragraphs}
    section = None
    for sentence in document_map.units("sentence"):
        a, b = bounds(sentence)
        parent = sentence["parent_id"]
        if chunk and (
            b - bounds(chunk[0])[0] > MAX_CHARS
            or len(chunk) >= max_sentences
            or (parent not in paragraphs and len(paragraphs) >= max_paragraphs)
            or sections[parent] != section
        ):
            yield chunk, (bounds(chunk[0])[0], end)
            chunk, paragraphs = [], set()
        if b - a > MAX_CHARS:
            yield [sentence], None
            continue
        chunk.append(sentence)
        paragraphs.add(parent)
        section = sections[parent]
        end = b
    if chunk:
        yield chunk, (bounds(chunk[0])[0], end)


def review(capture, span, purpose, alias, filename, instructions):
    body = capture.document_map.views["prose"][slice(*span)]
    prompt = (PROMPTS / f"{filename}.md").read_text(encoding="utf-8")
    prompt = (
        f"{prompt}\n\nREQUEST\n{instructions}\n\n"
        f"<draft_excerpt>\n{body}\n</draft_excerpt>\n"
        "Return the judgments JSON object. Use abstains when there is not enough information."
    )
    return team_gateway.call(
        capture.ctx,
        purpose=purpose,
        alias=alias,
        prompt=prompt,
        schema=PROMPTS / f"{filename}.schema.json",
        document_map=capture.document_map,
        view="prose",
        text=body,
        span=span,
    )
