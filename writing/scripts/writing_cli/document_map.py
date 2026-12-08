"""One exact source and two mapped views for emission producers."""

from __future__ import annotations

import html
import json
import os
import re
import unicodedata
from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass
from hashlib import blake2b

from .coordinates import Coordinates
from .textmap import TEXT

ID_ALGORITHM = "blake2b-128-short48-v1"
SELECTION_POLICY = "complete-units-v1"
WORD_RE = re.compile(r"[^\W_]+(?:[’'-][^\W_]+)*", re.UNICODE)
_UNIT_PREFIX = {"section": "sec", "paragraph": "p", "sentence": "s"}
_HEADING = re.compile(r"^ {0,3}(#{1,6})[ \t]+.*$", re.M)
_SETEXT = re.compile(r"^ {0,3}(=+|-+)[ \t]*\r?$")
_ABBREVIATION = re.compile(
    r"(?:\b(?:Dr|Mr|Mrs|Ms|Prof|St|Fig|No|vs|e\.g|i\.e|et al)"
    r"|\b(?:[A-Z]\.)+[A-Z]|\b[A-Z])\.$",
    re.I,
)
_SENTENCE_END = re.compile(r"""[.!?]+["'”’\)\]]*(?=\s|$)""")
_FOOTNOTE = re.compile(r"\[\^[^\]\n]+\]")
_URL = re.compile(r"""<?(?:https?://|ftp://|mailto:)[^\s<>"']+>?""")
_NUMERIC_CITATION = re.compile(r"\[\s*\d+(?:\s*[,;–-]\s*\d+)*\s*\]")
_AUTHOR_YEAR = re.compile(
    r"(?:(?:see(?: also)?|cf\.|e\.g\.,?)\s+)?"
    r"(?:[A-Z][\w’'-]*(?:,?\s+(?:[A-Z][\w’'-]*|and|&|et al\.?|de|van))*"
    r"\s*,?\s*)?(?:18|19|20)\d{2}[a-z]?"
    r"(?:\s*,\s*(?:pp?\.\s*\d+(?:[–-]\d+)?|(?:18|19|20)\d{2}[a-z]?))*",
)
_PARENS = re.compile(r"\(([^()\n]+)\)")


def _digest(*parts: str) -> str:
    payload = json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode()
    return blake2b(payload, digest_size=16).hexdigest()


def _normalized(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).split())


@dataclass(frozen=True)
class Run:
    op: str
    start: int
    end: int
    target_start: int
    target_end: int


class Projection:
    """Ordered runs with implicit gaps on the source side."""

    def __init__(self, source: Coordinates, pieces):
        self.source = source
        self.runs: list[Run] = []
        chunks = []
        cursor = 0
        for start, end, piece in pieces:
            if not piece:
                continue
            op = "copy" if source.text[start:end] == piece else "replace"
            if start == end:
                op = "separator"
            if (
                op == "copy"
                and self.runs
                and self.runs[-1].op == "copy"
                and self.runs[-1].end == start
            ):
                previous = self.runs.pop()
                run = Run(
                    op, previous.start, end, previous.target_start, cursor + len(piece)
                )
            else:
                run = Run(op, start, end, cursor, cursor + len(piece))
            self.runs.append(run)
            chunks.append(piece)
            cursor = run.target_end
        self.target = Coordinates("".join(chunks))
        self._source_ends = [run.end for run in self.runs]
        self._target_ends = [run.target_end for run in self.runs]

    def project(
        self, start: int, end: int, *, reverse: bool = False
    ) -> list[tuple[int, int]]:
        if start >= end:
            return []
        projected = []
        ends = self._target_ends if reverse else self._source_ends
        first = bisect_right(ends, start)
        for index in range(first, len(self.runs)):
            run = self.runs[index]
            a, b = run.start, run.end
            c, d = run.target_start, run.target_end
            if reverse:
                a, b, c, d = c, d, a, b
            if a >= end:
                break
            lo, hi = max(start, a), min(end, b)
            if lo >= hi:
                # A forward projection includes inserted spaces inside the source span.
                if a == b and start < a < end:
                    projected.append((c, d))
                continue
            if c == d:
                continue
            if run.op == "copy":
                projected.append((c + lo - a, c + hi - a))
            else:
                projected.append((c, d))
        return _merged(projected)

    def as_list(self) -> list[dict]:
        return [
            {
                "op": run.op,
                "source": self.source.span(run.start, run.end),
                "target": self.target.span(run.target_start, run.target_end),
            }
            for run in self.runs
        ]


