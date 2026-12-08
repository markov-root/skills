"""Count-only style observations and evidence-gated editorial candidates."""

from __future__ import annotations

import json
import re
from collections import Counter

from ..signal_gate import UNVERIFIED_MODEL_GROUP, evidence_id, served_model_group
from .base import Availability, Engine
from .editorial_evidence import (
    Capture,
    aliases,
    bounds,
    evidence_at,
    locate_quote,
    measurements,
    review,
    selected_chunks,
    parallel_results,
)
from .quality_policy import (
    CONSTRUCTIONS,
    HELD,
    LOCAL_SCREENS,
    MODEL_KEYS,
    POLICIES,
    QUALITY_CATALOGUE,
    SELECTOR_ONLY,
)
from .quality_rules import (
    COUNT_KEYS,
    Screen,
    acronym_screens,
    long_screen,
    mask,
    near_pairs,
    number_screen,
    construction_screen,
    has_literal_destination,
    placeholders,
    reference_screen,
    style_counts,
    typed_placeholder,
)

LOCAL = "quality-local"
VERSION = "1.0.0"


def _evidence(capture, unit, spans):
    start, _ = bounds(unit)
    return [evidence_at(capture.document_map, start + a, start + b) for a, b in spans]


def _counts(capture, unit, text, previous, keys):
    counts = style_counts(text, previous[1] if previous else None)
    for key in keys:
        spans = counts[key]
        evidence = _evidence(capture, unit, spans)
        if (
            previous
            and key in {"is_not_a_it_is_b_xsent", "contrastive_negation"}
            and counts["is_not_a_it_is_b_xsent"]
        ):
            evidence += _evidence(capture, previous[0], [(0, len(previous[1]))])
        observed = measurements([("occurrences", len(spans), "occurrence")])
        capture.signal(
            key,
            unit,
            "bounded-pattern",
            "local-count",
            "supports" if spans else "rejects",
            producer_id=LOCAL,
            evidence=evidence,
            observed=observed,
        )


def _placeholders(capture, unit, text):
    key = "placeholder"
    positions = placeholders(text)
    if not positions:
        for technique in ("literal-scan", "typed-placeholder"):
            capture.signal(
                key,
                unit,
                technique,
                technique,
                "rejects",
                producer_id=LOCAL,
                reason="No editorial placeholder syntax",
            )
        return
    for span in positions:
        evidence = _evidence(capture, unit, [span])[0]
        quote = evidence["quote"]
        proposition = evidence_id("marker", *span)
        marker = typed_placeholder(quote)
        resolved = marker == "unresolved locator" and has_literal_destination(
            quote,
            capture.document_map.sections,
        )
        if not marker and re.fullmatch(
            r"(?:TODO|TBD|FIXME|TK|XXX)(?::.*)?", text.strip()
        ):
            marker = "standalone editorial marker"
        votes = [
            capture.signal(
                key,
                unit,
                "literal-scan",
                "literal-scan",
                "supports",
                producer_id=LOCAL,
                evidence=[evidence],
                proposition_id=proposition,
            ),
            capture.signal(
                key,
                unit,
                "typed-placeholder",
                "typed-placeholder",
                ("rejects" if resolved else "supports") if marker else "abstains",
                producer_id=LOCAL,
                evidence=[evidence],
                proposition_id=proposition,
                reason="Destination resolves to an actual heading"
                if resolved
                else ""
                if marker
                else "Bare token could be ordinary prose",
            ),
        ]
        capture.candidate(
            key,
            unit,
            QUALITY_CATALOGUE[key],
            POLICIES[key],
            votes,
            message=f"Resolve this {marker or 'possible placeholder'}.",
            evidence=evidence,
            proposition_id=proposition,
        )


def _config(capture, name, default):
    cfg = capture.ctx.get("cfg")
    return (
        cfg.get("checks", "quality", name, default=default)
        if cfg is not None
        else default
    )


