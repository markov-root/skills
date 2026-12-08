"""`ai`: Pangram detector windows (ADRs 0006, 0009) — opt-in, spends Pangram credits.

Wraps `pangram.py check --json` so corpus logging behaves exactly as the
standalone script. One `info` finding per window not labelled "Human Written",
with label and confidence; never an aggregate score, never an authorship verdict.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile

from .base import Availability, Engine, finding

_SCRIPT = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "pangram.py",
)


class AI(Engine):
    check = "ai"
    engine = "pangram"
    runs_locally = False
    network = True
    spend = True
    opt_in = True
    summary = "windows that read as AI (Pangram detector; opt-in, spends credits; a screen, not a verdict)"

    def availability(self, ctx) -> Availability:
        if not os.path.isfile(_SCRIPT):
            return Availability(False, reason="pangram.py missing")
        if "document_maps" in ctx:
            return Availability(True, version="cache-v1")
        key = os.environ.get("PANGRAM_API_KEY") or os.path.isfile(
            os.path.expanduser("~/.config/pangram/key.env")
        )
        if not key:
            return Availability(
                False,
                reason="no Pangram key (PANGRAM_API_KEY or ~/.config/pangram/key.env)",
            )
        return Availability(True, version="pangram")

    def run(self, docs, ctx, out) -> None:
        if "document_maps" in ctx:
            self._capture_cache(docs, ctx, out)
            return
        for d in docs:
            src, tmp = d.abspath, None
            if not src or d.sel_start or d.sel_end != len(d.text) or d.tm.data_images:
                with tempfile.NamedTemporaryFile(
                    "w", suffix="." + d.fmt, delete=False, encoding="utf-8"
                ) as fh:
                    # keep line numbers: blank out text outside the selection line-for-line
                    fh.write(
                        "".join(
                            c if c == "\n" or d.sel_start <= i < d.sel_end else " "
                            for i, c in enumerate(d.tm.redact_data_images(0, len(d.text)))
                        )
                    )
                    tmp = src = fh.name
            try:
                r = subprocess.run(
                    [
                        sys.executable,
                        "-B",
                        _SCRIPT,
                        "check",
                        src,
                        "--json",
                        "--provenance",
                        "unknown",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=600,
                )
            finally:
                if tmp:
                    os.unlink(tmp)
            if r.returncode != 0:
                raise RuntimeError(
                    f"pangram.py exit {r.returncode}: {(r.stderr or r.stdout)[-300:]}"
                )
            res = json.loads(r.stdout)
            starts = d.tm.line_starts()
            for w in res.get("windows", []):
                if w.get("label") == "Human Written":
                    continue
                m = re.match(r"L(\d+)(?:-L?(\d+))?", w.get("anchor") or "")
                if not m:
                    continue
                a = int(m.group(1))
                b = int(m.group(2) or a)
                if a - 1 >= len(starts):
                    continue
                s = starts[a - 1]
                e = (starts[b] - 1) if b < len(starts) else len(d.text)
                conf = w.get("confidence")
                out.findings.append(
                    finding(
                        self,
                        d,
                        s,
                        max(0, e - s),
                        "PANGRAM_WINDOW",
                        "ai-likelihood",
                        "info",
                        f"{w.get('label')} ({w.get('category')}, confidence "
                        f"{conf}); a screen, not a verdict",
                        label=w.get("label"),
                        score=w.get("ai_assistance_score"),
                    )
                )
            out.checked_chars += d.prose_chars()

    def _capture_cache(self, docs, ctx, out) -> None:
        import pangram

        from ..pangram_projection import canonical_preparation, legacy_preparation, project_detection

        reasons, runs, windows = [], [], []
        all_eligible = 0
        model = ctx["cfg"].get("checks", "ai", "model", default=pangram.DEFAULT_MODEL)
        for doc in docs:
            document = ctx["document_maps"][doc.path]
            canonical = canonical_preparation(doc, document)
            all_eligible += pangram.word_count(canonical.text)
            preparation = canonical
            try:
                cached = pangram.read_cached_detection(pangram.corpus_dir(), preparation.text, model)
                if cached is None:
                    legacy = legacy_preparation(doc, pangram)
                    if legacy and legacy.text != canonical.text:
                        preparation = legacy
                        cached = pangram.read_cached_detection(pangram.corpus_dir(), legacy.text, model)
            except ValueError as exc:
                reasons.append({"document_id": document.document_id, "reason": str(exc)})
                continue
            if cached is None:
                reasons.append({
                    "document_id": document.document_id,
                    "reason": "no Pangram cache matches the selected preparation and model",
                })
                continue
            response, record = cached
            record = {"model_requested": model} | record
            run, mapped, receipt = project_detection(doc, document, preparation, response, record)
            runs.append(run)
            windows.extend(mapped)
            out.emissions.receipts.append(receipt)
            if run["alignment"] == "ran":
                out.checked_chars += doc.prose_chars()
            else:
                reasons.append({"document_id": document.document_id, "reason": run["reason"]})

        state = "unavailable" if not runs else "partial" if reasons else "ran"
        observation = {
            "state": state,
            "windows": windows,
            "runs": runs,
            "coverage": {
                "checked": sum(run["covered_words"] for run in runs),
                "eligible": all_eligible,
                "unit": "words",
            },
        }
        if reasons:
            observation.update(
                reason="one or more detector responses could not be fully mapped",
                diagnostics=reasons,
            )
            out.status, out.reason = state, observation["reason"]
        out.emissions.observations["pangram"] = observation
