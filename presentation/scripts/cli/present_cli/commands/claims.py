"""`present claims check|list|pin` (tasks 0006, 0022; ADR 0006): advisory concerns in tiers; flag,
never fix. `pin` is the one write: it records the exact versions of typed source references."""

from __future__ import annotations

import re
from pathlib import Path

from .. import annotate, claims, formats, ledger_edit, references, store
from ..console import Effects, Result, leaf
from ..context import DEFAULT_CLAIMS, load_talk, require_repo, require_talk, today
from . import script as script_cmd


def _configure_common(p):
    p.add_argument(
        "talk",
        nargs="?",
        help="talk folder; default the talk containing the working directory",
    )
    p.add_argument(
        "--ledger",
        type=Path,
        help="an explicit ledger file (e.g. a legacy CLAIMS.md); read-only",
    )
    p.add_argument("--id-pattern", help="override the claim ID regex for --ledger")


def _settings(res: Result, ns):
    """(repo or None, claims settings). With --ledger, a repository is optional."""
    if ns.ledger is not None:
        from ..repo import find_repo

        repo = require_repo(Result(command="probe")) if find_repo() else None
        cfg = dict(repo.claims if repo else DEFAULT_CLAIMS)
        if ns.id_pattern:
            cfg["id_pattern"] = ns.id_pattern
        return repo, cfg
    repo = require_repo(res)
    return repo, (repo.claims if repo else None)


def _talk_scripts(res: Result, repo, talk: Path) -> list[claims.ScriptInput]:
    data = load_talk(res, talk)
    if data is None:
        return []
    out = []
    for m in data["modules"]:
        art = talk / "modules" / m["id"] / "script"
        if not m["script"] or not (art / "script.yaml").is_file():
            continue
        try:
            text = script_cmd.script_text(art)
            anns = script_cmd.load_annotations(art / "src" / "annotations.yaml")
        except store.StoreError as exc:
            res.warn(exc.code, exc.message, next=exc.next)
            continue
        out.append(
            claims.ScriptInput(
                repo.rel(art / "src" / "script.md"), annotate.parse_script(text), anns
            )
        )
    return out


def _configure_check(p):
    _configure_common(p)
    p.add_argument(
        "--script",
        type=Path,
        action="append",
        help="an explicit script file (with --ledger); "
        "repeatable; its annotations are <dir>/annotations.yaml when present",
    )
    p.add_argument(
        "--tier", choices=claims.TIERS, action="append", help="show only these tiers"
    )


@leaf(
    "claims",
    "check",
    summary="advisory claim concerns in high/medium/low tiers",
    task="0006",
    configure=_configure_check,
    effects=Effects(
        description="Reads scripts, annotations and the claims ledger; never edits them. "
        "Resolves literature:/dataset: source references through the read-only `research` "
        "CLI when present."
    ),
)
def claims_check(ns, res: Result) -> Result:
    repo, cfg = _settings(res, ns)
    if cfg is None:
        return res
    if ns.ledger is not None:
        if not ns.ledger.is_file():
            return res.error(
                "file_not_found", f"{ns.ledger} does not exist", repairable=True
            )
        ledger = claims.load_ledger(ns.ledger, cfg["id_pattern"], cfg["statuses"])
        inputs = []
        for sp in ns.script or []:
            if not sp.is_file():
                return res.error(
                    "file_not_found", f"{sp} does not exist", repairable=True
                )
            ann = sp.parent / "annotations.yaml"
            anns = formats.load(ann) if ann.is_file() else []
            inputs.append(
                claims.ScriptInput(
                    str(sp),
                    annotate.parse_script(sp.read_text(encoding="utf-8")),
                    anns or [],
                )
            )
        label = str(ns.ledger)
    else:
        talk = require_talk(res, repo, ns.talk)
        if talk is None:
            return res
        ledger_path = claims.find_ledger(talk)
        if ledger_path is None:
            res.warn(
                "ledger_missing",
                f"{talk.name}/research/claims.md does not exist; every cited claim "
                "will be reported missing.",
                next=f"create {talk.name}/research/claims.md",
            )
        ledger = claims.load_ledger(ledger_path, cfg["id_pattern"], cfg["statuses"])
        inputs = _talk_scripts(res, repo, talk)
        label = talk.name
    report = claims.check(inputs, ledger, id_pattern=cfg["id_pattern"], talk_level=True)
    report["references"] = _resolve_sources(res, ledger, report)
    shown = [c for c in report["concerns"] if not ns.tier or c["tier"] in ns.tier]
    s = report["summary"]
    res.data = {
        "scope": label,
        "scripts": [i.label for i in inputs],
        "ledger": str(ledger.path) if ledger.path else None,
        "ledger_rows": len(ledger.rows),
        "blocking_tiers": cfg["blocking_tiers"],
        **report,
        "concerns": shown,
    }
    res.text.append(
        f"{label}: {len(inputs)} script(s), {len(ledger.rows)} ledger row(s) — concerns high "
        f"{s['high']} · medium {s['medium']} · low {s['low']} · licensed {s['licensed']}"
    )
    for c in shown:
        hint = c.get("suggestion")
        res.text.append(
            f"  [{c['tier']}] {c['code']} {c['where']}: {c['message']}"
            + (f" → suggest {hint['quote']!r}" if hint else "")
        )
    for lic in report["licensed"]:
        res.text.append(
            f"  [licensed] {lic['where']}: {lic['quote']!r} — {lic['licence']}"
        )
    res.text.append(
        "Advisory: flag these to the speaker; do not rewrite their framing."
    )
    blocked = claims.blocking(s, cfg["blocking_tiers"])
    if blocked:
        return res.error(
            "claims_blocking",
            f"concerns in blocking tier(s): {', '.join(blocked)}",
            repairable=True,
        )
    return res


