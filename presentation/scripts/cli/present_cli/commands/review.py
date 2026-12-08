"""`present review status` (task 0033): index docs/reviews/*.md against deck versions.

Deliberately shallow. A review file is the maintainer's prose; this command reads only the version
numbers in its title and in `## Round <n> (vX → applied in vY)` headings, and compares them with
the talk's deck versions. There is no review schema and no state machine (research 0002 §4).
An optional `R-<n>` item id in the prose is counted so other commands can cite items.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .. import store
from ..console import Effects, Result, leaf
from ..context import load_talk, require_repo, require_talk

VERSION = re.compile(r"\bv?(\d+\.\d+\.\d+)\b")
ROUND = re.compile(r"^#{2,3}\s+Round\s+(\d+)\b(.*)$", re.M)
ITEM = re.compile(r"\bR-(\d+)\b")
APPLIED = re.compile(r"applied\s+in\s+v?(\d+\.\d+\.\d+)", re.I)


def _deck_versions(talk: Path, data: dict[str, Any]) -> list[str]:
    found: set[str] = set()
    for m in data.get("modules", []):
        if m.get("deck"):
            found.update(store.complete_versions(talk / "modules" / m["id"] / "deck"))
    return sorted(found, key=store.parse)


def _later(versions: list[str], raised: str | None) -> str | None:
    if raised is None:
        return None
    newer = [v for v in versions if store.parse(v) > store.parse(raised)]
    return newer[-1] if newer else None


def index_file(path: Path, versions: list[str]) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    title = next((ln[2:].strip() for ln in text.splitlines() if ln.startswith("# ")), path.stem)
    in_title = [v for v in VERSION.findall(title)]
    raised = max(in_title, key=store.parse) if in_title else None
    rounds = []
    for m in ROUND.finditer(text):
        head = m.group(2)
        vers = VERSION.findall(head)
        applied = APPLIED.search(head)
        r_raised = vers[0] if vers else None
        if not vers and any(r["round"] == int(m.group(1)) for r in rounds):
            continue  # "Round 5 — progress" continues round 5; it is not a new round
        later = _later(versions, r_raised)
        rounds.append(
            {
                "round": int(m.group(1)),
                "raised_against": r_raised,
                "applied_in": applied.group(1) if applied else None,
                "declared_open": bool(re.search(r"\bOPEN\b", head)),
                "later_version": later,
                "open": r_raised is not None and applied is None and later is None,
            }
        )
    later = _later(versions, raised)
    items = sorted({int(n) for n in ITEM.findall(text)})
    return {
        "file": path.name,
        "title": title,
        "raised_against": raised,
        "later_version": later,
        "open": raised is not None and later is None and not any(r["applied_in"] for r in rounds),
        "versioned": raised is not None,
        "rounds": rounds,
        "items": [f"R-{n}" for n in items],
    }


def _configure(p):
    p.add_argument("talk", nargs="?", help="talk folder; default the talk containing the working directory")


@leaf(
    "review",
    "status",
    summary="index docs/reviews against deck versions: which round was raised against which version",
    task="0033",
    configure=_configure,
    effects=Effects(description="Reads docs/reviews/*.md and the deck version folders of one talk."),
)
def review_status(ns, res: Result) -> Result:
    repo = require_repo(res)
    if repo is None:
        return res
    talk = require_talk(res, repo, ns.talk)
    if talk is None:
        return res
    data = load_talk(res, talk)
    if data is None:
        return res
    versions = _deck_versions(talk, data)
    files = [index_file(p, versions) for p in sorted((talk / "docs" / "reviews").glob("*.md"))]
    open_n = sum(1 for f in files if f["open"])
    res.data = {
        "talk": talk.name,
        "deck_versions": versions,
        "latest_deck": versions[-1] if versions else None,
        "reviews": files,
        "open": [f["file"] for f in files if f["open"]],
    }
    res.text.append(f"{talk.name}: deck versions {', '.join(versions) or 'none'}")
    for f in files:
        if not f["versioned"]:
            state = "no deck version in title (not a round)"
        elif f["open"]:
            state = f"OPEN: raised against v{f['raised_against']}, no later deck version"
        else:
            state = f"raised against v{f['raised_against']}; later v{f['later_version']} exists"
        res.text.append(f"  {f['file']}: {state}")
        for r in f["rounds"]:
            bits = [f"round {r['round']}"]
            if r["raised_against"]:
                bits.append(f"against v{r['raised_against']}")
            if r["applied_in"]:
                bits.append(f"applied in v{r['applied_in']}")
            elif r["later_version"]:
                bits.append(f"not marked applied (later v{r['later_version']} exists)")
            if r["declared_open"]:
                bits.append("heading says OPEN")
            res.text.append("    " + ", ".join(bits))
        if f["items"]:
            res.text.append(f"    items: {', '.join(f['items'])}")
    if not files:
        res.text.append("no docs/reviews/*.md")
    elif open_n:
        res.warn("review_open", f"{open_n} review file(s) have no later deck version: {', '.join(res.data['open'])}")
    return res
