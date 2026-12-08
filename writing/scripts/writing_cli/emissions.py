"""Composition, integrity checks and read projections for ADR 0011."""

from __future__ import annotations

import json
import re
from collections import Counter
from hashlib import sha256
from pathlib import Path

from .contract import INTEGRITY, STATUS_BY_CODE, SUCCESS_CODES, USAGE, CliError
from .coordinates import Coordinates
from .signal_gate import supporting_groups

SCHEMA_VERSION = "1.1.0"
PROFILE = "analytical"
SCHEMA_DIR = Path(__file__).parent / "schemas" / "emissions" / "v1"
RECORD_TYPES = (
    "header",
    "document",
    "section",
    "paragraph",
    "sentence",
    "catalogue",
    "signal",
    "finding",
    "aggregate",
    "observation",
    "provenance",
    "footer",
)
DOMAINS = ("pangram", "citations", "language", "reading_map", "engagement")


def compact(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def digest(value) -> str:
    return sha256(compact(value).encode("utf-8")).hexdigest()


def schema_inventory() -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "profile": PROFILE,
        "schemas": {
            path.name: {
                "id": json.loads(path.read_text(encoding="utf-8"))["$id"],
                "path": str(path),
            }
            for path in sorted(SCHEMA_DIR.glob("*.json"))
        },
        "record_types": list(RECORD_TYPES),
    }


def _require(condition, detail):
    if not condition:
        raise CliError(INTEGRITY, detail, "emissions-integrity")


SOURCE_CATALOGUE = {
    "sources": {
        "key": "sources",
        "group": "truth",
        "unit": "paragraph",
        "label": "Unresolved source marker",
        "definition": "Literal source-wall marker in the draft.",
        "why": "The author marked a source as missing.",
        "before": None,
        "after": None,
        "evidence_class": "strong",
        "evidence_refs": ["writing source wall"],
        "scored": True,
        "listed": True,
        "default": True,
        "gate_policy_id": "source-wall-v1",
        "threshold": None,
    },
}


def _source_wall(ctx, outcomes, findings):
    """Expose the existing literal source-wall rule through the typed finding surface."""
    row = next((outcome for outcome in outcomes if outcome.check == "sources"), None)
    if row is None:
        return [], []
    signals = []
    run_id = ctx["run_id"]
    producer = f"source-wall-{run_id}"
    for item in findings:
        if item["check"] != "sources" or item["rule"] != "SOURCE_NEEDED":
            continue
        document = ctx["document_maps"][item["path"]]
        start, end = item["offset"], item["offset"] + item["length"]
        unit = next(
            (
                u
                for u in document.units("paragraph", selected=False)
                if any(
                    a <= start < b
                    for a, b in (span["chars"] for span in u["spans"]["original"])
                )
            ),
            None,
        )
        unit_id = unit["id"] if unit else document.document_id
        spans = document.spans(start, end)
        signal_id = "sig_" + digest([producer, document.document_id, start, end])[:24]
        signals.append(
            {
                "id": signal_id,
                "key": "sources",
                "document_id": document.document_id,
                "unit_id": unit_id,
                "technique": "literal-source-marker",
                "producer_id": producer,
                "run_id": run_id,
                "independence_group": "source-wall",
                "verdict": "supports",
                "evidence": [
                    {
                        "document_id": document.document_id,
                        "spans": spans,
                        "quote": item["match"],
                    }
                ],
            }
        )
        item["emission"] = {
            "key": "sources",
            "document_id": document.document_id,
            "unit_id": unit_id,
            "unit_kind": "paragraph" if unit else "document",
            "spans": spans,
            "signal_ids": [signal_id],
            "gate": {
                "policy_id": "source-wall-v1",
                "policy_version": "1.0.0",
                "required_independent": 1,
                "observed_independent": 1,
                "disposition": "reportable",
                "reason": "Literal source marker verified by the accepted source-wall rule.",
            },
        }
    return signals, [
        {
            "id": producer,
            "engine": row.engine,
            "version": "1",
            "run_ids": [run_id],
            "cost_usd": 0.0,
        }
    ]


