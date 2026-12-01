"""Reviewer comments and tracked changes: recognise them so no check reads them as prose.

Comments are someone else's notes about the text, not the text. Research 0005
found reviewer comments embedded in Google Docs exports caused about half of the
grammar false alarms on real drafts. Each recogniser below matches an explicit,
documented convention; none guesses from content. Recognised comments become
HIDDEN (so `fix` can never edit them), counted per kind, and can be checked
anyway with --include-comments.

Conventions
-----------
Google Docs HTML export   inline anchors <a href="#cmntN">[a]</a> (optionally in <sup>);
                          comment definitions (<a href="#cmnt_refN">) — Docs places them
                          after the body, so the region runs from the first one to the end.
Word via mammoth          anchors href="#comment-N"; definitions id="comment-N" / "#comment-ref-N".
gdoc-comments skill       inline [a] markers whose label has a "### [a]" entry under
                          "## Reviewer comments"; that section is hidden.
Word via pandoc           [text]{.comment-start …} and []{.comment-end …} hidden;
(--track-changes=all)     [text]{.deletion …} hidden; [text]{.insertion …} keeps the text.
CriticMarkup              {>>comment<<} and {--deleted--} hidden; {++added++}, {==highlight==}
                          keep the text; {~~old~>new~~} hides old, keeps new.
Obsidian                  %%comment%% hidden.
LaTeX                     \\todo \\comment \\note \\marginpar \\fxnote … hidden; changes package:
                          \\deleted{} hidden, \\added{} kept, \\replaced{new}{old} keeps new.
Already hidden elsewhere  HTML <!-- comments -->, LaTeX % comments, [//]: # (comment).
"""

from __future__ import annotations

import re

COMMENT_REASONS = {
    "comment",
    "comment-anchor",
    "comment-thread",
    "tracked-deletion",
    "tracked-insertion",
    "tracked-markup",
}
_MAX = 20000  # no single recognised comment spans more than this

_LATEX_COMMENT_CMDS = (
    "todo",
    "comment",
    "note",
    "marginpar",
    "marginnote",
    "fxnote",
    "fxwarning",
    "fxerror",
    "fxfatal",
    "pdfcomment",
    "annote",
    "remark",
)


def _brace_end(s: str, i: int) -> int | None:
    """Index after the brace group that opens at s[i] == '{'."""
    depth = 0
    for k in range(i, min(len(s), i + _MAX)):
        c = s[k]
        if c == "\\":
            continue
        if c == "{" and (k == 0 or s[k - 1] != "\\"):
            depth += 1
        elif c == "}" and (k == 0 or s[k - 1] != "\\"):
            depth -= 1
            if depth == 0:
                return k + 1
    return None


def _bracket_start(s: str, close: int) -> int | None:
    """Index of the '[' matching the ']' at s[close], scanning backwards."""
    depth = 0
    for k in range(close, max(-1, close - _MAX), -1):
        c = s[k]
        if k > 0 and s[k - 1] == "\\":
            continue
        if c == "]":
            depth += 1
        elif c == "[":
            depth -= 1
            if depth == 0:
                return k
    return None


def mask(text: str, fmt: str, hide, syntax) -> dict:
    """Apply every recogniser for `fmt`. `hide(a, b, reason)` / `syntax(a, b, reason)` mark spans.

    Returns {kind: count} for the report.
    """
    stats: dict = {}

    def note(kind):
        stats[kind] = stats.get(kind, 0) + 1

    if fmt == "tex":
        _latex(text, hide, syntax, note)
        return stats
    _gdoc_html(text, hide, note)
    _gdoc_skill(text, hide, note)
    _pandoc(text, hide, syntax, note)
    _critic(text, hide, syntax, note)
    for m in re.finditer(r"(?<![\d%])%%(?!%)(.{0," + str(_MAX) + r"}?)%%", text, re.S):
        hide(m.start(), m.end(), "comment")
        note("obsidian")
    return stats


def _gdoc_html(text, hide, note):
    anchor = re.compile(
        r"(?:<sup>\s*)?<a\b[^>]{0,300}?\bhref=\"#(?:cmnt|comment-)\d+\"[^>]{0,300}>[^<]{0,40}</a>(?:\s*</sup>)?"
    )
    for m in anchor.finditer(text):
        hide(m.start(), m.end(), "comment-anchor")
        note("google-docs/word-html anchor")
    d = re.search(
        r"href=\"#(?:cmnt_ref|comment-ref-)\d+\"|<dt\b[^>]*\bid=\"comment-\d+\"", text
    )
    if d:
        # Start at the line opening the comment block (a <div>/<dl>/<p> just above, if any).
        line_start = text.rfind("\n", 0, d.start()) + 1
        start = line_start
        back = text[max(0, line_start - 400) : line_start]
        opener = list(re.finditer(r"(?m)^[ \t]*<(div|dl|p)\b[^>]*>[ \t]*\r?$", back))
        if opener:
            start = max(0, line_start - 400) + opener[-1].start()
        end = len(text)
        body_end = text.find("</body>", d.start())
        if body_end > 0:
            end = body_end
        hide(start, end, "comment-thread")
        note("google-docs/word-html comment definitions")


