"""Policy, projection and receipts for emission producers using team call."""

from __future__ import annotations

import json
import math
import os
import signal
import subprocess
import tempfile
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from threading import BoundedSemaphore, Condition

from .model_cache import CACHE_VERSION, cache_identity
from .signal_gate import served_model_group
from .textmap import redact_embedded_data_images


@dataclass(frozen=True)
class CallResult:
    payload: dict | list | None
    receipt: dict
    state: str
    reason: str = ""


class CallBudget:
    """Track in-flight reservations, reported spend and unresolved exposure."""

    def __init__(self, parallelism=8, *, cache=None, bindings=None):
        self.lock = Condition()
        self.parallelism = min(8, max(1, parallelism))
        self.slots = BoundedSemaphore(self.parallelism)
        self.cache = cache or {}
        self.bindings = bindings or {}
        self.saved_cache = {}
        self.cost = 0.0
        self.reserved = 0.0
        self.unreconciled = 0.0
        self.receipts = []


def estimate_reservation(cfg, prompt, schema_text, output_tokens):
    # UTF-8 bytes overestimate input tokens for ordinary text and include the
    # actual instructions, evidence and response schema sent for this request.
    input_size = len(prompt.encode("utf-8")) + len(schema_text.encode("utf-8"))
    input_rate = float(cfg.get("emissions", "model_input_usd_per_million", default=1.0))
    output_rate = float(
        cfg.get("emissions", "model_output_usd_per_million", default=4.0)
    )
    if any(not math.isfinite(rate) or rate <= 0 for rate in (input_rate, output_rate)):
        return math.inf
    return (input_size * input_rate + output_tokens * output_rate) / 1_000_000


def model_summary(receipts, checks):
    totals = {
        check: {
            "calls": 0,
            "successes": 0,
            "timeouts": 0,
            "retries": 0,
            "parked": 0,
            "cost_usd": 0.0,
            "unreconciled_usd": 0.0,
            "wall_time_ms": checks.get(check) if isinstance(checks, dict) else None,
            "cache_lookups": 0,
            "cache_hits": 0,
        }
        for check in checks
    }
    for receipt in receipts:
        purpose = receipt["purpose"].split("-", 1)[0]
        check = {"citation": "citations"}.get(purpose, purpose)
        if check not in totals:
            continue
        row = totals[check]
        row["calls"] += receipt["attempted"]
        row["successes"] += receipt["attempted"] and receipt["state"] == "ran"
        row["cache_lookups"] += receipt.get("cache_lookup", False)
        row["cache_hits"] += receipt.get("cache_hit", False)
        row["timeouts"] += receipt.get("timed_out", False)
        row["retries"] += receipt["attempted"] and receipt["attempt"] > 1
        row["parked"] += receipt["state"] == "parked"
        row["cost_usd"] += receipt["cost_usd"] or 0
        row["unreconciled_usd"] += receipt.get("unreconciled_usd", 0)
    for row in totals.values():
        lookups = row["cache_lookups"]
        row["cache_hit_rate"] = (
            round(row["cache_hits"] / lookups, 4) if lookups else None
        )
        for key in ("cost_usd", "unreconciled_usd"):
            row[key] = round(row[key], 10)
    return totals


def call(
    ctx,
    *,
    purpose,
    alias,
    prompt,
    schema,
    document_map,
    view,
    text,
    span=None,
    output_tokens=2048,
):
    """Send an exact selected view slice with bounded attempts and shared admission."""
    prompt = redact_embedded_data_images(prompt)
    cfg = ctx["cfg"]
    retries = min(2, max(0, int(cfg.get("emissions", "model_retries", default=1))))
    timeout = min(
        600, max(1, int(cfg.get("emissions", "model_timeout_s", default=240)))
    )
    schema_text = (
        json.dumps(schema, sort_keys=True, ensure_ascii=False)
        if isinstance(schema, dict)
        else Path(schema).read_text(encoding="utf-8")
    )
    reserve = estimate_reservation(cfg, prompt, schema_text, output_tokens)
    result = None
    for attempt in range(1, retries + 2):
        next_result = _attempt(
            ctx,
            purpose,
            alias,
            prompt,
            schema_text,
            document_map,
            view,
            text,
            span,
            reserve,
            timeout,
            attempt,
        )
        # Keep the actual failure as the producer outcome if a retry cannot be admitted.
        if result is not None and not next_result.receipt["attempted"]:
            return result
        result = next_result
        if not result.receipt.get("retryable"):
            break
    return result