def _merged(ranges) -> list[tuple[int, int]]:
    merged: list[tuple[int, int]] = []
    for a, b in ranges:
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
        else:
            merged.append((a, b))
    return merged


def _display_pieces(doc):
    for segment in doc.tm.segments:
        start, end = segment.start, segment.end
        piece = doc.text[start:end]
        reason = segment.reason
        if reason == "html-entity":
            yield start, end, html.unescape(piece)
        elif segment.kind == TEXT or reason in {"footnote-ref", "url"}:
            # Keep original line breaks. Renderers need no independent offset normalisation.
            yield start, end, piece
        elif reason == "autolink":
            yield start + 1, end - 1, piece[1:-1]
        elif reason in {"inline-code", "inline-math", "image"}:
            yield start, start, " "
        elif reason in {"table-pipe", "table-delimiter"}:
            yield start, end, " " if reason == "table-pipe" else "\n"
        elif "\n" in piece:
            # Retain exact source line breaks while removing the hidden body.
            for newline in re.finditer(r"\r?\n", piece):
                yield start + newline.start(), start + newline.end(), newline.group()


def _citation_ranges(display: str, linked: list[tuple[int, int]]):
    candidates = [
        match.span()
        for pattern in (_FOOTNOTE, _NUMERIC_CITATION)
        for match in pattern.finditer(display)
    ]
    for url in _URL.finditer(display):
        # A terminal punctuation mark following a bare URL still belongs to the sentence.
        word = url.group().rstrip(".,;:!?")
        while word.endswith(")") and word.count(")") > word.count("("):
            word = word[:-1]
        candidates.append((url.start(), url.start() + len(word)))
    link_index = 0
    for match in _PARENS.finditer(display):
        while link_index < len(linked) and linked[link_index][1] <= match.start():
            link_index += 1
        inside_links = []
        for index in range(link_index, len(linked)):
            start, end = linked[index]
            if start >= match.end():
                break
            if match.start() < start and end < match.end():
                inside_links.append((start - match.start(1), end - match.start(1)))
        inner = match.group(1).strip()
        if inside_links:
            remainder = match.group(1)
            for start, end in reversed(inside_links):
                remainder = remainder[:start] + "@" + remainder[end:]
            remainder = re.sub(
                r"\b(?:see|also|cf|and|at)\b\.?", "", remainder, flags=re.I
            )
            parts = [part.strip() for part in re.split(r"\s*;\s*", remainder)]
            if all(
                _AUTHOR_YEAR.fullmatch(part)
                or (
                    "@" in part
                    and not re.search(r"[A-Za-z]", re.sub(r"\b\d{4}[a-z]\b", "", part))
                )
                for part in parts
            ):
                candidates.append(match.span())
                continue
        parts = re.split(r"\s*;\s*", inner)
        if all(_AUTHOR_YEAR.fullmatch(part) for part in parts):
            candidates.append(match.span())
    return _merged(sorted(candidates))


def _prose_pieces(display: str, removed):
    cursor = 0
    for start, end in removed:
        # Keep punctuation adjacent to the preceding words, and never glue words together.
        if end < len(display) and display[end] in ".,;:!?)]":
            while start > cursor and display[start - 1] in " \t":
                start -= 1
        yield cursor, start, display[cursor:start]
        if (
            start
            and end < len(display)
            and display[start - 1].isalnum()
            and display[end].isalnum()
        ):
            yield start, start, " "
        cursor = end
    yield cursor, len(display), display[cursor:]


