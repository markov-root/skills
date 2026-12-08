"""Command handlers and the entry point for the `writing` CLI (ADR 0010)."""

from __future__ import annotations

import json
import os
import re
import shlex
import sys
import time
from concurrent.futures import ThreadPoolExecutor

from . import config as cfgmod
from . import emissions, engines, inputs, store, variant
from .contract import (
    CONTRACT_VERSION,
    ERROR,
    EXIT_MEANINGS,
    FOUND,
    INTEGRITY,
    INTERRUPTED,
    OK,
    PARTIAL,
    REFUSED,
    UNAVAILABLE,
    USAGE,
    CliError,
    Diagnostic,
    Effect,
    NextHint,
    Result,
    emit,
    envelope,
)
from .engines.base import execute
from .findings import SEVERITY_RANK, group, merge_overlapping
from .registry import Arg, Command, extract_globals, parse

_HERE = os.path.dirname(os.path.abspath(__file__))
_SKILL_MD = os.path.join(os.path.dirname(os.path.dirname(_HERE)), "SKILL.md")


def version() -> str:
    try:
        with open(_SKILL_MD, encoding="utf-8") as fh:
            m = re.search(r'^\s*version:\s*"?([0-9][^"\s]*)"?', fh.read(), re.M)
            return m.group(1) if m else "0.0.0"
    except OSError:
        return "0.0.0"


def progress(ctx, msg: str) -> None:
    if not ctx.get("quiet"):
        print(f"writing: {msg}", file=sys.stderr, flush=True)


# =============================================================== check
CHECK_ARGS = (
    Arg(
        "targets",
        "check names (default set if none; `all` = every check) followed by inputs: "
        "FILE, FILE:L1-L2, DIR, GLOB or -",
        positional=True,
        nargs="*",
        metavar="[CHECK…] [INPUT…]",
    ),
    Arg("text", "check this text instead of files", flags=("--text",), metavar="TEXT"),
    Arg(
        "origin",
        "with --text/stdin: report locations as FILE:LINE where the chunk starts",
        flags=("--origin",),
        metavar="FILE:LINE",
    ),
    Arg(
        "section",
        "check only this Markdown section (heading text; includes subsections)",
        flags=("--section",),
        metavar="HEADING",
    ),
    Arg(
        "input_format",
        "force input format",
        flags=("--input-format",),
        choices=("md", "tex", "txt"),
    ),
    Arg(
        "lang",
        "spelling variant; overrides config `language` (default auto: detected from the text)",
        flags=("--lang",),
        choices=("auto", "en-US", "en-GB"),
    ),
    Arg(
        "local_only",
        "nothing leaves the machine: skip copyedit and ai",
        flags=("--local-only",),
        is_flag=True,
    ),
    Arg(
        "allow_remote",
        "override `private = true` / `allow_remote = false` for this run",
        flags=("--allow-remote",),
        is_flag=True,
    ),
    Arg(
        "model",
        "copyedit: pin one model alias instead of the configured chain",
        flags=("--model",),
        metavar="ALIAS",
    ),
    Arg(
        "runs",
        "copyedit: union of N model runs (repeats marked model-agreed)",
        flags=("--runs",),
        int_type=True,
    ),
    Arg(
        "limit",
        "max findings in the envelope (rest via `writing findings RUN`)",
        flags=("--limit",),
        int_type=True,
    ),
    Arg(
        "group_by", "collapse repeats", flags=("--group-by",), choices=("rule", "word")
    ),
    Arg(
        "fail_on",
        "exit 1 when any finding has at least this severity (gating mode)",
        flags=("--fail-on",),
        choices=("error", "warning", "info"),
    ),
    Arg(
        "baseline",
        "report only findings whose id is absent from this earlier run",
        flags=("--baseline",),
        metavar="RUN",
    ),
    Arg(
        "include_comments",
        "check reviewer comments and tracked deletions as prose (hidden by default)",
        flags=("--include-comments",),
        is_flag=True,
    ),
    Arg(
        "offline",
        "links: check local files and anchors only",
        flags=("--offline",),
        is_flag=True,
    ),
    Arg("emit", "seal a versioned analytical capture", flags=("--emit",), is_flag=True),
    Arg("include_text", "retain the private display snapshot", flags=("--include-text",), is_flag=True),
    Arg("only_key", "select this analytical key (repeat for OR)", flags=("--only-key",), repeated=True),
    Arg("document_key", "stable logical identity of a single input", flags=("--document-key",)),
    Arg("reference_baseline", "attach a named local reference distribution", flags=("--reference-baseline",)),
    Arg("changed_since", "reuse exact cached model evidence from a sealed run", flags=("--changed-since",)),
)


def resolve_language(cfg, docs, override: str | None) -> dict:
    """Pin cfg's language for this run and say where it came from.

    Explicit --lang or a configured en-US/en-GB wins; `auto` (the default)
    detects the variant from the selected prose of all inputs.
    """
    want = override or cfg.get("language", default="auto")
    text = "\n".join(  # prose only: code and markup (CSS `color`) must not vote
        i["text"] for d in docs for i in d.tm.annotation(d.sel_start, d.sel_end) if "text" in i
    )
    found = variant.detect(text)
    if want != "auto":
        source = "--lang" if override else "config"
        info = {"language": want, "source": source}
        if found["detected"] and found["language"] != want:
            info["text_looks_like"] = found["language"]
    else:
        source = "detected" if found["detected"] else "detected-fallback"
        info = {"language": found["language"], "source": source,
                "markers": {"en-GB": found["gb"], "en-US": found["us"]},
                "examples": found["examples"]}
    cfg.with_language(info["language"])
    return info


def split_targets(targets: list[str]) -> tuple[list[str], list[str]]:
    checks, rest = [], []
    for i, t in enumerate(targets):
        if (t in engines.ALL or t == "all") and not os.path.exists(t) and not rest:
            checks.append(t)
        else:
            rest = targets[i:]
            break
    return checks, rest


