"""Verify and project cached detector windows onto the shared prose view."""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass

from .coordinates import Coordinates

_WORD = re.compile(r"\S+")
_VIEWS = ("original", "display", "prose")


def _hash(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Preparation:
    text: str
    view: str
    version: str
    # The canonical preparation is a single slice. The legacy one drops lines.
    mapping: tuple[tuple[int, int, int], ...]  # prepared start, end, view start

    def project(self, document, start, end):
        result = {view: [] for view in _VIEWS}
        for left, right, source in self.mapping:
            lo, hi = max(start, left), min(end, right)
            if lo >= hi:
                continue
            spans = document.spans(source + lo - left, source + hi - left, self.view)
            for view in _VIEWS:
                result[view].extend(spans.get(view, []))
        return {view: ranges for view, ranges in result.items() if ranges}


def canonical_preparation(doc, document):
    spans = document.spans(doc.sel_start, doc.sel_end).get("prose", [])
    text = document.views["prose"]
    start, end = (spans[0]["chars"][0], spans[-1]["chars"][1]) if spans else (0, 0)
    return Preparation(
        text[start:end], "prose", "document-map-v1", ((0, end - start, start),)
    )


def legacy_preparation(doc, pangram):
    """Recreate full-file prepared Markdown/plain requests made by the legacy command."""
    if doc.sel_start or doc.sel_end != len(doc.text) or doc.fmt == "tex":
        return None
    from .comments import COMMENT_REASONS
    from .textmap import HIDDEN

    if doc.tm.comments_hidden and any(
        seg.kind == HIDDEN
        and (
            seg.reason in COMMENT_REASONS
            or seg.reason in {"html-inline", "html-block"}
            and "<!--" in doc.text[seg.start : seg.end]
        )
        for seg in doc.tm.segments
    ):
        return None
    text, origins = pangram.prepare(doc.text)
    starts = [0]
    for line in doc.text.splitlines(keepends=True):
        starts.append(starts[-1] + len(line))
    mapping = []
    pos = 0
    kept_lines = text.split("\n") if origins else []
    for line, origin in zip(kept_lines, origins, strict=True):
        mapping.append((pos, pos + len(line), starts[origin - 1]))
        pos += len(line) + 1
    return Preparation(text, "original", "legacy-pangram-v1", tuple(mapping))


def _verified_echo(submitted, echo):
    """Verify exact echo or whitespace-only normalization using ordered token boundaries."""
    if submitted == echo:
        return None
    sent = list(_WORD.finditer(submitted))
    returned = list(_WORD.finditer(echo))
    if [m.group() for m in sent] != [m.group() for m in returned]:
        raise ValueError("provider echo changes non-whitespace content")
    # A boundary inside a collapsed whitespace run has no unique source position.
    mapping = {}
    for original, normalized in zip(sent, returned):
        for delta in range(len(original.group()) + 1):
            mapping[normalized.start() + delta] = original.start() + delta
    mapping.setdefault(0, 0)
    mapping.setdefault(len(echo), len(submitted))
    return mapping


def _range_overlap(left, right):
    return max(0, min(left[1], right[1]) - max(left[0], right[0]))


def _word_ownership(words, ranges):
    """Maximal character overlap wins, with earliest provider window breaking ties."""
    covered = []
    owners = {}
    for index, window in enumerate(ranges):
        seen = set()
        for word_index, word in enumerate(words):
            weight = sum(_range_overlap(word, span) for span in window)
            if weight:
                seen.add(word_index)
                if weight > owners.get(word_index, (0, 0))[0]:
                    owners[word_index] = (weight, index)
        covered.append(seen)
    return covered, {word: index for word, (_, index) in owners.items()}


def _overlap_rows(document, window, covered, owned, words):
    rows = []
    for sentence in document.units("sentence"):
        ranges = sentence["spans"].get("prose", [])
        intersections = []
        for span in ranges:
            start, end = span["chars"]
            for left, right in window:
                lo, hi = max(start, left), min(end, right)
                if lo < hi:
                    intersections.append((lo, hi))
        if not intersections:
            continue
        overlap = {view: [] for view in _VIEWS}
        for start, end in intersections:
            for view, spans in document.spans(start, end, "prose").items():
                overlap[view].extend(spans)
        sentence_words = {
            index
            for index in covered
            if any(_range_overlap(words[index], span["chars"]) for span in ranges)
        }
        rows.append(
            {
                "sentence_id": sentence["id"],
                "spans": {view: spans for view, spans in overlap.items() if spans},
                "covered_words": len(sentence_words),
                "owned_words": len(sentence_words & owned),
            }
        )
    return rows


def project_detection(doc, document, preparation, response, record):
    """Keep provider measurements even when the response cannot be anchored."""
    request_hash = _hash(preparation.text)
    echo = response.get("text")
    echo_coordinates = Coordinates(echo) if isinstance(echo, str) else None
    submitted_coordinates = Coordinates(preparation.text)
    echo_hash = _hash(echo) if isinstance(echo, str) else None
    has_echo = echo_coordinates is not None
    window_text = echo if has_echo else preparation.text
    echo_coordinates = echo_coordinates or submitted_coordinates
    errors, windows, ranges, unlocated = [], [], [], []
    try:
        alignment = _verified_echo(preparation.text, echo) if has_echo else None
        echo_verified = True
    except ValueError as exc:
        errors.append(str(exc))
        echo_verified = False
        alignment = None

    for index, value in enumerate(response.get("windows") or []):
        if not isinstance(value, dict):
            errors.append(f"window {index + 1}: invalid object")
            continue
        label = value.get("label")
        score = value.get("ai_assistance_score")
        if type(score) not in (int, float) or not math.isfinite(score):
            score = None
        measurement = {
            "id": "pw_"
            + _hash(f"{document.document_id}\0{request_hash}\0{index}")[:16],
            "document_id": document.document_id,
            "label": label if isinstance(label, str) else "unknown",
            "score_kind": "ai_assistance_score",
            "score": score,
            "confidence_label": value.get("confidence")
            if isinstance(value.get("confidence"), str)
            else None,
            "source_spans": None,
            "overlaps": [],
        }
        provider_start, provider_end = value.get("start_index"), value.get("end_index")
        if (
            type(provider_start) is not int
            or type(provider_end) is not int
            or not 0 <= provider_start < provider_end <= len(window_text)
        ):
            errors.append(
                f"window {index + 1}: provider offsets unavailable or invalid"
            )
            unlocated.append(measurement)
            continue
        start, end = provider_start, provider_end
        coordinates = echo_coordinates
        if echo_verified and value.get("text") == window_text[start:end]:
            if alignment is not None:
                start, end = alignment.get(start), alignment.get(end)
            if start is not None and end is not None and start < end:
                measurement["source_spans"] = (
                    preparation.project(document, start, end) or None
                )
                coordinates = submitted_coordinates
        if measurement["source_spans"] is None:
            if not has_echo:
                # With no echo, mismatching offsets have no known coordinate basis.
                unlocated.append(measurement)
                errors.append(f"window {index + 1}: no exact request-slice match")
                continue
            start, end = provider_start, provider_end
            coordinates = echo_coordinates
            errors.append(f"window {index + 1}: source alignment unverified")
        measurement["provider_span"] = coordinates.span(start, end)
        measurement["provider_span_basis"] = (
            "submitted" if coordinates is submitted_coordinates else "provider_echo"
        )
        windows.append(measurement)
        ranges.append(
            [
                span["chars"]
                for span in (measurement["source_spans"] or {}).get("prose", [])
            ]
        )

    canonical = canonical_preparation(doc, document)
    lower, upper, source = canonical.mapping[0]
    words = [
        (source + word.start(), source + word.end())
        for word in _WORD.finditer(canonical.text, lower, upper)
    ]
    covered, owners = _word_ownership(words, ranges)
    totals = {}
    for index, window in enumerate(windows):
        owned = {word for word in covered[index] if owners[word] == index}
        window.update(
            covered_words=len(covered[index]),
            owned_words=len(owned),
            overlaps=_overlap_rows(
                document, ranges[index], covered[index], owned, words
            ),
        )
        if window["source_spans"] is not None:
            label = window["label"]
            totals[label] = totals.get(label, 0) + len(owned)

    if not windows:
        errors.append("provider returned no mappable window records")
    if len(owners) < len(words):
        errors.append(f"windows cover {len(owners)}/{len(words)} eligible words")
    eligible = len(words)
    observed = len(owners)
    state = "partial" if errors else "ran"
    producer_id = "pangram_" + _hash(document.document_id + request_hash)[:16]
    billed_words = response.get("billed_words")
    cost = response.get("cost_usd")
    provider_version = response.get("version") or record.get("version")
    record_id = record.get("id")
    run = {
        "document_id": document.document_id,
        "producer_id": producer_id,
        "request_sha256": request_hash,
        "echo_sha256": echo_hash,
        "offset_verification": "provider-echo"
        if has_echo
        else "verbatim-request-slices",
        "prepared_view": preparation.view,
        "preparation_version": preparation.version,
        "preparation_map": [
            {"prepared_chars": [start, end], "view_chars": [base, base + end - start]}
            for start, end, base in preparation.mapping
        ],
        "alignment": state,
        "authorship_provenance": record.get("provenance") or "unknown",
        "record_id": record_id,
        "billed_words": billed_words
        if type(billed_words) is int and billed_words >= 0
        else None,
        "provider_cost_usd": float(cost)
        if type(cost) in (int, float) and math.isfinite(cost)
        else None,
        "window_count": len(response.get("windows") or []),
        "covered_words": observed,
        "eligible_words": eligible,
        "largest_overlap_words": max(map(len, covered), default=0),
        "largest_window_pair_overlap_words": max(
            (
                len(left & right)
                for index, left in enumerate(covered)
                for right in covered[index + 1 :]
            ),
            default=0,
        ),
        "word_tokenizer": "unicode-whitespace-delimited-v1",
        "owned_words_by_label": totals,
        "shares_of_covered_words": {
            name: count / observed for name, count in totals.items()
        }
        if observed
        else {},
        "unlocated_windows": unlocated,
        "provider_measurements": {
            name: response[name]
            for name in ("fraction_ai", "fraction_ai_assisted", "fraction_human")
            if type(response.get(name)) in (int, float)
            and math.isfinite(response[name])
        },
        "cached": True,
    }
    if errors:
        run["reason"] = "; ".join(dict.fromkeys(errors))
    coverage = {"checked": observed, "eligible": eligible, "unit": "words"}
    receipt = {
        "id": producer_id,
        "engine": "pangram",
        "version": str(provider_version or "unknown"),
        "run_ids": [record_id] if isinstance(record_id, str) and record_id else [],
        "cost_usd": 0,
        "requested_model": record.get("model_requested"),
        "coverage": coverage,
        "effect": {
            "class": "cached-read",
            "reads": ["pangram-cache"],
            "writes": [],
            "network": False,
            "spend": False,
            "text_leaves_machine": False,
            "writes_user_files": False,
        },
    }
    return run, windows, receipt