class DocumentMap:
    def __init__(self, doc, logical_key: str | None = None, project_root=None):
        self.doc = doc
        if logical_key is not None:
            identity = ("logical", logical_key)
        elif doc.abspath:
            root = project_root or _project_root(doc.abspath)
            path = os.path.relpath(os.path.realpath(doc.abspath), root)
            identity = ("file", path.replace(os.sep, "/"))
        else:
            identity = ("chunk", doc.path, str(doc.line_offset), doc.sha256)
        self.document_id = "doc_" + _digest(*identity)
        original = Coordinates(doc.text, doc.line_offset + 1)
        self._display = Projection(original, _display_pieces(doc))
        linked = [
            interval
            for link in doc.tm.links
            for interval in self._display.project(link.label_start, link.label_end)
        ]
        display = self._display.target
        self._prose = Projection(
            display, _prose_pieces(display.text, _citation_ranges(display.text, linked))
        )
        self.coordinates = {
            "original": original,
            "display": display,
            "prose": self._prose.target,
        }
        self.views = {key: view.text for key, view in self.coordinates.items()}
        self.sections, self.paragraphs, self.sentences = [], [], []
        self._unit_digests = {}
        self._segment_ends = [segment.end for segment in doc.tm.segments]
        self._segment()

    def spans(self, start: int, end: int, view: str = "original") -> dict:
        self.coordinates[view].span(start, end)
        ranges = {view: [(start, end)]}
        if view == "original":
            ranges["display"] = self._display.project(start, end)
        if view == "prose":
            ranges["display"] = self._prose.project(start, end, reverse=True)
        if view != "original":
            ranges["original"] = self._through(
                self._display, ranges["display"], reverse=True
            )
        if view != "prose":
            ranges["prose"] = self._through(self._prose, ranges["display"])
        return {
            key: [
                self.coordinates[key].span(a, b, lines=key == "original")
                for a, b in positions
            ]
            for key, positions in ranges.items()
        }

    @staticmethod
    def _through(projection: Projection, positions, reverse: bool = False):
        return _merged(
            item
            for a, b in positions
            for item in projection.project(a, b, reverse=reverse)
        )

    def unit_text(self, unit: dict, view: str = "prose") -> str:
        # Some projections are disjoint. The unit's text is in whole-view order.
        return "".join(
            self.views[view][a:b] for a, b in (s["chars"] for s in unit["spans"][view])
        )

    def units(self, kind: str, selected: bool = True):
        group = {
            "section": self.sections,
            "paragraph": self.paragraphs,
            "sentence": self.sentences,
        }[kind]
        for unit in group:
            spans = unit["spans"]["original"]
            if not selected or (
                spans
                and all(
                    self.doc.sel_start
                    <= s["chars"][0]
                    <= s["chars"][1]
                    <= self.doc.sel_end
                    for s in spans
                )
            ):
                yield unit

    def as_dict(self, include_text: bool = False) -> dict:
        original = self.coordinates["original"]
        data = {
            "id": self.document_id,
            "input_sha256": self.doc.sha256,
            "id_algorithm": ID_ALGORITHM,
            "path": self.doc.path,
            "coordinate_basis": "file" if self.doc.abspath else "chunk",
            "line_origin": original.line_origin,
            "selection": original.span(
                self.doc.sel_start, self.doc.sel_end, lines=True
            ),
            "selection_policy": SELECTION_POLICY,
            "views": {
                key: coords.receipt() for key, coords in self.coordinates.items()
            },
            "maps": {
                "original_to_display": self._display.as_list(),
                "display_to_prose": self._prose.as_list(),
            },
            "sections": self.sections,
            "paragraphs": self.paragraphs,
            "sentences": self.sentences,
            "unit_digests": self._unit_digests,
        }
        if include_text:
            data["text"] = {"display": self.views["display"]}
        return data

    def _segment(self):
        sections = _sections(self)
        paragraphs = []
        sentences = []
        prose = self.views["prose"]
        original = self.coordinates["original"]
        paragraph_counts = Counter()
        sentence_per_line = Counter()
        for section_index, (_, start, body_end, _, _) in enumerate(sections):
            ranges = self.spans(start, body_end)["prose"]
            if not ranges:
                continue
            first, last = ranges[0]["chars"][0], ranges[-1]["chars"][1]
            for a, b, role in self._paragraphs(first, last):
                if not WORD_RE.search(prose, a, b):
                    continue
                paragraph_counts[section_index] += 1
                paragraphs.append(
                    (section_index, paragraph_counts[section_index], a, b, role)
                )
                for ordinal, (s, e) in enumerate(_sentences(prose, a, b), 1):
                    spans = self.spans(s, e, "prose")
                    line, _ = original.line_col(spans["original"][0]["chars"][0])
                    sentence_per_line[line] += 1
                    sentences.append(
                        (
                            len(paragraphs) - 1,
                            ordinal,
                            s,
                            e,
                            f"L{line}.{sentence_per_line[line]}",
                        )
                    )
        s_material = [
            (label, sections[parent][3] if parent is not None else "", label)
            for _, _, _, label, parent in sections
        ]
        p_material = [
            (prose[a:b], sections[parent][3], "") for parent, _, a, b, _ in paragraphs
        ]
        n_material = [
            (prose[a:b], p_material[parent][0], "") for parent, _, a, b, _ in sentences
        ]
        ids = _unit_ids(
            self.document_id,
            {"section": s_material, "paragraph": p_material, "sentence": n_material},
        )
        section_names = []
        section_ordinals = Counter()
        for index, (
            (begin, _, end, label, parent),
            (unit_id, basis, digest),
        ) in enumerate(zip(sections, ids["section"])):
            ordinal = section_ordinals[parent]
            section_ordinals[parent] += 1
            locator = (
                "Opening"
                if not index
                else "§" + ".".join(str(i) for i in _section_number(sections, index))
            )
            section_names.append(locator)
            level = sections.levels[index]
            inclusive_end = sections.ends[index]
            self.sections.append(
                _unit(
                    unit_id,
                    "section",
                    ids["section"][parent][0] if parent is not None else None,
                    ordinal,
                    label,
                    locator,
                    None,
                    self.spans(begin, inclusive_end),
                    basis,
                    level=level,
                    child_ids=[],
                    direct_spans=self.spans(begin, end),
                )
            )
            self._unit_digests[unit_id] = digest
            if parent is not None:
                self.sections[parent]["child_ids"].append(unit_id)
        for (parent, ordinal, a, b, role), (unit_id, basis, digest) in zip(
            paragraphs, ids["paragraph"]
        ):
            locator = f"{section_names[parent]} ¶{ordinal}"
            self.paragraphs.append(
                _unit(
                    unit_id,
                    "paragraph",
                    self.sections[parent]["id"],
                    ordinal,
                    f"Paragraph {ordinal}",
                    locator,
                    None,
                    self._unit_spans(a, b),
                    basis,
                    sentence_ids=[],
                    role=role,
                )
            )
            self.sections[parent]["child_ids"].append(unit_id)
            self._unit_digests[unit_id] = digest
        for (parent, ordinal, a, b, legacy), (unit_id, basis, digest) in zip(
            sentences, ids["sentence"]
        ):
            paragraph = self.paragraphs[parent]
            locator = f"{paragraph['locator']} s{ordinal}"
            self.sentences.append(
                _unit(
                    unit_id,
                    "sentence",
                    paragraph["id"],
                    ordinal,
                    f"Sentence {ordinal}",
                    locator,
                    legacy,
                    self._unit_spans(a, b),
                    basis,
                    words=len(WORD_RE.findall(prose[a:b])),
                )
            )
            paragraph["sentence_ids"].append(unit_id)
            self._unit_digests[unit_id] = digest

    def _paragraphs(self, start: int, end: int):
        """Consecutive prose lines of the same block role form a paragraph."""
        prose = self.views["prose"]
        original = self.coordinates["original"]
        current = None
        for line in re.finditer(r"[^\r\n]*(?:\r?\n|$)", prose[start:end]):
            a, b = start + line.start(), start + line.end()
            if a == b:
                continue
            body = line.group()
            stripped = body.strip()
            if not stripped:
                if current is not None:
                    yield current
                    current = None
                continue
            a += len(body) - len(body.lstrip())
            b = start + line.start() + len(body.rstrip())
            source = self.spans(a, b, "prose")["original"]
            if not source:
                continue
            offset = source[0]["chars"][0]
            line_index = bisect_right(original.lines, offset) - 1
            raw_start = original.lines[line_index]
            raw_end = (
                original.lines[line_index + 1]
                if line_index + 1 < len(original.lines)
                else len(original.text)
            )
            raw = original.text[raw_start:raw_end]
            role = "prose"
            if self.doc.fmt == "md":
                segment_index = bisect_right(self._segment_ends, raw_start)
                while segment_index < len(self.doc.tm.segments):
                    segment = self.doc.tm.segments[segment_index]
                    if segment.start >= raw_end:
                        break
                    if segment.reason == "table-pipe":
                        role = "table"
                        break
                    if segment.reason == "list-marker":
                        role = "list"
                        break
                    segment_index += 1
                if role == "prose" and re.match(
                    r"^\s*(?:Caption:|(?:Figure|Table)\s+\d+\s*[.:–—])", raw, re.I
                ):
                    role = "caption"
                if (
                    role == "prose"
                    and current
                    and current[2] == "list"
                    and raw.startswith(("  ", "\t"))
                ):
                    role = "list"
            if current is not None and current[2] != role:
                yield current
                current = None
            current = (current[0] if current else a, b, role)
        if current is not None:
            yield current

    def _unit_spans(self, start: int, end: int):
        spans = self.spans(start, end, "prose")
        # Display needs the actual sentence, including citations internal to its boundaries.
        if spans["display"]:
            left = spans["display"][0]["chars"][0]
            right = spans["display"][-1]["chars"][1]
            while footnote := _FOOTNOTE.match(self.views["display"], right):
                right = footnote.end()
            spans["display"] = [self.coordinates["display"].span(left, right)]
            source = self._display.project(left, right, reverse=True)
            if source:
                spans["original"] = [
                    self.coordinates["original"].span(
                        source[0][0], source[-1][1], lines=True
                    )
                ]
        return spans


