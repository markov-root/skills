"""Conservative source-anchor parsing over the original Markdown coordinates."""

from __future__ import annotations

import re
from dataclasses import dataclass
from hashlib import sha256

from .textmap import HIDDEN

_YEAR = r"(?:(?:18|19|20)[0-9]{2}[a-z]?|n\.d\.)"
_NAME = r"[^\W\d_][\w’'\-]*"
_AUTHORS = rf"{_NAME}(?:(?:,?\s+(?:{_NAME}|&)){{0,8}})"
_AUTHOR_YEAR = re.compile(
    rf"(?P<author>{_AUTHORS})(?P<et>\s+et\s+al\.?)?(?P<comma>,?)\s+"
    rf"(?P<month>(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+)?"
    rf"(?P<year>{_YEAR})(?:\s*[,]\s*(?:pp?\.\s*\d+(?:[–-]\d+)?|{_YEAR}))*"
)
_NARRATIVE = re.compile(
    rf"\b(?P<author>{_NAME}(?:\s+et\s+al\.)?)\s*\((?P<year>{_YEAR})\)"
)
_NUMERIC = re.compile(r"(?<![\\\]\w])\[\s*(\d+(?:\s*[,;–-]\s*\d+)*)\s*\](?![:(\[])")
_FOOTNOTE = re.compile(r"\[\^([^\]\s]+)\](?!:)")
_LEGAL = re.compile(
    r"(?<!\w)(?:Art(?:icle)?\.?\s+\d+[a-z]?(?:\(\d+[a-z]?\))*|"
    r"(?:§{1,2}|[Ss]ection\b)\s*\d+(?:\.\d+)*(?:\([a-z0-9]+\))*)"
)
_REFERENCE_HEAD = re.compile(
    r"^(?:references|bibliography|works cited|endnotes|sources)\s*:?$", re.I
)
_REFERENCE_ENTRY = re.compile(
    r"^\s*(?:\[(\d+)\]|(\d+)\.\s+|\[\^([^\]\s]+)\]:)\s*(.+)", re.M
)
_LINK_TARGET = re.compile(
    r"\]\(\s*(?:<([^>]+)>|([^\s]+?))(?:\s+[\"'].*[\"'])?\s*\)$", re.S
)
_URL = re.compile(r"https?://[^\s<>\]]+")
_CUE = re.compile(
    r"\b(?:according to|as reported (?:in|by)|source:|see(?: also)?|cf\.)\s*$", re.I
)
_LEAD = re.compile(r"^\s*(?:see(?: also)?|cf\.|e\.g\.,?)\s+", re.I)
_LATEX_CITE = re.compile(r"\\[A-Za-z]+\*?(?:\[[^\]]*\])*\{([^{}]+)\}")
_INSTRUMENT = re.compile(
    r"\b(?:Act|Regulation|Directive|Statute|Code|Treaty|Convention|U\.S\.C\.)\b"
)
_SCOPED_HIDDEN = frozenset(
    {"link-target", "footnote-ref", "url", "autolink", "latex-cite"}
)


@dataclass(frozen=True)
class Anchor:
    start: int
    end: int
    syntax: str
    label: str
    sources: tuple[tuple[str, str | None, str], ...] = ()
    parenthetical: bool = False
    legal_locator: str | None = None

    @property
    def rendered_style(self):
        return {
            "author-year": "author-year",
            "author-year-narrative": "author-year",
            "author-year-link": "author-year-link",
            "author-year-link-narrative": "author-year-link",
            "numeric": "numeric",
            "footnote": "footnote",
            "title-link": "inline-link",
            "bare-url": "bare-url",
            "legal-locator": "legal-locator",
            "latex-cite": "latex-cite",
        }[self.syntax]


def identifier(prefix, *parts):
    return (
        prefix
        + "_"
        + sha256("\0".join(str(part) for part in parts).encode()).hexdigest()[:20]
    )


def author_year(text):
    match = _AUTHOR_YEAR.fullmatch(text)
    if match and match["author"][0].isupper():
        return match
    return None


def _trim_url(text):
    text = text.rstrip(".,;:!?")
    while text.endswith(")") and text.count(")") > text.count("("):
        text = text[:-1]
    return text


def _numeric_ids(group):
    numbers = []
    for part in re.split(r"[,;]", group):
        endpoints = re.split(r"[–-]", part)
        if any(len(value.strip()) > 9 for value in endpoints):
            continue
        first, *last = map(int, endpoints)
        if not last:
            numbers.append(first)
        elif 0 <= last[0] - first <= 1000:
            numbers.extend(range(first, last[0] + 1))
    return list(dict.fromkeys(numbers))