def cmd_check(args, ctx) -> Result:
    checks, paths = split_targets(args.targets or [])
    explicit = set(checks)
    if not checks:
        names = list(engines.DEFAULT_SET)
    elif "all" in checks:
        names = list(engines.ALL if args.emit else engines.PROOFING)
    else:
        names = list(dict.fromkeys(checks))
    if args.emit:
        if args.limit is not None or args.group_by or args.baseline:
            raise CliError(USAGE, "--emit requires the full population; drop --limit, --group-by and --baseline",
                           "capture-population-filter")
    elif set(names).intersection(engines.ANALYTICAL) or (
        args.include_text or args.only_key or args.document_key is not None or args.reference_baseline or args.changed_since
    ):
        raise CliError(USAGE, "analytical checks and capture options require --emit", "emit-required")
    docs = inputs.resolve(
        paths, args.text, args.origin, args.section, args.input_format
    )
    first = next((d.abspath for d in docs if d.abspath), None)
    if args.origin:
        first = os.path.abspath(args.origin.rsplit(":", 1)[0])
    cfg = cfgmod.load(ctx["config"], first)
    ctx["cfg"] = cfg
    ctx["args"] = args
    if args.include_comments or cfg.get("comments", default="hide") == "check":
        for d in docs:  # check reviewer comments and tracked deletions as prose
            d.tm = inputs._build(d.text, d.fmt, d.path, comments=False)
    run_id = store.new_run_id()
    ctx["run_id"] = run_id
    if args.emit:
        _prepare_capture(args, ctx, docs, names)
    lang = resolve_language(cfg, docs, args.lang)  # over the prose the checks will see
    diags: list[Diagnostic] = []
    if ctx.get("limited_links_scope"):
        diags.append(Diagnostic("links-network-scope", "warning",
                                "links: using local link checks because the capture excludes source regions"))
    for d in docs:
        why = d.tm.suspicious_mask(float(cfg.get("mask_warn_ratio", default=0.35)))
        if why:
            big = d.tm.summary().get("largest_masked_block", {})
            diags.append(Diagnostic("high-mask-ratio", "warning",
                                    f"{d.path}: {why}; largest masked block: {big.get('reason')} at lines "
                                    f"{big.get('lines')}. Check that the input format is right "
                                    "(--input-format) before trusting a clean result."))
    remote_blocked = (
        cfg.get("private") or not cfg.get("allow_remote", default=True)
    ) and not args.allow_remote
    to_run, pre = [], []
    from .engines.base import Outcome

    for name in names:
        if args.emit and name == "copyedit":
            from .capture_copyedit import CaptureCopyedit
            eng = CaptureCopyedit()
        else:
            eng = engines.get(name)
        local = eng.runs_locally or (args.emit and name == "ai")
        if args.emit and name in ("grammar", "spelling") and _remote_languagetool(cfg):
            local = False
        if not local and args.local_only:
            pre.append(Outcome(name, eng.engine, "skipped", reason="--local-only"))
        elif not local and remote_blocked:
            why = "project is private" if cfg.get("private") else "allow_remote = false"
            pre.append(
                Outcome(
                    name,
                    eng.engine,
                    "refused",
                    reason=f"{why}; text would leave the machine",
                    hint=[f"writing check {name} … --allow-remote"],
                )
            )
        elif (
            eng.opt_in
            and name not in explicit
            and not cfg.get("checks", name, "enabled", default=False)
        ):
            pre.append(
                Outcome(
                    name,
                    eng.engine,
                    "skipped",
                    reason="opt-in (spends credits)",
                    hint=[
                        f"set [checks.{name}] enabled = true, or run `writing check {name} …`"
                    ],
                )
            )
        else:
            to_run.append(eng)
    progress(
        ctx,
        f"{len(docs)} input(s), checks: {', '.join(e.check for e in to_run) or 'none'}",
    )
    outcomes = list(pre)
    if to_run:
        with ThreadPoolExecutor(max_workers=len(to_run)) as pool:
            outcomes.extend(pool.map(lambda e: execute(e, docs, ctx), to_run))
    order = {n: i for i, n in enumerate(names)}
    outcomes.sort(key=lambda o: order.get(o.check, 99))
    if ctx.get("limited_links_scope"):
        for outcome in outcomes:
            if outcome.check == "links" and outcome.status == "ran":
                outcome.status = "partial"
                outcome.reason = "network link checking requires a full selection without hidden reviewer material"
    allf = [f for o in outcomes for f in o.findings]
    disabled = {
        n: cfg.get("checks", n, "disable_rules", default=[]) or [] for n in names
    }
    allf, suppressed = cfgmod.suppress(allf, docs, cfg, disabled)
    allf = merge_overlapping(allf)
    baseline_dropped = 0
    if args.baseline:
        _rec, base = store.load(args.baseline)
        base_ids = {b["id"] for b in base}
        before = len(allf)
        allf = [f for f in allf if f.id not in base_ids]
        baseline_dropped = before - len(allf)
    allf.sort(
        key=lambda f: (f.path, f.offset, -SEVERITY_RANK.get(f.severity, 0), f.check)
    )
    if args.group_by:
        allf = group(allf, args.group_by)
    request = {
        "checks": names,
        "explicit": sorted(explicit),
        "paths": paths,
        "text": None if args.emit else args.text,
        "origin": args.origin,
        "section": args.section,
        "input_format": args.input_format,
        "include_comments": args.include_comments,
        "local_only": args.local_only,
        "allow_remote": args.allow_remote,
        "model": args.model,
        "runs": args.runs,
        "offline": args.offline,
        "lang": args.lang,
        "cwd": os.getcwd(),
        "config": ctx["config"],
    }
    record = {
        "run_id": run_id,
        "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "version": version(),
        "language": lang,
        "request": request,
        "inputs": [
            d.summary() | {"abspath": d.abspath, "sel": [d.sel_start, d.sel_end]}
            for d in docs
        ],
        "checks": [o.as_dict() for o in outcomes],
    }
    fdicts = [f.as_dict() for f in allf]
    if args.emit:
        _project_finding_contexts(fdicts, ctx["document_maps"])
        request.update(emit=True, only_key=args.only_key, document_key=args.document_key,
                       reference_baseline=args.reference_baseline, include_text=args.include_text,
                       changed_since=args.changed_since)
    else:
        store.save(run_id, record, fdicts)
    actionable = [f for f in allf if f.emission is None or f.emission["gate"]["disposition"] == "reportable"]
    statuses = [o.status for o in outcomes]
    by_sev: dict = {}
    by_check: dict = {}
    by_cat: dict = {}
    for f in allf:
        by_sev[f.severity] = by_sev.get(f.severity, 0) + f.occurrences
        by_check[f.check] = by_check.get(f.check, 0) + f.occurrences
        by_cat[f.category] = by_cat.get(f.category, 0) + f.occurrences
    requested = [o for o in outcomes if not (o.status == "skipped")]
    if requested and all(o.status == "unavailable" for o in requested):
        code = UNAVAILABLE
    elif requested and all(o.status == "refused" for o in requested):
        code = REFUSED
    elif any(
        s in ("unavailable", "failed", "refused", "parked", "partial") for s in statuses
    ):
        code = PARTIAL
    else:
        code = FOUND if actionable else OK
    if args.fail_on and any(
        SEVERITY_RANK.get(f.severity, 0) >= SEVERITY_RANK[args.fail_on] for f in actionable
    ):
        code = ERROR
        diags.append(
            Diagnostic("fail-on", "error", f"findings at or above {args.fail_on}")
        )
    for o in outcomes:
        if o.status in ("unavailable", "failed", "refused", "parked", "partial"):
            diags.append(
                Diagnostic(
                    f"check-{o.status}",
                    "warning",
                    f"{o.check}: {o.reason or o.status}",
                    tuple(o.hint),
                )
            )
        for why, n in o.dropped.items():
            diags.append(
                Diagnostic(
                    f"dropped-{why}",
                    "info",
                    f"{o.check}: dropped {n} finding(s) that failed the {why} invariant",
                )
            )
        fb = o.meta.get("model_fallback")
        if fb:
            diags.append(
                Diagnostic(
                    "model-fallback",
                    "info",
                    f"copyedit fell back from {fb['from']} to {fb['to']}: {fb['reason']}",
                )
            )
    if args.emit:
        limit = len(fdicts)
    else:
        limit = 200 if args.limit is None else args.limit if args.limit > 0 else len(fdicts)
    shown = fdicts[:limit]
    nxt: list[NextHint] = []
    if len(allf) > limit:
        nxt.append(
            NextHint(
                ("writing", "findings", run_id, "--limit", "500"),
                f"{len(allf) - limit} more findings not shown",
            )
        )
    if allf and any(d.source == "file" for d in docs):
        nxt.append(
            NextHint(
                ("writing", "rerun", run_id),
                "after fixing, see fixed / new / persisting",
                "S",
            )
        )
        if any(f.fix for f in allf):
            nxt.append(
                NextHint(
                    ("writing", "fix", run_id, "--ids", "ID…"),
                    "preview chosen single-replacement fixes (writes only with --apply)",
                )
            )
    unknown = [f for f in allf if f.check == "spelling"]
    if unknown:
        words = sorted({f.match for f in unknown})[:10]
        nxt.append(
            NextHint(
                ("writing", "words", "add", *words),
                "teach names/terms that are correct",
                "S",
            )
        )
    for o in outcomes:
        if o.status == "unavailable" and o.hint:
            nxt.append(
                NextHint(
                    tuple(shlex.split(o.hint[0]))
                    if o.hint[0].startswith("writing")
                    else ("writing", "doctor"),
                    f"{o.check} unavailable: {o.reason}",
                    "S",
                )
            )
    if lang["source"] == "detected-fallback" and any(
        f.check == "spelling" for f in allf
    ):
        diags.append(
            Diagnostic(
                "language-undetected",
                "info",
                f"spelling checked as {lang['language']} (too few US/UK markers to "
                "detect a variant); pass --lang en-GB or set `language` if that is wrong",
            )
        )
    if lang.get("text_looks_like"):
        diags.append(
            Diagnostic(
                "language-mismatch",
                "warning",
                f"spelling checked as {lang['language']} ({lang['source']}) but the text "
                f"reads as {lang['text_looks_like']}; variant spellings will show as errors",
                (f"--lang {lang['text_looks_like']}",),
            )
        )
    data = {
        "run_id": run_id,
        "language": lang,
        "inputs": [d.summary() for d in docs],
        "checks": [o.as_dict() for o in outcomes],
        "summary": {
            "findings": sum(f.occurrences for f in allf),
            "by_severity": by_sev,
            "by_check": by_check,
            "by_category": by_cat,
            "suppressed": suppressed,
            "suppressed_by_baseline": baseline_dropped,
        },
        "findings": shown,
        "truncated": len(allf) > limit,
    }
    remote = any(
        not engines.get(o.check).runs_locally and o.status in ("ran", "partial")
        and not (args.emit and o.check in {"ai", "copyedit"})
        for o in outcomes
    )
    spend = any(
        engines.get(o.check).spend and o.status in ("ran", "partial")
        and not (args.emit and o.check in {"ai", "copyedit"})
        for o in outcomes
    )
    network = remote
    if args.emit:
        from .team_gateway import model_summary

        calls = ctx["call_budget"].receipts
        data["summary"]["model_calls"] = model_summary(
            calls, {outcome.check: outcome.duration_ms for outcome in outcomes}
        )
        remote = remote or any(call["sent"] for call in calls)
        remote = remote or (_remote_languagetool(cfg) and any(
            row.check in ("grammar", "spelling") and row.status not in ("skipped", "refused")
            for row in outcomes
        ))
        spend = spend or any(call["sent"] and call["route"] != "openai-codex" for call in calls)
        network = remote or any(
            receipt.get("effect", {}).get("network")
            for row in outcomes for receipt in row.emissions.receipts
        ) or any(
            row.check == "links" and row.status in ("ran", "partial") and not ctx["links_offline"]
            for row in outcomes
        )
    eff = Effect(
        "S" + ("N" if network else "") + ("$" if spend else ""),
        reads=[d.path for d in docs],
        writes=[store.run_path(run_id)],
        network=network,
        spend=spend,
        text_leaves_machine=remote,
    )
    res = Result(code, data, diags, nxt, eff)
    res.text = render_text(allf[:limit], outcomes, data)
    if args.emit:
        data["emissions"] = emissions.compose(
            ctx, outcomes, fdicts, lang, record["created"], record["version"], args.include_text,
        )
        data["findings"] = fdicts
        ctx["capture"] = (record, args.include_text)
    else:
        res.stream = [json.dumps(f, ensure_ascii=False) for f in fdicts]
    return res