def _gdoc_skill(text, hide, note):
    sec = re.search(r"(?m)^## Reviewer comments[ \t]*\r?$", text)
    if not sec:
        return
    nxt = re.search(r"(?m)^#{1,2} ", text[sec.end() :])
    end = sec.end() + nxt.start() if nxt else len(text)
    labels = set(
        re.findall(r"(?m)^### (\[[a-z]{1,3}\])[ \t]*\r?$", text[sec.start() : end])
    )
    if not labels:
        return
    start = sec.start()
    rule = re.search(r"(?m)^---[ \t]*\r?\n\s*\Z", text[max(0, start - 20) : start])
    if rule:
        start = max(0, start - 20) + rule.start()
    hide(start, end, "comment-thread")
    note("gdoc-comments section")
    for m in re.finditer(r"\[[a-z]{1,3}\](?![(\[:])", text[:start]):
        if m.group(0) in labels:
            hide(m.start(), m.end(), "comment-anchor")
            note("gdoc-comments marker")


def _pandoc(text, hide, syntax, note):
    for m in re.finditer(
        r"\]\{\.(comment-start|comment-end|deletion|insertion)\b[^}\n]{0,400}\}", text
    ):
        a = _bracket_start(text, m.start())
        if a is None:
            continue
        kind = m.group(1)
        if kind in ("comment-start", "comment-end"):
            hide(a, m.end(), "comment")
            note("word comment")
        elif kind == "deletion":
            hide(a, m.end(), "tracked-deletion")
            note("tracked deletion")
        else:
            syntax(a, a + 1, "tracked-markup")
            syntax(m.start(), m.end(), "tracked-markup")
            note("tracked insertion")


def _critic(text, hide, syntax, note):
    for m in re.finditer(r"\{>>.{0,%d}?<<\}" % _MAX, text, re.S):
        hide(m.start(), m.end(), "comment")
        note("criticmarkup comment")
    for m in re.finditer(r"\{--.{0,%d}?--\}" % _MAX, text, re.S):
        hide(m.start(), m.end(), "tracked-deletion")
        note("criticmarkup deletion")
    for m in re.finditer(r"\{~~(.{0,%d}?)~>(.{0,%d}?)~~\}" % (_MAX, _MAX), text, re.S):
        hide(m.start(), m.start(2), "tracked-deletion")
        syntax(m.end(2), m.end(), "tracked-markup")
        note("criticmarkup substitution")
    for open_, close in (("{++", "++}"), ("{==", "==}")):
        pat = re.escape(open_) + r"(.{0,%d}?)" % _MAX + re.escape(close)
        for m in re.finditer(pat, text, re.S):
            syntax(m.start(), m.start(1), "tracked-markup")
            syntax(m.end(1), m.end(), "tracked-markup")
            note(
                "criticmarkup addition" if open_ == "{++" else "criticmarkup highlight"
            )


def _latex(text, hide, syntax, note):
    cmd = re.compile(
        r"\\("
        + "|".join(_LATEX_COMMENT_CMDS)
        + r"|deleted|added|replaced)\*?(\[[^\]\n]{0,200}\])?(?=\{)"
    )
    for m in cmd.finditer(text):
        name = m.group(1)
        g1 = _brace_end(text, m.end())
        if g1 is None:
            continue
        if name in _LATEX_COMMENT_CMDS:
            hide(m.start(), g1, "comment")
            note(f"latex \\{name}")
        elif name == "deleted":
            hide(m.start(), g1, "tracked-deletion")
            note("latex \\deleted")
        elif name == "added":
            syntax(m.start(), m.end() + 1, "tracked-markup")
            syntax(g1 - 1, g1, "tracked-markup")
            note("latex \\added")
        elif name == "replaced" and g1 < len(text) and text[g1] == "{":
            g2 = _brace_end(text, g1)
            if g2 is None:
                continue
            syntax(m.start(), m.end() + 1, "tracked-markup")
            syntax(g1 - 1, g1, "tracked-markup")
            hide(g1, g2, "tracked-deletion")
            note("latex \\replaced")