def _finding_locators(findings, documents):
    """Denormalise navigation fields from the captured document units."""
    by_path = {doc["path"]: doc for doc in documents}
    by_id = {
        (doc["id"], unit["id"]): unit
        for doc in documents
        for key in ("sections", "paragraphs", "sentences")
        for unit in doc[key]
    }
    located = []
    for finding in findings:
        row = dict(finding)
        if meta := row.get("emission"):
            unit = by_id.get((meta["document_id"], meta["unit_id"]))
            locator = unit["locator"] if unit else "Document"
            legacy = unit["legacy_locator"] if unit else None
            row["emission"] = dict(meta, locator=locator, legacy_locator=legacy)
        else:
            doc = by_path[row["path"]]
            offset = row["offset"]
            unit = next(
                (
                    candidate
                    for key in ("sentences", "paragraphs", "sections")
                    for candidate in doc[key]
                    if any(
                        lo <= offset < hi
                        for lo, hi in (
                            span["chars"] for span in candidate["spans"]["original"]
                        )
                    )
                ),
                None,
            )
            row["locator"] = unit["locator"] if unit else "Document"
            row["legacy_locator"] = unit["legacy_locator"] if unit else None
        located.append(row)
    return located


def compose(
    ctx, outcomes, findings, language, created_at, writing_version, include_text
):
    from .aggregate import build_aggregates
    from .language_emissions import capture_language

    maps = ctx["document_maps"]
    observations = {name: {"state": "not_run"} for name in DOMAINS}
    domain_by_check = {
        "citations": ("citations",),
        "reading-map": ("reading_map", "engagement"),
        "ai": ("pangram",),
    }
    catalogue = {}
    aggregates = []
    signals = []
    producers = []
    key_states = {}
    for outcome in outcomes:
        payload = outcome.emissions
        for domain in domain_by_check.get(outcome.check, ()):
            if outcome.status not in {"ran", "partial"}:
                observations[domain] = {
                    "state": outcome.status,
                    "reason": outcome.reason,
                }
        for key, entry in payload.catalogue.items():
            _require(
                key not in catalogue or catalogue[key] == entry,
                f"conflicting catalogue entry {key}",
            )
            catalogue[key] = entry
            key_states[key] = payload.key_states.get(key, outcome.status)
        observations.update(payload.observations)
        signals.extend(payload.signals)
        aggregates.extend(payload.aggregates)
        producers.extend(payload.receipts)
    for check, entries in ctx.get("requested_catalogues", {}).items():
        outcome = next(row for row in outcomes if row.check == check)
        for key, entry in entries.items():
            catalogue.setdefault(key, entry)
            key_states.setdefault(
                key, outcome.emissions.key_states.get(key, outcome.status)
            )
    native_signals, native_producers = _source_wall(ctx, outcomes, findings)
    signals.extend(native_signals)
    documents = [item.as_dict(include_text) for item in maps.values()]
    # Keep the canonical finding store and envelope on the same objects.
    findings[:] = _finding_locators(findings, documents)
    receipts = producers + native_producers + ctx["call_budget"].receipts
    by_id = {}
    for receipt in receipts:
        key = receipt["id"]
        _require(
            key not in by_id or by_id[key] == receipt,
            f"conflicting producer receipt {key}",
        )
        by_id[key] = receipt
    costs = [
        row["cost_usd"] for row in by_id.values() if row.get("cost_usd") is not None
    ]
    observations["language"] = capture_language(
        findings, outcomes, maps, language, ctx["run_id"]
    )
    assembled, paragraph_order = build_aggregates(
        maps.values(),
        catalogue,
        signals,
        findings,
        key_states,
        reference=ctx.get("reference"),
    )
    existing = {
        (row["document_id"], row["unit_id"], row["key"], row["rollup"])
        for row in aggregates
    }
    aggregates.extend(
        row
        for row in assembled
        if (row["document_id"], row["unit_id"], row["key"], row["rollup"])
        not in existing
    )
    incomplete = any(row.status != "ran" for row in outcomes) or any(
        observation["state"] not in ("ran", "not_run")
        for observation in observations.values()
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "profile": PROFILE,
        "completeness": "partial" if incomplete else "complete",
        "catalogue": catalogue,
        "key_states": key_states,
        "documents": documents,
        "signals": signals,
        "aggregates": aggregates,
        "observations": observations,
        "provenance": {
            "writing_version": writing_version,
            "run_id": ctx["run_id"],
            "configuration_sha256": sha256(
                json.dumps(
                    {
                        "config": ctx["cfg"].values,
                        "words": sorted(ctx["cfg"].words),
                        "ignores": ctx["cfg"].ignores,
                        "keys": sorted(ctx.get("only_keys", {})),
                        "links_offline": ctx.get("links_offline", False),
                        "model": ctx["args"].model,
                        "reference": (ctx.get("reference") or {}).get("sha256"),
                    },
                    sort_keys=True,
                    default=str,
                    ensure_ascii=False,
                ).encode()
            ).hexdigest(),
            "policy_id": "writing-emissions",
            "policy_version": SCHEMA_VERSION,
            "created_at": created_at,
            "input_hashes": {
                item.document_id: item.doc.sha256 for item in maps.values()
            },
            "producers": list(by_id.values()),
            "total_cost_usd": round(sum(costs), 10) if costs else None,
        },
        "paragraph_order": paragraph_order,
    }