def _project_finding_contexts(findings, maps):
    for finding in findings:
        mapping = maps[finding["path"]]
        start = finding["offset"]
        end = start + finding["length"]
        display = mapping.views["display"]
        projected = mapping.spans(start, end)["display"]
        if not projected:
            finding["context"] = ""
            continue
        a, b = projected[0]["chars"][0], projected[-1]["chars"][1]
        finding["context"] = " ".join(
            (display[max(0, a - 40):a] + "«" + display[a:b] + "»" + display[b:b + 40]).split()
        )

def _remote_languagetool(cfg):
    from urllib.parse import urlparse

    address = cfg.get("engines", "languagetool", "url", default="")
    return bool(address and urlparse(address).hostname not in ("localhost", "127.0.0.1", "::1"))


def _prepare_capture(args, ctx, docs, names):
    from .baseline import load_reference
    from .document_map import build_document_map
    from .model_cache import model_bindings, policy_versions
    from .team_gateway import CallBudget

    if args.document_key is not None and (not args.document_key.strip() or len(docs) != 1):
        raise CliError(USAGE, "--document-key needs a nonempty key and exactly one input", "document-key")
    ctx["document_maps"] = {doc.path: build_document_map(doc, args.document_key) for doc in docs}
    if (len(ctx["document_maps"]) != len(docs) or
            len({item.document_id for item in ctx["document_maps"].values()}) != len(docs)):
        raise CliError(USAGE, "a capture may include each logical input only once", "duplicate-document")
    parallelism = ctx["cfg"].get("emissions", "model_parallelism", default=8)
    prior_cache = {}
    if args.changed_since:
        source, prior_cache = store.load_capture(args.changed_since, with_model_cache=True)
        args.changed_since = source["data"]["run_id"]
    ctx["call_budget"] = CallBudget(int(parallelism), cache=prior_cache, bindings=model_bindings())
    ctx["only_keys"] = set(args.only_key or ())
    catalogues = {name: engines.catalogue(name) for name in names}
    known_keys = {key for catalogue in catalogues.values() for key in catalogue}
    if ctx["only_keys"] - known_keys:
        unknown = ", ".join(sorted(ctx["only_keys"] - known_keys))
        raise CliError(USAGE, f"unknown or unrequested --only-key: {unknown}", "unknown-key")
    names[:] = [name for name in names if not ctx["only_keys"] or (
        (catalogues[name].keys() & ctx["only_keys"])
    )]
    ctx["requested_catalogues"] = {
        name: {key: row for key, row in catalogues[name].items()
               if not ctx["only_keys"] or key in ctx["only_keys"]}
        for name in names
    }
    ctx["cache_policy_versions"] = policy_versions(names)
    cfg = ctx["cfg"]
    private = (cfg.get("private") or not cfg.get("allow_remote", default=True)) and not args.allow_remote
    args.offline = bool(args.offline or args.local_only or private)
    ctx["links_offline"] = args.offline or cfg.get("checks", "links", "offline", default=False)
    if "links" in names and not ctx["links_offline"] and any(
        doc.sel_start != 0 or doc.sel_end != len(doc.text)
        or (doc.tm.comments_hidden and doc.tm.comment_stats)
        for doc in docs
    ):
        ctx["limited_links_scope"] = ctx["links_offline"] = args.offline = True
    if _remote_languagetool(cfg):
        for doc in docs:
            doc.tm.redact_annotation = True
    if args.reference_baseline:
        path = store.baseline_path(args.reference_baseline)
        try:
            ctx["reference"] = load_reference(path)
        except FileNotFoundError as exc:
            raise CliError(USAGE, f"reference baseline {args.reference_baseline!r} does not exist",
                           "no-reference-baseline") from exc
        except ValueError as exc:
            raise CliError(INTEGRITY, f"invalid reference baseline: {exc}", "reference-integrity") from exc

