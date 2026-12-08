"""Join native proofing findings to the captured document revision."""

from __future__ import annotations

import hashlib

_CHECKS = frozenset({"grammar", "spelling", "copyedit", "links"})


def _unit_matches(document_map, start, end):
    """Return all intersecting units at the most specific mapped level."""
    for kind in ("sentence", "paragraph", "section"):
        matches = []
        for unit in document_map.units(kind):
            for span in unit["spans"].get("original", []):
                lo, hi = span["chars"]
                if lo <= start < hi if start == end else lo < end and start < hi:
                    matches.append(unit)
                    break
        if matches:
            return matches
    return []


def _link_label(document, start, end):
    """Locate a visible label when the finding's target is hidden in display."""
    opening = None
    for segment in document.doc.tm.segments:
        if segment.start > end:
            return None
        if segment.reason == "link-bracket":
            opening = segment.end
        elif segment.reason == "link-target" and opening is not None:
            if segment.start <= start and end <= segment.end:
                return opening, segment.start
            opening = None
    return None


def capture_language(
    findings, outcomes, document_maps, language, run_id, *, origin_inputs=None
):
    """Read final native findings; historical joins require their stored input hashes."""
    checks = [
        row
        for o in outcomes
        if (row := (o if isinstance(o, dict) else o.as_dict()))["check"] in _CHECKS
    ]
    if not checks:
        return {
            "state": "not_run",
            "reason": "no native language or link checks requested",
        }

    hashes = {
        path: hashlib.sha256(document.views["original"].encode("utf-8")).hexdigest()
        for path, document in document_maps.items()
    }
    origins = (
        None if origin_inputs is None else {row["path"]: row for row in origin_inputs}
    )
    joins, unmapped, finding_ids = [], [], []
    for finding in findings:
        row = finding if isinstance(finding, dict) else finding.as_dict()
        if row["check"] not in _CHECKS:
            continue
        path, finding_id = row["path"], row["id"]
        finding_ids.append(finding_id)
        document = document_maps.get(path)
        source = origins.get(path) if origins is not None else None
        if document is None or (
            origins is not None
            and (
                source is None
                or hashes[path] != source.get("sha256")
                or document.doc.line_offset != source.get("line_offset", 0)
            )
        ):
            unmapped.append(
                {"finding_id": finding_id, "reason": "origin revision mismatch"}
            )
            continue
        text = document.views["original"]
        start, end = row["offset"], row["offset"] + row["length"]
        if not (0 <= start <= end <= len(text) and text[start:end] == row["match"]):
            unmapped.append(
                {"finding_id": finding_id, "reason": "original span mismatch"}
            )
            continue
        units = _unit_matches(document, start, end)
        spans = document.spans(start, end)
        label = None
        if row["check"] == "links" and not spans["display"]:
            label = _link_label(document, start, end)
            if label and not units:
                units = _unit_matches(document, *label)
        if not units or not spans.get("original"):
            unmapped.append(
                {"finding_id": finding_id, "reason": "no selected captured unit"}
            )
            continue
        joined = {
            "finding_id": finding_id,
            "document_id": document.document_id,
            "input_sha256": hashes[path],
            "origin_run_id": run_id,
            "unit_ids": [unit["id"] for unit in units],
            "unit_kind": units[0]["kind"],
            "spans": spans,
        }
        if row["check"] == "links":
            joined["link_status"] = row["category"]
            if label:
                joined["link_label_spans"] = document.spans(*label)
        joins.append(joined)

    states = {row["status"] for row in checks}
    state = next(iter(states)) if len(states) == 1 else "partial"
    if unmapped:
        state = "partial"
    result = {
        "state": state,
        "coverage": {
            "checked": len(joins),
            "eligible": len(joins) + len(unmapped),
            "unit": "findings",
        },
        "finding_ids": list(dict.fromkeys(finding_ids)),
        "resolution": language,
        "origin_run_ids": [run_id],
        "input_hashes": {
            doc.document_id: hashes[path] for path, doc in document_maps.items()
        },
        "checks": [
            {
                field: row[field]
                for field in ("check", "status", "reason", "coverage", "offline")
                if field in row
            }
            for row in checks
        ],
        "joins": joins,
        "unmapped": unmapped,
    }
    if state != "ran":
        result["reason"] = (
            "one or more native checks or finding projections are incomplete"
        )
    return result