def _indexed(values, kind):
    result = {}
    for item in values:
        key = item["id"]
        _require(
            isinstance(key, str) and key and key not in result,
            f"duplicate or invalid {kind} ID {key}",
        )
        result[key] = item
    return result


def _span(span, view, coords=None):
    a, b = span["chars"]
    u, v = span["bytes"]
    _require(
        0 <= a <= b <= view["chars"]
        and 0 <= u <= v <= view["bytes"]
        and b - a <= v - u <= 4 * (b - a),
        "out-of-bounds or inconsistent span",
    )
    if coords is not None:
        _require(
            [u, v] == [coords.utf8[a], coords.utf8[b]],
            "span disagrees with UTF-8 positions",
        )
        if "start_line" in span:
            start = coords.line_col(a)
            end = coords.line_col(b)
            _require(
                start == (span["start_line"], span["start_column"])
                and end == (span["end_line"], span["end_column"]),
                "source line positions disagree",
            )
    return a, b


def _validate_spans(spans, doc, coords):
    for view, ranges in (spans or {}).items():
        if view not in doc["views"]:
            continue  # Additive view properties can be introduced in a compatible minor.
        end = -1
        for span in ranges:
            a, b = _span(span, doc["views"][view], coords.get(view))
            _require(a >= end, "unordered or overlapping evidence spans")
            end = b


def _validate_document(doc, runtime_map):
    units = _indexed(
        (
            unit
            for kind in ("sections", "paragraphs", "sentences")
            for unit in doc[kind]
        ),
        "unit",
    )
    _require(
        set(units) == set(doc["unit_digests"]),
        "unit digest population disagrees with units",
    )
    _require(
        all(
            re.fullmatch(r"[a-f0-9]{32}", value)
            for value in doc["unit_digests"].values()
        ),
        "invalid full unit digest",
    )
    coords = (
        runtime_map.coordinates
        if runtime_map
        else dict(
            (key, Coordinates(text, doc["line_origin"] if key == "original" else 1))
            for key, text in doc.get("text", {}).items()
            if key in doc["views"]
        )
    )
    for view, view_coords in coords.items():
        _require(
            all(
                doc["views"][view][field] == value
                for field, value in view_coords.receipt().items()
            ),
            f"{view} snapshot metadata mismatch",
        )
    _require(
        doc["views"]["original"]["sha256"] == doc["input_sha256"],
        "original view hash differs from input",
    )
    _span(doc["selection"], doc["views"]["original"], coords.get("original"))
    for unit_id, unit in units.items():
        kind = unit["kind"]
        parent = unit["parent_id"]
        parent_kind = units[parent]["kind"] if parent in units else None
        _require(
            (kind == "section" and (parent is None or parent_kind == "section"))
            or (kind == "paragraph" and parent_kind == "section")
            or (kind == "sentence" and parent_kind == "paragraph"),
            "invalid unit parent",
        )
        if parent:
            parent_unit = units[parent]
            children = parent_unit.get("child_ids", parent_unit.get("sentence_ids", []))
            _require(unit_id in children, "missing reciprocal unit child")
        for child in unit.get("child_ids", unit.get("sentence_ids", [])):
            _require(
                child in units and units[child]["parent_id"] == unit_id,
                "invalid reciprocal unit child",
            )
        seen = {unit_id}
        while parent:
            _require(parent not in seen, "cyclic unit hierarchy")
            seen.add(parent)
            parent = units[parent]["parent_id"]
        _validate_spans(unit["spans"], doc, coords)
        _validate_spans(unit.get("direct_spans"), doc, coords)
    for left, right in (("original", "display"), ("display", "prose")):
        source_end = target_end = 0
        for row in doc["maps"][f"{left}_to_{right}"]:
            a, b = _span(row["source"], doc["views"][left], coords.get(left))
            c, d = _span(row["target"], doc["views"][right], coords.get(right))
            _require(
                a >= source_end and c == target_end and c < d, "non-monotone projection"
            )
            op = row["op"]
            _require(
                (op == "separator" and a == b)
                or (op == "replace" and a < b)
                or (op == "copy" and b - a == d - c),
                "invalid projection operation",
            )
            if op == "copy":
                _require(
                    row["source"]["bytes"][1] - row["source"]["bytes"][0]
                    == row["target"]["bytes"][1] - row["target"]["bytes"][0],
                    "copy byte length changed",
                )
                if left in coords and right in coords:
                    _require(
                        coords[left].text[a:b] == coords[right].text[c:d],
                        "projection copy changes text",
                    )
            source_end, target_end = b, d
        _require(
            target_end == doc["views"][right]["chars"],
            "projection does not cover its target",
        )
    return units, coords


