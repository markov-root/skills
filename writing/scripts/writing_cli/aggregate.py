"""Reconcile located evidence and selected prose across document scopes."""

from __future__ import annotations

import math
from collections import Counter, defaultdict

from .baseline import compare_reference
from .document_map import WORD_RE

TOKENIZER = "unicode-alphanumeric-internal-apostrophe-hyphen-v1"
PARAGRAPH_TIERS = ("truth", "clarity", "repetition", "ai_pattern")


def word_count(text):
    return sum(1 for _ in WORD_RE.finditer(text))


def _poisson_tail(mean, first, direction):
    """Sum a Poisson tail from its boundary, stopping beneath float precision."""
    if mean == 0:
        return float(first == 0)
    term = math.exp(first * math.log(mean) - mean - math.lgamma(first + 1))
    total = term
    k = first
    while term > total * 1e-16 and term:
        if direction == -1:
            if k == 0:
                break
            term *= k / mean
            k -= 1
        else:
            k += 1
            term *= mean / k
        total += term
    return total


def _bisect_probability(first, direction, low, high, probability):
    if direction == -1:
        while _poisson_tail(high, first, direction) > probability:
            high *= 2
    for _ in range(60):
        mean = (low + high) / 2
        tail = _poisson_tail(mean, first, direction)
        if (tail < probability) == (direction == 1):
            low = mean
        else:
            high = mean
    return (low + high) / 2


def garwood(count, level=0.95):
    """Invert the two Poisson tails for an exact confidence interval on the mean."""
    if isinstance(count, bool) or not isinstance(count, int) or count < 0:
        raise ValueError("count must be a nonnegative integer")
    if not 0 < level < 1:
        raise ValueError("level must be between zero and one")
    tail = (1 - level) / 2
    # At ordinary confidence levels the roots are on opposite sides of the mode.
    # Start the lower-tail inversion at zero for any requested level.
    lower = _bisect_probability(count, 1, 0, count, tail) if count else 0.0
    upper = _bisect_probability(count, -1, count, max(1, count * 2), tail)
    return lower, upper


def occurrence_rate(count, words):
    if count is None or count < 5 or not words:
        return None
    scale = 1000 / words
    low, high = garwood(count)
    return {
        "value": count * scale,
        "scale": 1000,
        "unit": "occurrence per 1000 prose words",
        "interval": {
            "method": "Garwood",
            "level": 0.95,
            "lower": low * scale,
            "upper": high * scale,
            "assumptions": "Poisson events at a constant rate per eligible prose word",
        },
    }


def _count_observations(signals):
    counts = defaultdict(dict)
    for signal in signals:
        if signal["verdict"] not in ("supports", "rejects"):
            continue
        for measure in signal.get("measurements", []):
            if (measure["metric"], measure["unit"]) != ("occurrences", "occurrence"):
                continue
            value = measure["value"]
            if value is None:
                continue
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError("occurrence measurements must be nonnegative integers")
            by_unit = counts[signal["key"]]
            unit = signal["unit_id"]
            if unit in by_unit and by_unit[unit] != value:
                raise ValueError(
                    f"conflicting occurrence counts for {signal['key']}/{unit}"
                )
            by_unit[unit] = value
    return counts


def _make_row(doc_id, scope_id, kind, rollup, key, state, covered, words, reference):
    count = sum(covered.values()) if covered is not None else None
    rate = occurrence_rate(count, words) if state == "ran" else None
    return {
        "document_id": doc_id,
        "unit_id": scope_id,
        "unit_kind": kind,
        "rollup": rollup,
        "key": key,
        "state": state,
        "distinct_affected": sum(n > 0 for n in covered.values())
        if covered is not None
        else None,
        "occurrences": count,
        "numerator": count,
        "numerator_unit": "occurrence",
        "denominator": words,
        "denominator_unit": "prose word",
        "rate": rate,
        "reference": compare_reference(
            reference,
            key,
            count if rate is not None else None,
            words,
            include_distribution=kind == "document",
        ),
    }


def selected_scopes(doc):
    """Use complete selected sentences, retaining containers that hold them."""
    by_kind = {
        kind: list(doc.units(kind, selected=False))
        for kind in ("section", "paragraph", "sentence")
    }
    selected_ids = {unit["id"] for kind in by_kind for unit in doc.units(kind)}
    parents = {
        unit["id"]: unit["parent_id"] for units in by_kind.values() for unit in units
    }
    selected = {
        unit["id"]: unit
        for units in by_kind.values()
        for unit in units
        if unit["id"] in selected_ids
    }
    scopes = defaultdict(list)
    for unit_id, unit in list(selected.items()):
        kind = unit["kind"]
        parent = parents[unit_id]
        direct = [unit_id] if kind in ("section", "paragraph") else []
        if kind == "sentence":
            direct.extend((parent, parents.get(parent)))
        if kind == "paragraph":
            direct.append(parent)
        for scope_id in direct:
            scopes[(scope_id, "direct")].append(unit_id)
        while parent is not None and parent in parents:
            scopes[(parent, "inclusive")].append(unit_id)
            parent = parents[parent]
        if kind == "section":
            scopes[(unit_id, "inclusive")].append(unit_id)
    for unit in by_kind["paragraph"]:
        scoped_units = scopes[(unit["id"], "inclusive")]
        if scoped_units or unit["id"] in selected:
            selected[unit["id"]] = unit
    by_kind = {
        kind: [
            unit
            for unit in units
            if unit["id"] in selected or scopes[(unit["id"], "inclusive")]
        ]
        for kind, units in by_kind.items()
    }
    return by_kind, selected, parents, scopes