def _local(capture, sentences, selected, active):
    document = capture.document_map
    all_units = {unit["id"]: unit for unit in (*document.sentences, *document.sections)}
    complete = (
        capture.doc.source == "file"
        and not capture.doc.line_offset
        and capture.doc.sel_start == 0
        and capture.doc.sel_end == len(capture.doc.text)
    )
    paragraphs = {unit["id"]: index for index, unit in enumerate(document.paragraphs)}
    # First-use status is computed on the complete ingested map. Only selected
    # units can emit evidence or participate in a remote projection.
    acronym = (
        acronym_screens(
            sentences,
            glossary=_config(capture, "glossary", ()),
            approved_expansions=_config(capture, "approved_expansions", {}),
            audience=_config(capture, "audience_acronyms", ()),
        )
        if "acronym_undefined" in active
        else {}
    )
    pairs = (
        near_pairs(
            [(unit, text) for unit, text in sentences if unit["id"] in selected],
            document.paragraphs,
        )
        if "near_duplicate" in active
        else {}
    )
    count_keys = [key for key in COUNT_KEYS if key in active]
    local = {}
    previous = None
    for unit, text in sentences:
        if unit["id"] not in selected:
            previous = None
            continue
        if previous and previous[0]["parent_id"] != unit["parent_id"]:
            previous = None
        if count_keys:
            _counts(capture, unit, text, previous, count_keys)
        if "placeholder" in active:
            _placeholders(capture, unit, text)
        for key in sorted(LOCAL_SCREENS & active):
            if key == "acronym_undefined":
                screen = acronym[unit["id"]]
            elif key == "long_sentence":
                original = document.unit_text(unit, "original")
                screen = long_screen(
                    text, bool(re.search(r"(?m)^\s*(?:[-*+] |\d+[.)] )", original))
                )
            elif key == "number_soup":
                screen = number_screen(text)
            elif key == "near_duplicate":
                screen = pairs.get(
                    unit["id"],
                    Screen("rejects", reason="No eligible similar earlier sentence"),
                )
            elif key in CONSTRUCTIONS:
                index = paragraphs[unit["parent_id"]]
                context = (
                    " ".join(
                        document.unit_text(paragraph)
                        for paragraph in document.paragraphs[
                            max(0, index - 1) : index + 1
                        ]
                    )
                    if key == "agentless_passive"
                    else ""
                )
                screen = construction_screen(key, text, context)
            else:
                screen = reference_screen(
                    text, document.sections, unit, complete_export=complete
                )
            evidence = _evidence(capture, unit, screen.spans)
            if screen.related and screen.related in all_units:
                linked = all_units[screen.related]
                # A located unit can support navigation without exposing a quoted excerpt.
                evidence.append(
                    {
                        "document_id": document.document_id,
                        "spans": linked["spans"],
                        "locator": linked["locator"],
                    }
                )
            observed = measurements(screen.measurements)
            if observed and not evidence:
                evidence = [{"measurement": measure} for measure in observed]
            local[(unit["id"], key)] = (
                capture.signal(
                    key,
                    unit,
                    "local-screen",
                    "local-screen",
                    screen.verdict,
                    producer_id=LOCAL,
                    evidence=evidence,
                    observed=observed,
                    reason=screen.reason,
                ),
                screen.related,
            )
        previous = (unit, text)
    return local


def _review_plan(document, sentences, keys, span):
    """Build opaque references to measured units within this exact excerpt."""
    allowed = {unit["id"]: unit for unit in sentences}
    if "paragraph_main_point" in keys:
        for unit in document.units("paragraph"):
            a, b = bounds(unit)
            if (
                span
                and span[0] <= a < b <= span[1]
                and set(unit["sentence_ids"]) <= allowed.keys()
            ):
                allowed[unit["id"]] = unit
    requested = {
        (unit_id, key)
        for unit_id, unit in allowed.items()
        for key in keys
        if QUALITY_CATALOGUE[key]["unit"] == unit["kind"]
    }
    return allowed, requested


def _judgments(result, requested):
    if not result or result.state != "ran" or not isinstance(result.payload, dict):
        return {}
    rows = {}
    duplicates = set()
    for row in result.payload.get("judgments", []):
        pair = tuple(row.get(field) for field in ("unit_id", "key"))
        if pair in requested:
            if pair in rows:
                duplicates.add(pair)
            rows[pair] = row
    ordered = sorted(requested)
    compact_rejects = result.payload.get("rejected", [])
    if isinstance(compact_rejects, list):
        for index in compact_rejects:
            if type(index) is not int or not 0 <= index < len(ordered):
                continue
            pair = ordered[index]
            if pair in rows:
                duplicates.add(pair)
            else:
                rows[pair] = {
                    "verdict": "rejects",
                    "reason": "Model explicitly rejected the requested pair",
                }
    return {pair: row for pair, row in rows.items() if pair not in duplicates}