def render_text(findings, outcomes, data) -> str:
    lines = []
    for f in findings:
        fix = (
            f" → {f.fix['replacement']!r}"
            if f.fix
            else (f" → {f.suggestions[:2]}" if f.suggestions else "")
        )
        more = f" (×{f.occurrences})" if f.occurrences > 1 else ""
        lines.append(
            f"{f.path}:{f.line}:{f.column}: {f.severity} {f.check}/{f.rule}: {f.message}{fix}{more} [{f.id}]"
        )
    for o in outcomes:
        cov = "" if o.coverage is None else f" coverage={o.coverage:.0%}"
        why = f" ({o.reason})" if o.reason else ""
        lines.append(f"# {o.check}: {o.status}{cov} findings={len(o.findings)}{why}")
    s = data["summary"]
    lang = data.get("language") or {}
    if lang:
        lines.append(f"# language: {lang['language']} ({lang['source']})")
    lines.append(
        f"# run {data['run_id']}: {s['findings']} finding(s) {s['by_severity']}; "
        f"suppressed {s['suppressed']}"
    )
    return "\n".join(lines)


# =============================================================== stored runs

def cmd_emissions(args, ctx) -> Result:
    if args.record and ctx["format"] != "jsonl":
        raise CliError(USAGE, "--record requires --format jsonl", "record-format")
    captured = store.load_capture(args.run, include_text=args.include_text)
    run_id = captured["data"]["run_id"]
    ctx["run_id"] = run_id
    selected = emissions.select(
        captured, keys=args.key or (), unit=args.unit, reportable_only=args.reportable_only,
        section=args.section, record_type=args.record, include_text=args.include_text,
        all_signals=args.all_signals,
    )
    effect = Effect("R", reads=[store.run_path(run_id)])
    selected.update(command="emissions", effect=effect.as_dict())
    ctx["emission_envelope"] = selected
    data = selected["data"]
    block = data["emissions"]
    lines = [
        f"{run_id} · {selected['status']} · {block['completeness']} capture",
        f"{len(block['documents'])} document(s) · {len(data['findings'])} finding(s) · "
        f"{len(block['signals'])} signal(s) · {len(block['aggregates'])} aggregate(s)",
    ]
    lines.extend(
        f"{finding['path']}:{finding['line']}:{finding['column']} {finding['rule']} {finding['message']}"
        for finding in data["findings"]
    )
    return Result(captured["exit_code"], data, effect=effect, text="\n".join(lines))


def cmd_baseline(args, ctx) -> Result:
    from .baseline import build_reference

    store.baseline_path(args.name)
    reference_ctx = dict(ctx)
    source = parse(COMMANDS, version(), ["check", "quality", *args.files, "--emit", "--local-only"])
    fresh = cmd_check(source, reference_ctx)
    block = fresh.data["emissions"]
    reference = build_reference(args.name, block["aggregates"], block["provenance"]["input_hashes"])
    if not reference["distribution"]:
        raise CliError(UNAVAILABLE, "baseline has no completely measured occurrence rates", "empty-reference")
    path = store.save_baseline(reference)
    return Result(OK, {"reference": reference, "path": str(path)},
                  effect=Effect("S", reads=[item["path"] for item in fresh.data["inputs"]], writes=[str(path)]))

def cmd_findings(args, ctx) -> Result:
    record, fs = store.load(args.run)
    if args.check:
        fs = [f for f in fs if f["check"] in args.check]
    if args.severity:
        fs = [
            f
            for f in fs
            if SEVERITY_RANK.get(f["severity"], 0) >= SEVERITY_RANK[args.severity]
        ]
    if args.rule:
        fs = [f for f in fs if f["rule"] == args.rule]
    if args.path:
        fs = [f for f in fs if f["path"] == args.path]
    if args.lines:
        a, _, b = args.lines.partition("-")
        lo, hi = int(a), int(b or a)
        fs = [f for f in fs if lo <= f["line"] <= hi]
    total = len(fs)
    fs = fs[: args.limit] if args.limit else fs
    res = Result(
        FOUND if fs else OK,
        {
            "run_id": record["run_id"],
            "total": total,
            "findings": fs,
            "truncated": total > len(fs),
        },
    )
    res.text = "\n".join(
        f"{f['path']}:{f['line']}:{f['column']}: {f['severity']} {f['check']}/{f['rule']}: "
        f"{f['message']} [{f['id']}]"
        for f in fs
    )
    res.stream = [json.dumps(f, ensure_ascii=False) for f in fs]
    return res


