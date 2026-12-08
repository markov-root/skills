"""`present sources list|check|unused` (task 0028): the talk's source register against its footers.

Read-only. The register is `research/sources.yaml`; the footers are the `sources:` of each
declarative deck's `slides.yaml`. URL liveness is checked only behind `--network`.
"""

from __future__ import annotations

from pathlib import Path

from .. import sources as src
from ..console import Effects, Result, leaf
from ..context import require_repo, require_talk


def _configure(p):
    p.add_argument("talk", nargs="?", help="talk folder; default the talk containing the working directory")


def _load(res: Result, ns):
    repo = require_repo(res)
    if repo is None:
        return None
    talk = require_talk(res, repo, ns.talk)
    if talk is None:
        return None
    reg = talk / "research" / "sources.yaml"
    entries, problem = src.load_register(reg)
    if problem:
        res.error("register_missing", f"{talk.name}/research/{problem}", repairable=True,
                  next=f"present sources add {talk.name} --key KEY --publisher P --title T --short S --date YYYY-MM-DD --url URL")
        return None
    feet, skipped = src.footers(talk)
    if skipped:
        res.warn("deck_not_read", f"{len(skipped)} deck file(s) not read ({skipped[0]}"
                 f"{'; …' if len(skipped) > 1 else ''}); footers they build are invisible here, so "
                 "`unused` may over-report", repairable=False)
    return repo, talk, entries, feet


@leaf(
    "sources",
    "list",
    summary="the source register with how many footers cite each entry",
    task="0028",
    configure=_configure,
    effects=Effects(description="Reads research/sources.yaml and each deck's slides.yaml."),
)
def sources_list(ns, res: Result) -> Result:
    got = _load(res, ns)
    if got is None:
        return res
    _, talk, entries, feet = got
    a = src.analyse(entries, feet)
    res.data = {"talk": talk.name, "entries": [{"key": e.key, "short": e.short, "url": e.url,
                                                 "cited_by": a["cited"][e.key]} for e in entries]}
    for e in entries:
        res.text.append(f"{e.key:<32} {a['cited'][e.key]:>3}  {e.short}")
    res.text.append(f"{len(entries)} register entries; {len(a['unused'])} uncited")
    return res


@leaf(
    "sources",
    "unused",
    summary="register entries no slide footer cites",
    task="0028",
    configure=_configure,
    effects=Effects(description="Reads research/sources.yaml and each deck's slides.yaml."),
)
def sources_unused(ns, res: Result) -> Result:
    got = _load(res, ns)
    if got is None:
        return res
    _, talk, entries, feet = got
    a = src.analyse(entries, feet)
    res.data = {"talk": talk.name, "unused": [{"key": e.key, "short": e.short, "url": e.url}
                                               for e in a["unused"]]}
    for e in a["unused"]:
        res.text.append(f"  {e.key}: {e.short}")
    res.text.append(f"{talk.name}: {len(a['unused'])} of {len(entries)} register entries are cited by no footer")
    return res


def _configure_check(p):
    _configure(p)
    p.add_argument("--max-per-slide", type=int, metavar="N", help="also report slides citing more than N sources")
    p.add_argument("--network", action="store_true",
                   help="also check that every register URL answers (the only option that uses the network)")