def validate(envelope, runtime_maps=None, *, include_text=None):
    """Check joins and exact coordinates that JSON Schema cannot express."""
    try:
        _validate(envelope, runtime_maps or {}, include_text)
    except (AttributeError, IndexError, KeyError, TypeError, ValueError) as exc:
        raise CliError(
            INTEGRITY, f"malformed emission: {exc}", "emissions-integrity"
        ) from exc


def _validate(env, runtime_maps, include_text):
    data = env["data"]
    block = data["emissions"]
    profile = block["profile"]
    code = env["exit_code"]
    _require(
        env["cli"] == "writing"
        and env["envelope_version"] == env["contract_version"] == 1
        and env["status"] == STATUS_BY_CODE.get(code)
        and env["ok"] == (code in SUCCESS_CODES)
        and env["meta"]["run_id"] == data["run_id"],
        "invalid emission envelope",
    )
    _require(
        re.fullmatch(r"1\.\d+\.\d+", block["schema_version"]) and profile == PROFILE,
        f"incompatible emissions profile {profile} {block['schema_version']}",
    )
    _require(
        block["completeness"] in ("complete", "partial")
        and data["truncated"] is False
        and "selection" not in block,
        "unsealed or incomplete canonical population",
    )
    provenance = block["provenance"]
    _require(
        provenance["run_id"] == data["run_id"], "provenance points to a different run"
    )
    documents = _indexed(block["documents"], "document")
    _require(bool(documents), "capture has no documents")
    _require(
        {doc_id: doc["input_sha256"] for doc_id, doc in documents.items()}
        == provenance["input_hashes"],
        "provenance input hashes disagree",
    )
    _require(
        Counter((doc["path"], doc["input_sha256"]) for doc in documents.values())
        == Counter((item["path"], item["sha256"]) for item in data["inputs"]),
        "capture input list disagrees",
    )
    units = {}
    coords = {}
    for doc_id, doc in documents.items():
        units[doc_id], coords[doc_id] = _validate_document(
            doc, runtime_maps.get(doc["path"])
        )
        if include_text is not None:
            _require(
                ("display" in doc.get("text", {})) == include_text,
                "snapshot text does not agree with the manifest",
            )

    def unit_ref(doc_id, unit_id, kind=None):
        _require(doc_id in documents, "record references an unknown document")
        resolved = (
            "document"
            if doc_id == unit_id
            else units[doc_id].get(unit_id, {}).get("kind")
        )
        _require(
            resolved is not None and (kind in (None, "span") or kind == resolved),
            f"record references an unknown or mismatched unit {unit_id}",
        )

    catalogue = block["catalogue"]
    _require(
        all(key == row["key"] for key, row in catalogue.items()),
        "catalogue keys disagree",
    )
    receipts = _indexed(provenance["producers"], "producer")
    signals = _indexed(block["signals"], "signal")
    for signal in signals.values():
        doc_id = signal["document_id"]
        unit_ref(doc_id, signal["unit_id"])
        _require(
            signal["key"] in catalogue
            and signal["producer_id"] in receipts
            and signal["run_id"] == data["run_id"],
            "unknown or incompatible signal provenance",
        )
        for evidence in signal["evidence"]:
            if "document_id" not in evidence:
                continue
            anchor_doc = evidence["document_id"]
            _require(anchor_doc in documents, "unknown evidence document")
            spans = evidence["spans"]
            _validate_spans(spans, documents[anchor_doc], coords[anchor_doc])
            quote = evidence.get("quote")
            available = [
                coords[anchor_doc][view].text[a:b]
                for view, ranges in spans.items()
                if ranges and view in coords[anchor_doc]
                for a, b in [(ranges[0]["chars"][0], ranges[-1]["chars"][1])]
            ]
            if quote is not None and runtime_maps:
                exact = [
                    "".join(
                        coords[anchor_doc][view].text[a:b]
                        for a, b in (span["chars"] for span in ranges)
                    )
                    for view, ranges in spans.items()
                    if ranges and view in coords[anchor_doc]
                ]
                _require(
                    quote in available or quote in exact,
                    "evidence quote does not match recorded coordinates",
                )
    by_path = {doc["path"]: key for key, doc in documents.items()}
    for finding in data["findings"]:
        _require(finding["path"] in by_path, "finding references an unknown path")
        doc_id = by_path[finding["path"]]
        start, end = finding["offset"], finding["offset"] + finding["length"]
        _require(
            0 <= start <= end <= documents[doc_id]["views"]["original"]["chars"],
            "finding outside original",
        )
        original = coords[doc_id].get("original")
        if original:
            _require(
                original.text[start:end] == finding["match"],
                "finding fails its exact source anchor",
            )
        meta = finding.get("emission")
        if meta is None:
            continue
        _require(
            meta["document_id"] == doc_id and meta["key"] in catalogue,
            "finding has incompatible emission identity",
        )
        unit_ref(doc_id, meta["unit_id"], meta["unit_kind"])
        unit = units[doc_id].get(
            meta["unit_id"], {"locator": "Document", "legacy_locator": None}
        )
        for locator in ("locator", "legacy_locator"):
            if locator in meta:
                _require(
                    meta[locator] == unit[locator],
                    "finding locator disagrees with its unit",
                )
        _validate_spans(meta["spans"], documents[doc_id], coords[doc_id])
        if meta["spans"] is None:
            _require(
                start == end and finding["fix"] is None,
                "spanless finding has a legacy highlight or fix",
            )
        linked = []
        for signal_id in meta["signal_ids"]:
            linked_signal = signals.get(signal_id)
            _require(
                linked_signal
                and linked_signal["key"] == meta["key"]
                and linked_signal["document_id"] == doc_id
                and linked_signal["unit_id"] == meta["unit_id"],
                "finding signal does not agree with its scope",
            )
            linked.append(linked_signal)
        gate = meta["gate"]
        if gate["disposition"] == "reportable":
            groups = supporting_groups(linked)
            _require(
                catalogue[meta["key"]]["listed"]
                and meta.get("citation_priority") != "low"
                and len(groups) >= gate["required_independent"]
                and gate["observed_independent"] == len(groups),
                "reportable finding is missing its evidence gate",
            )
    for aggregate in block["aggregates"]:
        unit_ref(aggregate["document_id"], aggregate["unit_id"], aggregate["unit_kind"])
        _require(aggregate["key"] in catalogue, "aggregate references an unknown key")
    finding_ids = {row["id"] for row in data["findings"]}
    for index, row in enumerate(block["paragraph_order"], 1):
        unit_ref(row["document_id"], row["paragraph_id"], "paragraph")
        _require(
            row["rank"] == index and set(row["finding_ids"]) <= finding_ids,
            "invalid paragraph rank or finding references",
        )
    observations = block["observations"]
    _require(set(DOMAINS) <= observations.keys(), "missing observation block")
    _require(
        set(observations["language"].get("finding_ids", [])) <= finding_ids,
        "unknown language finding",
    )
    for join in observations["language"].get("joins", []):
        doc_id = join["document_id"]
        for unit_id in join["unit_ids"]:
            unit_ref(doc_id, unit_id, join["unit_kind"])
        _require(
            join["input_sha256"] == documents[doc_id]["input_sha256"],
            "stale language observation",
        )
        _validate_spans(join["spans"], documents[doc_id], coords[doc_id])
    pangram = observations["pangram"]
    for run in pangram.get("runs", []):
        _require(
            run["document_id"] in documents and run["producer_id"] in receipts,
            "Pangram run references absent document or producer",
        )
    for window in pangram.get("windows", []):
        doc_id = window["document_id"]
        _require(doc_id in documents, "unknown Pangram document")
        _validate_spans(window["source_spans"], documents[doc_id], coords[doc_id])
        for overlap in window["overlaps"]:
            unit_ref(doc_id, overlap["sentence_id"], "sentence")
            _validate_spans(overlap["spans"], documents[doc_id], coords[doc_id])

    citations = observations["citations"]
    sources = _indexed(citations.get("sources", []), "citation source")
    instances = _indexed(citations.get("instances", []), "citation instance")
    claims = _indexed(citations.get("claims", []), "citation claim")
    for instance in instances.values():
        doc_id = instance["document_id"]
        unit_ref(doc_id, instance["unit_id"])
        _validate_spans(instance["spans"], documents[doc_id], coords[doc_id])
        _require(
            set(instance["source_ids"]) <= sources.keys(),
            "citation references an unknown source",
        )
    for claim in claims.values():
        doc_id = claim["document_id"]
        unit_ref(doc_id, claim["unit_id"])
        _validate_spans(claim.get("spans"), documents[doc_id], coords[doc_id])
        _require(
            set(claim["candidate_instance_ids"]) <= instances.keys()
            and set(claim["finding_ids"]) <= finding_ids,
            "citation claim has dangling references",
        )
    for verdict in citations.get("verdicts", []):
        _require(
            verdict["claim_id"] in claims
            and verdict["source_id"] in sources
            and set(verdict["finding_ids"]) <= finding_ids,
            "source verdict has dangling references",
        )
    reading = observations["reading_map"]
    for row in reading.get("units", []):
        unit_ref(row["document_id"], row["unit_id"], row["unit_kind"])
    axes = _indexed(reading.get("axes", []), "reading axis")
    for level in reading.get("levels", []):
        unit_ref(level["document_id"], level["unit_id"])
        _require(level["axis_id"] in axes, "level references an unknown reading axis")
    for band in reading.get("bands", []):
        doc_id = band["document_id"]
        unit_ref(doc_id, band["section_id"], "section")
        _require(band["axis_id"] in axes, "band references an unknown reading axis")
        for paragraph_id in band["paragraph_ids"]:
            unit_ref(doc_id, paragraph_id, "paragraph")
        _validate_spans(band["spans"], documents[doc_id], coords[doc_id])
    for paragraph in observations["engagement"].get("paragraphs", []):
        unit_ref(paragraph["document_id"], paragraph["paragraph_id"], "paragraph")