def _diff(a: list[dict], b: list[dict]) -> dict:
    ida, idb = {f["id"]: f for f in a}, {f["id"]: f for f in b}
    return {
        "fixed": [ida[i] for i in ida if i not in idb],
        "new": [idb[i] for i in idb if i not in ida],
        "persisting": [idb[i] for i in idb if i in ida],
    }


def cmd_diff(args, ctx) -> Result:
    _ra, fa = store.load(args.run_a)
    _rb, fb = store.load(args.run_b)
    d = _diff(fa, fb)
    data = {
        "run_a": _ra["run_id"],
        "run_b": _rb["run_id"],
        "counts": {k: len(v) for k, v in d.items()},
        **d,
    }
    res = Result(FOUND if d["new"] or d["persisting"] else OK, data)
    res.text = f"fixed {len(d['fixed'])} · new {len(d['new'])} · persisting {len(d['persisting'])}"
    return res


def cmd_rerun(args, ctx) -> Result:
    record, old = store.load(args.run)
    req = record["request"]
    if req.get("text") is not None or not req.get("paths"):
        raise CliError(
            REFUSED,
            "rerun needs file inputs; this run checked a text chunk",
            "rerun-not-files",
        )
    cwd = req.get("cwd") or os.getcwd()
    missing = [
        p
        for p in req["paths"]
        if not os.path.exists(os.path.join(cwd, p.split(":")[0]))
    ]
    if missing:
        raise CliError(
            REFUSED, f"inputs no longer exist: {missing}", "rerun-inputs-missing"
        )
    argv = list(req["explicit"]) if req.get("explicit") else []
    if "all" in argv:
        argv = ["all"]
    os.chdir(cwd)
    ns = parse(COMMANDS, version(), [
            "check",
            *argv,
            *req["paths"],
            *(["--section", req["section"]] if req.get("section") else []),
            *(["--local-only"] if req.get("local_only") else []),
            *(["--allow-remote"] if req.get("allow_remote") else []),
            *(["--model", req["model"]] if req.get("model") else []),
            *(["--runs", str(req["runs"])] if req.get("runs") else []),
            *(["--offline"] if req.get("offline") else []),
            *(["--lang", req["lang"]] if req.get("lang") else []),
            *(["--include-comments"] if req.get("include_comments") else []),
            *(["--emit"] if req.get("emit") else []),
            *(["--include-text"] if req.get("include_text") else []),
            *(["--document-key", req["document_key"]] if req.get("document_key") else []),
            *(["--reference-baseline", req["reference_baseline"]] if req.get("reference_baseline") else []),
            *(["--changed-since", req["changed_since"]] if req.get("changed_since") else []),
            *(value for key in (req.get("only_key") or []) for value in ("--only-key", key)),
            *(
                ["--input-format", req["input_format"]]
                if req.get("input_format")
                else []
            ),
        ]
    )
    res = cmd_check(ns, ctx)
    if req.get("emit"):
        new = res.data["findings"]
    else:
        _r, new = store.load(ctx["run_id"])
    d = _diff(old, new)
    res.data["rerun_of"] = record["run_id"]
    res.data["diff"] = {
        "counts": {k: len(v) for k, v in d.items()},
        "fixed": [f["id"] for f in d["fixed"]],
        "new": [f["id"] for f in d["new"]],
    }
    res.text = (res.text or "") + (
        f"\n# vs {record['run_id']}: fixed {len(d['fixed'])} · new {len(d['new'])}"
        f" · persisting {len(d['persisting'])}"
    )
    return res


def cmd_runs(args, ctx) -> Result:
    if args.action == "prune":
        return Result(
            OK, store.prune(args.apply), effect=Effect("S" if args.apply else "R")
        )
    runs = store.list_runs()[-args.limit :]
    return Result(OK, {"runs_dir": store.runs_dir(), "runs": runs})


# =============================================================== words / ignore
def cmd_words(args, ctx) -> Result:
    cfg = cfgmod.load(ctx["config"], args.project or os.getcwd())
    path = cfgmod.add_words(cfg, args.words, args.scope)
    return Result(
        OK, {"added": args.words, "file": path}, effect=Effect("S", writes=[path])
    )


def cmd_ignore(args, ctx) -> Result:
    cfg = cfgmod.load(ctx["config"], args.project or os.getcwd())
    entries = []
    for i in args.ids:
        if i.startswith("wr-"):
            entries.append({"id": i, "reason": args.reason})
        else:
            raise CliError(USAGE, f"{i!r} is not a finding id (wr-…)", "usage")
    path = cfgmod.add_ignores(cfg, entries, args.scope)
    return Result(
        OK, {"ignored": args.ids, "file": path}, effect=Effect("S", writes=[path])
    )


# =============================================================== discovery
def cmd_checks(args, ctx) -> Result:
    cfg = cfgmod.load(ctx["config"], os.getcwd())
    ctx["cfg"] = cfg
    rows = []
    for name in engines.ALL:
        e = engines.get(name)
        av = e.availability(ctx | {"document_maps": {}}) if name in engines.ANALYTICAL else e.availability(ctx)
        rows.append(
            {
                "check": name,
                "engine": e.engine,
                "summary": e.summary,
                "default": name in engines.DEFAULT_SET,
                "opt_in": e.opt_in,
                "available": av.ok,
                "version": av.version,
                "reason": av.reason,
                "hint": av.hint,
                "capture_only": name in engines.ANALYTICAL,
                "keys": sorted(engines.catalogue(name)),
                "effects": {
                    "local": e.runs_locally,
                    "capture_remote_optional": name in {"quality", "logic", "citations"},
                    "capture_ai_cache_only": name == "ai",
                    "network": e.network,
                    "spend": e.spend,
                    "text_leaves_machine": not e.runs_locally,
                },
            }
        )
    res = Result(OK, {"checks": rows, "default_set": list(engines.DEFAULT_SET)})
    res.text = "\n".join(
        f"{r['check']:9} {'✓' if r['available'] else '✗'} {r['engine']:14} "
        f"{'default ' if r['default'] else ''}{'opt-in ' if r['opt_in'] else ''}"
        f"{'' if r['effects']['local'] else 'REMOTE '}{r['reason']}"
        for r in rows
    )
    return res


def cmd_doctor(args, ctx) -> Result:
    res = cmd_checks(args, ctx)
    canaries = {}
    for name in ("grammar", "markdown", "links", "sources"):
        e = engines.get(name)
        if e.availability(ctx).ok:
            c = e.canary(ctx)
            canaries[name] = (
                "none" if c is None else ("passed" if c[0] else f"failed: {c[1]}")
            )
    if args.models:
        e = engines.get("copyedit")
        canaries["copyedit"] = e.model_canaries(ctx)
    res.data["canaries"] = canaries
    res.data["python"] = sys.version.split()[0]
    res.data["state_dir"] = cfgmod.state_dir()
    res.data["config_dir"] = cfgmod.user_dir()
    bad = [
        k for k, v in canaries.items() if isinstance(v, str) and v.startswith("failed")
    ]
    if bad:
        res.diagnostics.append(
            Diagnostic("canary-failed", "warning", f"canary failed: {bad}")
        )
    res.text = (
        (res.text or "")
        + "\n"
        + "\n".join(f"canary {k}: {v}" for k, v in canaries.items())
    )
    return res