def _project_root(path):
    parent = os.path.dirname(os.path.realpath(path))
    while parent != os.path.dirname(parent):
        if os.path.exists(os.path.join(parent, ".git")):
            return parent
        parent = os.path.dirname(parent)
    return os.getcwd()


def _sentences(text, start, end):
    cursor = start
    for match in _SENTENCE_END.finditer(text, start, end):
        stop = match.end()
        if stop < end and _ABBREVIATION.search(text[max(cursor, stop - 25) : stop]):
            continue
        if WORD_RE.search(text, cursor, stop):
            yield cursor, stop
            cursor = stop
            while cursor < end and text[cursor].isspace():
                cursor += 1
    if WORD_RE.search(text, cursor, end):
        yield cursor, end


class _Sections(list):
    def __init__(self):
        super().__init__()
        self.levels = []
        self.ends = []


def _sections(document):
    doc = document.doc
    headings = []
    if doc.fmt == "md":
        for match in _HEADING.finditer(doc.text):
            if not doc.tm.overlaps_hidden(match.start(1), match.end(1)):
                end = min(match.end() + 1, len(doc.text))
                label = _normalized(
                    "".join(
                        document.views["display"][a:b]
                        for a, b in document._display.project(match.end(1), match.end())
                    )
                )
                headings.append((match.start(), end, len(match.group(1)), label))
        lines = list(re.finditer(r"[^\n]*(?:\n|$)", doc.text))
        for previous, line in zip(lines, lines[1:]):
            underline = _SETEXT.fullmatch(line.group().rstrip("\n"))
            if not underline or not previous.group().strip():
                continue
            if not any(
                seg.reason in ("setext-underline", "thematic-break")
                and seg.start == line.start()
                for seg in doc.tm.segments
            ):
                continue
            if _HEADING.match(previous.group()):
                continue
            label = _normalized(
                "".join(
                    document.views["display"][a:b]
                    for a, b in document._display.project(
                        previous.start(), previous.end()
                    )
                )
            )
            headings.append(
                (
                    previous.start(),
                    line.end(),
                    1 if underline.group(1)[0] == "=" else 2,
                    label,
                )
            )
    headings.sort()
    result = _Sections()
    result.append(
        (0, 0, headings[0][0] if headings else len(doc.text), "Opening", None)
    )
    result.levels.append(0)
    result.ends.append(result[0][2])
    stack = []
    for index, (start, body, level, title) in enumerate(headings):
        while stack and result.levels[stack[-1]] >= level:
            result.ends[stack.pop()] = start
        parent = stack[-1] if stack else None
        next_start = (
            headings[index + 1][0] if index + 1 < len(headings) else len(doc.text)
        )
        result.append((start, body, next_start, title, parent))
        result.levels.append(level)
        result.ends.append(len(doc.text))
        stack.append(index + 1)
    return result