def _section_selector(documents, selector):
    matches = [
        (doc, row)
        for doc in documents
        for row in doc["sections"]
        if selector in (row["id"], row["locator"])
    ]
    if len(matches) != 1:
        qualifier = "ambiguous" if matches else "unknown"
        raise CliError(
            USAGE, f"{qualifier} section selector {selector!r}", f"section-{qualifier}"
        )
    doc, section = matches[0]
    group = {section["id"]}
    for bucket in ("sections", "paragraphs", "sentences"):
        for row in doc[bucket]:
            if row["parent_id"] in group:
                group.add(row["id"])
    return doc["id"], group


def select(
    env,
    *,
    keys=(),
    unit=None,
    reportable_only=False,
    section=None,
    record_type=None,
    include_text=False,
    all_signals=False,
):
    """Project rows around the original immutable control and supporting maps."""
    data = dict(env["data"])
    captured = data["emissions"]
    block = dict(captured)
    documents = [
        doc
        if include_text
        else {key: value for key, value in doc.items() if key != "text"}
        for doc in captured["documents"]
    ]
    block["documents"] = documents
    data["emissions"] = block
    data["findings"] = _finding_locators(data["findings"], documents)
    unknown = set(keys) - (
        captured["catalogue"].keys() | {item["check"] for item in data["checks"]}
    )
    if unknown:
        raise CliError(
            USAGE,
            f"unknown captured key(s): {', '.join(sorted(unknown))}",
            "unknown-key",
        )
    filtering = bool(keys or unit or reportable_only or section or record_type)
    if not filtering and all_signals:
        return dict(env, data=data)
    chosen = _section_selector(documents, section) if section else None
    kinds = {
        (doc["id"], row["id"]): row["kind"]
        for doc in documents
        for bucket in ("sections", "paragraphs", "sentences")
        for row in doc[bucket]
    }
    paths = {doc["path"]: doc for doc in documents}
    language = {
        row["finding_id"]: row
        for row in captured["observations"]["language"].get("joins", [])
    }

    def matches(key, doc_id, ids, kind):
        return (
            (not keys or key in keys)
            and (not unit or unit == kind)
            and (
                not chosen
                or (chosen[0] == doc_id and bool(chosen[1].intersection(ids)))
            )
        )

    def finding_matches(finding, *, check_disposition=True):
        meta = finding.get("emission")
        if (
            check_disposition
            and reportable_only
            and (meta or {}).get("gate", {}).get("disposition") != "reportable"
        ):
            return False
        if meta:
            return matches(
                meta["key"], meta["document_id"], [meta["unit_id"]], meta["unit_kind"]
            )
        join = language.get(finding["id"])
        if join:
            return matches(
                finding["check"],
                join["document_id"],
                join["unit_ids"],
                join["unit_kind"],
            )
        doc = paths[finding["path"]]
        off = finding["offset"]
        units = [
            row
            for bucket in ("sentences", "paragraphs", "sections")
            for row in doc[bucket]
            if any(
                lo <= off < hi
                for lo, hi in (s["chars"] for s in row["spans"]["original"])
            )
        ]
        return any(
            matches(finding["check"], doc["id"], [row["id"]], row["kind"])
            for row in units
        ) or (not unit and not chosen and (not keys or finding["check"] in keys))

    findings = data["findings"]
    data["findings"] = (
        [row for row in findings if finding_matches(row)] if filtering else findings
    )
    kept_signals = {
        item
        for finding in findings
        if finding_matches(finding)
        or (
            not all_signals
            and finding.get("emission", {}).get("gate", {}).get("disposition")
            in ("disputed", "withheld")
            and finding_matches(finding, check_disposition=False)
        )
        for item in finding.get("emission", {}).get("signal_ids", [])
    }
    block["signals"] = [
        row
        for row in captured["signals"]
        if row["id"] in kept_signals
        or (
            not reportable_only
            and (all_signals or row["verdict"] == "supports")
            and matches(
                row["key"],
                row["document_id"],
                [row["unit_id"]],
                kinds.get((row["document_id"], row["unit_id"])),
            )
        )
    ]
    block["aggregates"] = [
        row
        for row in captured["aggregates"]
        if matches(row["key"], row["document_id"], [row["unit_id"]], row["unit_kind"])
    ]
    visible_signals = block["signals"] if record_type in (None, "signal") else []
    omitted = Counter(row["verdict"] for row in captured["signals"])
    omitted.subtract(row["verdict"] for row in visible_signals)
    omitted = {verdict: count for verdict, count in sorted(omitted.items()) if count}
    if not filtering and not omitted:
        return dict(env, data=data)
    block["selection"] = {
        "all_signals": all_signals,
        "signals_omitted_by_verdict": omitted,
        "keys": list(dict.fromkeys(keys)),
        "unit": unit,
        "reportable_only": reportable_only,
        "section": section,
        "record_type": record_type,
        "counts": _counts(_body_rows(data, record_type)),
    }
    return dict(env, data=data)


