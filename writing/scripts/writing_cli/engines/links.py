"""`links`: dead links and anchors on lychee, with status classes (ADR 0010 §1).

Research 0004: 403/429 answers are usually bot-blocking, not dead links, so they
are `info` ("unverified"), never errors. 404/410, DNS and connection failures and
missing local files are `error`. --offline (or [checks.links] offline) checks
only local files and anchors, so no request leaves the machine.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile

from .base import Availability, Engine, finding

DEAD = (404, 410)
UNVERIFIED = (401, 403, 405, 406, 429, 451, 999)


def classify(status_text: str) -> tuple[str, str, str]:
    """(category, severity, rule) from lychee's status text."""
    m = re.search(r"\b([1-5]\d\d)\b", status_text or "")
    code = int(m.group(1)) if m else None
    low = (status_text or "").lower()
    if (
        code in DEAD
        or "file not found" in low
        or "dns" in low
        or "connection refused" in low
        or "failed to resolve" in low
        or "fragment" in low
    ):
        return "dead-link", "error", f"HTTP_{code}" if code else "DEAD"
    if code in UNVERIFIED or "timeout" in low or "timed out" in low:
        return "unverified-link", "info", f"HTTP_{code}" if code else "TIMEOUT"
    if code and code >= 500:
        return "server-error", "warning", f"HTTP_{code}"
    return "link-error", "warning", f"HTTP_{code}" if code else "ERROR"


class Links(Engine):
    check = "links"
    engine = "lychee"
    network = True
    summary = "dead links and anchors; blocked/rate-limited links reported as unverified (lychee)"

    def availability(self, ctx) -> Availability:
        if not shutil.which("lychee"):
            return Availability(
                False,
                reason="lychee not found",
                hint=["install lychee (cargo install lychee, or a release binary)"],
            )
        v = subprocess.run(
            ["lychee", "--version"], capture_output=True, text=True, timeout=30
        )
        return Availability(True, version=(v.stdout.split() or ["?"])[-1])

    def _offline(self, ctx) -> bool:
        return bool(
            getattr(ctx.get("args"), "offline", False)
            or ctx["cfg"].get("checks", "links", "offline", default=False)
        )

    def _lychee(self, ctx, path: str, offline: bool) -> dict:
        timeout = int(ctx["cfg"].get("checks", "links", "timeout_s", default=15))
        args = [
            "lychee",
            "--format",
            "json",
            "--no-progress",
            "--timeout",
            str(timeout),
            "--max-concurrency",
            "8",
            "--cache",
        ]
        if offline:
            args.append("--offline")
        for pat in ctx["cfg"].get("checks", "links", "exclude", default=[]) or []:
            args += ["--exclude", pat]
        r = subprocess.run([*args, path], capture_output=True, text=True, timeout=600)
        try:
            return json.loads(r.stdout or "{}")
        except json.JSONDecodeError as exc:
            raise RuntimeError(
                f"lychee output not JSON (exit {r.returncode}): {r.stderr[-200:]}"
            ) from exc

    def canary(self, ctx):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "canary.md")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write("[missing](./does-not-exist.md)\n")
            got = self._lychee(ctx, p, offline=True)
        n = sum(len(v) for v in (got.get("error_map") or {}).values())
        return n == 1, f"expected 1 dead local link, got {n}"

    def run(self, docs, ctx, out) -> None:
        offline = self._offline(ctx)
        out.meta["offline"] = offline
        for d in docs:
            if d.abspath:
                res = self._lychee(ctx, d.abspath, offline)
            else:
                with tempfile.NamedTemporaryFile(
                    "w", suffix="." + d.fmt, delete=False, encoding="utf-8"
                ) as fh:
                    fh.write(d.text)
                    tmp = fh.name
                try:
                    res = self._lychee(ctx, tmp, offline)
                finally:
                    os.unlink(tmp)
            starts = d.tm.line_starts()
            for _inp, errs in (res.get("error_map") or {}).items():
                for e in errs:
                    url = e.get("url", "")
                    status = e.get("status") or {}
                    text = (
                        status.get("text", "")
                        if isinstance(status, dict)
                        else str(status)
                    )
                    span = e.get("span") or {}
                    line = span.get("line") or 1
                    ls = starts[min(line, len(starts)) - 1]
                    le = starts[line] if line < len(starts) else len(d.text)
                    needle = url.replace("file://", "")
                    pos = -1
                    for cand in (url, os.path.basename(needle), needle):
                        if cand:
                            pos = d.text.find(cand, ls, le)
                            if pos >= 0:
                                break
                    if pos < 0:
                        col = (span.get("column") or 1) - 1
                        pos, length = min(ls + col, le), 0
                    else:
                        length = len(cand)
                    if not (d.sel_start <= pos <= d.sel_end):
                        continue
                    cat, sev, rule = classify(text)
                    out.findings.append(
                        finding(
                            self,
                            d,
                            pos,
                            length,
                            rule,
                            cat,
                            sev,
                            f"{text} ({url})" if url not in text else text,
                            url=url,
                        )
                    )
            out.checked_chars += d.prose_chars()