def _resolve_sources(res: Result, ledger: claims.Ledger, report: dict) -> dict:
    """Add source-reference concerns to `report`; one capability_unavailable per missing CLI."""
    resolver = references.Resolver()
    extra = references.source_concerns(ledger, resolver)
    report["concerns"] += extra
    for c in extra:
        report["summary"][c["tier"]] += 1
    refs = [ref for _, ref in references.ledger_refs(ledger)]
    for name, why in sorted(resolver.unavailable.items()):
        kind = "dataset" if name == "datasets" else name
        n = sum(1 for r in refs if r.kind == kind)
        res.warn(
            "capability_unavailable",
            f"{why}; {n} {kind}: reference(s) not checked.",
            next=references.install_hint(name),
        )
    return {
        "found": len(refs),
        "unchecked": sum(
            1 for r in refs if ("datasets" if r.kind == "dataset" else r.kind) in resolver.unavailable
        ),
        "unavailable": sorted(resolver.unavailable),
    }


def _configure_list(p):
    _configure_common(p)
    p.add_argument("--status", help="only rows with this status")


@leaf(
    "claims",
    "list",
    summary="print the claims ledger",
    task="0006",
    configure=_configure_list,
    effects=Effects(description="Reads the claims ledger."),
)
def claims_list(ns, res: Result) -> Result:
    repo, cfg = _settings(res, ns)
    if cfg is None:
        return res
    if ns.ledger is not None:
        path = ns.ledger
        if not path.is_file():
            return res.error(
                "file_not_found", f"{path} does not exist", repairable=True
            )
    else:
        talk = require_talk(res, repo, ns.talk)
        if talk is None:
            return res
        path = claims.find_ledger(talk)
        if path is None:
            return res.error(
                "ledger_missing",
                f"{talk.name}/research/claims.md does not exist",
                repairable=True,
            )
    ledger = claims.load_ledger(path, cfg["id_pattern"], cfg["statuses"])
    rows = [
        r
        for r in ledger.rows.values()
        if not ns.status or r.status == ns.status.upper()
    ]
    res.data = {
        "ledger": str(path),
        "rows": [r.__dict__ for r in rows],
        "problems": ledger.problems,
        "skipped_tables": ledger.skipped_tables,
        "counts": {
            st: sum(1 for r in ledger.rows.values() if r.status == st)
            for st in cfg["statuses"]
        },
    }
    for r in rows:
        res.text.append(f"{r.id:<8} {r.status:<11} {r.claim[:90]}")
    res.text.append(
        f"{len(ledger.rows)} row(s); "
        + ", ".join(f"{k} {v}" for k, v in res.data["counts"].items())
    )
    for p in ledger.problems:
        res.warn("ledger_row_invalid", f"{path.name}:{p['line']}: {p['message']}")
    return res


