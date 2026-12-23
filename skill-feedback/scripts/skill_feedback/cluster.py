"""Deterministic grouping of a skill's open notes (task 0036).

Pure functions over ``(id, date, feature, text)`` records: no I/O, no model calls
(capability-scaling doctrine), no package imports. The caller decides which notes
are candidates and which derived values may be shown (ADR 0017: shared terms are
body-derived, so commands reveal them only behind an explicit opt-in).

Method, version ``CLUSTER_VERSION``:

1. Each note becomes a set of content terms: lower-cased words of three or more
   characters, stop words removed, one light suffix strip (``-ing``, ``-ed``,
   ``-es``, ``-s`` when four characters remain). The normalised feature adds one
   ``feature:<name>`` term, so a shared feature raises similarity without being
   required (recorded features are free text and often absent).
2. Terms are weighted by inverse document frequency over the candidate set, so
   words most notes share (for example the ``evidence`` label of structured
   notes) carry little weight. Below ``IDF_REFERENCE_NOTES`` candidates the
   document count is floored at that value, so a handful of notes sharing a theme
   is not mistaken for a corpus where the theme is noise.
3. Similarity is the cosine of the binary IDF-weighted vectors.
4. Single-link clustering: two notes join one group when their similarity is at
   least ``threshold`` (default ``DEFAULT_THRESHOLD``), transitively.
5. Groups are ordered by size (descending), then first date, then first id;
   members by ``(date, id)``. Identical input gives identical output.

The default threshold 0.25 was tuned on the real portfolio (task 0036 evidence):
it puts hcom's reply-to-stopped-sender notes and herdr's onspawn ack-failed notes
each in one group without merging unrelated themes.
"""

from __future__ import annotations

import math
import re

CLUSTER_VERSION = 1
DEFAULT_THRESHOLD = 0.25
ACTIONABLE_KINDS = ("friction", "bug", "wish", "idea")
# Task 0077 AC-1: one definition of open. A planned note has been triaged to a
# task, so it is counted separately (``PLANNED_STATUSES``), never as open.
OPEN_STATUSES = ("open",)
PLANNED_STATUSES = ("planned",)
TOP_TERMS = 5
# Small candidate sets would make every shared word look common (IDF near zero),
# so IDF is computed as if over at least this many notes.
IDF_REFERENCE_NOTES = 50

_STOP_WORDS = frozenset(
    """
    a about above after again against all already also an and any are as at be been
    before being below between both but by can could did do does doing done down
    during each either else etc even few for from further get gets got had has have
    having he her here him his how if in instead into is it its itself just like make
    made makes may me might more most must my need needed needs no nor not now of off
    on once one only onto or other our out over own per rather same shall she should
    so some still such than that the their them then there these they this those
    through to too two under until up upon use used uses using very via was we were
    what when where whether which while who whom whose why will with within without
    would yet you your
    """.split()
)
_WORD = re.compile(r"[a-z][a-z0-9_-]{2,}")
_SHOWABLE_TERM = re.compile(r"[a-z][a-z-]{2,23}")
_SUFFIXES = ("ing", "ed", "es", "s")


def open_actionable(
    entries: list[dict], statuses: tuple[str, ...] = OPEN_STATUSES
) -> list[dict]:
    """Friction/bug/wish/idea notes in *statuses* (default: open only)."""
    return [
        entry
        for entry in entries
        if entry.get("status") in statuses and entry.get("kind") in ACTIONABLE_KINDS
    ]


def _stem(word: str) -> str:
    for suffix in _SUFFIXES:
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[: -len(suffix)]
    return word


def content_terms(text: str, surfaces: dict[str, str] | None = None) -> set[str]:
    """Content-word terms of *text* (see the module docstring, step 1).

    When *surfaces* is given it maps each stem to the lexically smallest word seen
    for it, so displayed terms are real words (``stopped``), not stems (``stopp``).
    """
    terms: set[str] = set()
    for raw in _WORD.findall(text.lower()):
        word = raw.strip("-_")
        if len(word) < 3 or word in _STOP_WORDS:
            continue
        stem = _stem(word)
        terms.add(stem)
        if surfaces is not None and (stem not in surfaces or word < surfaces[stem]):
            surfaces[stem] = word
    return terms


