"""Read-only citation retrieval and exact passage verification."""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from hashlib import sha256
from urllib.parse import urldefrag

from .coordinates import Coordinates

_MAX_SOURCE_CHARS = 15_000
_HEADINGS = re.compile(r"^#{1,6}[ \t]+(.+)$", re.M)
_TERMS = re.compile(r"[^\W\d_]{4,}", re.UNICODE)


@dataclass(frozen=True)
class HeldSource:
    title: str
    version: str
    admission: str
    body: str
    digest: str


@dataclass(frozen=True)
class Retrieval:
    state: str
    reason: str = ""
    source: HeldSource | None = None
    accessed_corpus: bool = False


def _get(ref, *flags):
    try:
        result = subprocess.run(
            ["research", "get", ref, *flags],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None, "unavailable"
    if result.returncode == 4:
        return None, "unavailable"
    if result.returncode == 3:
        return None, "not_held"
    if result.returncode:
        return None, "unverified"
    try:
        items = json.loads(result.stdout)["data"]["items"]
        record = items[0]["record"]
    except (ValueError, KeyError, TypeError, IndexError):
        return None, "unverified"
    return (record, "held") if isinstance(record, dict) else (None, "unverified")


def retrieve(source, *, enabled=False, permit_unreviewed=False):
    """Use a version-pinned verbatim get; never fetch or write into the corpus."""
    uri = source["uri"]
    if uri is None:
        return Retrieval("unverified", "citation has no resolved corpus locator")
    if not enabled:
        return Retrieval(
            "unavailable",
            "read-only corpus lookup is disabled by configuration or policy",
        )
    flags = ["--include-unreviewed"] if permit_unreviewed else []
    # URL fragments describe a passage within a publication, not a second publication.
    try:
        ref = urldefrag(uri).url
    except ValueError:
        return Retrieval("unverified", "citation URI is malformed")
    head, state = _get(ref, "--body", "none", *flags)
    if head is None:
        return Retrieval(
            state, "corpus could not resolve the cited URL", accessed_corpus=True
        )
    version = head.get("version") or head.get("version_number")
    if type(version) not in (str, int) or not str(version).isdecimal():
        return Retrieval(
            "unverified", "corpus returned no immutable version", accessed_corpus=True
        )
    pinned, state = _get(ref, "--version", str(version), *flags)
    if pinned is None:
        return Retrieval(
            state,
            "corpus could not read the pinned source version",
            accessed_corpus=True,
        )
    body = pinned.get("body")
    digest = pinned.get("content_sha256")
    admission = pinned.get("admission") or head.get("admission")
    title = pinned.get("title") or source["title"]
    if (
        not isinstance(body, str)
        or not body.strip()
        or sha256(body.encode("utf-8")).hexdigest() != digest
        or str(pinned.get("version")) != str(version)
        or admission
        not in ({"admitted", "unreviewed"} if permit_unreviewed else {"admitted"})
    ):
        return Retrieval(
            "unverified",
            "source body, version or admission could not be verified",
            accessed_corpus=True,
        )
    return Retrieval(
        "held",
        source=HeldSource(title, str(version), admission, body, digest),
        accessed_corpus=True,
    )


def relevant_passage(source, claim):
    """Supply a complete relevant Markdown section when the whole source is large."""
    body = source.body
    if len(body) <= _MAX_SOURCE_CHARS:
        return 0, body
    keywords = set(_TERMS.findall(claim.casefold()))
    starts = (
        [0]
        + [match.start() for match in _HEADINGS.finditer(body) if match.start() > 0]
        + [len(body)]
    )
    best = None
    best_matches = 0
    for start, end in zip(starts, starts[1:]):
        if end - start > _MAX_SOURCE_CHARS:
            continue
        passage = body[start:end]
        matches = len(keywords & set(_TERMS.findall(passage.casefold())))
        if matches > best_matches:
            best, best_matches = (start, passage), matches
    return best


def verify_passage(source, passage, quote):
    """Locate a unique verbatim quote within the exact supplied source passage."""
    if not isinstance(quote, str) or not quote.strip():
        return None
    start, body = passage
    pos = body.find(quote)
    if pos < 0 or body.find(quote, pos + 1) >= 0:
        return None
    start += pos
    end = start + len(quote)
    if source.body[start:end] != quote:
        return None
    coords = Coordinates(source.body)
    return coords.span(start, end, lines=True)


def source_verdict(candidate, retrieval, model_result=None, passage=None):
    """Convert lack of verification into an explicit evidence state."""
    row = {
        "source_id": candidate["id"],
        "locator": None,
        "quote": None,
        "verdict": "unverified",
        "note": retrieval.reason,
        "finding_ids": [],
        "retrieval_state": retrieval.state,
    }
    if retrieval.source is None:
        if retrieval.state == "not_held":
            row["verdict"] = "not_held"
        return row
    if not isinstance(model_result, dict) or passage is None:
        row["note"] = "no independently assessed passage verdict"
        return row
    verdict = model_result.get("verdict")
    if verdict == "unverified":
        row["note"] = "retrieved passage does not resolve the proposition"
        return row
    quote = model_result.get("quote")
    span = verify_passage(retrieval.source, passage, quote)
    note = model_result.get("qualification")
    if (
        span is None
        or verdict not in {"supported", "partial", "conflict", "unsupported"}
        or not isinstance(note, str)
        or not note.strip()
    ):
        row["note"] = "source verdict lacked a unique verbatim quote or a qualification"
        return row
    if verdict == "unsupported" and len(passage[1]) != len(retrieval.source.body):
        row["note"] = (
            "a partial source view cannot establish that the source lacks evidence"
        )
        return row
    first, last = span["start_line"], span["end_line"]
    if span["end_column"] == 1 and last > first:
        last -= 1
    row.update(
        verdict=verdict,
        quote=quote,
        note=note,
        locator=f"v{retrieval.source.version}:L{first}-L{last}",
        source_span=span,
        source_body_sha256=retrieval.source.digest,
    )
    return row