def _configure_pin(p):
    p.add_argument(
        "talk",
        nargs="?",
        help="talk folder; default the talk containing the working directory",
    )
    p.add_argument(
        "--apply",
        action="store_true",
        help="write the resolved versions into the ledger (default: dry run, writes nothing)",
    )


@leaf(
    "claims",
    "pin",
    summary="write the exact resolved version into unpinned literature:/dataset: sources",
    task="0022",
    configure=_configure_pin,
    effects=Effects(
        writes=True,
        description="Dry run by default: resolves unpinned literature:/dataset: references in the "
        "ledger's Source cells and lists the edits. --apply rewrites only those references in "
        "research/claims.md; every other byte is kept.",
    ),
)
def claims_pin(ns, res: Result) -> Result:
    repo = require_repo(res)
    if repo is None:
        return res
    cfg = repo.claims
    talk = require_talk(res, repo, ns.talk)
    if talk is None:
        return res
    path = claims.find_ledger(talk)
    if path is None:
        return res.error(
            "ledger_missing",
            f"{talk.name}/research/claims.md does not exist",
            repairable=True,
        )
    ledger = claims.load_ledger(path, cfg["id_pattern"], cfg["statuses"])
    resolver = references.Resolver()
    changes, skipped = references.pin_changes(ledger, resolver)
    for name, why in sorted(resolver.unavailable.items()):
        res.warn("capability_unavailable", f"{why}; its references stay unpinned.",
                 next=references.install_hint(name))
    text = path.read_text(encoding="utf-8")
    written = False
    if ns.apply and changes:
        out = text
        for line in sorted({c["line"] for c in changes}):
            col = references.source_column(out, line)
            out = references.apply_pins(out, [c for c in changes if c["line"] == line], col)
        if out != text:
            path.write_text(out, encoding="utf-8")
            written = True
    res.data = {
        "ledger": repo.rel(path),
        "dry_run": not ns.apply,
        "written": written,
        "changes": changes,
        "skipped": skipped,
    }
    for c in changes:
        res.text.append(f"  {c['claim']} (line {c['line']}): {c['from']} → {c['to']}")
    for s_ in skipped:
        res.text.append(f"  {s_['claim']} (line {s_['line']}): {s_['reference']} not pinned — "
                        f"{s_['status']}{': ' + s_['message'] if s_['message'] else ''}")
    verb = "pinned" if written else "would pin"
    res.text.append(f"{repo.rel(path)}: {verb} {len(changes)} reference(s); "
                    f"{len(skipped)} left unpinned"
                    + ("" if ns.apply else " (dry run; --apply writes)"))
    return res


# --------------------------------------------------------------------------- import and add (0032, 0034)


def _ledger_target(res: Result, ns):
    """(repo, cfg, talk, ledger path, ledger text) for a writing command; the ledger may not exist yet."""
    repo = require_repo(res)
    if repo is None:
        return None
    talk = require_talk(res, repo, ns.talk)
    if talk is None:
        return None
    path = claims.find_ledger(talk) or talk / "research" / "claims.md"
    text = path.read_text(encoding="utf-8") if path.is_file() else ledger_edit.skeleton()
    return repo, repo.claims, talk, path, text


def _check_refs(res: Result, refs: list[str], *, strict: bool) -> bool:
    """Resolve typed references through the neighbour CLIs. Strict: an unresolved one is an error."""
    resolver = references.Resolver()
    ok = True
    for raw in refs:
        ref = references.parse_one(raw)
        if ref is None:
            continue
        r = resolver.resolve(ref)
        if r.status == "unresolved":
            msg = f"{ref.raw} does not resolve: {r.message}"
            if strict:
                res.error("source_unresolved", msg, repairable=True,
                          next="pass a literature:/dataset: reference that `research` resolves, or the page URL")
                ok = False
            else:
                res.warn("source_unresolved", msg)
    for name, why in sorted(resolver.unavailable.items()):
        res.warn("capability_unavailable", f"{why}; its references were not validated.",
                 next=references.install_hint(name))
    return ok


def _write_effects(res: Result, repo, path: Path, new_text: str, ns, extra: Path | None = None,
                   extra_text: str | None = None) -> bool:
    if ns.dry_run:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    ledger_edit.write_atomic(path, new_text)
    if extra is not None and extra_text is not None:
        ledger_edit.write_atomic(extra, extra_text)
    return True