def _feature_term(feature: str | None) -> str | None:
    if not feature:
        return None
    normalised = re.sub(r"[^a-z0-9]+", "-", feature.lower()).strip("-")
    return f"feature:{normalised}" if normalised else None


def cluster_notes(
    notes: list[dict], *, threshold: float = DEFAULT_THRESHOLD, one_group: bool = False
) -> list[dict]:
    """Group *notes* (dicts with ``id``, ``date``, ``feature``, ``text``).

    Returns every group, singletons included, as dicts with ``ids``, ``count``,
    ``first_date``, ``last_date``, ``features`` and ``terms`` (shared, body-derived;
    callers must gate their display). With *one_group* every note joins a single
    group whatever its similarity (task 0077: drafting from chosen note ids).
    """
    ordered = sorted(notes, key=lambda note: (note.get("date") or "", note["id"]))
    term_sets: list[set[str]] = []
    surfaces: dict[str, str] = {}
    for note in ordered:
        terms = content_terms(note.get("text") or "", surfaces)
        feature = _feature_term(note.get("feature"))
        if feature:
            terms.add(feature)
        term_sets.append(terms)
    count = len(ordered)
    frequency: dict[str, int] = {}
    for terms in term_sets:
        for term in terms:
            frequency[term] = frequency.get(term, 0) + 1
    reference = max(count, IDF_REFERENCE_NOTES)
    idf = {
        term: math.log((reference + 1) / (seen + 0.5))
        for term, seen in frequency.items()
    }
    norms = [math.sqrt(sum(idf[t] ** 2 for t in terms)) for terms in term_sets]

    parent = list(range(count))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    for left in range(count):
        if not norms[left]:
            continue
        for right in range(left + 1, count):
            if not norms[right]:
                continue
            shared = term_sets[left] & term_sets[right]
            if not shared:
                continue
            score = sum(idf[t] ** 2 for t in shared) / (norms[left] * norms[right])
            if score >= threshold:
                root_left, root_right = find(left), find(right)
                if root_left != root_right:
                    parent[max(root_left, root_right)] = min(root_left, root_right)

    if one_group:
        parent = [0] * count
    members: dict[int, list[int]] = {}
    for index in range(count):
        members.setdefault(find(index), []).append(index)

    groups: list[dict] = []
    for indices in members.values():
        group_notes = [ordered[i] for i in indices]
        groups.append(
            {
                "ids": [note["id"] for note in group_notes],
                "count": len(group_notes),
                "first_date": group_notes[0].get("date"),
                "last_date": group_notes[-1].get("date"),
                "features": sorted(
                    {note["feature"] for note in group_notes if note.get("feature")}
                ),
                "terms": _shared_terms([term_sets[i] for i in indices], idf, surfaces),
            }
        )
    groups.sort(
        key=lambda group: (-group["count"], group["first_date"] or "", group["ids"][0])
    )
    return groups


def _shared_terms(
    term_sets: list[set[str]], idf: dict[str, float], surfaces: dict[str, str]
) -> list[str]:
    """Top terms held by at least two members (one member: its own top terms)."""
    support: dict[str, int] = {}
    for terms in term_sets:
        for term in terms:
            if _SHOWABLE_TERM.fullmatch(term):
                support[term] = support.get(term, 0) + 1
    floor = 2 if len(term_sets) > 1 else 1
    ranked = sorted(
        (term for term, seen in support.items() if seen >= floor),
        key=lambda term: (-support[term], -idf[term], term),
    )
    shown: list[str] = []
    for term in ranked:
        word = surfaces.get(term, term)
        if _SHOWABLE_TERM.fullmatch(word) and word not in shown:
            shown.append(word)
        if len(shown) == TOP_TERMS:
            break
    return shown