def _document_rows(doc, catalogue, signals, findings, key_states, reference):
    doc_id = doc.document_id
    by_kind, selected, parents, scopes = selected_scopes(doc)
    words_by_sentence = {
        unit["id"]: word_count(doc.unit_text(unit)) for unit in by_kind["sentence"]
    }
    count_signals = _count_observations(signals)
    reportable = defaultdict(Counter)
    paragraph_findings = defaultdict(list)
    for finding in findings:
        emission = finding["emission"]
        key, unit_id = emission["key"], emission["unit_id"]
        entry = catalogue.get(key, {})
        if emission["gate"]["disposition"] != "reportable" or not entry.get("listed"):
            continue
        if unit_id != doc_id and unit_id not in selected:
            continue
        reportable[key][unit_id] += 1
        unit = selected.get(unit_id)
        if not unit or not entry.get("scored") or entry["group"] not in PARAGRAPH_TIERS:
            continue
        if unit["kind"] == "sentence":
            unit = selected.get(parents[unit_id])
        if unit and unit["kind"] == "paragraph":
            paragraph_findings[unit["id"]].append((finding["id"], entry["group"]))

    scopes_to_emit = [(doc_id, "document", "inclusive", [doc_id, *selected])]
    scopes_to_emit.extend(
        (unit["id"], kind, rollup, scopes[(unit["id"], rollup)])
        for kind, rollups in (
            ("section", ("direct", "inclusive")),
            ("paragraph", ("direct",)),
        )
        for unit in by_kind[kind]
        for rollup in rollups
    )
    occurrence_keys = [
        (key, entry)
        for key, entry in sorted(catalogue.items())
        if entry.get("group") != "reading"
    ]
    for scope_id, kind, rollup, members in scopes_to_emit:
        sentence_ids = [member for member in members if member in words_by_sentence]
        for key, entry in occurrence_keys:
            state = key_states.get(key, "not_run")
            covered, words = None, None
            if key in count_signals:
                measured = count_signals[key]
                covered = {
                    member: measured[member] for member in members if member in measured
                }
                if covered:
                    words = sum(words_by_sentence[member] for member in covered)
                    if state == "ran" and len(covered) < len(sentence_ids):
                        state = "partial"
                elif sentence_ids:
                    if state in ("ran", "partial"):
                        state = "unavailable"
                    covered = None
                elif state == "ran":
                    words = 0
            elif entry.get("listed"):
                found = reportable[key]
                if state == "ran":
                    covered = {
                        member: found[member] for member in members if member in found
                    }
                    words = sum(words_by_sentence[member] for member in sentence_ids)
                elif state == "partial":
                    covered = {
                        member: found[member] for member in members if member in found
                    } or None
            elif state == "ran":
                # A non-listing key needs measured zero or a typed positive count.
                state = "not_run"
            yield _make_row(
                doc_id, scope_id, kind, rollup, key, state, covered, words, reference
            )
    for para in by_kind["paragraph"]:
        items = paragraph_findings[para["id"]]
        if items:
            tiers = Counter(group for _, group in items)
            yield {
                "document_id": doc_id,
                "paragraph_id": para["id"],
                "tier_counts": [tiers[group] for group in PARAGRAPH_TIERS],
                "finding_ids": list(
                    dict.fromkeys(finding_id for finding_id, _ in items)
                ),
            }


def build_aggregates(
    document_maps, catalogue, signals, findings, key_states, reference=None
):
    """Build scoped counts and a stable, lexicographically tiered paragraph order."""
    by_doc_signals = defaultdict(list)
    by_doc_findings = defaultdict(list)
    for signal in signals:
        by_doc_signals[signal["document_id"]].append(signal)
    for finding in findings:
        if emission := finding.get("emission"):
            by_doc_findings[emission["document_id"]].append(finding)

    aggregates, paragraph_order = [], []
    for doc in document_maps:
        for record in _document_rows(
            doc,
            catalogue,
            by_doc_signals[doc.document_id],
            by_doc_findings[doc.document_id],
            key_states,
            reference,
        ):
            target = paragraph_order if "paragraph_id" in record else aggregates
            target.append(record)
    paragraph_order.sort(key=lambda row: tuple(-count for count in row["tier_counts"]))
    for rank, row in enumerate(paragraph_order, 1):
        row["rank"] = rank
    return aggregates, paragraph_order
