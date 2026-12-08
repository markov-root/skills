"""Local reading estimates and separately calibrated, provisional features."""

from __future__ import annotations

import re
from bisect import bisect_left
from collections import Counter
from itertools import groupby
from statistics import median

from ..aggregate import TOKENIZER, WORD_RE, selected_scopes
from .base import Availability, Engine

DEFAULT_WPM = 238  # Brysbaert (2019), adult mean silent reading rate for non-fiction.
NUMBER = re.compile(r"(?<!\w)\d+(?:[.,:/\-]\d+)*(?!\w)")
MIN_RATED = 5
MIN_NORMS_COVERAGE = 0.75
AXES = {
    "effort": (
        "Median sentence length in selected paragraph prose (length proxy).",
        ("Very short", "Short", "Typical", "Long", "Very long"),
    ),
    "abstractness": (
        "Six minus the mean rating of rated lexical word occurrences.",
        ("Very concrete", "Concrete", "Mixed", "Abstract", "Highly abstract"),
    ),
    "interest": (
        "Reader willingness to continue for a specified reading task.",
        ("Low", "Limited", "Typical", "Engaging", "Highly engaging"),
    ),
}
INACTIVE_FEATURES = {
    "surprisal": (
        "Contextual language-model surprisal",
        "bit per word",
        "No approved model configured.",
    ),
    "embedding_similarity": (
        "Adjacent sentence embedding similarity",
        "cosine similarity",
        "No approved encoder configured.",
    ),
    "reader_interest": (
        "Target-reader willingness to continue",
        "ordinal level",
        "Human-rated holdout pending.",
    ),
}

READING_KEYS = {
    "reading_time": (
        "Reading estimate",
        "Selected prose words divided by assumed reading speed.",
    ),
    "length_distribution": (
        "Length distribution",
        "Per-unit histograms and length quantiles in prose words.",
    ),
    "number_density": (
        "Number density",
        "Isolated number tokens per 1,000 selected prose words.",
    ),
    "reading_effort": ("Reading effort proxy", AXES["effort"][0]),
    "reading_abstractness": ("Word abstractness proxy", AXES["abstractness"][0]),
    "reader_interest": ("Reader interest", AXES["interest"][0]),
}
AXIS_KEYS = {
    "effort": "reading_effort",
    "abstractness": "reading_abstractness",
    "interest": "reader_interest",
}
METRIC_KEYS = {
    "reading_minutes": "reading_time",
    "number_tokens": "number_density",
    "number_density": "number_density",
    "median_sentence_length": "reading_effort",
    "concreteness_mean": "reading_abstractness",
    "reader_interest": "reader_interest",
}
READING_CATALOGUE = {
    key: {
        "key": key,
        "group": "reading",
        "unit": "paragraph" if key in AXIS_KEYS.values() else "document",
        "label": label,
        "definition": formula,
        "why": None,
        "before": None,
        "after": None,
        "evidence_class": "unvalidated" if key in AXIS_KEYS.values() else "moderate",
        "evidence_refs": ["task:0095"] if key in AXIS_KEYS.values() else ["task:0094"],
        "scored": False,
        "listed": False,
        "default": True,
        "gate_policy_id": None,
        "threshold": None,
    }
    for key, (label, formula) in READING_KEYS.items()
}


def measurement(metric, value, unit):
    return {"metric": metric, "value": value, "unit": unit}


def _quantile(sorted_values, p):
    index = (len(sorted_values) - 1) * p
    left = int(index)
    return sorted_values[left] + (index - left) * (
        sorted_values[min(left + 1, len(sorted_values) - 1)] - sorted_values[left]
    )


def length_distribution(lengths):
    counts = Counter(lengths)
    values = sorted(lengths)
    quartiles = (
        [_quantile(values, p) for p in (0.25, 0.50, 0.75, 0.90)]
        if values
        else [None] * 4
    )
    q1, middle, q3, p90 = quartiles
    return {
        "count": len(values),
        "unit": "prose word",
        "histogram": [
            {"words": length, "units": counts[length]} for length in sorted(counts)
        ],
        "quantile_method": "linear interpolation at (n - 1) × p",
        "median": middle,
        "iqr": q3 - q1 if q1 is not None else None,
        "p90": p90,
    }