EXPLAIN_TOPICS = {
    "comments": "Reviewer comments and tracked changes are masked by default and counted per input "
    "under `comments`. Findings and fixes exclude masked comments. Legacy copyedit can still send "
    "them in model prompts; use `check copyedit FILE --emit` for the masked input or `--local-only` "
    "to skip model calls. Recognised: Google "
    "Docs HTML exports (#cmnt anchors + definitions), Word via mammoth (#comment-N) or pandoc "
    "--track-changes=all ([..]{.comment-start}, {.deletion}, {.insertion}), the gdoc-comments skill's "
    "[a] markers + '## Reviewer comments', CriticMarkup ({>> <<} {-- --} {++ ++} {~~ ~> ~~} {== ==}), "
    "Obsidian %%..%%, LaTeX \\todo/\\comment/\\note/\\marginpar/\\fx* and the changes package; HTML <!-- --> "
    "and LaTeX % comments are always hidden. PDF text extraction does not carry annotations. "
    "--include-comments (or comments = \"check\") checks them as prose. An input that is mostly raw HTML "
    "gets a diagnostic: convert it first (gdoc-comments / document-to-markdown).",
    "workflow": "1. `writing check FILE` (default set) or `writing check grammar FILE:120-180` (isolated).\n"
    "2. Read findings (`--format text` is the cheapest): path:line:col, severity, check/rule, "
    "message, fix, id.\n3. Fix in the editor, or `writing fix RUN --ids …` (preview; --apply "
    "writes).\n4. `writing rerun RUN` → fixed / new / persisting.\n5. Teach names: "
    "`writing words add TERM`; silence a deliberate choice: `writing ignore ID --reason …`.",
    "integrity": "D1 text-map round trip + masked_ratio (exit 5 on violation); D2 coverage per check "
    "(<100% → partial, exit 12); D3 anchor equality (a finding is emitted only if the file "
    "holds exactly its match at its offset); D4 canary per deterministic engine; D5 two "
    "independent engines, agreement marked `agreed`; D6 --baseline RUN; D7 model provenance; "
    "D8 fix pre/post-conditions. None of these judge the prose.",
    "severity": "error = objective defect; warning = likely defect or convention breach; info = advisory "
    "or unverified (e.g. a link that answered 403/429). Never an aggregate score.",
    "privacy": "copyedit and ai send text off the machine. `private = true` in .writing.toml or "
    "`allow_remote = false` refuses them unless --allow-remote; --local-only skips them.",
    "exit-codes": "\n".join(f"{k}: {v}" for k, v in EXIT_MEANINGS.items()),
    "config": "Discovery: --config, nearest .writing.toml, ~/.config/writing/config.toml. Keys: language "
    "(auto|en-US|en-GB; default auto detects the spelling variant from the text and reports it, --lang overrides), private, allow_remote, max_cost_usd, [dictionary] words/files, "
    "[checks.<name>] disable_rules, [checks.copyedit] models/chunk_words/parallel/runs, "
    "[checks.ai] enabled, [engines.languagetool] url/auto_start/port/image/lifecycle (per-run: started for a run and removed after it unless another run holds a lease or `writing engine start` pinned it; persistent: kept running). Sidecars: "
    ".writing-words.txt, .writing-ignores.jsonl. Inline: <!-- writing-ignore [check[/RULE]] --> "
    "(next line), <!-- writing-disable … --> … <!-- writing-enable -->.",
}


def cmd_explain(args, ctx) -> Result:
    topic = args.topic
    if not topic:
        data = {
            "commands": [
                {"name": c.name, "summary": c.summary, "effect": c.effect}
                for c in COMMANDS
            ],
            "checks": list(engines.ALL),
            "default_set": list(engines.DEFAULT_SET),
            "topics": sorted(EXPLAIN_TOPICS),
            "exit_codes": EXIT_MEANINGS,
        }
        res = Result(OK, data)
        res.text = (
            "\n".join(f"{c.name:8} {c.summary}" for c in COMMANDS)
            + f"\nchecks: {', '.join(engines.ALL)}\ntopics: {', '.join(sorted(EXPLAIN_TOPICS))}"
        )
        return res
    for c in COMMANDS:
        if c.name == topic:
            details = c.as_dict()
            if topic == "emissions":
                path = os.path.join(os.path.dirname(_SKILL_MD), "knowledge", "proofing-emissions.md")
                with open(path, encoding="utf-8") as file:
                    guide = file.read()
                details.update(emissions.schema_inventory(), documentation=path, guide=guide)
                return Result(OK, details, text=guide.rstrip())
            res = Result(OK, details)
            res.text = f"{c.name}: {c.details}\n" + "\n".join(
                f"  e.g. {e}" for e in c.examples
            )
            return res
    if topic in engines.ALL:
        e = engines.get(topic)
        d = {
            "check": topic,
            "engine": e.engine,
            "summary": e.summary,
            "local": e.runs_locally,
            "network": e.network,
            "spend": e.spend,
            "opt_in": e.opt_in,
            "default": topic in engines.DEFAULT_SET,
            "details": getattr(e, "details", ""),
            "catalogue": engines.catalogue(topic),
            "keys": sorted(engines.catalogue(topic)),
            "capture_only": topic in engines.ANALYTICAL,
            "capture_remote_optional": topic in {"quality", "logic", "citations"},
            "capture_ai_cache_only": topic == "ai",
        }
        res = Result(OK, d)
        res.text = f"{topic}: {e.summary}\n{d['details']}"
        return res
    if topic in EXPLAIN_TOPICS:
        res = Result(OK, {"topic": topic, "text": EXPLAIN_TOPICS[topic]})
        res.text = EXPLAIN_TOPICS[topic]
        return res
    raise CliError(
        USAGE,
        f"unknown topic {topic!r}",
        "unknown-topic",
        [c.name for c in COMMANDS] + list(engines.ALL) + sorted(EXPLAIN_TOPICS),
    )


def cmd_contract(args, ctx) -> Result:
    return Result(
        OK,
        {
            "cli": "writing",
            "contract_version": CONTRACT_VERSION,
            "emissions": emissions.schema_inventory(),
            "version": version(),
            "commands": [c.as_dict() for c in COMMANDS],
            "exit_codes": EXIT_MEANINGS,
            "checks": list(engines.ALL),
            "default_set": list(engines.DEFAULT_SET),
        },
    )


