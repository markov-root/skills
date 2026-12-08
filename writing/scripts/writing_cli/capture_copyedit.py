"""Run native copyedit findings on the captured, selected prose projection."""

from __future__ import annotations

from collections import Counter

from . import team_gateway
from .engines.base import finding
from .engines.copyedit import (
    PROMPT_VERSION,
    SCHEMA_FILE,
    SEVERITY,
    Copyedit,
    _chunks,
    _prompt,
    anchor,
)


class CaptureCopyedit(Copyedit):
    def run(self, docs, ctx, out):
        cfg = ctx["cfg"]
        models = self._models(ctx)
        language = cfg.get("language", default="en-US")
        repetitions = max(
            1, int(ctx["args"].runs or cfg.get("checks", "copyedit", "runs", default=1))
        )
        words = int(cfg.get("checks", "copyedit", "chunk_words", default=600))
        parked = {}
        fallbacks = []
        failures = []
        seen = {}
        served = set()
        model_counts = Counter()
        calls = 0
        for doc in docs:
            mapping = ctx["document_maps"][doc.path]
            for a, b in _chunks(doc, words):
                projected = mapping.spans(a, b)["prose"]
                if not projected:
                    continue
                start, end = projected[0]["chars"][0], projected[-1]["chars"][1]
                text = mapping.views["prose"][start:end]
                prompt = _prompt(text, language, cfg.words)
                covered = False
                for repetition in range(repetitions):
                    calls += 1
                    result, alias = self._review(
                        ctx,
                        models,
                        parked,
                        fallbacks,
                        mapping,
                        start,
                        end,
                        text,
                        prompt,
                    )
                    if result is None or result.state != "ran":
                        failures.append(
                            (result.state, result.reason)
                            if result
                            else ("unavailable", "no eligible route")
                        )
                        continue
                    covered = True
                    model_counts[alias] += 1
                    served.add(result.receipt["served_model"])
                    self._retain_findings(
                        out,
                        doc,
                        mapping,
                        result.payload,
                        text,
                        start,
                        alias,
                        repetition,
                        seen,
                    )
                if covered:
                    out.checked_chars += doc.tm.prose_chars(a, b)
        for item, repetitions_seen in seen.values():
            if len(repetitions_seen) > 1:
                item.confidence = "model-agreed"
            out.findings.append(item)
        out.meta.update(
            models=models,
            models_used=dict(model_counts),
            served_models=sorted(served),
            prompt_version=PROMPT_VERSION,
            chunks=calls,
            runs=repetitions,
        )
        if fallbacks:
            out.meta["model_fallback"] = fallbacks[0]
        if failures:
            out.status = "partial" if model_counts else failures[0][0]
            out.reason = failures[0][1]
        elif not calls:
            out.checked_chars = out.total_chars

    @staticmethod
    def _review(ctx, models, parked, fallbacks, mapping, start, end, text, prompt):
        result = None
        for index, alias in enumerate(models):
            if alias in parked:
                result = parked[alias]
                continue
            result = team_gateway.call(
                ctx,
                purpose="copyedit",
                alias=alias,
                prompt=prompt,
                schema=SCHEMA_FILE,
                document_map=mapping,
                view="prose",
                text=text,
                span=(start, end),
            )
            if result.state == "ran":
                return result, alias
            if result.state in ("parked", "unavailable", "refused"):
                parked[alias] = result
                if index + 1 < len(models):
                    fallbacks.append(
                        {
                            "from": alias,
                            "to": models[index + 1],
                            "reason": result.reason,
                        }
                    )
        return result, None

    def _retain_findings(
        self, out, doc, mapping, payload, text, start, alias, repetition, seen
    ):
        used = set()
        for item in payload.get("findings", []):
            anchored = anchor(
                text, item.get("quote", ""), item.get("correction", ""), used
            )
            if not anchored:
                out.dropped["unanchored-quote"] = (
                    out.dropped.get("unanchored-quote", 0) + 1
                )
                continue
            a, b, replacement, expected = anchored
            ranges = mapping.spans(start + a, start + b, "prose")["original"]
            if len(ranges) != 1:
                out.dropped["noncontiguous-projection"] = (
                    out.dropped.get("noncontiguous-projection", 0) + 1
                )
                continue
            source_start, source_end = ranges[0]["chars"]
            if doc.text[
                source_start:source_end
            ] != expected or not doc.tm.is_prose_span(source_start, source_end):
                out.dropped["protected-projection"] = (
                    out.dropped.get("protected-projection", 0) + 1
                )
                continue
            key = (doc.path, source_start, source_end, replacement)
            if key not in seen:
                category = item.get("category", "other")
                row = finding(
                    self,
                    doc,
                    source_start,
                    source_end - source_start,
                    category,
                    category,
                    SEVERITY.get(category, "error"),
                    item.get("explanation", ""),
                    [replacement],
                    confidence="model",
                    model=alias,
                    quote=item["quote"],
                    expect=expected,
                )
                seen[key] = (row, set())
            seen[key][1].add(repetition)
