"""`copyedit`: model copyedit through `team call` (ADR 0010 §1, §4).

The highest-recall engine in research 0004 (95-96% of seeded errors at 3-4
flags per 1,000 words). The `team` skill owns routing, served-model integrity,
quota parking and spend records; this adapter owns chunking, anchoring and the
model chain:

- chain: config `checks.copyedit.models` (default codex-default -> glm). A route
  that parks (team exit 10) or is unavailable falls through to the next alias;
  once parked, a route is skipped for the rest of the run. Every fallback is
  recorded and surfaced as a diagnostic.
- anchoring: a finding is kept only when its verbatim quote occurs in the chunk;
  the span is narrowed to the changed words by trimming the common prefix and
  suffix of quote and correction, then widened to whole words.
- coverage: a chunk that no model could check is reported, never skipped silently.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor

from .base import Availability, Engine, finding

_PROMPTS = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "prompts"
)
PROMPT_FILE = os.path.join(_PROMPTS, "copyedit.md")
SCHEMA_FILE = os.path.join(_PROMPTS, "copyedit.schema.json")
PROMPT_VERSION = "copyedit-1"
SEVERITY = {"other": "warning"}


def _prompt(text: str, language: str, words) -> str:
    with open(PROMPT_FILE, encoding="utf-8") as fh:
        tpl = fh.read()
    tpl = tpl.split("-->", 1)[1].lstrip("\n") if tpl.startswith("<!--") else tpl
    dictionary = ", ".join(sorted(words)[:300]) if words else "(none)"
    return (
        tpl.replace("{language}", language)
        .replace("{dictionary}", dictionary)
        .replace("{text}", text)
    )


def _chunks(doc, words_per_chunk: int) -> list[tuple[int, int]]:
    out, a, count, last = [], None, 0, None
    for s, e in doc.tm.paragraphs(doc.sel_start, doc.sel_end):
        n = len(doc.text[s:e].split())
        if a is None:
            a = s
        if count and count + n > words_per_chunk:
            out.append((a, last))
            a, count = s, 0
        count += n
        last = e
    if a is not None:
        out.append((a, last))
    return out


def anchor(
    chunk: str, quote: str, correction: str, used: set
) -> tuple[int, int, str] | None:
    """(start, end, replacement) relative to chunk, or None when the quote is absent."""
    if not quote:
        return None
    k = chunk.find(quote)
    while k >= 0 and k in used:
        k = chunk.find(quote, k + 1)
    if k < 0:
        return None
    used.add(k)
    q, c = quote, correction
    a = 0
    while a < min(len(q), len(c)) and q[a] == c[a]:
        a += 1
    b = 0
    while b < min(len(q), len(c)) - a and q[len(q) - 1 - b] == c[len(c) - 1 - b]:
        b += 1
    # Widen only where the span cuts a word in half (same amount in quote and
    # correction, because the trimmed prefix/suffix are shared).
    if a < len(q) - b:  # non-empty span
        while a > 0 and q[a - 1].isalnum() and q[a].isalnum():
            a -= 1
        while b > 0 and q[len(q) - b].isalnum() and q[len(q) - b - 1].isalnum():
            b -= 1
    else:  # pure insertion: anchor it to the adjacent word so the location is readable
        if b > 0 and q[len(q) - b].isalnum():
            while b > 0 and q[len(q) - b].isalnum():
                b -= 1
        elif a > 0 and q[a - 1].isalnum():
            while a > 0 and q[a - 1].isalnum():
                a -= 1
    qs, qe = a, len(q) - b
    rep = c[a : len(c) - b]
    if qs == qe and not rep:
        return None
    return k + qs, k + qe, rep, q[qs:qe]


class Copyedit(Engine):
    check = "copyedit"
    engine = "team-call"
    runs_locally = False
    network = True
    spend = True
    summary = "model copyedit: spelling, grammar, agreement, wrong/missing/repeated words, punctuation"
    details = (
        "Runs `team call` per ~600-word chunk on the model chain (default codex-default then glm). "
        "Text leaves the machine. Findings carry model, served model, prompt version and run ids."
    )

    def __init__(self):
        self._lock = threading.Lock()
        self._parked: dict = {}

    def _models(self, ctx) -> list[str]:
        pinned = getattr(ctx.get("args"), "model", None)
        if pinned:
            return [pinned]
        return list(
            ctx["cfg"].get(
                "checks", "copyedit", "models", default=["codex-default", "glm"]
            )
        )

    def availability(self, ctx) -> Availability:
        if not shutil.which("team"):
            return Availability(
                False,
                reason="`team` CLI not on PATH (needed for model calls)",
                hint=["install the team skill's CLI", "writing check --local-only …"],
            )
        return Availability(True, version=PROMPT_VERSION)

    def _call(self, alias: str, prompt: str, timeout: int) -> dict:
        with tempfile.NamedTemporaryFile(
            "w", suffix=".txt", delete=False, encoding="utf-8"
        ) as fh:
            fh.write(prompt)
            pf = fh.name
        try:
            r = subprocess.run(
                [
                    "team",
                    "call",
                    alias,
                    "--schema",
                    SCHEMA_FILE,
                    "--json",
                    "--prompt-file",
                    pf,
                ],
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            return {
                "exit_code": 124,
                "diagnostics": [{"message": f"timed out after {timeout}s"}],
            }
        finally:
            os.unlink(pf)
        try:
            return json.loads(r.stdout)
        except json.JSONDecodeError:
            return {
                "exit_code": r.returncode or 1,
                "diagnostics": [{"message": (r.stderr or r.stdout)[-300:]}],
            }

    def _run_chunk(
        self, text: str, ctx, models: list[str], fallbacks: list
    ) -> tuple[dict | None, str]:
        timeout = int(ctx["cfg"].get("checks", "copyedit", "timeout_s", default=300))
        language = ctx["cfg"].get("language", default="en-US")
        language = "en-US" if language == "auto" else language
        prompt = _prompt(text, language, ctx["cfg"].words)
        last_reason = "no model in chain"
        for i, alias in enumerate(models):
            with self._lock:
                parked = self._parked.get(alias)
            if parked:
                last_reason = parked
                continue
            env = self._call(alias, prompt, timeout)
            code = env.get("exit_code", 1)
            if code == 0 and isinstance(env.get("json"), dict):
                return env, alias
            msg = (
                "; ".join(d.get("message", "") for d in env.get("diagnostics", []))[
                    :200
                ]
                or f"exit {code}"
            )
            last_reason = f"{alias}: {msg}"
            if code in (
                3,
                4,
                10,
                127,
            ):  # unavailable / refused / parked: skip this route for the run
                with self._lock:
                    if alias not in self._parked:
                        self._parked[alias] = last_reason
                        if i + 1 < len(models):
                            fallbacks.append(
                                {"from": alias, "to": models[i + 1], "reason": msg}
                            )
        return None, last_reason

    def run(self, docs, ctx, out) -> None:
        models = self._models(ctx)
        cfg = ctx["cfg"]
        words_per_chunk = int(cfg.get("checks", "copyedit", "chunk_words", default=600))
        parallel = max(1, int(cfg.get("checks", "copyedit", "parallel", default=6)))
        nruns = max(
            1,
            int(
                getattr(ctx.get("args"), "runs", None)
                or cfg.get("checks", "copyedit", "runs", default=1)
            ),
        )
        max_cost = float(cfg.get("max_cost_usd", default=1.0))
        jobs = []
        for d in docs:
            for a, b in _chunks(d, words_per_chunk):
                for r in range(nruns):
                    jobs.append((d, a, b, r))
        fallbacks: list = []
        spent = {"usd": 0.0, "stopped": False}
        results = []

        def work(job):
            d, a, b, r = job
            with self._lock:
                if spent["stopped"]:
                    return job, None, "cost limit reached"
            env, used = self._run_chunk(d.tm.redact_data_images(a, b), ctx, models, fallbacks)
            if env:
                cost = (env.get("usage") or {}).get("cost_usd") or 0.0
                with self._lock:
                    spent["usd"] += cost
                    if spent["usd"] > max_cost:
                        spent["stopped"] = True
            return job, env, used

        with ThreadPoolExecutor(max_workers=parallel) as pool:
            results = list(pool.map(work, jobs))
        seen: dict = {}  # (path, start, end, rep) -> [finding, runs]
        served, used_models, run_ids, failed = set(), {}, [], []
        checked_spans: dict = {}
        for (d, a, b, r), env, used in results:
            if env is None:
                failed.append({"path": d.path, "chunk": [a, b], "reason": used})
                continue
            used_models[used] = used_models.get(used, 0) + 1
            served.add(env.get("served_model") or "?")
            if env.get("run_id"):
                run_ids.append(env["run_id"])
            checked_spans.setdefault(d.path, set()).add((a, b))
            chunk, positions = d.tm.redact_data_images(a, b), set()
            for item in env["json"].get("findings", []):
                got = anchor(
                    chunk, item.get("quote", ""), item.get("correction", ""), positions
                )
                if got is None:
                    out.dropped["unanchored-quote"] = (
                        out.dropped.get("unanchored-quote", 0) + 1
                    )
                    continue
                s, e, rep, expect = got
                key = (d.path, a + s, a + e, rep)
                if key in seen:
                    seen[key][1].add(r)
                    continue
                cat = item.get("category", "other")
                f = finding(
                    self,
                    d,
                    a + s,
                    e - s,
                    cat,
                    cat,
                    SEVERITY.get(cat, "error"),
                    item.get("explanation", ""),
                    [rep],
                    confidence="model",
                    model=used,
                    quote=item.get("quote"),
                    expect=expect,
                )
                seen[key] = [f, {r}]
        for f, runs_seen in seen.values():
            if len(runs_seen) > 1:
                f.confidence = "model-agreed"
            out.findings.append(f)
        by_path = {d.path: d for d in docs}
        for path, spans in checked_spans.items():
            d = by_path[path]
            out.checked_chars += sum(d.tm.prose_chars(a, b) for a, b in spans)
        out.meta.update(
            {
                "models": models,
                "models_used": used_models,
                "served_models": sorted(served),
                "prompt_version": PROMPT_VERSION,
                "chunks": len(jobs),
                "runs": nruns,
                "cost_usd": round(spent["usd"], 6),
                "team_run_ids": run_ids[:50],
            }
        )
        if fallbacks:
            out.meta["model_fallback"] = fallbacks[0]
        if failed:
            out.meta["failed_chunks"] = failed[:20]
        if not used_models:
            out.status = (
                "parked"
                if any(
                    "park" in (f["reason"] or "") or "quota" in (f["reason"] or "")
                    for f in failed
                )
                else "failed"
            )
            out.reason = failed[0]["reason"] if failed else "no chunks"
        elif spent["stopped"]:
            out.reason = f"stopped at max_cost_usd={max_cost}"

    def model_canaries(self, ctx) -> dict:
        out = {}
        for alias in self._models(ctx):
            env = self._call(
                alias, _prompt("They was late to the the meeting.", "en-US", ()), 120
            )
            n = (
                len((env.get("json") or {}).get("findings", []))
                if env.get("exit_code") == 0
                else -1
            )
            out[alias] = (
                "passed"
                if n >= 1
                else (
                    f"failed: exit {env.get('exit_code')}"
                    if n < 0
                    else "failed: 0 findings"
                )
            )
        return out