def _unit(doc_id, unit_id, kind, sentences, paragraph_lengths, wpm):
    sentence_lengths = [length for length, _ in sentences]
    words = sum(sentence_lengths)
    numbers = sum(count for _, count in sentences)
    return {
        "document_id": doc_id,
        "unit_id": unit_id,
        "unit_kind": kind,
        "state": "ran",
        "measurements": [
            measurement("prose_words", words, "prose word"),
            measurement("sentences", len(sentences), "sentence"),
            measurement("paragraphs", len(paragraph_lengths), "paragraph"),
            measurement("reading_minutes", words / wpm, "minute"),
            measurement("number_tokens", numbers, "number token"),
            measurement(
                "number_density",
                numbers * 1000 / words if words else None,
                "number token per 1000 prose words",
            ),
        ],
        "sentence_lengths": length_distribution(sentence_lengths),
        "paragraph_lengths": length_distribution(paragraph_lengths),
    }


def _coverage(checked, eligible, unit):
    return {"checked": checked, "eligible": eligible, "unit": unit}


def _features(paragraph_id, doc_id, tokens, lengths, norms):
    lexical = [
        token.casefold() for token in tokens if any(char.isalpha() for char in token)
    ]
    rated = (
        [norms.values[token] for token in lexical if token in norms.values]
        if norms
        else []
    )
    median_length = median(lengths) if lengths else None
    enough_norms = bool(
        lexical
        and len(rated) >= MIN_RATED
        and len(rated) / len(lexical) >= MIN_NORMS_COVERAGE
    )
    concreteness = sum(rated) / len(rated) if enough_norms else None
    coverage = (
        _coverage(len(rated), len(lexical), "lexical word occurrence")
        if norms
        else None
    )
    return {
        "document_id": doc_id,
        "paragraph_id": paragraph_id,
        "state": "partial",
        "measurements": [
            measurement("median_sentence_length", median_length, "prose word"),
            measurement("concreteness_mean", concreteness, "norm rating from 1 to 5"),
            *(
                measurement(key, None, unit)
                for key, (_, unit, _) in INACTIVE_FEATURES.items()
            ),
        ],
        "coverage": coverage,
        "index": None,
        "rank": None,
    }, {
        "effort": median_length,
        "abstractness": 6 - concreteness if concreteness is not None else None,
    }


def _bands(doc, levels, axes):
    """Emit maximal runs of three or more consecutively high provisional levels."""
    by_axis = {(entry["axis_id"], entry["unit_id"]): entry for entry in levels}
    for axis in axes:
        if axis["name"] == "interest":
            continue

        def band_group(paragraph):
            level = by_axis.get((axis["id"], paragraph["id"]), {})
            return paragraph["parent_id"], level.get("value") in (4, 5)

        for (section_id, high), paragraphs in groupby(doc.paragraphs, band_group):
            stretch = list(paragraphs)
            if not high or len(stretch) < 3:
                continue
            start = stretch[0]["spans"]["original"][0]["chars"][0]
            end = stretch[-1]["spans"]["original"][-1]["chars"][1]
            yield {
                "document_id": doc.document_id,
                "section_id": section_id,
                "axis_id": axis["id"],
                "rule_id": "three-consecutive-levels-4-or-5",
                "paragraph_ids": [p["id"] for p in stretch],
                "spans": doc.spans(start, end),
                "coverage": _coverage(len(stretch), len(stretch), "paragraph"),
                "evidence_ids": [],
            }


