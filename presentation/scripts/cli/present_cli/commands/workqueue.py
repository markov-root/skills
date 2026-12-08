"""`present talk next` (task 0031): a read-only, ranked work queue.

Every row is computed from data the CLI already holds and names the exact command to run next. The
command never writes: it calls only read-only leaves (`validate`, `claims check`, `lesson list`).
Ranking is by tier (blocker, high, medium, low), then by the order of the protocol's stages.
"""
from __future__ import annotations

import datetime as _dt
from pathlib import Path
from typing import Any

import yaml

from .. import claims as claims_mod
from .. import console, references, store
from ..console import Effects, Result, leaf, make_step
from ..context import TALK_FILE, Repo, load_talk, require_repo, talk_of, today, value

TIERS = ("blocker", "high", "medium", "low")
STAGE = {"talk": 0, "outline": 1, "claims": 2, "script": 3, "deck": 4, "lesson": 5, "delivery": 6, "validate": 7}


def _row(talk: str, tier: str, kind: str, what: str, argv: list[str], why: str, *, module: str | None = None,
         count: int | None = None) -> dict[str, Any]:
    st = make_step(argv, why)
    return {"talk": talk, "tier": tier, "kind": kind, "module": module, "what": what, "count": count,
            "argv": st["argv"], "effect": st["effect"], "complete": st["complete"], "why": why}


def _sub(*argv: str) -> Result:
    """Run a read-only leaf in-process (never prints, never exits)."""
    return console.run([*argv, "-j"])


def _src_changed(repo: Repo, art: Path) -> list[str]:
    """Source files whose content differs from the latest version's receipt (exact, by hash)."""
    v = store.latest(art)
    if v is None or not (art / "src").is_dir():
        return []
    listed = store.receipt(art, v).get("inputs", {}).get("files", {})
    out = []
    for p in store.src_files(art):
        rel = repo.rel(p)
        if rel not in listed or listed[rel].get("sha256") != store.sha256(p):
            out.append(rel)
    return out


def _stale_pins(repo: Repo, art: Path) -> list[str]:
    """Pins (`selector: latest`) of the deck's latest version that name an older version than latest now."""
    v = store.latest(art)
    if v is None:
        return []
    out = []
    for name, pin in store.receipt(art, v).get("inputs", {}).get("pins", {}).items():
        if not isinstance(pin, dict) or pin.get("selector") != "latest" or not pin.get("resolved") or not pin.get("path"):
            continue
        target = repo.root / pin["path"]
        cur = store.latest(target.parent.parent) if target.parent.parent.is_dir() else None
        if cur and store.parse(cur) > store.parse(str(pin["resolved"])):
            out.append(f"{name} v{pin['resolved']} → v{cur}")
    return out


def _parked(art: Path) -> list[str]:
    p = art / "src" / "parked.yaml"
    if not p.is_file():
        return []
    try:
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or []
    except yaml.YAMLError:
        return []
    return [str(e.get("id")) for e in data if isinstance(e, dict) and e.get("id")]


