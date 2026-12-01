"""`sources`: unresolved [[SOURCE NEEDED]] markers (ADR 0004), via source_wall.py."""

from __future__ import annotations

import os
import sys

from .base import Availability, Engine, finding

_SCRIPTS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOKEN = "[[SOURCE NEEDED"


def _wall():
    if _SCRIPTS not in sys.path:
        sys.path.insert(0, _SCRIPTS)
    import source_wall  # noqa: PLC0415 - sibling script, imported lazily

    return source_wall


class Sources(Engine):
    check = "sources"
    engine = "source_wall"
    summary = "unresolved [[SOURCE NEEDED]] markers (fact-integrity wall, ADR 0004)"

    def availability(self, ctx) -> Availability:
        try:
            _wall()
        except ImportError as exc:
            return Availability(False, reason=f"source_wall.py not importable: {exc}")
        return Availability(True, version="1")

    def canary(self, ctx):
        found = _wall().parse_markers("A claim. [[SOURCE NEEDED: canary]]\n")
        return (len(found) == 1, f"expected 1 marker, found {len(found)}")

    def run(self, docs, ctx, out) -> None:
        wall = _wall()
        for d in docs:
            starts = d.tm.line_starts()
            used: dict[int, int] = {}
            for para, line, note in wall.parse_markers(d.text):
                ls = starts[line - 1]
                le = starts[line] if line < len(starts) else len(d.text)
                pos = d.text.find(TOKEN, used.get(line, ls), le)
                if pos < 0:
                    continue
                used[line] = pos + len(TOKEN)
                close = d.text.find("]]", pos, le)
                end = close + 2 if close >= 0 else pos + len(TOKEN)
                if not (d.sel_start <= pos < d.sel_end):
                    continue
                msg = f"unresolved source marker (¶{para})" + (
                    f": {note}" if note else ""
                )
                out.findings.append(
                    finding(
                        self,
                        d,
                        pos,
                        end - pos,
                        "SOURCE_NEEDED",
                        "source",
                        "error",
                        msg,
                        paragraph=para,
                    )
                )
            out.checked_chars += d.prose_chars()