def build_reading_observations(
    document_maps, *, wpm=DEFAULT_WPM, norms=None, calibrations=None
):
    if type(wpm) is not int or wpm < 1:
        raise ValueError("words per minute must be a positive integer")
    calibrations = calibrations or {}
    active_calibrations = {}
    if "effort" in calibrations:
        active_calibrations["effort"] = calibrations["effort"]
    if norms and "abstractness" in calibrations:
        active_calibrations["abstractness"] = calibrations["abstractness"]
    axes = []
    for name, (formula, labels) in AXES.items():
        calibration = active_calibrations.get(name)
        axes.append(
            {
                "id": f"{name}-pilot-v1",
                "name": name,
                "unit": "paragraph",
                "state": "ran" if calibration else "unavailable",
                "validation": "unvalidated",
                "labels": list(labels),
                "cutoffs": list(calibration.cutoffs) if calibration else [],
                "reference_id": calibration.reference_id if calibration else None,
                "reference_sha256": calibration.sha256 if calibration else None,
                "formula": formula,
                "reason": None
                if calibration
                else (
                    "Human-rated holdout pending."
                    if name == "interest"
                    else "Frozen calibration unavailable."
                ),
            }
        )
    units, features, levels, bands = [], [], [], []
    for doc in document_maps:
        by_kind, selected, _, scopes = selected_scopes(doc)
        doc_id = doc.document_id
        prose_paragraphs = [
            paragraph
            for paragraph in by_kind["paragraph"]
            if paragraph.get("role", "prose") == "prose"
        ]
        prose_ids = {paragraph["id"] for paragraph in prose_paragraphs}
        tokens, sentences, paragraph_lengths = {}, {}, {}
        for sentence in by_kind["sentence"]:
            if sentence["parent_id"] not in prose_ids:
                continue
            text = doc.unit_text(sentence)
            sid = sentence["id"]
            tokens[sid] = WORD_RE.findall(text)
            sentences[sid] = (len(tokens[sid]), len(NUMBER.findall(text)))

        for paragraph in prose_paragraphs:
            pid = paragraph["id"]
            sids = [sid for sid in paragraph["sentence_ids"] if sid in sentences]
            lengths = [sentences[sid][0] for sid in sids]
            paragraph_lengths[pid] = sum(lengths)
            units.append(
                _unit(
                    doc_id,
                    pid,
                    "paragraph",
                    [sentences[sid] for sid in sids],
                    [sum(lengths)],
                    wpm,
                )
            )
            emitted, scores = _features(
                pid,
                doc_id,
                [token for sid in sids for token in tokens[sid]],
                lengths,
                norms,
            )
            features.append(emitted)
            complete_paragraph = len(sids) == len(paragraph["sentence_ids"])
            for axis in axes:
                score = scores.get(axis["name"]) if complete_paragraph else None
                value = (
                    1 + bisect_left(axis["cutoffs"], score)
                    if axis["cutoffs"] and score is not None
                    else None
                )
                levels.append(
                    {
                        "document_id": doc_id,
                        "unit_id": pid,
                        "axis_id": axis["id"],
                        "state": "ran" if value is not None else "unavailable",
                        "value": value,
                        "coverage": (
                            _coverage(
                                len(sids), len(paragraph["sentence_ids"]), "sentence"
                            )
                            if axis["name"] == "effort"
                            else emitted["coverage"]
                            if axis["name"] == "abstractness"
                            else None
                        ),
                        "evidence_ids": [],
                    }
                )

        for section in by_kind["section"]:
            sid = section["id"]
            # Inclusive section scopes can contain partially selected paragraphs.
            section_members = scopes[(sid, "inclusive")]
            section_sentences = [uid for uid in section_members if uid in sentences]
            section_paragraphs = dict.fromkeys(
                selected[uid]["parent_id"] for uid in section_sentences
            )
            units.append(
                _unit(
                    doc_id,
                    sid,
                    "section",
                    [sentences[uid] for uid in section_sentences],
                    [paragraph_lengths[uid] for uid in section_paragraphs],
                    wpm,
                )
            )

        units.append(
            _unit(
                doc_id,
                doc_id,
                "document",
                list(sentences.values()),
                list(paragraph_lengths.values()),
                wpm,
            )
        )
        bands.extend(
            _bands(doc, (row for row in levels if row["document_id"] == doc_id), axes)
        )

    return {
        "reading_map": {
            "state": "ran",
            "words_per_minute": wpm,
            "words_per_minute_basis": "Brysbaert 2019 adult silent non-fiction mean"
            if wpm == DEFAULT_WPM
            else "caller-supplied",
            "tokenizer": TOKENIZER,
            "number_tokenizer": "isolated Unicode digits with internal decimal, group, date or range separator",
            "population": "Complete selected sentences in prose paragraphs. Table, list and caption paragraphs are excluded. Section rows include descendant sections.",
            "units": units,
            "axes": axes,
            "levels": levels,
            "bands": bands,
        },
        "engagement": {
            "state": "partial",
            "reason": "Reader validation and optional model features are unavailable.",
            "profile": {
                "id": "reading-features-pilot",
                "version": "1.0.0",
                "audience_validation": "unvalidated",
                "eligibility": "Selected prose only; calibrated levels require a complete paragraph.",
                "formula": "Separate measured features. No composite index or rank.",
            },
            "ranked_count": 0,
            "features": [
                {
                    "key": "median_sentence_length",
                    "definition": AXES["effort"][0],
                    "unit": "prose word",
                    "state": "ran",
                    "reason": None,
                },
                {
                    "key": "concreteness_mean",
                    "definition": (
                        "Mean single-word ratings with at least five rated words and at least 75% token coverage."
                    ),
                    "unit": "norm rating from 1 to 5",
                    "state": "ran" if norms else "unavailable",
                    "reason": None
                    if norms
                    else "No admitted concreteness norms configured.",
                },
                *(
                    {
                        "key": key,
                        "definition": definition,
                        "unit": unit,
                        "state": "unavailable",
                        "reason": reason,
                    }
                    for key, (definition, unit, reason) in INACTIVE_FEATURES.items()
                ),
            ],
            "norms": norms.provenance if norms else None,
            "paragraphs": features,
        },
    }