def _editorial_vote(capture, unit, key, result, row, eligible, related, local_vote):
    evidence = []
    if not result or result.state != "ran":
        verdict = "unavailable"
        reason = (
            result.reason
            if result
            else "No editorial model configured or excerpt exceeds the projection bound"
        )
    elif not row:
        verdict, reason = (
            "abstains",
            "No unique judgment returned for the requested unit",
        )
    else:
        verdict = row["verdict"]
        reason = row["reason"].strip()[:500]
        if verdict == "supports":
            evidence = _validate_judgment(
                capture, key, unit, row, eligible, related, local_vote
            )
            if not evidence or not reason:
                evidence = []
                verdict, reason = (
                    "abstains",
                    "Positive judgment lacked exact or distinct in-scope evidence",
                )
    return capture.signal(
        key,
        unit,
        "editorial-review",
        served_model_group(result.receipt if result else {}),
        verdict,
        producer_id=result.receipt["id"] if result else LOCAL,
        evidence=evidence,
        reason=reason,
    )


def _review_votes(capture, requested, eligible, results, local):
    reviewed = [(result, _judgments(result, requested)) for result in results or [None]]
    stats = Counter()
    for unit_id, key in sorted(requested):
        unit = eligible[unit_id]
        local_vote, related = local.get((unit_id, key), (None, None))
        model_votes = [
            _editorial_vote(
                capture,
                unit,
                key,
                result,
                rows.get((unit_id, key)),
                eligible,
                related,
                local_vote,
            )
            for result, rows in reviewed
        ]
        for vote in model_votes:
            stats[key, vote["verdict"]] += 1
        votes = [local_vote, *model_votes] if local_vote else model_votes
        support = next(
            (
                vote
                for vote in model_votes
                if vote["verdict"] == "supports"
                and vote["independence_group"] != UNVERIFIED_MODEL_GROUP
            ),
            local_vote,
        )
        if support and support["verdict"] == "supports":
            anchor = next(
                (item for item in support["evidence"] if "quote" in item), None
            )
            capture.candidate(
                key,
                unit,
                QUALITY_CATALOGUE[key],
                POLICIES[key],
                votes,
                message=support.get("reason", QUALITY_CATALOGUE[key]["definition"])
                if support is not local_vote
                else QUALITY_CATALOGUE[key]["definition"],
                evidence=anchor,
                observed=local_vote.get("measurements", ()) if local_vote else (),
            )
    return stats


def _validate_judgment(capture, key, unit, row, eligible, related, local_vote):
    document = capture.document_map
    quote = locate_quote(document, unit, row["quote"])
    if quote is None:
        return []
    evidence = [quote]
    if key == "acronym_undefined" and local_vote:
        a, b = bounds(unit)
        q_start, q_end = quote["spans"]["prose"][0]["chars"]
        if not a <= q_start < q_end <= b or not any(
            x >= q_start and y <= q_end
            for event in local_vote["evidence"]
            for x, y in (s["chars"] for s in event.get("spans", {}).get("prose", []))
        ):
            return []
    needs_related = key in {
        "near_duplicate",
        "term_drift",
        "paragraph_main_point",
        "repetition_run",
        "signpost_undelivered",
    }
    if needs_related or row["related_quote"]:
        other = eligible.get(row["related_unit_id"])
        if key == "near_duplicate" and row["related_unit_id"] != related:
            return []
        if (
            key == "paragraph_main_point"
            and other is not None
            and other["parent_id"] != unit["id"]
        ):
            return []
        anchor = locate_quote(document, other, row["related_quote"]) if other else None
        if anchor is None or anchor["spans"]["prose"] == quote["spans"]["prose"]:
            return []
        evidence.append(anchor)
    return evidence