def _configure_import(p):
    p.add_argument("talk", nargs="?", help="talk folder; default the talk containing the working directory")
    p.add_argument("--file", type=Path, required=True,
                   help="the fact-check rows.csv (columns: step, band, claim, figure, publisher, title, "
                   "date, url, research_ref, quote, locator, status, note; optional id, correction)")
    p.add_argument("--start", type=int, help="first number for new IDs (default: above the highest in use)")
    p.add_argument("--dry-run", action="store_true", help="report what would change; write nothing")


@leaf(
    "claims",
    "import",
    summary="ingest a fact-check rows.csv into the ledger; generate the corrections log",
    task="0032",
    configure=_configure_import,
    effects=Effects(
        writes=True,
        description="Appends new rows and updates matched rows in research/claims.md, appends changes "
        "to research/corrections.yaml and regenerates the marked corrections log. Never marks a row "
        "VERIFIED without a source and a quote; never downgrades a checked row. --dry-run writes nothing. "
        "Re-running the same file changes nothing. Resolves typed references through the read-only "
        "`research` CLI when present.",
    ),
)
def claims_import(ns, res: Result) -> Result:
    got = _ledger_target(res, ns)
    if got is None:
        return res
    repo, cfg, talk, path, text = got
    if not ns.file.is_file():
        return res.error("file_not_found", f"{ns.file} does not exist", repairable=True)
    raw, missing = ledger_edit.read_csv(ns.file.read_text(encoding="utf-8-sig"))
    if missing:
        return res.error("csv_columns_missing", f"{ns.file.name} lacks column(s): {', '.join(missing)}",
                         repairable=True,
                         next="the contract is in the presentation skill's knowledge/claims.md")
    incoming, problems = ledger_edit.build_incoming(raw, cfg["statuses"])
    for msg in problems:
        res.warn("import_row_adjusted", msg)
    ledger = claims.parse_ledger(text, cfg["id_pattern"], cfg["statuses"], path)
    try:
        plan = ledger_edit.plan_import(ledger, incoming, cfg["id_pattern"], ns.start, today().isoformat())
    except ValueError as exc:
        return res.error("id_pattern_mismatch", str(exc), repairable=True)
    for code, msg in plan.warnings:
        res.warn(code, msg)
    _check_refs(res, [i.ref for i in incoming if i.ref], strict=False)
    cpath = ledger_edit.corrections_path(path)
    entries = ledger_edit.load_corrections(cpath)
    entries_new = entries + plan.corrections
    new_text = ledger_edit.apply_rows(text, plan.new, plan.updated)
    new_text = ledger_edit.apply_register(new_text, entries_new)
    changed = new_text != (path.read_text(encoding="utf-8") if path.is_file() else "")
    wrote = False
    if changed:
        import yaml

        extra = (yaml.safe_dump({"corrections": entries_new}, sort_keys=False, allow_unicode=True)
                 if plan.corrections else None)
        wrote = _write_effects(res, repo, path, new_text, ns, cpath if extra else None, extra)
    unverified = [n["id"] for n in plan.new if n["status"] == "UNVERIFIED"] + [
        u["id"] for u in plan.updated if u["values"]["status"] == "UNVERIFIED"]
    res.data = {
        "ledger": repo.rel(path), "dry_run": ns.dry_run, "written": wrote,
        "new": [{k: n[k] for k in ("id", "status", "claim", "csv_row")} for n in plan.new],
        "updated": [{"id": u["id"], "changed": u["changed"], "status": u["values"]["status"]}
                    for u in plan.updated],
        "unchanged": plan.unchanged, "corrections": plan.corrections, "unverified": unverified,
    }
    for n in plan.new:
        res.text.append(f"  + {n['id']} {n['status']:<11} {n['claim'][:80]}")
    for u in plan.updated:
        res.text.append(f"  ~ {u['id']} {u['values']['status']:<11} changed: {', '.join(u['changed']) or 'notes'}")
    verb = "wrote" if wrote else "would write" if changed else "no change"
    res.text.append(f"{repo.rel(path)}: {verb}: {len(plan.new)} new, {len(plan.updated)} updated, "
                    f"{len(plan.unchanged)} unchanged, {len(plan.corrections)} correction(s)"
                    + (" (dry run)" if ns.dry_run else ""))
    if unverified:
        res.warn("rows_unverified", f"{len(unverified)} row(s) stay UNVERIFIED: {', '.join(unverified[:12])}"
                 + (" …" if len(unverified) > 12 else ""),
                 next=f"present claims check {talk.name}")
    return res