def _body_rows(data, record_type=None):
    block = data["emissions"]

    def enabled(name):
        return record_type in (None, name)

    for document in block["documents"]:
        doc_id = document["id"]
        if enabled("document"):
            fields = {
                k: v
                for k, v in document.items()
                if k not in ("sections", "paragraphs", "sentences")
            }
            fields["paragraph_order"] = [
                row for row in block["paragraph_order"] if row["document_id"] == doc_id
            ]
            yield {"record": "document", **fields}
        ranks = {
            row["paragraph_id"]: row["rank"]
            for row in block["paragraph_order"]
            if row["document_id"] == doc_id
        }
        for kind in ("section", "paragraph", "sentence"):
            if enabled(kind):
                for unit in document[kind + "s"]:
                    fields = (
                        {"rank": ranks.get(unit["id"])} if kind == "paragraph" else {}
                    )
                    yield {"record": kind, "document_id": doc_id, **unit, **fields}
    for record, rows in (
        ("catalogue", block["catalogue"].values()),
        ("signal", block["signals"]),
        ("aggregate", block["aggregates"]),
        (
            "observation",
            (
                dict(value, domain=key)
                for key, value in block["observations"].items()
                if key in DOMAINS
            ),
        ),
        ("provenance", [block["provenance"]]),
    ):
        if enabled(record):
            yield from (dict(row, record=record) for row in rows)
    if enabled("finding"):
        for finding in data["findings"]:
            fields = {k: v for k, v in finding.items() if k != "emission"}
            yield {"record": "finding", **fields, **finding.get("emission", {})}