def _model(capture, keys, local):
    if not keys:
        return Counter()
    document = capture.document_map
    configured = aliases(capture.ctx, "quality")
    stats = Counter()
    covered_paragraphs = set()

    def review_window(window):
        sentences, span = window
        eligible, requested = _review_plan(document, sentences, keys, span)
        results = []
        if configured and span and requested:
            metadata = {
                unit_id: [unit["kind"], *[p - span[0] for p in bounds(unit)]]
                for unit_id, unit in eligible.items()
            }
            definitions = {
                key: QUALITY_CATALOGUE[key]["definition"] for key in sorted(keys)
            }
            instructions = json.dumps(
                dict(
                    units=metadata,
                    definitions=definitions,
                    requests=sorted(requested),
                    left_boundary=(span[0] == 0 and not capture.doc.line_offset),
                    right_boundary=span[1] == len(document.views["prose"]),
                ),
                ensure_ascii=False,
            )
            results = [
                review(
                    capture,
                    span,
                    "quality-review",
                    alias,
                    "quality-review",
                    instructions,
                )
                for alias in configured[:2]
            ]
        return eligible, requested, results

    windows = selected_chunks(document, max_sentences=12)
    for eligible, requested, results in parallel_results(
        capture.ctx, review_window, windows
    ):
        covered_paragraphs.update(
            unit["id"] for unit in eligible.values() if unit["kind"] == "paragraph"
        )
        stats.update(_review_votes(capture, requested, eligible, results, local))
    if "paragraph_main_point" in keys:
        for unit in document.units("paragraph"):
            if unit["id"] not in covered_paragraphs:
                capture.signal(
                    "paragraph_main_point",
                    unit,
                    "editorial-review",
                    UNVERIFIED_MODEL_GROUP,
                    "unavailable",
                    producer_id=LOCAL,
                    reason="Complete paragraph did not fit in one selected excerpt",
                )
                stats["paragraph_main_point", "unavailable"] += 1
    return stats


class Quality(Engine):
    check = "quality"
    engine = "quality-signals"
    summary = "Style counts and independently gated editorial checks"

    def availability(self, ctx):
        return Availability(True, VERSION)

    def canary(self, ctx):
        counts = style_counts("The plan requires seals, not locks.")
        return len(
            counts["contrast_comma_negative"]
        ) == 1, "One aligned negative alternative"

    def run(self, docs, ctx, out):
        catalogue_keys = set(QUALITY_CATALOGUE) & (
            ctx["only_keys"] or set(QUALITY_CATALOGUE)
        )
        out.emissions.catalogue.update(
            {key: QUALITY_CATALOGUE[key] for key in sorted(catalogue_keys)}
        )
        deferred = HELD | (SELECTOR_ONLY - ctx["only_keys"])
        active = catalogue_keys - deferred
        stats = Counter()
        for doc in docs:
            document = ctx["document_maps"][doc.path]
            capture = Capture(self, doc, document, ctx, out)
            visible = mask(document.views["prose"])
            sentences = [
                (unit, visible[slice(*bounds(unit))])
                for unit in document.units("sentence", selected=False)
            ]
            selected = {unit["id"] for unit in document.units("sentence")}
            local = _local(capture, sentences, selected, active)
            stats.update(_model(capture, MODEL_KEYS & active, local))
            out.checked_chars += doc.prose_chars()
        if docs:
            capture.local_receipt(
                LOCAL, VERSION, sum(doc.prose_chars() for doc in docs)
            )
        for key in sorted(catalogue_keys):
            if key in deferred:
                state = "not_run"
            elif key not in MODEL_KEYS:
                state = "ran"
            else:
                seen = sum(
                    stats[key, vote] for vote in ("supports", "rejects", "abstains")
                )
                unavailable = stats[key, "unavailable"]
                if unavailable:
                    state = "partial" if seen or key in LOCAL_SCREENS else "unavailable"
                else:
                    state = "ran"
            out.emissions.key_states[key] = state
        if any(
            state in {"partial", "unavailable"}
            for state in out.emissions.key_states.values()
        ):
            any_completed = any(
                state in {"partial", "ran"}
                for state in out.emissions.key_states.values()
            )
            out.status = "partial" if any_completed else "unavailable"
            out.reason = (
                "Some requested editorial judgments have no available review evidence"
            )
