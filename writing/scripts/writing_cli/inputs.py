"""Resolve inputs and selectors into documents (ADR 0010 §2).

A Document always carries the ORIGINAL text of its file (or the stdin/--text
chunk) plus a selection [sel_start, sel_end) and a line offset, so every engine
reports file coordinates even when only lines 120-180 or one section was checked.
"""

from __future__ import annotations

import glob
import hashlib
import os
import re
import sys
from dataclasses import dataclass

from . import textmap
from .contract import INTEGRITY, USAGE, CliError

_EXTS = (".md", ".markdown", ".mdx", ".qmd", ".rmd", ".tex", ".latex", ".txt")
_SKIP_DIRS = {".git", "node_modules", ".venv", "__pycache__", ".cache"}


@dataclass
class Document:
    path: str  # as reported in findings
    abspath: str | None
    text: str
    fmt: str
    tm: textmap.TextMap
    sha256: str
    sel_start: int
    sel_end: int
    line_offset: int = 0
    source: str = "file"  # file | stdin | text
    selector: str = ""

    def prose_chars(self) -> int:
        return self.tm.prose_chars(self.sel_start, self.sel_end)

    def summary(self) -> dict:
        s = {
            "path": self.path,
            "source": self.source,
            "sha256": self.sha256,
            "words": len(self.text[self.sel_start : self.sel_end].split()),
            "prose_chars": self.prose_chars(),
            **self.tm.summary(),
        }
        if self.selector:
            s["selector"] = self.selector
        if self.line_offset:
            s["line_offset"] = self.line_offset
        return s


def _read(path: str) -> str:
    with open(path, "rb") as fh:
        raw = fh.read()
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise CliError(USAGE, f"{path}: not UTF-8 text ({exc})", "not-utf8") from exc


def _build(text: str, fmt: str, path: str, comments: bool = True):
    try:
        return textmap.build(text, fmt, comments)
    except textmap.TextMapIntegrityError as exc:
        raise CliError(INTEGRITY, f"{path}: {exc}", "textmap-integrity") from exc


def _section_span(tm: textmap.TextMap, heading: str) -> tuple[int, int]:
    want = heading.strip().lower()
    lines = tm.text.split("\n")
    starts = tm.line_starts()
    hits = []
    for i, ln in enumerate(lines):
        m = re.match(r"^ {0,3}(#{1,6})[ \t]+(.*?)[ \t#]*$", ln.rstrip("\r"))
        if m and not tm.overlaps_hidden(starts[i] + m.start(1), starts[i] + m.end(1)):
            title = re.sub(r"[*_`]", "", m.group(2)).strip().lower()
            hits.append((i, len(m.group(1)), title))
    exact = [h for h in hits if h[2] == want]
    pick = exact or [h for h in hits if want in h[2]]
    if not pick:
        raise CliError(
            USAGE,
            f"no heading matches --section {heading!r}",
            "section-not-found",
            [f"--section {h[2]!r}" for h in hits[:8]],
        )
    if len(pick) > 1 and not exact:
        raise CliError(
            USAGE,
            f"--section {heading!r} matches {len(pick)} headings; be exact",
            "section-ambiguous",
            [f"--section {h[2]!r}" for h in pick[:8]],
        )
    i, level, _ = pick[0]
    end = len(tm.text)
    for j, lv, _t in hits:
        if j > i and lv <= level:
            end = starts[j]
            break
    return starts[i], end


def _split_range(arg: str) -> tuple[str, int | None, int | None]:
    if os.path.exists(arg):
        return arg, None, None
    m = re.match(r"^(.*):(\d+)(?:-(\d+))?$", arg)
    if m and os.path.exists(m.group(1)):
        a = int(m.group(2))
        b = int(m.group(3)) if m.group(3) else a
        return m.group(1), a, b
    return arg, None, None


def _expand(arg: str) -> list[str]:
    if any(c in arg for c in "*?[") and not os.path.exists(arg):
        found = sorted(glob.glob(arg, recursive=True))
        if not found:
            raise CliError(USAGE, f"no files match {arg!r}", "no-match")
        return found
    if os.path.isdir(arg):
        out = []
        for root, dirs, files in os.walk(arg):
            dirs[:] = sorted(
                d for d in dirs if d not in _SKIP_DIRS and not d.startswith(".")
            )
            out.extend(
                os.path.join(root, f)
                for f in sorted(files)
                if f.lower().endswith(_EXTS)
            )
        if not out:
            raise CliError(USAGE, f"{arg}: no .md/.tex/.txt files", "no-match")
        return out
    return [arg]


def resolve(
    paths: list[str],
    text: str | None,
    origin: str | None,
    section: str | None,
    fmt_override: str | None,
) -> list[Document]:
    docs: list[Document] = []
    if text is not None and paths:
        raise CliError(USAGE, "give either --text or input paths, not both", "usage")
    if text is not None or (not paths and not sys.stdin.isatty()) or paths == ["-"]:
        try:
            if text is not None:
                chunk = text
            else:
                binary = getattr(sys.stdin, "buffer", None)
                chunk = binary.read().decode("utf-8") if binary is not None else sys.stdin.read()
        except UnicodeDecodeError as exc:
            raise CliError(USAGE, f"stdin is not UTF-8 text ({exc})", "not-utf8") from exc
        path, line_offset, src = (
            "<text>" if text is not None else "<stdin>",
            0,
            "text" if text is not None else "stdin",
        )
        fmt = fmt_override or "md"
        if origin:
            m = re.match(r"^(.*):(\d+)$", origin)
            if not m or int(m.group(2)) < 1:
                raise CliError(USAGE, "--origin must be FILE:LINE", "usage")
            path, line_offset = m.group(1), int(m.group(2)) - 1
            fmt = fmt_override or textmap.detect_format(path)
        tm = _build(chunk, fmt, path)
        docs.append(
            Document(
                path,
                None,
                chunk,
                fmt,
                tm,
                hashlib.sha256(chunk.encode()).hexdigest(),
                0,
                len(chunk),
                line_offset,
                src,
            )
        )
        return docs
    if origin:
        raise CliError(USAGE, "--origin applies only to stdin or --text", "usage")
    if not paths:
        raise CliError(
            USAGE,
            "no input: give FILE…, -, or --text",
            "no-input",
            ["writing check FILE.md", "writing check --text 'a sentence'"],
        )
    for arg in paths:
        base, first, last = _split_range(arg)
        for path in _expand(base):
            if not os.path.isfile(path):
                raise CliError(USAGE, f"{path}: no such file", "no-such-file")
            body = _read(path)
            fmt = fmt_override or textmap.detect_format(path)
            tm = _build(body, fmt, path)
            s, e, selector = 0, len(body), ""
            if first is not None:
                try:
                    s, e = tm.line_range_to_offsets(first, last)
                except ValueError as exc:
                    raise CliError(USAGE, f"{path}: {exc}", "bad-range") from exc
                selector = f"lines {first}-{last}"
            if section:
                if fmt != "md":
                    raise CliError(USAGE, "--section needs a Markdown input", "usage")
                s2, e2 = _section_span(tm, section)
                s, e = max(s, s2), min(e, e2)
                if s > e:
                    raise CliError(USAGE, f"{path}: line range and section do not overlap", "empty-selection")
                selector = (selector + "; " if selector else "") + f"section {section!r}"
            docs.append(
                Document(
                    path,
                    os.path.abspath(path),
                    body,
                    fmt,
                    tm,
                    hashlib.sha256(body.encode()).hexdigest(),
                    s,
                    e,
                    0,
                    "file",
                    selector,
                )
            )
    return docs
