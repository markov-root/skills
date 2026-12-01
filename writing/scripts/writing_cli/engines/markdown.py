"""`markdown`: document structure on rumdl (ADR 0010 §1; research 0004).

Prose-appropriate defaults: MD013 (line length), MD041 (first line heading),
MD033 (inline HTML) and MD034 (bare URLs) are disabled. A project's own
.rumdl.toml / markdownlint config is honoured unless --no-config is configured.
The command is configurable (`[checks.markdown] command = ["rumdl"]`).
"""

from __future__ import annotations

import json
import shutil
import subprocess

from .base import Availability, Engine, finding

CANARY = "# A\n\n### C\n\nText.\n"


def _cmd(ctx) -> list[str]:
    return list(ctx["cfg"].get("checks", "markdown", "command", default=["rumdl"]))


def _bytes_to_cp(s: str):
    m, b = {}, 0
    for i, ch in enumerate(s):
        m[b] = i
        b += len(ch.encode())
    m[b] = len(s)
    return m


class Markdown(Engine):
    check = "markdown"
    engine = "rumdl"
    summary = "Markdown structure: heading levels, lists, emphasis-as-heading, trailing spaces (rumdl)"

    def availability(self, ctx) -> Availability:
        cmd = _cmd(ctx)
        if not shutil.which(cmd[0]):
            return Availability(
                False, reason=f"{cmd[0]} not found", hint=["uv tool install rumdl"]
            )
        try:
            v = subprocess.run(
                [*cmd, "--version"], capture_output=True, text=True, timeout=120
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return Availability(False, reason=str(exc), hint=["uv tool install rumdl"])
        return Availability(True, version=(v.stdout.split() or ["?"])[-1])

    def _lint(self, ctx, text: str) -> list[dict]:
        disable = (
            ctx["cfg"].get("checks", "markdown", "disable_rules", default=[]) or []
        )
        args = [
            *_cmd(ctx),
            "check",
            "--output-format",
            "json",
            "--stdin-filename",
            "input.md",
        ]
        if disable:
            args += ["--disable", ",".join(disable)]
        r = subprocess.run(
            [*args, "-"], input=text, capture_output=True, text=True, timeout=120
        )
        try:
            return json.loads(r.stdout or "[]")
        except json.JSONDecodeError as exc:
            raise RuntimeError(
                f"rumdl output not JSON (exit {r.returncode}): {r.stderr[-200:]}"
            ) from exc

    def canary(self, ctx):
        got = self._lint(ctx, CANARY)
        return (
            any(i.get("rule") == "MD001" for i in got),
            f"expected MD001 on a skipped heading level, got {[i.get('rule') for i in got]}",
        )

    def run(self, docs, ctx, out) -> None:
        for d in docs:
            if d.fmt != "md":
                out.checked_chars += d.prose_chars()
                continue
            items = self._lint(ctx, d.text)
            starts = d.tm.line_starts()
            b2c = None
            for it in items:
                line, col = it.get("line", 1), it.get("column", 1)
                if line - 1 >= len(starts):
                    continue
                s = min(starts[line - 1] + max(col - 1, 0), len(d.text))
                le = starts[line] - 1 if line < len(starts) else len(d.text)
                e = max(s, min(le, s + 80))
                sugg = []
                fx = it.get("fix")
                if fx and isinstance(fx.get("range"), dict):
                    b2c = b2c or _bytes_to_cp(d.text)
                    fs, fe = b2c.get(fx["range"]["start"]), b2c.get(fx["range"]["end"])
                    if fs is not None and fe is not None:
                        s, e = fs, fe
                        sugg = [fx.get("replacement", "")]
                if not (d.sel_start <= s <= d.sel_end):
                    continue
                sev = (
                    "warning" if it.get("severity") in ("error", "warning") else "info"
                )
                out.findings.append(
                    finding(
                        self,
                        d,
                        s,
                        e - s,
                        it.get("rule", "MD"),
                        "structure",
                        sev,
                        it.get("message", ""),
                        sugg,
                    )
                )
            out.checked_chars += d.prose_chars()