def _select_observations(observations, keys):
    """Project a requested reading operation without changing its denominators."""
    reading = observations["reading_map"]
    for row in reading["units"]:
        row["measurements"] = [
            measure
            for measure in row["measurements"]
            if METRIC_KEYS.get(measure["metric"], "length_distribution") in keys
            or measure["metric"] == "prose_words"
        ]
        if "length_distribution" not in keys:
            del row["sentence_lengths"], row["paragraph_lengths"]
    reading["axes"] = [
        axis for axis in reading["axes"] if AXIS_KEYS[axis["name"]] in keys
    ]
    axis_ids = {axis["id"] for axis in reading["axes"]}
    for kind in ("levels", "bands"):
        reading[kind] = [row for row in reading[kind] if row["axis_id"] in axis_ids]
    engagement = observations["engagement"]
    axes_requested = set(AXIS_KEYS.values()) & keys
    if not axes_requested:
        observations["engagement"] = {
            "state": "not_run",
            "reason": "No engagement operation selected.",
        }
    elif keys != READING_CATALOGUE.keys():
        engagement["features"] = [
            row for row in engagement["features"] if METRIC_KEYS.get(row["key"]) in keys
        ]
        for row in engagement["paragraphs"]:
            row["measurements"] = [
                measure
                for measure in row["measurements"]
                if METRIC_KEYS.get(measure["metric"]) in keys
            ]
        if "reading_abstractness" not in keys:
            engagement["norms"] = None
            for row in engagement["paragraphs"]:
                row["coverage"] = None


class ReadingMap(Engine):
    check = "reading-map"
    engine = "reading-map"
    summary = "Reading-time, lengths, number density and provisional reading features"

    def availability(self, ctx):
        if "document_maps" not in ctx:
            return Availability(
                False, reason="reading-map requires the emissions document map"
            )
        return Availability(True, version="1")

    def run(self, docs, ctx, out):
        keys = set(READING_CATALOGUE) & (
            ctx.get("only_keys") or READING_CATALOGUE.keys()
        )
        cfg = ctx.get("cfg")
        configured_wpm = (
            cfg.get("checks", "reading-map", "words_per_minute", default=DEFAULT_WPM)
            if cfg
            else DEFAULT_WPM
        )
        norms = (
            ctx.get("concreteness_norms") if "reading_abstractness" in keys else None
        )
        observations = build_reading_observations(
            [ctx["document_maps"][doc.path] for doc in docs],
            wpm=ctx.get("reading_words_per_minute", configured_wpm),
            norms=norms,
            calibrations=ctx.get("reading_calibrations"),
        )
        if keys != READING_CATALOGUE.keys():
            _select_observations(observations, keys)
        out.emissions.observations.update(observations)
        out.emissions.catalogue.update(
            {key: READING_CATALOGUE[key] for key in sorted(keys)}
        )
        states = dict.fromkeys(keys, "ran")
        if "reading_abstractness" in keys and norms is None:
            states["reading_abstractness"] = "unavailable"
        if "reader_interest" in keys:
            states["reader_interest"] = "unavailable"
        out.emissions.key_states.update(states)
        unavailable = [key for key, state in states.items() if state == "unavailable"]
        if ctx.get("only_keys") and unavailable:
            out.status = "partial"
            out.reason = "Requested reading measurements unavailable: " + ", ".join(
                sorted(unavailable)
            )
        out.checked_chars = sum(doc.prose_chars() for doc in docs)