def _reference_definitions(doc, reference_ranges):
    result = {}
    for start, end in reference_ranges:
        for match in _REFERENCE_ENTRY.finditer(doc.text, start, end):
            number, number_dot, footnote, title = match.groups()
            key = (
                "footnote:" + footnote
                if footnote
                else "numeric:" + (number or number_dot)
            )
            link = _URL.search(title)
            definition = (title.strip(), _trim_url(link.group()) if link else None, key)
            if key in result:
                result[key] = (
                    key,
                    None,
                    key,
                )  # ambiguous definitions cannot identify a source
            else:
                result[key] = definition
    return result


def _unit_range(unit):
    spans = unit["spans"]["original"]
    return spans[0]["chars"][0], spans[-1]["chars"][1]


def _reference_ranges(document):
    excluded = set()
    ranges = []
    for section in document.units("section", selected=False):
        if section["parent_id"] in excluded or _REFERENCE_HEAD.fullmatch(
            section["label"]
        ):
            excluded.add(section["id"])
            start, end = _unit_range(section)
            if document.doc.sel_start <= start and end <= document.doc.sel_end:
                ranges.append((start, end))
    return excluded, ranges


def _link_candidates(doc):
    from .comments import COMMENT_REASONS

    hidden_comments = [s for s in doc.tm.segments if s.kind == HIDDEN and s.reason in COMMENT_REASONS]
    for link in doc.tm.links:
        if any(s.start < link.end and link.start < s.end for s in hidden_comments):
            continue
        target = _LINK_TARGET.fullmatch(doc.text[link.label_end:link.end])
        if not target:
            continue
        url = target[1] or target[2]
        if not url.startswith(("https://", "http://")):
            continue
        label = doc.tm.redact_data_images(link.label_start, link.label_end).strip().strip("*_")
        if label:
            yield link.start, link.end, label, url


def _paragraph_ranges(document, excluded):
    # The prose map may trim a citation after the final punctuation. Recover the
    # remainder of that physical paragraph without crossing a blank line or selection.
    paragraphs = list(document.units("paragraph"))
    for index, paragraph in enumerate(paragraphs):
        if paragraph["parent_id"] in excluded:
            continue
        start, end = _unit_range(paragraph)
        boundary = (
            _unit_range(paragraphs[index + 1])[0]
            if index + 1 < len(paragraphs)
            else document.doc.sel_end
        )
        newline = re.search(r"\r?\n[ \t]*\r?\n", document.doc.text[end:boundary])
        if newline:
            boundary = end + newline.start()
        else:
            # Without a blank line the next unit could start at a heading.
            next_line = document.doc.text.find("\n", end, boundary)
            if next_line >= 0:
                boundary = next_line
        yield paragraph, start, max(end, boundary)


def citation_paragraphs(document):
    """Selected prose paragraphs eligible for citation checking."""
    excluded, _ = _reference_ranges(document)
    return [
        paragraph
        for paragraph in document.units("paragraph")
        if paragraph["parent_id"] not in excluded
    ]