def cmd_version(args, ctx) -> Result:
    res = Result(OK, {"version": version(), "contract_version": CONTRACT_VERSION})
    res.text = f"writing {version()}"
    return res


def cmd_engine(args, ctx) -> Result:
    from .engines.languagetool import lifecycle

    cfg = cfgmod.load(ctx["config"], os.getcwd())
    ctx["cfg"] = cfg
    from .engines.languagetool import set_pinned
    if args.action == "start":
        data = lifecycle("start", cfg, persistent=True)
        if data.get("ok"):
            set_pinned(True)  # kept running across runs until `writing engine stop`
        data["pinned"] = True
    elif args.action == "stop":
        set_pinned(False)
        data = lifecycle("stop", cfg)
    else:
        from .engines.languagetool import pinned
        data = lifecycle("status", cfg)
        data["pinned"] = pinned()
        data["lifecycle"] = cfg.get("engines", "languagetool", "lifecycle", default="per-run")
    res = Result(
        OK if data.get("ok") else UNAVAILABLE,
        data,
        effect=Effect("R" if args.action == "status" else "S"),
    )
    res.text = json.dumps(data)
    return res


def cmd_fix(args, ctx) -> Result:
    from . import fix

    return fix.run(args, ctx)


COMMANDS = (
    Command(
        "check",
        "run one, several, the default set, or `all` checks over files, ranges, sections "
        "or text",
        "Isolated or combined proofing. Positional check names come first (copyedit, "
        "grammar, spelling, markdown, links, sources, ai, or all); then inputs. No names = default "
        "set (copyedit grammar spelling markdown sources). Locations always refer to the original "
        "input.",
        "S(+N/$ for remote checks)",
        CHECK_ARGS,
        (
            "writing check report.md",
            "writing check grammar spelling report.md:120-180",
            "writing check all docs/",
            "writing check copyedit --text 'They was late.'",
            "writing check --local-only --format text draft.md",
        ),
    ),
    Command(
        "emissions", "replay a sealed analytical capture",
        "Replay the original run status and typed data. Key selectors are ORed, then combined with "
        "unit kind, reportable disposition and section (including descendants). Supporting maps, "
        "domain observations and receipts remain available. --include-text requires a captured display "
        "snapshot. Replay shows supporting signals and referenced evidence by default; --all-signals "
        "keeps every signal in scope. JSONL has ordered typed records and a count/hash footer with omitted "
        "signals by verdict; --record restricts its body.",
        "R",
        (
            Arg("run", "run id or last", positional=True),
            Arg("include_text", "include captured display text", flags=("--include-text",), is_flag=True),
            Arg("key", "only this captured key (repeat for OR)", flags=("--key",), repeated=True),
            Arg("unit", "only this unit kind", flags=("--unit",), choices=("sentence", "paragraph", "section")),
            Arg("reportable_only", "only findings with reportable gates", flags=("--reportable-only",), is_flag=True),
            Arg("section", "short section ID or unique locator", flags=("--section",)),
            Arg("all_signals", "include all captured signals in scope", flags=("--all-signals",), is_flag=True),
            Arg("record", "only this JSONL body record type", flags=("--record",), choices=emissions.RECORD_TYPES),
        ),
        ("writing emissions last --format jsonl --record finding", "writing emissions last --include-text"),
    ),
    Command(
        "baseline", "build a local reference baseline",
        "Build a named, digest-validated distribution of completely measured local occurrence rates.",
        "S",
        (
            Arg("action", "build", positional=True, choices=("build",)),
            Arg("name", "reference name", positional=True),
            Arg("files", "reference documents", positional=True, nargs="+"),
        ),
        ("writing baseline build NAME draft.md",),
    ),
    Command(
        "findings",
        "query a stored run's findings",
        "Filter a stored run by check, severity, rule, path or line range.",
        "R",
        (
            Arg("run", "run id or `last`", positional=True),
            Arg("check", "only these checks", flags=("--check",), repeated=True),
            Arg(
                "severity",
                "minimum severity",
                flags=("--severity",),
                choices=("error", "warning", "info"),
            ),
            Arg("rule", "only this rule", flags=("--rule",)),
            Arg("path", "only this input path", flags=("--path",)),
            Arg("lines", "only lines A-B", flags=("--lines",), metavar="A-B"),
            Arg(
                "limit", "max findings", flags=("--limit",), int_type=True, default=500
            ),
        ),
        ("writing findings last --check grammar --severity error",),
    ),
    Command(
        "diff",
        "fixed / new / persisting between two runs",
        "Compares finding fingerprints, which survive edits elsewhere in a file.",
        "R",
        (
            Arg("run_a", "earlier run", positional=True),
            Arg("run_b", "later run", positional=True),
        ),
        ("writing diff RUN_A RUN_B",),
    ),
    Command(
        "rerun",
        "repeat a run's checks on its inputs and diff against it",
        "The fix loop: after editing, rerun reports fixed / new / persisting.",
        "S(+N/$)",
        (Arg("run", "run id or `last`", positional=True),),
        ("writing rerun last",),
    ),
    Command(
        "fix",
        "preview or apply chosen single-replacement fixes (guarded; ADR 0010 §8)",
        "Applies only the finding ids given. Preview by default; --apply writes atomically after "
        "byte-level pre/post-conditions; `writing fix undo FIX_RUN` restores.",
        "R | W with --apply",
        (
            Arg("run", "run id, `last`, or `undo`", positional=True),
            Arg(
                "ids",
                "finding ids (or FIX_RUN after `undo`)",
                positional=True,
                nargs="*",
            ),
            Arg("ids_flag", "finding ids", flags=("--ids",), repeated=True),
            Arg("apply", "write the changes", flags=("--apply",), is_flag=True),
            Arg(
                "all_rule_fixes",
                "every single-replacement fix from rule checks named by --check",
                flags=("--all-rule-fixes",),
                is_flag=True,
            ),
            Arg(
                "check",
                "with --all-rule-fixes: rule checks to take fixes from",
                flags=("--check",),
                repeated=True,
            ),
        ),
        (
            "writing fix last --ids wr-1a2b3c4d5e",
            "writing fix last --ids wr-1a2b3c4d5e --apply",
            "writing fix undo FIX_RUN",
        ),
    ),
    Command(
        "words",
        "add correct names/terms to the dictionary",
        "Dictionary words suppress spelling "
        "findings and are passed to copyedit as known-correct terms.",
        "S",
        (
            Arg("action", "add", positional=True, metavar="add"),
            Arg("words", "words", positional=True, nargs="+"),
            Arg(
                "scope",
                "project (.writing-words.txt) or user",
                flags=("--scope",),
                choices=("project", "user"),
                default="project",
            ),
            Arg("project", "project directory (default: cwd)", flags=("--project",)),
        ),
        ("writing words add wireheading Amodei",),
    ),
    Command(
        "ignore",
        "silence specific findings by id, with a reason",
        "Recorded with reason and date; "
        "suppressed findings are counted in every report.",
        "S",
        (
            Arg("ids", "finding ids", positional=True, nargs="+"),
            Arg("reason", "why this is deliberate", flags=("--reason",), default=""),
            Arg(
                "scope",
                "project or user",
                flags=("--scope",),
                choices=("project", "user"),
                default="project",
            ),
            Arg("project", "project directory (default: cwd)", flags=("--project",)),
        ),
        (
            "writing ignore wr-1a2b3c4d5e --reason 'house style keeps the serial comma off'",
        ),
    ),
    Command(
        "engine",
        "start / stop / status of the local LanguageTool server",
        "Pinned container bound "
        "to 127.0.0.1; or set [engines.languagetool] url to use a shared server.",
        "S",
        (
            Arg(
                "action",
                "status, start or stop",
                positional=True,
                choices=("status", "start", "stop"),
            ),
            Arg("name", "languagetool", positional=True, nargs="?"),
        ),
        ("writing engine start languagetool",),
    ),
    Command(
        "runs",
        "list or prune stored runs",
        "Runs live under $XDG_STATE_HOME/writing/runs.",
        "R | S",
        (
            Arg("action", "list or prune", positional=True, choices=("list", "prune")),
            Arg("apply", "prune: actually delete", flags=("--apply",), is_flag=True),
            Arg(
                "limit", "list: how many", flags=("--limit",), int_type=True, default=20
            ),
        ),
        ("writing runs list",),
    ),
    Command(
        "checks",
        "checks, engines, availability and effects",
        "Read-only.",
        "R",
        (),
        ("writing checks",),
    ),
    Command(
        "doctor",
        "availability, canaries and paths (read-only)",
        "Runs each available deterministic "
        "engine's canary; --models also probes each copyedit model route (spends a few tokens).",
        "R (+N/$ with --models)",
        (
            Arg(
                "models",
                "probe copyedit model routes",
                flags=("--models",),
                is_flag=True,
            ),
        ),
        ("writing doctor",),
    ),
    Command(
        "explain",
        "commands, checks and topics",
        "Topics: workflow, integrity, severity, privacy, exit-codes, config.",
        "R",
        (Arg("topic", "command, check or topic", positional=True, nargs="?"),),
        ("writing explain workflow",),
    ),
    Command(
        "contract",
        "the machine-readable contract",
        "Generated from the command registry.",
        "R",
        (),
        (),
    ),
    Command(
        "version", "print the version", "From SKILL.md metadata.version.", "R", (), ()
    ),
)
HANDLERS = {
    "check": cmd_check,
    "emissions": cmd_emissions,
    "baseline": cmd_baseline,
    "findings": cmd_findings,
    "diff": cmd_diff,
    "rerun": cmd_rerun,
    "fix": cmd_fix,
    "words": cmd_words,
    "ignore": cmd_ignore,
    "engine": cmd_engine,
    "runs": cmd_runs,
    "checks": cmd_checks,
    "doctor": cmd_doctor,
    "explain": cmd_explain,
    "contract": cmd_contract,
    "version": cmd_version,
}


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="backslashreplace")
        except (AttributeError, ValueError):
            pass
    t0 = time.monotonic()
    ctx: dict = {"config": None, "quiet": False, "format": "json"}
    command = "writing"
    try:
        g, rest = extract_globals(argv)
        ctx.update(g)
        if not rest:
            rest = ["explain"]
        args = parse(COMMANDS, version(), rest)
        command = args.command or "explain"
        if command == "words" and args.action != "add":
            raise CliError(USAGE, "usage: writing words add WORD…", "usage")
        res = HANDLERS[command](args, ctx)
    except CliError as exc:
        res = Result(
            exc.code, {}, [Diagnostic(exc.diag, "error", str(exc), exc.candidates)]
        )
    except KeyboardInterrupt:
        res = Result(
            INTERRUPTED, {}, [Diagnostic("interrupted", "error", "interrupted")]
        )
    except Exception as exc:  # last resort: still exactly one envelope
        res = Result(
            ERROR,
            {},
            [Diagnostic("internal-error", "error", f"{type(exc).__name__}: {exc}")],
        )
    if "cfg" in ctx:  # per-run LanguageTool: drop this run's lease, stop the container if unused
        try:
            from .engines.languagetool import release
            rel = release(ctx["cfg"])
            if rel and rel.get("stopped") and isinstance(res.data, dict):
                res.data.setdefault("languagetool", {})["stopped_after_run"] = True
        except Exception as exc:  # never lose the envelope over cleanup
            res.diagnostics.append(Diagnostic("languagetool-release", "warning", str(exc)))
    env = envelope(
        command, res, version(), int((time.monotonic() - t0) * 1000), ctx.get("run_id")
    )
    if "capture" in ctx and "emissions" in res.data:
        record, include_text = ctx["capture"]
        try:
            snapshot = dict(env, command="check")
            emissions.validate(snapshot, ctx["document_maps"], include_text=include_text)
            model_cache = ctx["call_budget"].saved_cache
            store.save_capture(ctx["run_id"], record, snapshot, include_text, model_cache)
            ctx["emission_envelope"] = snapshot
        except (CliError, OSError, KeyboardInterrupt) as exc:
            code = exc.code if isinstance(exc, CliError) else INTERRUPTED if isinstance(exc, KeyboardInterrupt) else ERROR
            diag = exc.diag if isinstance(exc, CliError) else "capture-write"
            res = Result(code, diagnostics=[Diagnostic(diag, "error", str(exc) or "capture interrupted")])
            env = envelope(command, res, version(), int((time.monotonic() - t0) * 1000), ctx.get("run_id"))
    env = ctx.get("emission_envelope", env)
    fmt = ctx.get("format", "json")
    if fmt == "jsonl" and "emission_envelope" in ctx:
        for line in emissions.stream(env):
            sys.stdout.buffer.write(line)
        sys.stdout.buffer.flush()
    elif (
        fmt == "text"
        and res.text is not None
        and res.exit_code in (OK, FOUND, PARTIAL, ERROR)
        and not (res.exit_code == ERROR and not res.data)
    ):
        sys.stdout.write(res.text + ("\n" if res.text else ""))
        for d in env["diagnostics"]:
            print(f"# {d['severity']}: {d['message']}", file=sys.stderr)
    elif fmt == "jsonl" and res.stream is not None:
        for line in res.stream:
            sys.stdout.write(line + "\n")
        env = dict(env)
        env["data"] = {k: v for k, v in env["data"].items() if k != "findings"}
        emit(env)
    else:
        emit(env)
    return res.exit_code
