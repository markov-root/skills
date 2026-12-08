"""Citation anchors, claim coverage and source evidence for emission capture."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from hashlib import sha256
from pathlib import Path

from .. import citation_resolver, team_gateway
from ..citation_parser import (
    author_year,
    citation_paragraphs,
    identifier,
    scan_citations,
)
from ..signal_gate import GatePolicy, gate_signals, make_signal, served_model_group
from .base import Availability, Engine
from .editorial_evidence import aliases, parallel_results

FORMAT = "citations.format"
LEGAL = "citations.legal-locator"
NEEDS = "citations.needs-source"
VERIFY = "citations.claim-vs-source"
KEYS = (FORMAT, LEGAL, NEEDS, VERIFY)
_LOCAL = frozenset({FORMAT, LEGAL})
_PROMPTS = Path(__file__).resolve().parent.parent / "prompts"
_MAX_PARAGRAPH_CHARS = 30_000
_STYLES = {
    "author-year": {"author-year"},
    "author-year-link": {"author-year-link"},
    "inline-link": {"author-year-link", "inline-link"},
    "numeric": {"numeric"},
    "footnote": {"footnote"},
}
_LABELS = {
    FORMAT: (
        "Citation format",
        "Check parsed citation anchors against the configured house style.",
    ),
    LEGAL: ("Legal locators", "Record explicit legal article and section locators."),
    NEEDS: (
        "Needs a source",
        "Assess specific claims against the evidence cited anywhere in their paragraph.",
    ),
    VERIFY: (
        "Claim versus source",
        "Compare an atomic claim with a verifiable passage in the cited source.",
    ),
}
_HIGH_BASES = frozenset(
    {"quantitative", "dated-event", "attribution", "pivotal", "legal"}
)
_POLICIES = {
    FORMAT: GatePolicy("citations-format-v1"),
    NEEDS: GatePolicy("citations-needs-source-v1", version="1.1.0"),
    VERIFY: GatePolicy("citations-claim-vs-source-v1", version="1.1.0"),
}


def _catalogue(key):
    label, definition = _LABELS[key]
    return {
        "key": key,
        "group": "citations",
        "unit": "paragraph" if key == LEGAL else "sentence",
        "label": label,
        "definition": definition,
        "why": None,
        "before": None,
        "after": None,
        "evidence_class": "unvalidated" if key not in _LOCAL else "moderate",
        "evidence_refs": [],
        "scored": False,
        "listed": False,
        "default": True,
        "gate_policy_id": _POLICIES[key].policy_id if key in _POLICIES else None,
        "threshold": None,
    }


def _unit_at(sentences, paragraph, start, end):
    closest = paragraph
    for sentence in sentences:
        a, b = sentence["spans"]["original"][0]["chars"]
        if a < end and start < b:
            return sentence
        if b <= start:
            closest = sentence
    return closest


def _position(document, anchor, unit, sentences):
    if anchor.syntax.endswith("-narrative"):
        return "narrative"
    # Prose following the anchor contributes to placement; citation tokens do not.
    end = unit["spans"]["original"][-1]["chars"][1]
    remainder = document.spans(min(anchor.end, end), end)["prose"]
    prose = document.views["prose"]
    trailing = "".join(prose[a:b] for a, b in (span["chars"] for span in remainder))
    if re.search(r"[^\W_]", trailing):
        return "mid-sentence"
    if not sentences or unit["id"] == sentences[-1]["id"]:
        return "paragraph-end"
    return "sentence-end"


def _format_events(anchor, style, placement, position):
    if style not in _STYLES or anchor.legal_locator:
        return []
    events = []
    if anchor.rendered_style not in _STYLES[style]:
        kind = (
            "missing-link"
            if style == "author-year-link" and anchor.rendered_style == "author-year"
            else "wrong-syntax"
        )
        events.append(kind)
    if style in {"author-year", "author-year-link"} and anchor.parenthetical:
        if (match := author_year(anchor.label)) is not None:
            if re.search(r"\bet\s+al(?!\.)\b", anchor.label):
                events.append("missing-et-al-period")
            if not match["comma"]:
                events.append("missing-year-comma")
            if match["month"]:
                events.append("month-in-author-year")
    if position != "narrative":
        if placement == "paragraph-end" and position != "paragraph-end":
            events.append("placement")
        if placement == "sentence-end" and position == "mid-sentence":
            events.append("placement")
    return events


def _signal(
    ctx,
    document,
    unit,
    key,
    technique,
    producer,
    group,
    verdict,
    *,
    evidence=(),
    proposition=None,
    reason="",
):
    return make_signal(
        key=key,
        document_id=document.document_id,
        unit_id=unit["id"],
        run_id=ctx["run_id"],
        technique=technique,
        producer_id=producer,
        independence_group=group,
        verdict=verdict,
        evidence=evidence,
        proposition_id=proposition,
        reason=reason,
    )


def _decision(ctx, document, unit, key, proposition, signals):
    gate, signal_ids = gate_signals(
        _POLICIES[key],
        signals,
        key=key,
        document_id=document.document_id,
        unit_id=unit["id"],
        run_id=ctx["run_id"],
        proposition_id=proposition,
    )
    return {"gate": gate, "signal_ids": signal_ids}


def _locally_parsed(ctx, document, active, style, placement, producer):
    sources, instances, signals = {}, [], []
    selected = defaultdict(list)
    for sentence in document.units("sentence"):
        selected[sentence["parent_id"]].append(sentence)
    for paragraph, anchor in scan_citations(document):
        doc = document.doc
        sentences = selected[paragraph["id"]]
        unit = _unit_at(sentences, paragraph, anchor.start, anchor.end)
        position = _position(document, anchor, unit, sentences)
        anchor_id = identifier("cit", document.document_id, anchor.start, anchor.end)
        spans = document.spans(anchor.start, anchor.end)
        evidence = {
            "quote": doc.text[anchor.start : anchor.end],
            "spans": spans,
            "document_id": document.document_id,
        }
        source_ids = []
        for title, uri, reference in anchor.sources:
            source_id = (
                identifier("src", uri)
                if uri
                else identifier("src", document.document_id, reference)
            )
            sources.setdefault(
                source_id,
                {
                    "id": source_id,
                    "title": title,
                    "uri": uri,
                    "version": None,
                    "admission": "unknown",
                },
            )
            source_ids.append(source_id)
        instance = {
            "id": anchor_id,
            "document_id": document.document_id,
            "unit_id": unit["id"],
            "paragraph_id": paragraph["id"],
            "spans": spans,
            "syntax": anchor.syntax,
            "style": anchor.rendered_style,
            "placement": position,
            "events": [],
            "source_ids": list(dict.fromkeys(source_ids)),
            "event_details": [],
        }
        if FORMAT in active:
            events = _format_events(anchor, style, placement, position)
            if not events:
                state = "rejects" if style in _STYLES else "abstains"
                signals.append(
                    _signal(
                        ctx,
                        document,
                        unit,
                        FORMAT,
                        "anchor-syntax",
                        producer,
                        "citation-parser",
                        state,
                        evidence=[evidence],
                        proposition=anchor_id,
                        reason="no configured citation style"
                        if state == "abstains"
                        else "no format event",
                    )
                )
            for event in events:
                proposition = identifier("cite-event", anchor_id, event)
                signal = _signal(
                    ctx,
                    document,
                    unit,
                    FORMAT,
                    "anchor-syntax",
                    producer,
                    "citation-parser",
                    "supports",
                    evidence=[evidence],
                    proposition=proposition,
                    reason=event,
                )
                signals.append(signal)
                instance["events"].append(signal["id"])
                instance["event_details"].append(
                    {"event": event}
                    | _decision(ctx, document, unit, FORMAT, proposition, [signal])
                )
        if LEGAL in active and anchor.legal_locator:
            signal = _signal(
                ctx,
                document,
                paragraph,
                LEGAL,
                "legal-locator",
                producer,
                "citation-parser",
                "supports",
                evidence=[evidence],
                proposition=anchor_id,
            )
            signals.append(signal)
            instance["events"].append(signal["id"])
            instance["legal_locator"] = anchor.legal_locator
        instances.append(instance)
    return instances, sources, signals, selected


def _model_alias(ctx, stem):
    legacy_alias = ctx["cfg"].get(
        "checks", "citations", "model", default="codex-default"
    )
    configured = aliases(ctx, "citations", default=(legacy_alias,))
    stage = int(not stem.startswith("citation-claims") and len(configured) > 1)
    return configured[stage] if configured else None


def _call(ctx, document, paragraph, stem, extra=None, *, window=None):
    spans = paragraph["spans"]["prose"]
    start, end = window or (spans[0]["chars"][0], spans[-1]["chars"][1])
    body = document.views["prose"][start:end]
    prompt = (_PROMPTS / f"{stem}.md").read_text(encoding="utf-8")
    if extra is not None:
        prompt += "\n" + json.dumps(extra, ensure_ascii=False)
    prompt += "\nParagraph text:\n" + body
    alias = _model_alias(ctx, stem)
    result = team_gateway.call(
        ctx,
        purpose=stem,
        alias=alias,
        prompt=prompt,
        schema=_PROMPTS / f"{stem}.schema.json",
        document_map=document,
        view="prose",
        text=body,
        span=(start, end),
    )
    return result, body, start


def _nomination_windows(paragraphs):
    """Keep whole paragraphs in ordered, bounded prose windows."""
    batch = []
    for paragraph in paragraphs:
        start, end = _prose_bounds(paragraph)
        if batch and (
            len(batch) == 5
            or end - _prose_bounds(batch[0])[0] > 6_000
            or paragraph["parent_id"] != batch[0]["parent_id"]
        ):
            yield batch
            batch = []
        batch.append(paragraph)
    if batch:
        yield batch


def _prose_bounds(paragraph):
    spans = paragraph["spans"]["prose"]
    return spans[0]["chars"][0], spans[-1]["chars"][1]


def _nomination_batch(ctx, document, batch):
    if len(batch) == 1:
        paragraph = batch[0]
        start, end = _prose_bounds(paragraph)
        if end - start > _MAX_PARAGRAPH_CHARS:
            yield paragraph, None, None, None
        else:
            yield paragraph, *_call(ctx, document, paragraph, "citation-claims")
        return
    base = _prose_bounds(batch[0])[0]
    end = _prose_bounds(batch[-1])[1]
    requested = {
        paragraph["id"]: [a - base, b - base]
        for paragraph in batch
        for a, b in [_prose_bounds(paragraph)]
    }
    result, _, _ = _call(
        ctx,
        document,
        batch[0],
        "citation-claims-batch",
        {"paragraphs": requested},
        window=(base, end),
    )
    rows = {}
    duplicates = set()
    if result.state == "ran" and isinstance(result.payload, dict):
        for row in result.payload.get("paragraphs", []):
            paragraph_id = row.get("paragraph_id")
            if paragraph_id in requested:
                if paragraph_id in rows:
                    duplicates.add(paragraph_id)
                rows[paragraph_id] = row.get("claims")
    for paragraph in batch:
        paragraph_id = paragraph["id"]
        start, stop = _prose_bounds(paragraph)
        body = document.views["prose"][start:stop]
        selected = result
        if result.state == "ran":
            claims = rows.get(paragraph_id)
            if paragraph_id in duplicates or not isinstance(claims, list):
                selected = team_gateway.CallResult(
                    None,
                    result.receipt,
                    "failed",
                    "batch omitted a unique paragraph judgment",
                )
            else:
                selected = team_gateway.CallResult(
                    {"claims": claims}, result.receipt, "ran"
                )
        yield paragraph, selected, body, start


def _nominations(ctx, document, paragraphs):
    alias = _model_alias(ctx, "citation-claims")
    hashes = [
        sha256(
            b"".join(
                (_PROMPTS / f"{stem}.{suffix}").read_bytes()
                for stem in ("citation-claims", "citation-claims-batch")
            )
        ).hexdigest()
        for suffix in ("md", "schema.json")
    ]
    completed = {}
    pending = []
    derived = {}
    for paragraph in paragraphs:
        start, end = _prose_bounds(paragraph)
        paragraph_id = paragraph["id"]
        receipt, cached = team_gateway.citation_paragraph_cache(
            ctx,
            document,
            paragraph_id,
            (start, end),
            alias,
            hashes,
        )
        if cached is not None:
            completed[paragraph_id] = (
                paragraph,
                cached,
                document.views["prose"][start:end],
                start,
            )
        else:
            derived[paragraph_id] = receipt
            pending.append(paragraph)

    def collect(batch):
        return list(_nomination_batch(ctx, document, batch))

    for results in parallel_results(ctx, collect, _nomination_windows(pending)):
        for paragraph, result, body, start in results:
            paragraph_id = paragraph["id"]
            result = team_gateway.record_citation_paragraph(
                ctx, derived[paragraph_id], result
            )
            completed[paragraph_id] = (paragraph, result, body, start)
    for paragraph in paragraphs:
        yield completed[paragraph["id"]]


def _anchored_claims(document, sentences, paragraph, result, body, base):
    """Return unique atomic propositions paired with their exact draft spans."""
    candidates = (
        result.payload.get("claims") if isinstance(result.payload, dict) else None
    )
    if not isinstance(candidates, list):
        return [], None
    claims, seen, dropped = [], set(), 0
    for row in candidates:
        if not isinstance(row, dict):
            dropped += 1
            continue
        quote, claim, question = (
            row.get(key) for key in ("quote", "claim", "question")
        )
        if not all(
            isinstance(value, str) and value.strip()
            for value in (quote, claim, question)
        ):
            dropped += 1
            continue
        at = body.find(quote)
        priority = row.get("priority")
        if (
            at < 0
            or body.find(quote, at + 1) >= 0
            or priority not in ("high", "medium", "low")
        ):
            dropped += 1
            continue
        spans = document.spans(base + at, base + at + len(quote), "prose")
        if not spans["original"]:
            dropped += 1
            continue
        start = spans["original"][0]["chars"][0]
        end = spans["original"][-1]["chars"][1]
        unit = _unit_at(sentences, paragraph, start, end)
        claim_id = identifier(
            "claim", document.document_id, unit["id"], claim.casefold().strip()
        )
        if claim_id in seen:
            continue
        seen.add(claim_id)
        if row.get("basis") in _HIGH_BASES:
            priority = "high"
        record = {
            "id": claim_id,
            "document_id": document.document_id,
            "unit_id": unit["id"],
            "paragraph_id": paragraph["id"],
            "claim": claim,
            "question": question,
            "priority": priority,
            "priority_basis": row.get("basis"),
            "spans": spans,
            "quote": quote,
            "candidate_instance_ids": [],
            "finding_ids": [],
        }
        claims.append((record, unit))
    return claims, dropped


def _read_sources(ctx, source_ids, sources, cache, out):
    args, cfg = ctx["args"], ctx["cfg"]
    allowed = not getattr(args, "local_only", False) and (
        getattr(args, "allow_remote", False)
        or not (cfg.get("private") or not cfg.get("allow_remote", default=True))
    )
    lookup = cfg.get("checks", "citations", "research", default=False) and allowed
    unreviewed = cfg.get("checks", "citations", "include_unreviewed", default=False)
    for source_id in source_ids:
        source = sources[source_id]
        if source_id in cache:
            result, _ = cache[source_id]
            if result.source:
                _pin_source(source, result.source)
            continue
        receipt_id = identifier("citation-lookup", ctx["run_id"], source_id)
        result = citation_resolver.retrieve(
            source, enabled=lookup, permit_unreviewed=unreviewed
        )
        cache[source_id] = (result, receipt_id)
        if result.source:
            _pin_source(source, result.source)
        out.emissions.receipts.append(
            {
                "id": receipt_id,
                "engine": "research-corpus",
                "version": "read-only-v1",
                "run_ids": [],
                "cost_usd": 0,
                "source_id": source_id,
                "state": "unavailable"
                if result.state == "unavailable"
                else "partial"
                if result.state == "unverified"
                else "ran",
                "retrieval_state": result.state,
                "fetched_version": source["version"],
                "effect": {
                    "class": "corpus-lookup",
                    "reads": ["research-corpus"] if result.accessed_corpus else [],
                    "writes": [],
                    "network": result.accessed_corpus,
                    "spend": False,
                    "text_leaves_machine": False,
                    "writes_user_files": False,
                },
            }
        )


def _pin_source(record, held):
    record.update(
        title=held.title,
        version=held.version,
        admission=held.admission,
        body_sha256=held.digest,
    )


def _verify_claim(ctx, document, paragraph, claim, source_ids, sources, cache, out):
    _read_sources(ctx, source_ids, sources, cache, out)
    passages = {}
    passages_chars = 0
    for source_id in source_ids:
        retrieval, _ = cache[source_id]
        if retrieval.source is not None:
            passage = citation_resolver.relevant_passage(
                retrieval.source, claim["claim"]
            )
            if passage and passages_chars + len(passage[1]) <= 30_000:
                passages[source_id] = passage
                passages_chars += len(passage[1])
    response = None
    answers = {}
    if passages:
        response, _, _ = _call(
            ctx,
            document,
            paragraph,
            "citation-verify",
            {
                "claim": claim["claim"],
                "sources": [
                    {
                        "source_id": source_id,
                        "passage": body,
                        "whole_source": len(body)
                        == len(cache[source_id][0].source.body),
                    }
                    for source_id, (_, body) in passages.items()
                ],
            },
        )
        verdicts = (
            response.payload.get("verdicts")
            if isinstance(response.payload, dict)
            else None
        )
        if isinstance(verdicts, list):
            for row in verdicts:
                if isinstance(row, dict) and isinstance(row.get("source_id"), str):
                    key = row["source_id"]
                    answers[key] = row if key not in answers else None
    records = [
        citation_resolver.source_verdict(
            sources[source_id],
            cache[source_id][0],
            answers.get(source_id),
            passages.get(source_id),
        )
        | {"claim_id": claim["id"]}
        for source_id in source_ids
    ]
    return response, records


def _paragraph_coverage(unit, anchors, verdicts):
    supported = {row["source_id"] for row in verdicts if row["verdict"] == "supported"}
    direct = {
        source
        for anchor in anchors
        if anchor["unit_id"] == unit["id"]
        for source in anchor["source_ids"]
    }
    if supported & direct:
        return "direct"
    if supported:
        return "elsewhere"
    if any(row["verdict"] == "partial" for row in verdicts):
        return "partial"
    if any(row["verdict"] in {"unverified", "not_held"} for row in verdicts):
        return "unknown"
    if anchors and not verdicts:
        return "unknown"
    return "none"


def _claim_signals(
    ctx,
    document,
    paragraph,
    unit,
    claim,
    anchors,
    records,
    nomination,
    verification,
    adjudication,
    producer,
    active,
):
    claim_id = claim["id"]
    coverage = claim["paragraph_coverage"]
    evidence = {
        "quote": claim["quote"],
        "spans": claim["spans"],
        "document_id": document.document_id,
    }
    signals = []
    for key in (NEEDS, VERIFY):
        if key not in active:
            continue
        is_gap = key == NEEDS
        if is_gap:
            signals.append(
                _signal(
                    ctx,
                    document,
                    unit,
                    key,
                    "atomic-claim-nomination",
                    nomination.receipt["id"],
                    served_model_group(nomination.receipt),
                    "supports" if claim["priority"] != "low" else "abstains",
                    evidence=[evidence],
                    proposition=claim_id,
                    reason="generic Low is excluded"
                    if claim["priority"] == "low"
                    else "",
                )
            )
            verdict = {
                "direct": "rejects",
                "elsewhere": "rejects",
                "none": "supports",
                "unknown": "unavailable",
                "partial": "abstains",
            }[coverage]
            paragraph_evidence = {
                "document_id": document.document_id,
                "spans": paragraph["spans"],
            }
            signals.append(
                _signal(
                    ctx,
                    document,
                    unit,
                    key,
                    "paragraph-source-coverage",
                    producer,
                    "citation-parser",
                    verdict,
                    evidence=[paragraph_evidence],
                    proposition=claim_id,
                    reason=f"paragraph coverage: {coverage}",
                )
            )
            if adjudication is not None:
                response = (
                    adjudication.payload
                    if isinstance(adjudication.payload, dict)
                    else {}
                )
                decision = response.get("decision")
                verdict = {
                    "needed": "supports",
                    "covered": "rejects",
                    "unnecessary": "rejects",
                    "uncertain": "abstains",
                }.get(decision, "abstains")
                if adjudication.state != "ran":
                    verdict = "unavailable"
                if response.get("quote") != claim["quote"] or not isinstance(
                    response.get("reason"), str
                ):
                    verdict = (
                        "abstains" if adjudication.state == "ran" else "unavailable"
                    )
                signals.append(
                    _signal(
                        ctx,
                        document,
                        unit,
                        key,
                        "gap-adjudication",
                        adjudication.receipt["id"],
                        served_model_group(adjudication.receipt),
                        verdict,
                        evidence=[evidence],
                        proposition=claim_id,
                        reason=response.get("reason") or adjudication.reason,
                    )
                )
        elif not records and anchors:
            signals.append(
                _signal(
                    ctx,
                    document,
                    unit,
                    key,
                    "source-comparison",
                    producer,
                    "source-retrieval",
                    "unavailable",
                    proposition=claim_id,
                    reason="citation has no resolved source",
                )
            )
        if not records:
            continue
        for record in records:
            state = record["verdict"]
            verdict = {
                "supported": "rejects",
                "partial": "abstains",
                "conflict": "supports",
                "unverified": "unavailable",
                "not_held": "unavailable",
                "unsupported": "supports",
            }[state]
            if is_gap and verdict == "supports":
                verdict = "abstains"  # disagreement with one source cannot prove a citation gap
            source_evidence = (
                [
                    {
                        "source_id": record["source_id"],
                        "locator": record["locator"],
                        "quote": record["quote"],
                    }
                ]
                if record["locator"]
                else []
            )
            proposition = (
                claim_id
                if is_gap
                else identifier("comparison", claim_id, record["source_id"])
            )
            signal = _signal(
                ctx,
                document,
                unit,
                key,
                f"source-comparison-{record['source_id']}",
                verification.receipt["id"] if verification else producer,
                served_model_group(verification.receipt)
                if verification and record["locator"]
                else "source-retrieval",
                verdict,
                evidence=source_evidence,
                proposition=proposition,
                reason=record["note"],
            )
            signals.append(signal)
            if not is_gap:
                record.update(
                    _decision(ctx, document, unit, key, proposition, [signal])
                )
    if NEEDS in active:
        claim.update(_decision(ctx, document, unit, NEEDS, claim_id, signals))
    return signals


def _semantic_capture(ctx, document, paragraphs, active, out, corpus, producer, cache):
    claims, verdicts = [], []
    completed = {key: 0 for key in active}
    states = {key: [] for key in active}
    instances, sources, _, sentences = corpus
    by_paragraph = defaultdict(list)
    for anchor in instances:
        by_paragraph[anchor["paragraph_id"]].append(anchor)
    for paragraph, nomination, body, base in _nominations(ctx, document, paragraphs):
        anchors = by_paragraph[paragraph["id"]]
        if nomination is None:
            for key in active:
                states[key].append("parked")
                for unit in sentences[paragraph["id"]] or [paragraph]:
                    out.emissions.signals.append(
                        _signal(
                            ctx,
                            document,
                            unit,
                            key,
                            "atomic-claim-nomination",
                            producer,
                            "citation-parser",
                            "unavailable",
                            reason="complete paragraph exceeds model input budget",
                        )
                    )
            continue
        if nomination.state != "ran":
            for key in active:
                states[key].append(nomination.state)
                for unit in sentences[paragraph["id"]] or [paragraph]:
                    out.emissions.signals.append(
                        _signal(
                            ctx,
                            document,
                            unit,
                            key,
                            "atomic-claim-nomination",
                            nomination.receipt["id"],
                            served_model_group(nomination.receipt),
                            "unavailable",
                            reason=nomination.reason,
                        )
                    )
            continue
        nominations, dropped = _anchored_claims(
            document,
            sentences[paragraph["id"]],
            paragraph,
            nomination,
            body,
            base,
        )
        paragraph_state = {key: "partial" if dropped else "ran" for key in active}
        if dropped is None:
            paragraph_state = dict.fromkeys(active, "failed")
        nominated_units = {unit["id"] for _, unit in nominations}
        for key in active:
            for unit in sentences[paragraph["id"]]:
                if unit["id"] not in nominated_units:
                    out.emissions.signals.append(
                        _signal(
                            ctx,
                            document,
                            unit,
                            key,
                            "atomic-claim-nomination",
                            nomination.receipt["id"],
                            served_model_group(nomination.receipt),
                            "rejects" if paragraph_state[key] == "ran" else "abstains",
                            reason="no anchored atomic proposition accepted",
                        )
                    )
        source_ids = list(
            dict.fromkeys(
                source_id for anchor in anchors for source_id in anchor["source_ids"]
            )
        )
        for claim, unit in nominations:
            verification, records = _verify_claim(
                ctx,
                document,
                paragraph,
                claim,
                source_ids,
                sources,
                cache,
                out,
            )
            coverage = _paragraph_coverage(unit, anchors, records)
            claim["candidate_instance_ids"] = [anchor["id"] for anchor in anchors]
            claim["paragraph_coverage"] = coverage
            eligible = (
                NEEDS in active
                and coverage in {"none", "partial"}
                and claim["priority"] != "low"
            )
            adjudication = None
            if eligible:
                adjudication, _, _ = _call(
                    ctx,
                    document,
                    paragraph,
                    "citation-gap",
                    {
                        "atomic_claim": claim["claim"],
                        "quote": claim["quote"],
                        "question": claim["question"],
                        "paragraph_citations": [
                            {
                                "source_id": row["source_id"],
                                "verdict": row["verdict"],
                                "quote": row["quote"],
                                "qualification": row["note"],
                            }
                            for row in records
                        ],
                    },
                )
                if adjudication.state != "ran":
                    paragraph_state[NEEDS] = "partial"
            if NEEDS in active and coverage in {"unknown", "partial"}:
                paragraph_state[NEEDS] = "partial"
            if VERIFY in active and any(
                row["verdict"] in {"unverified", "not_held"} for row in records
            ):
                paragraph_state[VERIFY] = "partial"
            if VERIFY in active and anchors and not records:
                paragraph_state[VERIFY] = "partial"
            out.emissions.signals.extend(
                _claim_signals(
                    ctx,
                    document,
                    paragraph,
                    unit,
                    claim,
                    anchors,
                    records,
                    nomination,
                    verification,
                    adjudication,
                    producer,
                    active,
                )
            )
            claim["display_eligible"] = (
                eligible and claim["gate"]["disposition"] == "reportable"
            )
            claims.append(claim)
            verdicts.extend(records)
        for key, state in paragraph_state.items():
            completed[key] += state == "ran"
            states[key].append(state)
    return claims, verdicts, completed, states


class Citations(Engine):
    check = "citations"
    engine = "citations"
    summary = "citation format, legal locators, and paragraph-scoped citation evidence"

    def availability(self, ctx):
        if "document_maps" not in ctx:
            return Availability(False, reason="citation evidence requires --emit")
        return Availability(True, version="1.0.0")

    def run(self, docs, ctx, out):
        active = set(ctx.get("only_keys") or KEYS) & set(KEYS)
        if not active:
            out.checked_chars = out.total_chars
            return
        cfg = ctx["cfg"]
        style = cfg.get("checks", "citations", "style")
        placement = cfg.get("checks", "citations", "placement", default="anywhere")
        style_source = (
            "config:checks.citations.style"
            if isinstance(style, str) and style in _STYLES
            else None
        )
        if style_source is None:
            style = None
        producer = f"citation-parser-{ctx['run_id']}"
        observation = {
            "style": style,
            "style_source": style_source,
            "instances": [],
            "claims": [],
            "sources": [],
            "verdicts": [],
        }
        if style_source is None:
            observation["style_reason"] = "citation house style is unconfirmed"
        for key in KEYS:
            if key in active:
                out.emissions.catalogue[key] = _catalogue(key)
        total_paragraphs, completed = 0, dict.fromkeys(active, 0)
        states = {key: [] for key in active}
        retrieved = {}
        for doc in docs:
            document = ctx["document_maps"][doc.path]
            corpus = _locally_parsed(ctx, document, active, style, placement, producer)
            instances, sources, signals, _ = corpus
            out.emissions.signals.extend(signals)
            observation["instances"].extend(instances)
            paragraphs = citation_paragraphs(document)
            total_paragraphs += len(paragraphs)
            if LEGAL in active or (FORMAT in active and style is not None):
                out.checked_chars += doc.prose_chars()
            for key in active & _LOCAL:
                state = "unavailable" if key == FORMAT and style is None else "ran"
                completed[key] += len(paragraphs) if state == "ran" else 0
                states[key].append(state)
            semantic = active - _LOCAL
            if semantic:
                claims, verdicts, done, results = _semantic_capture(
                    ctx,
                    document,
                    paragraphs,
                    semantic,
                    out,
                    corpus,
                    producer,
                    retrieved,
                )
                observation["claims"].extend(claims)
                observation["verdicts"].extend(verdicts)
                for key in semantic:
                    completed[key] += done[key]
                    states[key].extend(results[key])
            observation["sources"].extend(sources.values())

        observation["operations"] = {}
        for key in KEYS:
            if key not in active:
                continue
            key_states = set(states[key])
            state = (
                "ran"
                if not key_states
                else next(iter(key_states))
                if len(key_states) == 1
                else "partial"
            )
            out.emissions.key_states[key] = state
            observation["operations"][key] = {
                "state": state,
                "coverage": {
                    "checked": completed[key],
                    "eligible": total_paragraphs,
                    "unit": "paragraphs",
                },
            }
        unique = {source["id"]: source for source in observation["sources"]}
        observation["sources"] = list(unique.values())
        observed = set(out.emissions.key_states.values())
        state = next(iter(observed)) if len(observed) == 1 else "partial"
        observation["state"] = state
        observation["coverage"] = {
            "checked": sum(completed.values()),
            "eligible": total_paragraphs * len(active),
            "unit": "paragraph-operations",
        }
        if state != "ran":
            out.status = state
            out.reason = observation["reason"] = (
                "one or more citation operations have incomplete evidence"
            )
        else:
            out.checked_chars = out.total_chars
        out.emissions.receipts.append(
            {
                "id": producer,
                "engine": "citation-parser",
                "version": "1.0.0",
                "run_ids": [],
                "cost_usd": 0,
                "coverage": {
                    "checked": total_paragraphs,
                    "eligible": total_paragraphs,
                    "unit": "paragraphs",
                },
                "effect": {
                    "class": "local",
                    "reads": ["captured-document"],
                    "writes": [],
                    "network": False,
                    "spend": False,
                    "text_leaves_machine": False,
                    "writes_user_files": False,
                },
            }
        )
        out.emissions.observations["citations"] = observation