def _configure_add(p):
    p.add_argument("talk", nargs="?", help="talk folder; default the talk containing the working directory")
    p.add_argument("--claim", required=True, help="the claim, in the words it is used")
    p.add_argument("--ref", help="evidence: a literature:/dataset: reference (or its research:/data: alias) "
                   "or a page URL; required unless the status is UNVERIFIED")
    p.add_argument("--status", default="UNVERIFIED", help="VERIFIED | SECONDARY | SOFT | UNVERIFIED "
                   "(default UNVERIFIED: a missing source)")
    p.add_argument("--notes", default="", help="the Notes cell")
    p.add_argument("--dry-run", action="store_true", help="report the row; write nothing")


@leaf(
    "claims",
    "add",
    summary="append one row to the claims ledger (a missing source becomes an UNVERIFIED row)",
    task="0034",
    configure=_configure_add,
    effects=Effects(
        writes=True,
        description="Appends one row with the next ID to research/claims.md (creating it when absent). "
        "A typed reference is resolved through the read-only `research` CLI and an unresolved one "
        "refuses the write. --dry-run writes nothing.",
    ),
)
def claims_add(ns, res: Result) -> Result:
    got = _ledger_target(res, ns)
    if got is None:
        return res
    repo, cfg, talk, path, text = got
    status = ns.status.upper()
    if status not in cfg["statuses"]:
        return res.error("status_invalid", f"{ns.status!r} is not one of {', '.join(cfg['statuses'])}",
                         repairable=True)
    ref = (ns.ref or "").strip()
    if status != "UNVERIFIED" and not ref:
        return res.error("source_required", f"a {status} row needs --ref (a typed reference or a URL)",
                         repairable=True,
                         next=f'present claims add {talk.name} --claim "…" --status UNVERIFIED')
    source = ref
    if ref:
        typed = references.parse(ref)
        if typed:
            parsed = references.parse_one(ref)
            if parsed is None:
                return res.error("reference_invalid", f"{ref!r} is not exactly one literature:/dataset: "
                                 "reference", repairable=True)
            source = parsed.text()
            if not _check_refs(res, [source], strict=True):
                return res
        elif not re.match(r"https?://\S+$", ref):
            return res.error("reference_invalid", f"{ref!r} is neither a typed reference "
                             "(literature:<ref>, dataset:<id>) nor an http(s) URL", repairable=True)
    else:
        source = "none yet"
    ledger = claims.parse_ledger(text, cfg["id_pattern"], cfg["statuses"], path)
    dup = next((r for r in ledger.rows.values() if ledger_edit.norm(r.claim) == ledger_edit.norm(ns.claim)), None)
    if dup is not None:
        res.data = {"ledger": repo.rel(path), "id": dup.id, "written": False, "duplicate": True}
        res.text.append(f"{dup.id} already holds this claim ({dup.status}); nothing added.")
        res.warn("claim_exists", f"{dup.id} already holds this claim", next=f"present claims list {talk.name}")
        return res
    try:
        (rid,) = ledger_edit.next_ids(ledger, 1, cfg["id_pattern"])
    except ValueError as exc:
        return res.error("id_pattern_mismatch", str(exc), repairable=True)
    notes = ns.notes or ("Source needed." if status == "UNVERIFIED" and not ref else "")
    row = {"id": rid, "claim": ns.claim, "source": source, "status": status, "notes": notes}
    new_text = ledger_edit.apply_rows(text, [row], [])
    wrote = _write_effects(res, repo, path, new_text, ns)
    res.data = {"ledger": repo.rel(path), "dry_run": ns.dry_run, "written": wrote, "row": row}
    res.text.append(f"{repo.rel(path)}: {'added' if wrote else 'would add'} {rid} {status} — {ns.claim[:80]}")
    res.text.append(f"Anchor it in the script's annotations.yaml (kind: claim, claim: {rid}); "
                    "the spoken text carries no marker.")
    return res