def _counts(rows):
    counts = dict.fromkeys(RECORD_TYPES, 0)
    counts["header"] = counts["footer"] = 1
    for row in rows:
        counts[row["record"]] += 1
    return counts


def stream(env):
    """Yield physical lines (bytes) with LF framing and an exact-byte footer digest."""
    data = env["data"]
    block = data["emissions"]
    selection = block.get("selection")
    header = {
        field: block[field] for field in ("schema_version", "profile", "completeness")
    }
    header.update(record="header", run_id=data["run_id"], seq=0)
    if selection:
        header["selection"] = selection
    checksum = sha256()
    counts = dict.fromkeys(RECORD_TYPES, 0)
    line = (compact(header) + "\n").encode("utf-8")
    checksum.update(line)
    counts["header"] = 1
    yield line
    seq = 0
    for seq, row in enumerate(
        _body_rows(data, (selection or {}).get("record_type")), 1
    ):
        row["seq"] = seq
        counts[row["record"]] += 1
        line = (compact(row) + "\n").encode("utf-8")
        checksum.update(line)
        yield line
    counts["footer"] = 1
    control = dict(
        env, data={k: v for k, v in data.items() if k not in ("emissions", "findings")}
    )
    footer = {
        "record": "footer",
        "seq": seq + 1,
        "counts": counts,
        "signals_omitted_by_verdict": (selection or {}).get(
            "signals_omitted_by_verdict", {}
        ),
        "sha256": checksum.hexdigest(),
        "envelope": control,
    }
    yield (compact(footer) + "\n").encode("utf-8")


