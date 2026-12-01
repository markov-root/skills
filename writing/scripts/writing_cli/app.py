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
from . import engines, inputs, store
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
from .registry import Arg, Command, build_parser, extract_globals, parse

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
        default=200,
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
)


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
        names = list(engines.ALL)
    else:
        names = list(dict.fromkeys(checks))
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
    diags: list[Diagnostic] = []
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
        eng = engines.get(name)
        if not eng.runs_locally and args.local_only:
            pre.append(Outcome(name, eng.engine, "skipped", reason="--local-only"))
        elif not eng.runs_locally and remote_blocked:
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
    run_id = store.new_run_id()
    ctx["run_id"] = run_id
    request = {
        "checks": names,
        "explicit": sorted(explicit),
        "paths": paths,
        "text": args.text,
        "origin": args.origin,
        "section": args.section,
        "input_format": args.input_format,
        "include_comments": args.include_comments,
        "local_only": args.local_only,
        "allow_remote": args.allow_remote,
        "model": args.model,
        "runs": args.runs,
        "offline": args.offline,
        "cwd": os.getcwd(),
        "config": ctx["config"],
    }
    record = {
        "run_id": run_id,
        "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "version": version(),
        "request": request,
        "inputs": [
            d.summary() | {"abspath": d.abspath, "sel": [d.sel_start, d.sel_end]}
            for d in docs
        ],
        "checks": [o.as_dict() for o in outcomes],
    }
    fdicts = [f.as_dict() for f in allf]
    store.save(run_id, record, fdicts)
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
        code = FOUND if allf else OK
    if args.fail_on and any(
        SEVERITY_RANK.get(f.severity, 0) >= SEVERITY_RANK[args.fail_on] for f in allf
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
    limit = args.limit if args.limit and args.limit > 0 else len(fdicts)
    shown = [f.as_dict() for f in allf[:limit]]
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
    data = {
        "run_id": run_id,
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
        for o in outcomes
    )
    spend = any(
        engines.get(o.check).spend and o.status in ("ran", "partial") for o in outcomes
    )
    eff = Effect(
        "S" + ("N" if remote else "") + ("$" if spend else ""),
        reads=[d.path for d in docs],
        writes=[store.run_path(run_id)],
        network=remote,
        spend=spend,
        text_leaves_machine=remote,
    )
    res = Result(code, data, diags, nxt, eff)
    res.text = render_text(allf[:limit], outcomes, data)
    res.stream = [json.dumps(f, ensure_ascii=False) for f in fdicts]
    return res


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
    lines.append(
        f"# run {data['run_id']}: {s['findings']} finding(s) {s['by_severity']}; "
        f"suppressed {s['suppressed']}"
    )
    return "\n".join(lines)


# =============================================================== stored runs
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
            *(["--include-comments"] if req.get("include_comments") else []),
            *(
                ["--input-format", req["input_format"]]
                if req.get("input_format")
                else []
            ),
        ]
    )
    res = cmd_check(ns, ctx)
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
        av = e.availability(ctx)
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
                "effects": {
                    "local": e.runs_locally,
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
    "comments": "Reviewer comments and tracked changes are hidden by default (no check reads or reports "
    "inside them; `fix` cannot edit them) and counted per input under `comments`. Recognised: Google "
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
    "(en-US|en-GB), private, allow_remote, max_cost_usd, [dictionary] words/files, "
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
            res = Result(OK, c.as_dict())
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
    fmt = ctx.get("format", "json")
    if (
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