@leaf(
    "sources",
    "check",
    summary="footer sources missing from the register, link-dropping label collisions, crowded footers",
    task="0028",
    configure=_configure_check,
    effects=Effects(
        network=True,
        description="Reads research/sources.yaml and each deck's slides.yaml. Touches the network "
        "only when --network is given.",
    ),
)
def sources_check(ns, res: Result) -> Result:
    got = _load(res, ns)
    if got is None:
        return res
    _, talk, entries, feet = got
    a = src.analyse(entries, feet, ns.max_per_slide)
    dead = []
    if ns.network:
        urls = sorted({e.url for e in entries if e.url})
        dead = [r for r in src.liveness(urls) if not r["ok"]]
    res.data = {
        "talk": talk.name,
        "uncatalogued": [{"module": f.module, "slide": f.slide, "source": f.text, "url": f.url}
                         for f in a["uncatalogued"]],
        "collisions": a["collisions"],
        "crowded": a["crowded"],
        "dead_urls": dead,
        "network": ns.network,
    }
    for f in a["uncatalogued"]:
        res.text.append(f"  uncatalogued [{f.slide}] {f.text}" + (f" <{f.url}>" if f.url else ""))
    for c in a["collisions"]:
        res.text.append(f"  collision: {c['message']}")
    for c in a["crowded"]:
        res.text.append(f"  crowded [{c['slide']}] {c['count']} sources")
    for d in dead:
        res.text.append(f"  dead {d['url']} ({d['status'] or d['error']})")
    n = len(a["uncatalogued"]) + len(a["collisions"]) + len(a["crowded"]) + len(dead)
    res.text.append(f"{talk.name}: {n} finding(s) over {len(feet)} footer source(s)"
                    + ("" if ns.network else "; URLs not checked (--network)"))
    return res


def _configure_add(p):
    _configure(p)
    p.add_argument("--key", required=True, help="stable register key, e.g. lot4-report")
    p.add_argument("--publisher", required=True)
    p.add_argument("--title", required=True)
    p.add_argument("--short", required=True, help="the footer label: 'Publisher, Short title, D Month YYYY'")
    p.add_argument("--date", required=True, help="publication date of the cited item (YYYY-MM-DD)")
    p.add_argument("--url", help="https URL of the item")
    p.add_argument("--dry-run", action="store_true", help="print the entry; write nothing")


def _entry_text(ns) -> str:
    import yaml as _yaml

    fields = {"key": ns.key, "publisher": ns.publisher, "title": ns.title, "short": ns.short,
              "date": str(ns.date)}
    if ns.url:
        fields["url"] = ns.url
    lines = []
    for i, (k, v) in enumerate(fields.items()):
        val = _yaml.safe_dump(v, default_flow_style=True, allow_unicode=True, width=10_000).strip()
        if val.endswith("\n..."):
            val = val[: -len("\n...")]
        val = val.removesuffix("...").strip()
        lines.append(("  - " if i == 0 else "    ") + f"{k}: {val}")
    return "\n".join(lines) + "\n"


@leaf(
    "sources",
    "add",
    summary="append one entry to research/sources.yaml (creates the register if absent)",
    task="0030",
    configure=_configure_add,
    effects=Effects(writes=True, description="Appends one entry to <talk>/research/sources.yaml; "
                    "comments and existing entries are kept byte-for-byte."),
)
def sources_add(ns, res: Result) -> Result:
    from ..ledger_edit import write_atomic

    repo = require_repo(res)
    if repo is None:
        return res
    talk = require_talk(res, repo, ns.talk)
    if talk is None:
        return res
    reg = talk / "research" / "sources.yaml"
    entry = _entry_text(ns)
    if reg.is_file():
        entries, problem = src.load_register(reg)
        if problem:
            res.error("register_invalid", f"{talk.name}/research/{problem}", repairable=True)
            return res
        if any(e.key == ns.key for e in entries):
            res.error("key_exists", f"{ns.key} is already in {talk.name}/research/sources.yaml",
                      repairable=False, next=f"present sources list {talk.name}")
            return res
        text = reg.read_text(encoding="utf-8")
        new = text + ("" if text.endswith("\n") else "\n") + entry
    else:
        new = f"# Source register for {talk.name}: one entry per cited item (present sources add).\nsources:\n" + entry

    res.data = {"talk": talk.name, "key": ns.key, "path": repo.rel(reg), "dry_run": ns.dry_run}
    if ns.dry_run:
        res.text.append(entry.rstrip())
        res.text.append(f"dry run: would append {ns.key} to {repo.rel(reg)}")
        return res
    reg.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(reg, new)
    check, problem = src.load_register(reg)
    if problem or not any(e.key == ns.key for e in check):
        res.error("register_invalid", f"append left {repo.rel(reg)} unreadable: {problem}", repairable=True)
        return res
    res.text.append(f"added {ns.key} to {repo.rel(reg)} ({len(check)} entries)")
    return res
