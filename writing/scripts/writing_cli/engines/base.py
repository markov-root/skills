"""The engine port and the shared self-verification layer (ADR 0010 §7).

Every check is an Engine. The runner wraps each engine's raw output with the
mechanical invariants — anchor equality (D3), coverage accounting (D2), canary
(D4) — so no adapter can forget them. None of these alter what a finding says.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from ..findings import Finding, locate


@dataclass
class Availability:
    ok: bool
    version: str = ""
    reason: str = ""
    hint: list = field(default_factory=list)  # commands or install steps


@dataclass
class ProducerOutput:
    """Independent emission payloads composed by the CLI after proofing."""

    catalogue: dict = field(default_factory=dict)
    signals: list = field(default_factory=list)
    aggregates: list = field(default_factory=list)
    observations: dict = field(default_factory=dict)
    receipts: list = field(default_factory=list)
    key_states: dict = field(default_factory=dict)


@dataclass
class Outcome:
    check: str
    engine: str
    status: str = (
        "ran"  # ran | partial | skipped | unavailable | failed | refused | parked
    )
    findings: list = field(default_factory=list)
    checked_chars: int = 0
    total_chars: int = 0
    reason: str = ""
    hint: list = field(default_factory=list)
    duration_ms: int = 0
    meta: dict = field(default_factory=dict)
    dropped: dict = field(default_factory=dict)  # invariant drops by reason

    emissions: ProducerOutput = field(default_factory=ProducerOutput)

    @property
    def coverage(self) -> float | None:
        if self.status in ("skipped", "unavailable", "refused"):
            return None
        return (
            round(self.checked_chars / self.total_chars, 4) if self.total_chars else 1.0
        )

    def as_dict(self) -> dict:
        d = {
            "check": self.check,
            "engine": self.engine,
            "status": self.status,
            "findings": len(self.findings),
            "coverage": self.coverage,
            "duration_ms": self.duration_ms,
        }
        if self.reason:
            d["reason"] = self.reason
        if self.hint:
            d["hint"] = self.hint
        if self.dropped:
            d["dropped"] = self.dropped
        if self.meta:
            d.update(self.meta)
        return d


class Engine:
    check = ""
    engine = ""
    runs_locally = True  # False: text leaves the machine
    network = False
    spend = False
    opt_in = False
    summary = ""

    def availability(self, ctx) -> Availability:  # pragma: no cover - interface
        raise NotImplementedError

    def canary(self, ctx) -> tuple[bool, str] | None:
        """Run on a fixed known-bad input; (passed, detail). None = no canary for this engine."""
        return None

    def run(self, docs, ctx, out: Outcome) -> None:  # pragma: no cover - interface
        raise NotImplementedError


def _in_comment(tm, start: int, end: int) -> bool:
    from ..comments import COMMENT_REASONS

    return any(s.reason in COMMENT_REASONS and s.kind == 2 and s.start < end and s.end > start
               for s in tm.segments)


def _ws(s: str) -> str:
    """Each whitespace char -> one space (engines render newlines as spaces in context)."""
    return "".join(" " if c.isspace() else c for c in s)


def execute(engine: Engine, docs, ctx) -> Outcome:
    """Run one engine with availability, canary, coverage and anchor invariants."""
    t0 = time.monotonic()
    out = Outcome(check=engine.check, engine=engine.engine)
    out.total_chars = sum(d.prose_chars() for d in docs)
    try:
        av = engine.availability(ctx)
    except Exception as exc:  # a broken probe fails this check only
        av = Availability(False, reason=f"availability probe failed: {type(exc).__name__}: {exc}")
    if not av.ok:
        out.status, out.reason, out.hint = "unavailable", av.reason, av.hint
        out.duration_ms = int((time.monotonic() - t0) * 1000)
        return out
    out.engine = f"{engine.engine}@{av.version}" if av.version else engine.engine
    try:
        can = engine.canary(ctx)
    except Exception as exc:
        can = (False, f"canary raised {type(exc).__name__}: {exc}")
    if can is not None:
        passed, detail = can
        out.meta["canary"] = "passed" if passed else f"failed: {detail}"
        if not passed:
            out.status, out.reason = "failed", f"canary failed: {detail}"
            out.hint = ["writing doctor"]
            out.duration_ms = int((time.monotonic() - t0) * 1000)
            return out
    try:
        engine.run(docs, ctx, out)
    except (
        Exception
    ) as exc:  # an engine crash is a check failure, never a crash of the run
        out.status, out.reason = "failed", f"{type(exc).__name__}: {exc}"
        out.findings = []
        out.emissions = ProducerOutput()
    by_path = {d.path: d for d in docs}
    kept = []
    for f in out.findings:
        d = by_path.get(f.path)
        # D3 anchor equality: the reported span must hold exactly the reported match.
        expect = f.extra.pop("expect", None)
        # D3: the engine's own view of what it flagged (model quote, LanguageTool context)
        # must equal what the file holds at the reported offset.
        if d is None or d.text[f.offset : f.offset + f.length] != f.match or (
            expect is not None and _ws(expect) != _ws(f.match)
        ):
            out.dropped["unanchored"] = out.dropped.get("unanchored", 0) + 1
            continue
        if not (d.sel_start <= f.offset <= d.sel_end) or (
            "document_maps" in ctx and f.offset + f.length > d.sel_end
        ):
            out.dropped["outside-selection"] = (
                out.dropped.get("outside-selection", 0) + 1
            )
            continue
        if engine.check not in (
            "links",
            "markdown",
            "sources",
        ) and d.tm.overlaps_hidden(f.offset, f.offset + f.length):
            out.dropped["in-hidden-region"] = out.dropped.get("in-hidden-region", 0) + 1
            continue
        if d.tm.comments_hidden and _in_comment(d.tm, f.offset, f.offset + max(f.length, 1)):
            # Reviewer comments are someone else's notes: no check reports inside them.
            out.dropped["in-comment"] = out.dropped.get("in-comment", 0) + 1
            continue
        kept.append(locate(f, d.text, d.tm.line_col, d.line_offset))
    out.findings = kept
    # D2 coverage: anything short of 100% is partial, never silently "ran".
    if out.status == "ran" and out.total_chars and out.checked_chars < out.total_chars:
        out.status = "partial"
        if not out.reason:
            out.reason = (
                f"checked {out.checked_chars}/{out.total_chars} prose characters"
            )
    out.duration_ms = int((time.monotonic() - t0) * 1000)
    return out


def finding(
    engine: Engine,
    doc,
    offset: int,
    length: int,
    rule: str,
    category: str,
    severity: str,
    message: str,
    suggestions=(),
    confidence="rule",
    **extra,
) -> Finding:
    f = Finding(
        check=engine.check,
        engine=engine.engine,
        rule=rule,
        category=category,
        severity=severity,
        path=doc.path,
        offset=offset,
        length=length,
        match=doc.text[offset : offset + length],
        message=message,
        suggestions=list(suggestions),
        confidence=confidence,
    )
    if extra:
        f.extra.update(extra)
    return f