def _attempt(
    ctx,
    purpose,
    alias,
    prompt,
    schema_text,
    document_map,
    view,
    text,
    span,
    reserve,
    timeout,
    attempt,
):
    budget = ctx["call_budget"]
    args = ctx["args"]
    cfg = ctx["cfg"]
    alias = getattr(args, "model", None) or alias
    schema_digest = sha256(schema_text.encode()).hexdigest()
    input_digest = sha256(text.encode()).hexdigest()
    prompt_digest = sha256(prompt.encode()).hexdigest()
    with budget.lock:
        index = len(budget.receipts)
        receipt = {
            "id": f"team-call-{ctx['run_id']}-{index + 1}",
            "engine": "team-call",
            "version": "1.1.0",
            "attempt": attempt,
            "attempted": False,
            "route": None,
            "requested_model": alias,
            "served_model": None,
            "vendor": None,
            "prompt_sha256": prompt_digest,
            "schema_sha256": schema_digest,
            "input_sha256": input_digest,
            "document_id": document_map.document_id,
            "view": view,
            "purpose": purpose,
            "run_ids": [],
            "cost_usd": None,
            "sent": False,
        }

        def finish(state, reason="", payload=None):
            receipt.update(state=state, reason=reason)
            return CallResult(payload, receipt, state, reason)

        budget.receipts.append(receipt)
        if not alias:
            return finish("skipped", "no model alias configured")
        if view not in ("display", "prose"):
            return finish("refused", "model calls need a display or prose projection")
        body = document_map.views[view]
        start, end = (0, len(body)) if span is None else span
        if (
            not (0 <= start < end <= len(body))
            or body[start:end] != text
            or text not in prompt
        ):
            return finish(
                "refused", "model input does not match the recorded view and span"
            )
        anchors = document_map.spans(start, end, view)["original"]
        doc = document_map.doc
        if not anchors or any(
            not doc.sel_start <= a <= b <= doc.sel_end
            for a, b in (anchor["chars"] for anchor in anchors)
        ):
            return finish("refused", "model input extends outside the selected source")
        receipt["input_span"] = document_map.coordinates[view].span(start, end)
        identity = cache_identity(
            purpose,
            budget.bindings.get(alias),
            document_map,
            view,
            start,
            end,
            [
                prompt_digest,
                schema_digest,
                input_digest,
                ctx.get("cache_policy_versions", {}).get(purpose.split("-", 1)[0]),
            ],
        )
        if identity:
            key, unit_ids, family = identity
            receipt.update(
                cache_lookup=(attempt == 1), cache_key=key, cache_unit_ids=unit_ids
            )
            entry = budget.cache.get(key)
            if entry and entry["served_family"] == family:
                receipt.update(
                    cache_hit=True,
                    route=entry["route"],
                    served_model=entry["served_model"],
                    integrity_basis=entry["integrity_basis"],
                    run_ids=entry["run_ids"],
                    origin_run_id=entry["origin_run_id"],
                    origin_producer_id=entry["origin_producer_id"],
                )
                budget.saved_cache[key] = dict(entry, receipt_id=receipt["id"])
                return finish("ran", payload=entry["payload"])
        if getattr(args, "local_only", False):
            return finish("skipped", "--local-only")
        if (
            cfg.get("private") or not cfg.get("allow_remote", default=True)
        ) and not getattr(args, "allow_remote", False):
            return finish("refused", "project remote policy")
        cap = float(cfg.get("max_cost_usd", default=1.0))
        per_call_cap = float(
            cfg.get("emissions", "model_reservation_usd", default=0.25)
        )
        if (
            not all(math.isfinite(value) for value in (cap, reserve, per_call_cap))
            or reserve <= 0
        ):
            return finish("parked", "invalid model cost settings")
        if reserve > per_call_cap:
            return finish("parked", "estimated model cost exceeds the per-call ceiling")
        while budget.cost + budget.unreconciled + reserve <= cap:
            if budget.cost + budget.unreconciled + budget.reserved + reserve <= cap:
                break
            budget.lock.wait()
        else:
            return finish("parked", "run model cost reservation exhausted")
        budget.reserved += reserve
        receipt["reserved_usd"] = reserve
    cost = None
    uncertain = False
    try:
        with budget.slots:
            receipt["attempted"] = True
            result = _invoke(alias, prompt, schema_text, timeout=timeout)
        code = result.get("exit_code", 1)
        usage = result.get("usage") or {}
        amount = usage.get("cost_usd")
        if type(amount) in (int, float) and math.isfinite(amount) and amount >= 0:
            cost = amount
        route = result.get("route")
        sent = bool(result.get("run_id")) or bool(result.get("uncertain"))
        uncertain = sent and route != "openai-codex" and cost is None
        receipt.update(
            sent=sent,
            route=route,
            served_model=result.get("served_model"),
            run_ids=[result["run_id"]] if result.get("run_id") else [],
            cost_usd=cost,
            integrity_basis=result.get("integrity_basis"),
        )
        if code:
            state = (
                "parked"
                if code == 10
                else "unavailable"
                if code in (3, 4)
                else "failed"
            )
            receipt["retryable"] = code == 1
            return finish(state, f"team call exited {code}")
        if (
            not receipt["served_model"]
            or not receipt["run_ids"]
            or not receipt["integrity_basis"]
        ):
            return finish("failed", "team call has no verified served-model receipt")
        payload = result.get("json")
        if not isinstance(payload, (dict, list)):
            return finish("failed", "team call returned no structured payload")
        if identity and served_model_group(receipt) == family:
            # Keep only verified and reasonably bounded structured decisions.
            if len(json.dumps(payload, ensure_ascii=False).encode("utf-8")) <= 131_072:
                entry = {
                    "policy": CACHE_VERSION,
                    "unit_ids": unit_ids,
                    "served_family": family,
                    "route": receipt["route"],
                    "served_model": receipt["served_model"],
                    "integrity_basis": receipt["integrity_basis"],
                    "run_ids": receipt["run_ids"],
                    "origin_run_id": ctx["run_id"],
                    "origin_producer_id": receipt["id"],
                    "receipt_id": receipt["id"],
                    "payload": payload,
                }
                with budget.lock:
                    budget.saved_cache[key] = entry
        return finish("ran", payload=payload)
    except FileNotFoundError:
        receipt["attempted"] = False
        return finish("unavailable", "team CLI unavailable")
    except subprocess.TimeoutExpired:
        uncertain = True
        receipt.update(sent=True, timed_out=True, retryable=True)
        return finish("failed", "team call timed out; estimated cost is unreconciled")
    finally:
        with budget.lock:
            budget.reserved -= reserve
            if cost is not None:
                budget.cost += cost
            elif uncertain:
                budget.unreconciled += reserve
                receipt["unreconciled_usd"] = reserve
            budget.lock.notify_all()