def _section_number(sections, index):
    numbers = []
    while index is not None:
        parent = sections[index][4]
        numbers.append(
            sum(1 for section in sections[1 : index + 1] if section[4] == parent)
        )
        index = parent
    return reversed(numbers)


def _unit(
    unit_id,
    kind,
    parent_id,
    ordinal,
    label,
    locator,
    legacy,
    spans,
    match_basis,
    **fields,
):
    return {
        "id": unit_id,
        "kind": kind,
        "parent_id": parent_id,
        "ordinal": ordinal,
        "label": label,
        "locator": locator,
        "legacy_locator": legacy,
        "spans": spans,
        "match_basis": match_basis,
        **fields,
    }


def _unit_ids(document_id, groups):
    candidates = defaultdict(list)
    for kind, entries in groups.items():
        texts = [_normalized(content) for content, _, _ in entries]
        counts = Counter(texts)
        context = [
            (
                texts[index],
                _normalized(parent),
                texts[index - 1] if index else "",
                texts[index + 1] if index + 1 < len(texts) else "",
            )
            for index, (_, parent, _) in enumerate(entries)
        ]
        context_counts = Counter(context)
        occurrences = Counter()
        for index, text in enumerate(texts):
            basis = "content"
            disambiguator = ()
            if counts[text] > 1:
                basis = "context"
                disambiguator = context[index][1:]
                if context_counts[context[index]] > 1:
                    basis = "ordinal"
                    occurrences[context[index]] += 1
                    disambiguator += (str(occurrences[context[index]]),)
            full = _digest(document_id, kind, text, *disambiguator)
            candidates[kind].append((full, basis, text, disambiguator))
    results = {}
    for kind, rows in candidates.items():
        prefix = _UNIT_PREFIX[kind] + "_"
        taken = {full[:12] for full, *_ in rows}
        assigned = {}
        used = set()
        for index in sorted(range(len(rows)), key=rows.__getitem__):
            full, basis, text, disambiguator = rows[index]
            short = full[:12]
            if short in used:
                salt = 0
                while True:
                    salt += 1
                    candidate = blake2b(
                        json.dumps(
                            (full, text, disambiguator, salt), ensure_ascii=False
                        ).encode(),
                        digest_size=16,
                    ).hexdigest()[:12]
                    if candidate not in taken:
                        taken.add(candidate)
                        short = candidate
                        break
            used.add(short)
            assigned[index] = (short, basis, full)
        results[kind] = [
            (prefix + assigned[i][0], *assigned[i][1:]) for i in range(len(rows))
        ]
    return results


def build_document_map(
    doc, logical_key: str | None = None, project_root=None
) -> DocumentMap:
    return DocumentMap(doc, logical_key, project_root)