def _paragraph_anchors(doc, start, end, links, refs):
    raw = doc.text[start:end]
    mask = list(raw)
    for seg in doc.tm.segments:
        if seg.start >= end:
            break
        if seg.end <= start or seg.kind != HIDDEN or seg.reason in _SCOPED_HIDDEN:
            continue
        a, b = max(start, seg.start) - start, min(end, seg.end) - start
        mask[a:b] = [" "] * (b - a)
    for a, b, _, _ in links:
        mask[a - start : b - start] = ["\u0001"] * (b - a)
    masked = "".join(mask)
    parens = list(re.finditer(r"\(([^()\r\n]*)\)", masked))
    emitted = []

    for a, b, label, url in links:
        parent = next((p for p in parens if p.start() < a - start < p.end()), None)
        citation_group = False
        if parent:
            rest = _LEAD.sub("", parent[1]).replace("\u0001", "").strip(" ;,")
            citation_group = not rest or all(
                author_year(piece.strip()) for piece in rest.split(";") if piece.strip()
            )
        match = author_year(label)
        linked_legal = _LEGAL.search(label)
        if match:
            syntax = "author-year-link" if parent else "author-year-link-narrative"
        elif linked_legal:
            syntax = "legal-locator"
        elif _CUE.search(raw[max(0, a - start - 60) : a - start]) or (
            citation_group and re.match(r"https?://[^/]+/[^/?#]", url)
        ):
            syntax = "title-link"
        else:
            continue
        emitted.append(
            Anchor(
                a,
                b,
                syntax,
                label,
                ((label, url, url),),
                bool(parent),
                linked_legal.group() if linked_legal else None,
            )
        )

    for group in parens:
        inner = _LEAD.sub("", group[1])
        begin = group.start(1) + len(group[1]) - len(inner)
        for part in re.finditer(r"[^;]+", inner):
            label = part.group().strip()
            match = author_year(label)
            if match:
                a = (
                    start
                    + begin
                    + part.start()
                    + len(part.group())
                    - len(part.group().lstrip())
                )
                key = "author-year:" + match["author"].casefold() + ":" + match["year"]
                emitted.append(
                    Anchor(
                        a,
                        a + len(label),
                        "author-year",
                        label,
                        (refs.get(key, (label, None, key)),),
                        True,
                    )
                )

    occupied = [(anchor.start, anchor.end) for anchor in emitted]

    def free(match):
        return not any(
            start + match.start() < b and a < start + match.end() for a, b in occupied
        )

    for match in _NARRATIVE.finditer(masked):
        if free(match) and match["author"][0].isupper():
            key = "author-year:" + match["author"].casefold() + ":" + match["year"]
            emitted.append(
                Anchor(
                    start + match.start(),
                    start + match.end(),
                    "author-year-narrative",
                    match.group(),
                    (refs.get(key, (match.group(), None, key)),),
                )
            )
    for pattern, syntax in ((_NUMERIC, "numeric"), (_FOOTNOTE, "footnote")):
        for match in pattern.finditer(masked):
            if syntax == "footnote" and not any(
                seg.reason == "footnote-ref"
                and seg.start <= start + match.start() < seg.end
                for seg in doc.tm.segments
            ):
                continue
            values = _numeric_ids(match[1]) if syntax == "numeric" else [match[1]]
            if values:
                keys = [f"{syntax}:{value}" for value in values]
                sources = tuple(refs.get(key, (key, None, key)) for key in keys)
                emitted.append(
                    Anchor(
                        start + match.start(),
                        start + match.end(),
                        syntax,
                        match.group(),
                        sources,
                    )
                )
    for match in _URL.finditer(masked):
        url = _trim_url(match.group())
        a = start + match.start()
        b = a + len(url)
        if a > start and doc.text[a - 1 : b + 1] == f"<{url}>":
            a, b = a - 1, b + 1
        emitted.append(Anchor(a, b, "bare-url", url, ((url, url, url),)))
    for seg in doc.tm.segments:
        if seg.reason != "latex-cite" or not start <= seg.start < seg.end <= end:
            continue
        match = _LATEX_CITE.fullmatch(doc.text[seg.start : seg.end])
        if match:
            keys = [key.strip() for key in match[1].split(",") if key.strip()]
            sources = tuple((key, None, "latex:" + key) for key in dict.fromkeys(keys))
            emitted.append(Anchor(seg.start, seg.end, "latex-cite", match[1], sources))
    for match in _LEGAL.finditer(masked):
        locator = match.group()
        if not free(match) or (
            locator.casefold().startswith("section") and not _INSTRUMENT.search(masked)
        ):
            continue
        emitted.append(
            Anchor(
                start + match.start(),
                start + match.end(),
                "legal-locator",
                locator,
                legal_locator=locator,
            )
        )
    return sorted(emitted, key=lambda anchor: (anchor.start, anchor.end))


def scan_citations(document):
    """Yield (paragraph, anchor) pairs with one anchor per citation instance."""
    excluded, reference_ranges = _reference_ranges(document)
    doc = document.doc
    ref_defs = _reference_definitions(doc, reference_ranges)
    for match in re.finditer(r"^\s*\[\^([^\]\s]+)\]:[ \t]*([^\r\n]+)", doc.text, re.M):
        if doc.sel_start <= match.start() <= match.end() <= doc.sel_end:
            key = "footnote:" + match[1]
            link = _URL.search(match[2])
            ref_defs.setdefault(
                key, (match[2], _trim_url(link.group()) if link else None, key)
            )
    links = list(_link_candidates(doc))
    for paragraph, start, end in _paragraph_ranges(document, excluded):
        local = [item for item in links if start <= item[0] < item[1] <= end]
        for anchor in _paragraph_anchors(doc, start, end, local, ref_defs):
            yield paragraph, anchor
