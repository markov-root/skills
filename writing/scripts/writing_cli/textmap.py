"""The text map: which characters of a document are prose, and where they are.

Every check reads prose through this module and reports locations in the
ORIGINAL input. A per-character mask classifies the document:

- ``TEXT``   prose a checker may read and flag;
- ``SYNTAX`` markup around prose (``#``, ``**``, ``[``, list markers, table pipes);
- ``HIDDEN`` content that is not prose (code, math, link targets, URLs, HTML,
  front matter, reference definitions, LaTeX preamble and commands).

Integrity (ADR 0010 §7 D1): research 0004 found a regex mask that silently hid
41% of a document. Two mechanical invariants guard against that class of bug:
inline markup never crosses a paragraph break, and the segments partition the
text exactly. A violation raises ``TextMapIntegrityError`` (exit 5). The
``masked_ratio`` and the largest masked block are reported on every input so an
over-eager mask is visible even when no invariant breaks.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field

TEXT, SYNTAX, HIDDEN = 0, 1, 2
KIND_NAMES = {TEXT: "text", SYNTAX: "syntax", HIDDEN: "hidden"}

# Hidden blocks allowed to span blank lines (multi-paragraph by nature).
_BLOCK_KINDS = (
    "front-matter",
    "fenced-code",
    "math-block",
    "html-block",
    "latex-preamble",
    "latex-env",
    "indented-code",
    # recognised comments and tracked changes (comments.py): explicit delimiters, may span paragraphs
    "comment",
    "comment-thread",
    "comment-anchor",
    "tracked-deletion",
    "tracked-markup",
)
_COMMENT_KINDS = ("comment", "comment-thread", "comment-anchor", "tracked-deletion", "tracked-markup")


class TextMapIntegrityError(Exception):
    """The text map violated an invariant; reporting locations would be unsafe."""


@dataclass(frozen=True)
class Segment:
    start: int
    end: int
    kind: int
    reason: str = ""  # why it is masked: "fenced-code", "link-target", ...

    @property
    def length(self) -> int:
        return self.end - self.start


@dataclass(frozen=True)
class LinkSpan:
    """The source boundaries of one parsed Markdown link, before mask coalescing."""

    start: int
    label_end: int
    end: int

    @property
    def label_start(self) -> int:
        return self.start + 1


@dataclass
class TextMap:
    text: str
    fmt: str
    segments: list[Segment]
    _line_starts: list[int] = field(default_factory=list, repr=False)
    comment_stats: dict = field(default_factory=dict)
    comments_hidden: bool = True
    redact_annotation: bool = False
    links: list[LinkSpan] = field(default_factory=list)
    data_images: list[tuple[int, int]] = field(default_factory=list, repr=False)

    # ------------------------------------------------------------------ geometry
    def line_starts(self) -> list[int]:
        if not self._line_starts:
            starts = [0]
            starts.extend(m.end() for m in re.finditer("\n", self.text))
            self._line_starts = starts
        return self._line_starts

    def line_col(self, offset: int) -> tuple[int, int]:
        """1-based line and column (code points) of a code-point offset."""
        starts = self.line_starts()
        lo, hi = 0, len(starts) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if starts[mid] <= offset:
                lo = mid
            else:
                hi = mid - 1
        return lo + 1, offset - starts[lo] + 1

    def line_range_to_offsets(self, first: int, last: int) -> tuple[int, int]:
        starts = self.line_starts()
        n = len(starts)
        if first < 1 or last < first or first > n:
            raise ValueError(f"line range {first}-{last} outside 1-{n}")
        end = starts[last] if last < n else len(self.text)
        return starts[first - 1], end

    # ------------------------------------------------------------------ queries
    def prose_chars(self, start: int = 0, end: int | None = None) -> int:
        """Non-whitespace prose characters in [start, end): the unit of coverage (D2)."""
        end = len(self.text) if end is None else end
        total = 0
        for s in self.segments:
            if s.kind == TEXT and s.end > start and s.start < end:
                piece = self.text[max(s.start, start):min(s.end, end)]
                total += len(piece) - sum(1 for c in piece if c.isspace())
        return total

    def masked_ratio(self) -> float:
        total = len(self.text)
        if not total:
            return 0.0
        return round(sum(s.length for s in self.segments if s.kind != TEXT) / total, 4)

    def suspicious_mask(self, ratio_limit: float = 0.35, inline_limit: int = 400) -> str | None:
        """Why this mask looks wrong, or None (D1). Block kinds may be large; inline ones may not."""
        inline = [s for s in self.segments if s.kind == HIDDEN and s.reason not in _BLOCK_KINDS
                  and s.reason not in ("reference-definition",)]
        big = max(inline, key=lambda s: s.length, default=None)
        if big and big.length > inline_limit:
            l1, _ = self.line_col(big.start)
            l2, _ = self.line_col(big.end - 1)
            return f"one inline '{big.reason}' span hides {big.length} chars (lines {l1}-{l2})"
        html = sum(s.length for s in self.segments if s.reason in ("html-block", "html-inline"))
        if len(self.text) >= 2000 and html / len(self.text) > 0.5:
            return (f"{html / len(self.text):.0%} of the input is HTML, so its text is hidden from checkers; "
                    "convert it first (gdoc-comments for a Google Docs export, document-to-markdown otherwise)")
        non_comment = sum(s.length for s in self.segments if s.kind != TEXT and s.reason not in _COMMENT_KINDS)
        ratio = non_comment / len(self.text) if self.text else 0.0
        if len(self.text) >= 2000 and ratio > ratio_limit:
            return f"{ratio:.0%} of the text is hidden from checkers (recognised comments excluded)"
        return None

    def largest_masked_block(self) -> Segment | None:
        masked = [s for s in self.segments if s.kind == HIDDEN]
        return max(masked, key=lambda s: s.length) if masked else None

    def is_prose_span(self, start: int, end: int) -> bool:
        """True when every character of [start, end) is TEXT (fix safety)."""
        if start >= end:
            # An insertion point: prose on at least one side.
            return any(s.kind == TEXT and s.start <= start <= s.end for s in self.segments)
        return all(s.kind == TEXT for s in self.segments if s.start < end and s.end > start)

    def overlaps_hidden(self, start: int, end: int) -> bool:
        lo, hi = (start, end) if end > start else (start, start + 1)
        return any(s.kind == HIDDEN and s.start < hi and s.end > lo for s in self.segments)

    def hidden_regions(self) -> list[tuple[int, int]]:
        return [(s.start, s.end) for s in self.segments if s.kind == HIDDEN]

    def paragraphs(self, start: int = 0, end: int | None = None) -> list[tuple[int, int]]:
        """Spans of consecutive non-blank lines containing prose, clipped to [start, end)."""
        end = len(self.text) if end is None else end
        out = []
        for m in re.finditer(r"(?:[^\n]*\S[^\n]*(?:\n|$))+", self.text):
            s, e = max(m.start(), start), min(m.end(), end)
            if s < e and self.prose_chars(s, e) > 0:
                out.append((s, e))
        return out

    def redact_data_images(self, start: int, end: int) -> str:
        """Blank embedded image payloads while retaining source character widths."""
        cursor = start
        pieces = []
        for image_start, image_end in self.data_images:
            a, b = max(image_start, start), min(image_end, end)
            if a < b:
                pieces.extend((self.text[cursor:a], " " * (b - a)))
                cursor = b
        pieces.append(self.text[cursor:end])
        return "".join(pieces)

    def annotation(self, start: int = 0, end: int | None = None) -> list[dict]:
        """LanguageTool AnnotatedText for [start, end): offsets map back exactly."""
        end = len(self.text) if end is None else end
        items: list[dict] = []
        for s in self.segments:
            a, b = max(s.start, start), min(s.end, end)
            if a >= b:
                continue
            piece = self.redact_data_images(a, b)
            if s.kind == TEXT:
                items.append({"text": piece})
            else:
                interp = _interpret_as(s.reason, piece)
                if self.redact_annotation:
                    # AnnotatedText offsets count UTF-16. Keep source widths while
                    # excluding the original hidden content from the request.
                    piece = "".join(
                        char if char in "\r\n" else "\U00010000" if ord(char) > 0xFFFF else " "
                        for char in piece
                    )
                item = {"markup": piece}
                if interp:
                    item["interpretAs"] = interp
                items.append(item)
        return items

    def summary(self) -> dict:
        big = self.largest_masked_block()
        out = {
            "format": self.fmt,
            "chars": len(self.text),
            "prose_chars": self.prose_chars(),
            "masked_ratio": self.masked_ratio(),
        }
        if self.comments_hidden:
            chars = sum(s.length for s in self.segments if s.reason in _COMMENT_KINDS and s.kind == HIDDEN)
            out["comments"] = {"hidden": True, "found": self.comment_stats, "hidden_chars": chars}
        else:
            out["comments"] = {"hidden": False, "note": "--include-comments: comments are checked as prose"}
        if big:
            l1, _ = self.line_col(big.start)
            l2, _ = self.line_col(max(big.start, big.end - 1))
            out["largest_masked_block"] = {
                "reason": big.reason,
                "chars": big.length,
                "lines": [l1, l2],
            }
        return out


def _interpret_as(reason: str, piece: str) -> str:
    """What LanguageTool should 'see' in place of masked content."""
    if reason == "html-entity":
        ch = html.unescape(piece)
        return " " if ch == "\xa0" else ch
    if reason in _BLOCK_KINDS or "\n\n" in piece:
        return "\n\n"
    if reason in (
        "inline-code",
        "inline-math",
        "url",
        "autolink",
        "latex-cite",
        "latex-ref",
        "html-inline",
        "footnote-ref",
    ):
        return "x"
    if reason == "table-pipe":
        return "\n\n"
    if "\n" in piece:
        return "\n"
    return ""


_DATA_IMAGE = re.compile(
    r"\bdata:image/[a-z0-9.+-]+(?:;[a-z0-9_.+-]+=[^\s;,<>\])]+)*;base64,[a-z0-9+/=_-]+",
    re.I,
)


def redact_embedded_data_images(text: str) -> str:
    """Blank ASCII data URI payloads in otherwise unprojected prompt material."""
    return _DATA_IMAGE.sub(lambda match: " " * len(match.group()), text)


# ============================================================================ build
def build(text: str, fmt: str, comments: bool = True) -> TextMap:
    """Classify `text`. With comments=True (default) reviewer comments and tracked
    deletions are HIDDEN and counted; comments=False checks them as prose."""
    if fmt not in ("md", "tex", "txt"):
        raise ValueError(f"unknown format {fmt!r}")
    mask = [TEXT] * len(text)
    reasons = [""] * len(text)
    blocks: list[tuple[int, int, str]] = []  # hidden blocks allowed to span paragraphs
    stats: dict = {}
    if comments:
        from . import comments as _comments

        def hide(a, b, reason):
            _set(mask, reasons, a, b, HIDDEN, reason)
            blocks.append((a, b, reason))

        def syntax(a, b, reason):
            _set(mask, reasons, a, b, SYNTAX, reason)
            blocks.append((a, b, reason))

        stats = _comments.mask(text, fmt, hide, syntax)
    links: list[LinkSpan] = []
    if fmt == "md":
        _mask_markdown(text, mask, reasons, blocks, links)
    elif fmt == "tex":
        _mask_latex(text, mask, reasons, blocks)
    data_images = [match.span() for match in _DATA_IMAGE.finditer(text)]
    for start, end in data_images:
        _set(mask, reasons, start, end, HIDDEN, "data-image")
    segments = _segments(text, mask, reasons)
    tm = TextMap(text=text, fmt=fmt, segments=segments, comment_stats=stats, comments_hidden=comments,
                 links=links, data_images=data_images)
    _verify(tm, blocks)
    return tm


def detect_format(name: str) -> str:
    low = name.lower()
    if low.endswith((".md", ".markdown", ".mdx", ".qmd", ".rmd")):
        return "md"
    if low.endswith((".tex", ".latex")):
        return "tex"
    return "txt"


def _set(mask, reasons, start, end, kind, reason):
    for i in range(start, end):
        if kind > mask[i]:  # HIDDEN wins over SYNTAX wins over TEXT
            mask[i] = kind
            reasons[i] = reason


def _segments(text, mask, reasons) -> list[Segment]:
    segs: list[Segment] = []
    if not text:
        return segs
    start = 0
    for i in range(1, len(text) + 1):
        if i == len(text) or mask[i] != mask[start] or reasons[i] != reasons[start]:
            segs.append(Segment(start, i, mask[start], reasons[start]))
            start = i
    return segs


def _verify(tm: TextMap, blocks) -> None:
    pos = 0
    for s in tm.segments:
        if s.start != pos or s.end <= s.start:
            raise TextMapIntegrityError(f"segments do not partition the text at offset {pos}")
        pos = s.end
    if pos != len(tm.text):
        raise TextMapIntegrityError("segments do not cover the whole text")
    allowed = [(a, b) for a, b, _ in blocks]
    for s in tm.segments:
        if s.kind == TEXT or s.reason in _BLOCK_KINDS:
            continue
        piece = tm.text[s.start : s.end]
        if re.search(r"\n[ \t]*\n", piece) and not any(
            a <= s.start and s.end <= b for a, b in allowed
        ):
            line, _ = tm.line_col(s.start)
            raise TextMapIntegrityError(
                f"inline markup '{s.reason}' crosses a paragraph break at line {line}; "
                "refusing to report locations from an unsafe mask"
            )


# ============================================================================ markdown
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_ATX = re.compile(r"^( {0,3}#{1,6})([ \t]+|$)")
_SETEXT = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")
_HR = re.compile(r"^ {0,3}((\*[ \t]*){3,}|(-[ \t]*){3,}|(_[ \t]*){3,})$")
_LIST = re.compile(r"^([ \t]*)([-*+]|\d{1,9}[.)])([ \t]+)(\[[ xX]\][ \t]+)?")
_QUOTE = re.compile(r"^[ \t]{0,3}(>[ \t]?)+")
_REFDEF = re.compile(r"^ {0,3}\[(?!\^)[^\]\n]+\]:[ \t]*\S")
_FOOTDEF = re.compile(r"^ {0,3}\[\^[^\]\n]+\]:[ \t]*")
_HTML_BLOCK = re.compile(r"^ {0,3}<(!--|/?[A-Za-z][A-Za-z0-9-]*(\s|/?>|$))")
_HTML_BLOCK_TAGS = set(
    "address article aside base basefont blockquote body caption center col colgroup dd details dialog "
    "dir div dl dt fieldset figcaption figure footer form frame frameset h1 h2 h3 h4 h5 h6 head header hr "
    "html iframe legend li link main menu menuitem nav noframes ol optgroup option p param search section "
    "summary table tbody td tfoot th thead title tr track ul script pre style textarea".split())


def _is_html_block_start(line: str) -> bool:
    """CommonMark HTML blocks: comments, block-level tags, or a line holding only one tag."""
    s = line.lstrip(" ")
    if len(line) - len(s) > 3 or not s.startswith("<"):
        return False
    if s.startswith(("<!--", "<?", "<!")):
        return True
    m = re.match(r"</?([A-Za-z][A-Za-z0-9-]*)", s)
    if not m:
        return False
    if m.group(1).lower() in _HTML_BLOCK_TAGS:
        return True
    return bool(re.match(r"</?[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*)?/?>\s*$", s))
_TABLE_DELIM = re.compile(r"^ {0,3}\|?[ \t]*:?-{1,}:?[ \t]*(\|[ \t]*:?-{1,}:?[ \t]*)*\|?[ \t]*$")
_URL = re.compile(
    r"\b(?:(?:https?|ftp)://|www\.)(?:[^\s<>()\[\]]|\([^\s<>()]*\))*(?:[^\s<>()\[\].,;:!?'\"]|\([^\s<>()]*\))"
    r"|\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
_EMAIL_AUTOLINK = re.compile(r"<[^\s<>@]+@[^\s<>]+>")
_HTML_INLINE = re.compile(r"<!--.*?-->|</?[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*)?/?>", re.S)


def _mask_markdown(text, mask, reasons, blocks, links):
    raw = text.split("\n")
    # CRLF: match on lines without the trailing \r; offsets use the raw lengths.
    lines = [ln[:-1] if ln.endswith("\r") else ln for ln in raw]
    starts, pos = [], 0
    for line in raw:
        starts.append(pos)
        pos += len(line) + 1

    def line_span(i, j):  # lines i..j inclusive, including the trailing newline of j
        end = starts[j] + len(raw[j]) + (1 if j < len(raw) - 1 else 0)
        return starts[i], end

    def hide_lines(i, j, reason):
        s, e = line_span(i, j)
        _set(mask, reasons, s, e, HIDDEN, reason)
        blocks.append((s, e, reason))

    i, n = 0, len(lines)
    # front matter
    first = lines[0].lstrip("\ufeff").strip() if n else ""
    if first in ("---", "+++"):
        closers = ("---", "...") if first == "---" else ("+++",)
        for j in range(1, n):
            if lines[j].strip() in closers:
                hide_lines(0, j, "front-matter")
                i = j + 1
                break
    prev_blank, in_list, list_col = True, False, 0
    while i < n:
        line = lines[i]
        stripped = line.strip()
        if not stripped:
            prev_blank = True
            i += 1
            continue
        fence_limit = list_col + 3 if in_list else 3
        m = re.match(r"^[ \t]*(`{3,}|~{3,})", line)
        if m and _indent(line) <= fence_limit and not (m.group(1)[0] == "`" and "`" in line[m.end():]):
            fence = m.group(1)
            j = i + 1
            close = re.compile(r"^[ \t]*" + re.escape(fence[0]) + "{" + str(len(fence)) + r",}[ \t]*$")
            while j < n and not (close.match(lines[j]) and _indent(lines[j]) <= fence_limit):
                j += 1
            hide_lines(i, min(j, n - 1), "fenced-code")
            i, prev_blank = j + 1, False
            continue
        if stripped.startswith("$$"):
            j = i
            if not (stripped.endswith("$$") and len(stripped) > 2):
                j = i + 1
                while j < n and "$$" not in lines[j]:
                    j += 1
            if j < n:  # an unclosed $$ hides nothing (never swallow the rest of the file)
                hide_lines(i, j, "math-block")
                i, prev_blank = j + 1, False
                continue
        if stripped.startswith("\\[") and not re.match(r"\\\[[^\]]{0,12}\]", stripped):
            j = i
            while j < n and "\\]" not in lines[j] and (j == i or lines[j].strip()):
                j += 1
            if j < n and "\\]" in lines[j]:
                hide_lines(i, j, "math-block")
                i, prev_blank = j + 1, False
                continue
        if prev_blank and _is_html_block_start(line):
            j = i
            if stripped.startswith("<!--"):
                while j < n and "-->" not in lines[j]:
                    j += 1
            else:
                while j + 1 < n and lines[j + 1].strip():
                    j += 1
            hide_lines(i, min(j, n - 1), "html-block")
            i, prev_blank = j + 1, False
            continue
        if prev_blank and _indent(line) >= (list_col + 4 if in_list else 4):
            j = i
            while j + 1 < n and (re.match(r"^( {4}|\t)", lines[j + 1]) or not lines[j + 1].strip()):
                j += 1
            while j > i and not lines[j].strip():
                j -= 1
            hide_lines(i, j, "indented-code")
            i, prev_blank = j + 1, False
            continue
        if _REFDEF.match(line):
            hide_lines(i, i, "reference-definition")
            i, prev_blank = i + 1, False
            continue
        # table: a header row followed by a delimiter row
        if "|" in line and i + 1 < n and _TABLE_DELIM.match(lines[i + 1]) and "-" in lines[i + 1]:
            j = i
            _mask_table_row(text, mask, reasons, starts[i], line)
            _set(mask, reasons, *line_span(i + 1, i + 1), SYNTAX, "table-delimiter")
            j = i + 2
            while j < n and lines[j].strip() and "|" in lines[j]:
                _mask_table_row(text, mask, reasons, starts[j], lines[j])
                j += 1
            _inline_lines(text, mask, reasons, starts, lines, i, j - 1, links)
            i, prev_blank = j, False
            continue
        # paragraph-ish block: collect until blank line or a new block start
        j = i
        while (
            j + 1 < n
            and lines[j + 1].strip()
            and not _FENCE.match(lines[j + 1])
            and not lines[j + 1].strip().startswith("$$")
        ):
            j += 1
        in_list = in_list and _indent(lines[i]) >= list_col  # list continuation keeps the context
        for k in range(i, j + 1):
            ln, s0 = lines[k], starts[k]
            if _HR.match(ln):
                _set(mask, reasons, s0, s0 + len(ln), SYNTAX, "thematic-break")
                continue
            if k > i and _SETEXT.match(ln):
                _set(mask, reasons, s0, s0 + len(ln), SYNTAX, "setext-underline")
                continue
            off = 0
            q = _QUOTE.match(ln)
            if q:
                _set(mask, reasons, s0, s0 + q.end(), SYNTAX, "blockquote")
                off = q.end()
            rest = ln[off:]
            h = _ATX.match(rest)
            if h:
                _set(mask, reasons, s0 + off, s0 + off + h.end(), SYNTAX, "heading")
                t = re.search(r"[ \t]+#+[ \t]*$", rest)
                if t:
                    _set(
                        mask, reasons, s0 + off + t.start(), s0 + off + len(rest), SYNTAX, "heading"
                    )
                continue
            lm = _LIST.match(rest)
            if lm:
                _set(mask, reasons, s0 + off, s0 + off + lm.end(), SYNTAX, "list-marker")
                in_list, list_col = True, off + lm.end()
                continue
            fd = _FOOTDEF.match(rest)
            if fd:
                _set(mask, reasons, s0 + off, s0 + off + fd.end(), SYNTAX, "footnote-definition")
        _inline_lines(text, mask, reasons, starts, lines, i, j, links)
        i, prev_blank = j + 1, False


def _indent(line: str) -> int:
    """Leading indentation width, tabs counted to the next multiple of 4."""
    w = 0
    for c in line:
        if c == " ":
            w += 1
        elif c == "\t":
            w += 4 - w % 4
        else:
            break
    return w


def _mask_table_row(text, mask, reasons, s0, line):
    for m in re.finditer(r"\|", line):
        if m.start() > 0 and line[m.start() - 1] == "\\":
            continue
        _set(mask, reasons, s0 + m.start(), s0 + m.end(), SYNTAX, "table-pipe")


def _inline_lines(text, mask, reasons, starts, lines, i, j, links):
    s = starts[i]
    e = starts[j] + len(lines[j])
    _mask_inline(text, mask, reasons, s, e, links)


def _mask_inline(text, mask, reasons, start, end, links):
    """Inline constructs inside one paragraph [start, end); never crosses it."""
    seg = text[start:end]

    def hide(a, b, reason, kind=HIDDEN):
        _set(mask, reasons, start + a, start + b, kind, reason)

    def take_link(a, close, stop):
        if mask[start + a] != HIDDEN:
            links.append(LinkSpan(start + a, start + close, start + stop))
        take(a, a + 1, "link-bracket", SYNTAX)
        take(close, stop, "link-target")
        # A destination can contain characters already identified as inline
        # math or an autolink. They belong to the destination's mask.
        for index in range(start + close, start + stop):
            if reasons[index] in {"inline-math", "inline-code", "autolink", "html-inline"}:
                reasons[index] = "link-target"

    # 1. code spans (highest precedence): backtick runs of equal length
    taken = [False] * len(seg)
    k = 0
    while k < len(seg):
        if seg[k] == "`" and (k == 0 or seg[k - 1] != "\\"):
            run = len(re.match(r"`+", seg[k:]).group(0))
            close = re.compile(r"(?<!`)`{" + str(run) + r"}(?!`)")
            m = close.search(seg, k + run)
            if m:
                hide(k, m.end(), "inline-code")
                for t in range(k, m.end()):
                    taken[t] = True
                k = m.end()
                continue
            k += run
            continue
        k += 1

    def free(a, b):
        return not any(taken[a:b])

    def take(a, b, reason, kind=HIDDEN):
        hide(a, b, reason, kind)
        for t in range(a, b):
            taken[t] = True

    # 2. inline math: $…$ (not $ 5 and $ 6), \(…\), \[…\]
    for m in re.finditer(
        r"(?<![\\$\w])\$(?=[^\s$])((?:\\.|[^$\\\n])+?)(?<=[^\s\\])\$(?![\d$])", seg
    ):
        if free(m.start(), m.end()):
            take(m.start(), m.end(), "inline-math")
    for m in re.finditer(r"\\\((?:.|\n)+?\\\)", seg):
        if free(m.start(), m.end()):
            take(m.start(), m.end(), "inline-math")
    # 3. autolinks and inline HTML
    for m in re.finditer(r"<(?:https?|ftp|mailto):[^\s<>]+>", seg):
        if free(m.start(), m.end()):
            take(m.start(), m.end(), "autolink")
    for m in _EMAIL_AUTOLINK.finditer(seg):
        if free(m.start(), m.end()):
            take(m.start(), m.end(), "autolink")
    for m in _HTML_INLINE.finditer(seg):
        if free(m.start(), m.end()):
            take(m.start(), m.end(), "html-inline")
    # 4. images, links, footnote refs (balanced brackets and parentheses)
    k = 0
    while k < len(seg):
        if seg[k] == "[" and (k == 0 or seg[k - 1] != "\\") and free(k, k + 1):
            image = k > 0 and seg[k - 1] == "!" and free(k - 1, k)
            close = _match(seg, k, "[", "]")
            if close is None:
                k += 1
                continue
            label = seg[k + 1 : close]
            if label.startswith("^"):  # footnote reference
                take(k, close + 1, "footnote-ref")
                k = close + 1
                continue
            nxt = close + 1
            if nxt < len(seg) and seg[nxt] == "(":
                pclose = _match(seg, nxt, "(", ")")
                if pclose is not None:
                    if image:
                        take(k - 1, pclose + 1, "image")
                    else:
                        take_link(k, close, pclose + 1)
                    k = pclose + 1
                    continue
            if nxt < len(seg) and seg[nxt] == "[":
                rclose = _match(seg, nxt, "[", "]")
                if rclose is not None:
                    if image:
                        take(k - 1, rclose + 1, "image")
                    else:
                        take_link(k, close, rclose + 1)
                    k = rclose + 1
                    continue
            k += 1
            continue
        k += 1
    # 5. bare URLs
    for m in _URL.finditer(seg):
        if free(m.start(), m.end()):
            take(m.start(), m.end(), "url")
    # 6. emphasis / strikethrough delimiter runs (flanking rules, simplified)
    for m in re.finditer(r"\*+|_+|~~", seg):
        a, b = m.start(), m.end()
        if not free(a, b) or (a > 0 and seg[a - 1] == "\\"):
            continue
        before = seg[a - 1] if a > 0 else " "
        after = seg[b] if b < len(seg) else " "
        if m.group(0)[0] == "_" and before.isalnum() and after.isalnum():
            continue  # snake_case is text
        left_flank = not after.isspace()
        right_flank = not before.isspace()
        if left_flank or right_flank:
            take(a, b, "emphasis", SYNTAX)
    # 7. HTML entities (&nbsp; &amp; &#8217;): syntax that LanguageTool reads as the character
    for m in re.finditer(r"&(?:[A-Za-z][A-Za-z0-9]{1,31}|#\d{1,7}|#[xX][0-9A-Fa-f]{1,6});", seg):
        if free(m.start(), m.end()):
            take(m.start(), m.end(), "html-entity", SYNTAX)
    # 8. backslash escapes: the backslash is syntax, the escaped char is text
    for m in re.finditer(r"\\[!-/:-@\[-`{-~]", seg):
        if free(m.start(), m.start() + 1):
            take(m.start(), m.start() + 1, "escape", SYNTAX)


def _match(s: str, k: int, open_ch: str, close_ch: str) -> int | None:
    """Index of the bracket closing s[k], honouring nesting and escapes; None if absent."""
    depth = 0
    i = k
    while i < len(s):
        c = s[i]
        if c == "\\":
            i += 2
            continue
        if c == "\n" and i + 1 < len(s) and s[i + 1] == "\n":
            return None
        if c == open_ch:
            depth += 1
        elif c == close_ch:
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return None


# ============================================================================ latex
_TEX_HIDE_ENVS = (
    "equation",
    "equation*",
    "align",
    "align*",
    "gather",
    "gather*",
    "multline",
    "multline*",
    "figure",
    "figure*",
    "table",
    "table*",
    "tabular",
    "verbatim",
    "lstlisting",
    "minted",
    "tikzpicture",
    "thebibliography",
    "displaymath",
    "math",
)
_TEX_HIDE_ARG_CMDS = (
    "cite",
    "citep",
    "citet",
    "ref",
    "eqref",
    "autoref",
    "cref",
    "Cref",
    "label",
    "url",
    "href",
    "includegraphics",
    "input",
    "include",
    "bibliography",
    "bibliographystyle",
    "usepackage",
    "documentclass",
    "pageref",
    "nocite",
)


def _mask_latex(text, mask, reasons, blocks):
    # Comments first; every other pattern runs on `scan`, a same-length copy with
    # comments blanked, so "% \end{document}" or "% $5" cannot affect prose.
    scan = list(text)
    for m in re.finditer(r"(?<!\\)%[^\n]*", text):
        _set(mask, reasons, m.start(), m.end(), HIDDEN, "latex-comment")
        scan[m.start():m.end()] = " " * (m.end() - m.start())
    scan = "".join(scan)
    begin_doc = scan.find("\\begin{document}")
    if begin_doc > 0:
        e = begin_doc + len("\\begin{document}")
        _set(mask, reasons, 0, e, HIDDEN, "latex-preamble")
        blocks.append((0, e, "latex-preamble"))
    end_doc = scan.find("\\end{document}")
    if end_doc >= 0:
        _set(mask, reasons, end_doc, len(text), HIDDEN, "latex-preamble")
        blocks.append((end_doc, len(text), "latex-preamble"))
    for env in _TEX_HIDE_ENVS:
        pat = re.compile(r"\\begin\{" + re.escape(env) + r"\}.*?\\end\{" + re.escape(env) + r"\}", re.S)
        for m in pat.finditer(scan):
            _set(mask, reasons, m.start(), m.end(), HIDDEN, "latex-env")
            blocks.append((m.start(), m.end(), "latex-env"))
    for m in re.finditer(r"\$\$.+?\$\$|(?<!\\)\\\[.+?\\\]", scan, re.S):
        _set(mask, reasons, m.start(), m.end(), HIDDEN, "math-block")
        blocks.append((m.start(), m.end(), "math-block"))
    no_par = r"(?:\\.|[^$\\\n]|\n(?![ \t]*\n))+?"
    for m in re.finditer(r"(?<![\\$])\$(?!\$)" + no_par + r"\$|\\\(" + no_par + r"\\\)", scan):
        _set(mask, reasons, m.start(), m.end(), HIDDEN, "inline-math")
    for m in re.finditer(r"\\(" + "|".join(_TEX_HIDE_ARG_CMDS) + r")\*?(\[[^\]]*\])*\{[^{}]*\}", scan):
        _set(mask, reasons, m.start(), m.end(), HIDDEN,
             "latex-cite" if m.group(1).startswith(("cite", "nocite")) else "latex-ref")
    for m in re.finditer(r"\\(begin|end)\{[^}]*\}(\[[^\]]*\]|\{[^{}]*\})*", scan):
        _set(mask, reasons, m.start(), m.end(), SYNTAX, "latex-command")
    for m in re.finditer(r"\\\\(\[[^\]]*\])?|\\[A-Za-z@]+\*?(\[[^\]]*\])?|\\[^A-Za-z\s]", scan):
        _set(mask, reasons, m.start(), m.end(), SYNTAX, "latex-command")
    for m in re.finditer(r"(?<!\\)[{}]", scan):
        _set(mask, reasons, m.start(), m.end(), SYNTAX, "latex-brace")
