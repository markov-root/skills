"""Versioned reference distributions for document-level occurrence rates."""

from __future__ import annotations

import hashlib
import json
import re
from fractions import Fraction


def _digest(payload):
    canonical = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def build_reference(name, aggregate_rows, input_sha256_by_document):
    """Build a reproducible reference from completely measured documents."""
    distribution = {}
    for row in aggregate_rows:
        if (
            row["unit_kind"] != "document"
            or row["rollup"] != "inclusive"
            or row["state"] != "ran"
            or row["denominator_unit"] != "prose word"
            or row["numerator_unit"] != "occurrence"
            or not row["denominator"]
            or row["numerator"] is None
        ):
            continue
        by_document = distribution.setdefault(row["key"], {})
        doc_id = row["document_id"]
        if doc_id in by_document:
            raise ValueError(f"duplicate reference aggregate for {doc_id}/{row['key']}")
        by_document[doc_id] = [row["numerator"], row["denominator"]]
    payload = {
        "schema_version": "1.0.0",
        "id": name,
        "inputs": input_sha256_by_document,
        "distribution": distribution,
    }
    reference = {**payload, "sha256": _digest(payload)}
    return validate_reference(reference)


def validate_reference(reference):
    if not isinstance(reference, dict):
        raise ValueError("invalid reference baseline")
    payload = {key: value for key, value in reference.items() if key != "sha256"}
    if (
        reference.get("schema_version") != "1.0.0"
        or not isinstance(reference.get("id"), str)
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", reference["id"])
        or reference.get("sha256") != _digest(payload)
    ):
        raise ValueError("incompatible reference baseline or invalid digest")
    inputs = reference.get("inputs")
    distribution = reference.get("distribution")
    if not isinstance(inputs, dict) or not isinstance(distribution, dict):
        raise ValueError("missing reference populations")
    if any(
        not isinstance(sha, str) or not re.fullmatch("[a-f0-9]{64}", sha)
        for sha in inputs.values()
    ):
        raise ValueError("invalid reference input digest")
    for samples in distribution.values():
        if not isinstance(samples, dict):
            raise ValueError("invalid reference distribution")
        for doc_id, sample in samples.items():
            if (
                doc_id not in inputs
                or not isinstance(sample, list)
                or len(sample) != 2
                or any(type(value) is not int for value in sample)
                or sample[0] < 0
                or sample[1] < 1
            ):
                raise ValueError("invalid reference sample")
    return reference


def load_reference(path):
    return validate_reference(json.loads(path.read_text(encoding="utf-8")))


def compare_reference(
    reference, key, numerator, denominator, *, include_distribution=True
):
    """Compare measured rates with a pooled reference and a midrank percentile."""
    if reference is None:
        return None
    distribution = reference["distribution"].get(key, {})
    samples = list(distribution.values())
    record = {
        "id": reference["id"],
        "sha256": reference["sha256"],
        "documents": len(samples),
        "corpus_documents": len(reference["inputs"]),
        "scope": "document",
        "ratio": None,
        "percentile": None,
    }
    if include_distribution:
        record["distribution"] = [
            {
                "document_id": doc_id,
                "input_sha256": reference["inputs"][doc_id],
                "numerator": sample[0],
                "denominator": sample[1],
            }
            for doc_id, sample in sorted(distribution.items())
        ]
    if numerator is None or numerator < 5 or not denominator or not samples:
        return record
    target = Fraction(numerator, denominator)
    pooled = Fraction(sum(n for n, _ in samples), sum(d for _, d in samples))
    rates = [Fraction(n, d) for n, d in samples]
    record["ratio"] = float(target / pooled) if pooled else None
    record["percentile"] = (
        sum(rate < target for rate in rates) + sum(rate == target for rate in rates) / 2
    ) / len(rates)
    return record
