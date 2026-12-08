"""The finding contract shared by every check (ADR 0010 §5).

A finding is a located, evidence-carrying flag. Its ``id`` is a fingerprint over
the check, rule, normalised match, a few words of context on each side, and the
path — never the line number, so it survives edits elsewhere in the file and
lets ``diff``/``rerun`` say fixed / new / persisting.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass, field

SEVERITIES = ("error", "warning", "info")
SEVERITY_RANK = {"error": 3, "warning": 2, "info": 1}
CONFIDENCES = ("rule", "model", "model-agreed", "agreed")


@dataclass
class Finding:
    check: str
    engine: str
    rule: str
    category: str
    severity: str
    path: str
    offset: int
    length: int
    match: str
    message: str
    suggestions: list[str] = field(default_factory=list)
    confidence: str = "rule"
    # filled by locate()
    line: int = 0
    column: int = 0
    end_line: int = 0
    end_column: int = 0
    context: str = ""
    id: str = ""
    fix: dict | None = None
    engines: list[str] = field(default_factory=list)
    occurrences: int = 1
    related: list[str] = field(default_factory=list)
    extra: dict = field(default_factory=dict)
    emission: dict | None = None

    def as_dict(self) -> dict:
        d = asdict(self)
        if not d["related"]:
            d.pop("related")
        if not d["extra"]:
            d.pop("extra")
        if d["emission"] is None:
            d.pop("emission")
        return d


def _words(s: str) -> list[str]:
    return re.findall(r"\w+", s.lower())


def fingerprint(
    check: str, rule: str, path: str, text: str, offset: int, length: int
) -> str:
    # Context stays inside the finding's paragraph, so edits elsewhere never change the id.
    left_raw = re.split(r"\n[ \t]*\n", text[max(0, offset - 80) : offset])[-1]
    right_raw = re.split(r"\n[ \t]*\n", text[offset + length : offset + length + 80])[0]
    left = " ".join(_words(left_raw)[-4:])
    right = " ".join(_words(right_raw)[:4])
    match = " ".join(text[offset : offset + length].split()).lower()
    raw = "\x1f".join((check, rule, path, left, match, right))
    return "wr-" + hashlib.sha256(raw.encode()).hexdigest()[:10]


def locate(f: Finding, text: str, line_col, line_offset: int = 0) -> Finding:
    """Fill line/column/context/id/fix from the offset (code points into `text`)."""
    f.line, f.column = line_col(f.offset)
    end = f.offset + max(f.length, 1) - 1 if f.length else f.offset
    f.end_line, f.end_column = line_col(min(end, max(len(text) - 1, 0)))
    if f.length == 0:
        f.end_line, f.end_column = f.line, f.column
    f.line += line_offset
    f.end_line += line_offset
    a = max(0, f.offset - 40)
    b = min(len(text), f.offset + f.length + 40)
    ctx = (
        text[a : f.offset]
        + "«"
        + text[f.offset : f.offset + f.length]
        + "»"
        + text[f.offset + f.length : b]
    )
    f.context = (
        ("…" if a > 0 else "") + " ".join(ctx.split()) + ("…" if b < len(text) else "")
    )
    f.id = fingerprint(f.check, f.rule, f.path, text, f.offset, f.length)
    uniq = [s for s in dict.fromkeys(f.suggestions) if s != f.match]
    f.suggestions = uniq
    if len(uniq) == 1 and f.emission is None:
        f.fix = {"offset": f.offset, "length": f.length, "replacement": uniq[0]}
    if not f.engines:
        f.engines = [f.engine]
    return f


def merge_overlapping(findings: list[Finding]) -> list[Finding]:
    """Merge cross-engine duplicates: overlapping spans + same single fix (ADR 0010 §5).

    Conflicting corrections stay separate and are cross-linked through `related`;
    the tool never chooses between engines.
    """
    out: list[Finding] = []
    for f in sorted(findings, key=lambda x: (x.path, x.offset, x.check)):
        merged = False
        for g in out:
            if (g.path != f.path or g.check == f.check
                    or f.emission is not None or g.emission is not None):
                continue
            if f.offset <= g.offset + max(g.length, 1) and g.offset <= f.offset + max(
                f.length, 1
            ):
                same_fix = (
                    f.fix
                    and g.fix
                    and f.fix["replacement"] == g.fix["replacement"]
                    and f.fix["offset"] == g.fix["offset"]
                    and f.fix["length"] == g.fix["length"]
                )
                if same_fix:
                    for e in f.engines:
                        if e not in g.engines:
                            g.engines.append(e)
                    g.confidence = "agreed"
                    g.related.append(f.id)
                    merged = True
                    break
                if f.id not in g.related:
                    g.related.append(f.id)
                if g.id not in f.related:
                    f.related.append(g.id)
        if not merged:
            out.append(f)
    return out


def group(findings: list[Finding], key: str) -> list[Finding]:
    """Collapse repeats by rule or by matched word; keeps the first, counts the rest."""
    buckets: dict[tuple, Finding] = {}
    order = []
    for f in findings:
        k = (f.check, f.rule) if key == "rule" else (f.check, f.rule, f.match.lower())
        if k in buckets:
            buckets[k].occurrences += 1
            buckets[k].extra.setdefault("also_at", []).append(
                f"{f.path}:{f.line}:{f.column}"
            )
        else:
            buckets[k] = f
            order.append(k)
    return [buckets[k] for k in order]