def _invoke(alias, prompt, schema_text, *, timeout):
    with tempfile.TemporaryDirectory(prefix="writing-team-call-") as work:
        schema = Path(work) / "schema.json"
        schema.write_text(schema_text, encoding="utf-8")
        with subprocess.Popen(
            ["team", "call", alias, "-p", "bare", "--schema", str(schema), "--json"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        ) as process:
            try:
                stdout, _ = process.communicate(prompt, timeout=timeout)
            except (subprocess.TimeoutExpired, KeyboardInterrupt):
                # Stop the team process and its model runner together before releasing admission.
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.communicate()
                raise
    try:
        result = json.loads(stdout)
    except json.JSONDecodeError:
        return {"exit_code": process.returncode or 1, "uncertain": True}
    return (
        result
        if isinstance(result, dict)
        else {"exit_code": process.returncode or 1, "uncertain": True}
    )


def citation_paragraph_cache(
    ctx, document, paragraph_id, span, alias, prompt_schema_hashes
):
    """Begin a context-independent citation nomination for one paragraph."""
    budget = ctx.get("call_budget")
    binding = budget.bindings.get(alias) if budget else None
    if not binding:
        return None, None
    start, end = span
    body_hash = sha256(document.views["prose"][start:end].encode()).hexdigest()
    identity = cache_identity(
        "citation-paragraph",
        binding,
        document,
        "prose",
        start,
        end,
        [
            *prompt_schema_hashes,
            body_hash,
            ctx.get("cache_policy_versions", {}).get("citation"),
        ],
    )
    if not identity or identity[1] != [paragraph_id]:
        return None, None
    key, unit_ids, family = identity
    with budget.lock:
        receipt = {
            "id": f"team-call-{ctx['run_id']}-{len(budget.receipts) + 1}",
            "engine": "team-call",
            "version": "1.1.0",
            "attempt": 1,
            "attempted": False,
            "sent": False,
            "cost_usd": None,
            "purpose": "citation-paragraph",
            "requested_model": alias,
            "served_model": None,
            "route": None,
            "run_ids": [],
            "cache_lookup": True,
            "cache_key": key,
            "cache_unit_ids": unit_ids,
            "state": "not_run",
            "document_id": document.document_id,
            "view": "prose",
            "input_sha256": body_hash,
            "input_span": document.coordinates["prose"].span(start, end),
            "prompt_template_sha256": prompt_schema_hashes[0],
            "schema_bundle_sha256": prompt_schema_hashes[1],
        }
        budget.receipts.append(receipt)
        entry = budget.cache.get(key)
        if entry and entry["served_family"] == family:
            receipt.update(
                state="ran",
                cache_hit=True,
                route=entry["route"],
                served_model=entry["served_model"],
                integrity_basis=entry["integrity_basis"],
                run_ids=entry["run_ids"],
                origin_run_id=entry["origin_run_id"],
                origin_producer_id=entry["origin_producer_id"],
            )
            budget.saved_cache[key] = dict(entry, receipt_id=receipt["id"])
            return receipt, CallResult(entry["payload"], receipt, "ran")
    return receipt, None


def record_citation_paragraph(ctx, receipt, result):
    if receipt is None or result is None or result.state != "ran":
        return result
    parent = result.receipt
    budget = ctx["call_budget"]
    family = served_model_group(parent)
    if family != budget.bindings[receipt["requested_model"]][1]:
        return result
    if len(json.dumps(result.payload, ensure_ascii=False).encode("utf-8")) > 131_072:
        return result
    with budget.lock:
        receipt.update(
            state="ran",
            route=parent["route"],
            served_model=parent["served_model"],
            integrity_basis=parent["integrity_basis"],
            run_ids=parent["run_ids"],
            parent_producer_id=parent["id"],
        )
        budget.saved_cache[receipt["cache_key"]] = {
            "policy": CACHE_VERSION,
            "unit_ids": receipt["cache_unit_ids"],
            "served_family": family,
            "route": receipt["route"],
            "served_model": receipt["served_model"],
            "integrity_basis": receipt["integrity_basis"],
            "run_ids": receipt["run_ids"],
            "origin_run_id": ctx["run_id"],
            "origin_producer_id": receipt["id"],
            "receipt_id": receipt["id"],
            "payload": result.payload,
        }
    return CallResult(result.payload, receipt, "ran")