def _reviews_newer(talk: Path, art: Path) -> list[str]:
    v = store.latest(art)
    rev = talk / "docs" / "reviews"
    if v is None or not rev.is_dir():
        return []
    try:
        built = _dt.datetime.fromisoformat(str(store.receipt(art, v).get("created", "")).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return []
    return sorted(p.name for p in rev.iterdir() if p.is_file() and p.stat().st_mtime > built)


def queue_for(repo: Repo, talk: Path) -> list[dict[str, Any]]:
    from . import outline
    from .lesson import open_lessons

    name = talk.name
    probe = Result(command="probe")
    data = load_talk(probe, talk)
    if data is None:
        return [_row(name, "blocker", "talk", "talk.yaml is unreadable or invalid", ["present", "schema", "check",
                 f"{name}/{TALK_FILE.as_posix()}"], probe.errors[0]["message"])]
    rows: list[dict[str, Any]] = []
    delivered = data["status"] == "delivered"
    records = sorted((talk / "delivery").glob("*.y*ml")) if (talk / "delivery").is_dir() else []

    # status and delivery
    if records and data["status"] == "preparing":
        rows.append(_row(name, "high", "delivery", "a delivery record exists but the talk is not marked delivered",
                         ["present", "talk", "mark", name, "--status", "delivered"], "state the delivery in talk.yaml"))
    date = value(data.get("date"))
    if not records and data["status"] != "cancelled" and date:
        try:
            past = _dt.date.fromisoformat(date) < today()
        except ValueError:
            past = False
        if past:
            rows.append(_row(name, "high", "delivery", f"dated {date} but no delivery record",
                             ["present", "delivery", "record", name, "--date", date, "--mark-delivered"],
                             "record what was latest when it was delivered"))

    # stage 2: the outline
    rep = outline.analyse(talk, data)
    sig = outline.signoff_state(talk)
    scripted = outline.has_script_version(talk)
    blocking = [f for f in rep["findings"] if f["severity"] == "blocking"]
    if blocking and not delivered:
        rows.append(_row(name, "high" if scripted else "medium", "outline", f"{len(blocking)} outline problem(s): "
                         f"{blocking[0]['message']}", ["present", "outline", "check", name],
                         "the outline needs a time budget and a reason for every beat before it can lock", count=len(blocking)))
    elif sig["state"] in ("unsigned", "changed") and not delivered:
        rows.append(_row(name, "high" if scripted else "medium", "outline",
                         "the outline is not signed" if sig["state"] == "unsigned"
                         else "the outline changed after it was signed",
                         ["present", "outline", "sign", name, "--by", "<name>"],
                         "the outline locks before prose; a script version already exists" if scripted
                         else "the outline locks before prose"))

    # claims (stage 3)
    cl = _sub("claims", "check", name)
    concerns = (cl.data or {}).get("concerns", [])
    by_tier: dict[str, list[dict[str, Any]]] = {}
    for c in concerns:
        by_tier.setdefault(c["tier"], []).append(c)
    if by_tier.get("high"):
        rows.append(_row(name, "high", "claims", f"{len(by_tier['high'])} high-tier claim concern(s), e.g. "
                         f"{by_tier['high'][0]['code']} at {by_tier['high'][0]['where']}",
                         ["present", "claims", "check", name, "--tier", "high"],
                         "flag these to the speaker; never rewrite their framing", count=len(by_tier["high"])))
    medium = [c for c in by_tier.get("medium", [])]
    if medium:
        rows.append(_row(name, "medium", "claims", f"{len(medium)} medium-tier claim concern(s) (anchors, missing "
                         "rows, unresolved sources)", ["present", "claims", "check", name, "--tier", "medium"],
                         "orphaned anchors and missing ledger rows", count=len(medium)))
    led = claims_mod.find_ledger(talk)
    unpinned = 0
    if led is not None:
        ledger = claims_mod.load_ledger(led, repo.claims["id_pattern"], repo.claims["statuses"])
        unpinned = sum(1 for _, ref in references.ledger_refs(ledger) if not ref.pinned)
    if unpinned:
        rows.append(_row(name, "medium", "claims", f"{unpinned} typed source reference(s) are not pinned to a version",
                         ["present", "claims", "pin", name], "a dry run lists the exact versions; --apply writes them",
                         count=unpinned))
    n_rows = len(ledger.rows) if led is not None else 0
    if sig["state"] == "signed" and n_rows == 0 and not delivered:
        rows.append(_row(name, "high", "claims", "the outline is signed but the claims ledger is empty",
                         ["present", "claims", "import", name, "--file", "<rows.csv>"],
                         "stage 3: each load-bearing statement in a beat needs a row before the script "
                         "(or `present claims add` one at a time)"))
    newer = by_tier.get("low", [])
    newer = [c for c in newer if c["code"] == "source_newer_available"]

    # scripts and decks
    mods = [m for m in data["modules"]]
    stale_any = False
    for m in mods:
        mid = m["id"]
        ref = f"{name}/{mid}"
        for kind in ("script", "deck"):
            if not m.get(kind):
                continue
            art = talk / "modules" / mid / kind
            st = store.summary(art)
            if not st["exists"]:
                if kind == "script" and not delivered:
                    rows.append(_row(name, "medium", "script", f"{mid}: no script yet",
                                     ["present", "script", "new", ref], "start the module's script", module=mid))
                continue
            if not st["latest"] and not delivered:
                first = ["present", "script", "bump", ref, "--level", "major", "--note", "first draft"] \
                    if kind == "script" else ["present", "deck", "build", ref, "--note", "first build"]
                rows.append(_row(name, "medium", kind, f"{mid}: {kind} started, no version yet",
                                 first, "write src/ then cut the first version", module=mid))
            changed = _src_changed(repo, art)
            if changed and st["latest"]:
                verb = ["present", "script", "bump", ref, "--note", "<what changed>"] if kind == "script" \
                    else ["present", "deck", "build", ref]
                rows.append(_row(name, "medium", kind, f"{mid}: {kind} src changed since v{st['latest']} "
                                 f"({len(changed)} file(s))", verb, "freeze the edit as a new version", module=mid,
                                 count=len(changed)))
            elif st["latest"] and st["latest"] not in st["approved"] and not delivered:
                rows.append(_row(name, "medium", kind, f"{mid}: {kind} v{st['latest']} is not approved",
                                 ["present", kind, "show", ref], "check it, then `present %s approve %s`" % (kind, ref),
                                 module=mid))
            if kind == "deck":
                stale = _stale_pins(repo, art)
                if stale:
                    stale_any = True
                    rows.append(_row(name, "high" if not delivered else "medium", "deck",
                                     f"{mid}: deck v{st['latest']} was built on older pins ({'; '.join(stale)})",
                                     ["present", "deck", "build", ref], "rebuild on the current pins", module=mid,
                                     count=len(stale)))
                parked = _parked(art)
                if parked:
                    rows.append(_row(name, "low", "deck", f"{mid}: {len(parked)} parked slide(s): {', '.join(parked)}",
                                     ["present", "deck", "unpark", parked[0], ref, "--dry-run"],
                                     "preview returning a parked slide to its recorded position", module=mid,
                                     count=len(parked)))
                rv = _reviews_newer(talk, art)
                if rv:
                    rows.append(_row(name, "low", "deck", f"{mid}: {len(rv)} review file(s) newer than deck "
                                     f"v{st['latest']} (by file time; a heuristic)",
                                     ["present", "deck", "show", ref], "check the review items against the deck",
                                     module=mid, count=len(rv)))

    # lessons
    open_n, _total = open_lessons(talk)
    if open_n:
        rows.append(_row(name, "medium", "lesson", f"{open_n} lesson(s) still to route",
                         ["present", "lesson", "list", name, "--open"], "each proven finding goes to its owner",
                         count=open_n))

    # re-delivery
    if delivered and (newer or stale_any):
        rows.append(_row(name, "medium", "delivery", "delivered, but its sources or pins have moved on "
                         f"({len(newer)} source(s) with a newer release; {'stale deck pins' if stale_any else 'pins current'})",
                         ["present", "claims", "check", name, "--tier", "low"],
                         "decide whether a re-delivery needs the newer figures", count=len(newer)))
    elif newer:
        rows.append(_row(name, "low", "claims", f"{len(newer)} cited source(s) have a newer release",
                         ["present", "claims", "check", name, "--tier", "low"], "date every figure; prefer the newest",
                         count=len(newer)))

    # validate (read-only)
    v = _sub("validate", "--talk", name)
    findings = [f for f in (v.data or {}).get("findings", []) if f["code"] not in
                ("outline_unsigned", "outline_changed_since_signoff", "outline_missing", "claims_gate")]
    vb = [f for f in findings if f["severity"] == "blocking"]
    vw = [f for f in findings if f["severity"] == "warning"]
    if vb:
        rows.append(_row(name, "blocker", "validate", f"{len(vb)} blocking validate finding(s), e.g. {vb[0]['code']} at "
                         f"{vb[0]['where']}", ["present", "validate", "--talk", name, "--severity", "blocking"],
                         "validate blocks until these are fixed", count=len(vb)))
    if vw:
        rows.append(_row(name, "low", "validate", f"{len(vw)} validate warning(s)",
                         ["present", "validate", "--talk", name, "--severity", "warning"], "advisory", count=len(vw)))
    return rows


def _configure(p):
    p.add_argument("talk", nargs="?", help="talk folder; default the talk containing the working directory, "
                   "or every talk from the repository root")
    p.add_argument("--limit", type=int, default=0, help="show only the first N rows (0 = all)")


@leaf("talk", "next", summary="a ranked, read-only work queue; every row names the command to run",
      task="0031", configure=_configure,
      effects=Effects(description="Reads talks, receipts, ledgers and lessons; runs validate and claims check "
                      "in-process (read-only). Writes nothing."))
def talk_next(ns, res: Result) -> Result:
    repo = require_repo(res)
    if repo is None:
        return res
    if ns.talk:
        from ..context import require_talk

        t = require_talk(res, repo, ns.talk)
        if t is None:
            return res
        talks = [t]
    else:
        inside = talk_of(repo, Path.cwd())
        talks = [inside] if inside else [t for t in repo.talks()
                                         if (load_talk(Result(command="probe"), t) or {}).get("status") != "cancelled"]
    rows: list[dict[str, Any]] = []
    for t in talks:
        rows += queue_for(repo, t)
    rows.sort(key=lambda r: (TIERS.index(r["tier"]), r["talk"], STAGE.get(r["kind"], 9)))
    total = len(rows)
    if ns.limit and ns.limit > 0:
        rows = rows[: ns.limit]
    for n, r in enumerate(rows, 1):
        r["rank"] = n
    res.data = {"talks": [t.name for t in talks], "total": total, "queue": rows}
    for r in rows:
        res.text.append(f"{r['rank']:>2}. [{r['tier']}] {r['talk']}: {r['what']}")
        res.text.append("      $ " + " ".join(r["argv"]) + (f"   # {r['why']}" if r["why"] else ""))
    if not rows:
        res.text.append("nothing queued: no outstanding signals.")
    return res