def verify_stream(lines):
    """Verify a full byte stream before using its control footer."""
    checksum = sha256()
    counts = dict.fromkeys(RECORD_TYPES, 0)
    footer = None
    header = None
    try:
        for index, line in enumerate(lines):
            _require(
                line.endswith(b"\n")
                and not line.endswith(b"\r\n")
                and b"\n" not in line[:-1]
                and footer is None,
                "invalid JSONL framing",
            )
            row = json.loads(line.decode("utf-8"))
            record = row["record"]
            _require(
                record in counts
                and row["seq"] == index
                and ((index == 0) == (record == "header")),
                "invalid stream record or sequence",
            )
            counts[record] += 1
            if record == "header":
                header = row
            if record == "footer":
                footer = row
            else:
                checksum.update(line)
        _require(
            footer is not None
            and footer["counts"] == counts
            and footer["sha256"] == checksum.hexdigest(),
            "missing footer, incorrect counts or incorrect stream digest",
        )
        _require(
            footer["envelope"]["data"]["run_id"] == header["run_id"],
            "stream run identity mismatch",
        )
        _require(
            footer.get("signals_omitted_by_verdict", {})
            == header.get("selection", {}).get("signals_omitted_by_verdict", {}),
            "stream omitted-signal counts disagree",
        )
    except (AttributeError, KeyError, TypeError, ValueError) as exc:
        raise CliError(
            INTEGRITY, f"malformed emission stream: {exc}", "emissions-integrity"
        ) from exc
    return footer
