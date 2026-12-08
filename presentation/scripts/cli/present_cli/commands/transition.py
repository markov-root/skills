"""Status transitions and discovery (task 0030): `talk mark`, `script list`, `deck list`,
`deck park|unpark`. Nothing here asks a human to edit YAML: the CLI owns each transition.

`talk mark` rewrites one top-level scalar line of audience/talk.yaml (so comments and layout
survive) and regenerates the talk's README header. `deck park` and `unpark` move whole slide
blocks between src/slides.yaml and src/parked.yaml as text, so comments inside blocks survive; the
restore position is data on the parked entry (`restore_after: <slide id>`).
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path
from typing import Any

import yaml

from .. import store
from ..console import Effects, Result, leaf
from ..context import (TALK_FILE, Repo, load_talk, module_candidates, require_artifact, require_repo,
                       require_talk, talk_of)

STATUSES = ("preparing", "delivered", "cancelled")


# --------------------------------------------------------------------------- talk mark


def set_top_level_scalar(text: str, key: str, value: str) -> str | None:
    """Replace `key: …` at column 0, once; None when the key is absent or repeated."""
    pat = re.compile(rf"^{re.escape(key)}:[ \t]*[^\n#]*?([ \t]+#[^\n]*)?$", re.M)
    found = pat.findall(text)
    if len(found) != 1:
        return None
    return pat.sub(lambda m: f"{key}: {value}{m.group(1) or ''}", text, count=1)


def _configure_mark(p):
    p.add_argument("talk", nargs="?", help="talk folder; default the talk containing the working directory")
    p.add_argument("--status", choices=STATUSES, help="set the talk's lifecycle status")
    p.add_argument("--sync-id", action="store_true", help="set talk.yaml `id` to the folder name")
    p.add_argument("--dry-run", action="store_true", help="report the change without writing")


def mark_talk(res: Result, repo: Repo, talk: Path, *, status: str | None, sync_id: bool, dry_run: bool) -> bool:
    """Apply the requested scalar changes and regenerate the README; False after recording an error."""
    data = load_talk(res, talk)
    if data is None:
        return False
    path = talk / TALK_FILE
    text = path.read_text(encoding="utf-8")
    changes: dict[str, dict[str, str]] = {}
    new = text
    for key, want, have in (("status", status, data["status"]),
                            ("id", talk.name if sync_id else None, data["id"])):
        if want is None or want == have:
            continue
        out = set_top_level_scalar(new, key, want)
        if out is None:
            res.error("field_not_rewritable", f"{repo.rel(path)}: no single top-level `{key}:` line to rewrite.",
                      repairable=False)
            return False
        new = out
        changes[key] = {"from": str(have), "to": want}
    res.data.update({"talk": talk.name, "changes": changes, "dry_run": dry_run, "readme": None})
    if not changes:
        res.text.append(f"{talk.name}: already as requested")
        return True
    if dry_run:
        res.text.append(f"would change {talk.name}: " + ", ".join(f"{k} {v['from']} → {v['to']}" for k, v in changes.items()))
        return True
    path.write_text(new, encoding="utf-8")
    from .talk import talk_readme

    sub = Result(command="talk.readme")
    talk_readme(argparse.Namespace(talk=talk.name, check=False), sub)
    res.data["readme"] = {"changed": sub.data.get("changed", []), "unmarked": sub.data.get("unmarked", [])}
    for w in sub.warnings:
        res.warnings.append(w)
    res.text.append(f"{talk.name}: " + ", ".join(f"{k} {v['from']} → {v['to']}" for k, v in changes.items())
                    + f"; README blocks updated: {len(res.data['readme']['changed'])}")
    return True


@leaf("talk", "mark", summary="set a talk's status (or sync its id) and regenerate its README",
      task="0030", configure=_configure_mark,
      effects=Effects(writes=True, description="Rewrites one top-level line of audience/talk.yaml and the "
                      "talk's generated README header; --dry-run writes nothing."))
def talk_mark(ns, res: Result) -> Result:
    repo = require_repo(res)
    if repo is None:
        return res
    talk = require_talk(res, repo, ns.talk)
    if talk is None:
        return res
    if not ns.status and not ns.sync_id:
        return res.error("argument_missing", "give --status <preparing|delivered|cancelled> and/or --sync-id.",
                         repairable=True, next_argv=["present", "talk", "mark", talk.name, "--status", "delivered"])
    mark_talk(res, repo, talk, status=ns.status, sync_id=ns.sync_id, dry_run=ns.dry_run)
    return res


# --------------------------------------------------------------------------- script list, deck list


def _configure_list(p):
    p.add_argument("talk", nargs="?", help="talk folder; default the talk containing the working directory, "
                   "or every talk from the repository root")


def _list_artifacts(kind: str, ns, res: Result) -> Result:
    repo = require_repo(res)
    if repo is None:
        return res
    if ns.talk:
        talk = require_talk(res, repo, ns.talk)
        if talk is None:
            return res
        talks = [talk]
    else:
        inside = talk_of(repo, Path.cwd())
        talks = [inside] if inside else repo.talks()
    rows: list[dict[str, Any]] = []
    for t in talks:
        data = load_talk(Result(command="probe"), t)
        declared = {m["id"]: m for m in (data or {}).get("modules", [])}
        mods = sorted(p.name for p in (t / "modules").iterdir() if p.is_dir()) if (t / "modules").is_dir() else []
        for mid in dict.fromkeys([*declared, *mods]):
            wants = declared.get(mid, {}).get(kind, True)
            art = t / "modules" / mid / kind
            st = store.summary(art) if wants else {}
            rows.append({"talk": t.name, "module": mid, "ref": f"{t.name}/{mid}", "declared": bool(wants),
                         "exists": bool(st.get("exists")), "versions": st.get("versions", []),
                         "latest": st.get("latest"), "approved": st.get("approved", []),
                         "problems": st.get("problems", [])})
    res.data = {"kind": kind, "artifacts": rows}
    for r in rows:
        state = ("none declared" if not r["declared"] else
                 f"latest {r['latest']}" + (" approved" if r["latest"] in r["approved"] else " unapproved")
                 if r["latest"] else ("started, no version" if r["exists"] else "not started"))
        res.text.append(f"{r['ref']:<40} {kind}: {state}")
    if not rows:
        res.text.append("no modules")
    return res


@leaf("script", "list", summary="list each module's script: versions, latest, approval", task="0030",
      configure=_configure_list, effects=Effects(description="Reads script folders of one talk or every talk."))
def script_list(ns, res: Result) -> Result:
    return _list_artifacts("script", ns, res)


@leaf("deck", "list", summary="list each module's deck: versions, latest, approval", task="0030",
      configure=_configure_list, effects=Effects(description="Reads deck folders of one talk or every talk."))
def deck_list(ns, res: Result) -> Result:
    return _list_artifacts("deck", ns, res)


# --------------------------------------------------------------------------- deck park / unpark

_ENTRY = re.compile(r"^- ", re.M)
_RESTORE = re.compile(r"^  restore_after:.*\n?", re.M)


def split_entries(text: str) -> tuple[str, list[str]]:
    """(header, blocks): the text before the first `- ` entry, then each top-level entry verbatim."""
    starts = [m.start() for m in _ENTRY.finditer(text)]
    if not starts:
        return text, []
    blocks = [text[a:b] for a, b in zip(starts, [*starts[1:], len(text)])]
    return text[: starts[0]], [b if b.endswith("\n") else b + "\n" for b in blocks]


def entry_id(block: str) -> str | None:
    try:
        v = yaml.safe_load(block)
    except yaml.YAMLError:
        return None
    return v[0].get("id") if isinstance(v, list) and v and isinstance(v[0], dict) else None


def _configure_park(p):
    p.add_argument("slide", help="slide id")
    p.add_argument("ref", nargs="?", help="<talk>/<module>; default from the working directory")
    p.add_argument("--dry-run", action="store_true")


def _configure_unpark(p):
    _configure_park(p)
    p.add_argument("--after", help="insert after this slide id (default: the recorded restore_after)")


def _deck_src(ns, res: Result) -> tuple[Repo, Path] | None:
    repo = require_repo(res)
    if repo is None:
        return None
    art = require_artifact(res, repo, ns.ref, "deck")
    if art is None:
        return None
    src = art / "src"
    if not (src / "slides.yaml").is_file():
        res.error("artifact_not_found", f"{repo.rel(art)}: no src/slides.yaml (a build.py deck has no slide list).",
                  repairable=False)
        return None
    return repo, art


@leaf("deck", "park", summary="move a slide from slides.yaml to parked.yaml, recording where it returns",
      task="0030", configure=_configure_park,
      effects=Effects(writes=True, description="Edits src/slides.yaml and src/parked.yaml as text (comments "
                      "survive); the restore position is stored as `restore_after`. --dry-run writes nothing."))
def deck_park(ns, res: Result) -> Result:
    got = _deck_src(ns, res)
    if got is None:
        return res
    repo, art = got
    slides_p, parked_p = art / "src" / "slides.yaml", art / "src" / "parked.yaml"
    head, blocks = split_entries(slides_p.read_text(encoding="utf-8"))
    ids = [entry_id(b) for b in blocks]
    if ns.slide not in ids:
        return res.error("slide_not_found", f"{ns.slide!r} is not in {repo.rel(slides_p)}; slides: {', '.join(str(i) for i in ids)}.",
                         repairable=True, candidates=[str(i) for i in ids])
    i = ids.index(ns.slide)
    after = ids[i - 1] if i else None
    block = blocks[i]
    if after:
        block = block.rstrip("\n") + f"\n  restore_after: {after}\n"
    remaining = head + "".join(blocks[:i] + blocks[i + 1:])
    phead, pblocks = ("", [])
    if parked_p.is_file():
        phead, pblocks = split_entries(parked_p.read_text(encoding="utf-8"))
        if ns.slide in [entry_id(b) for b in pblocks]:
            return res.error("slide_already_parked", f"{ns.slide} is already in {repo.rel(parked_p)}.", repairable=True,
                             next_argv=["present", "deck", "unpark", ns.slide, repo.rel(art.parent)])
    res.data = {"deck": repo.rel(art), "slide": ns.slide, "restore_after": after, "dry_run": ns.dry_run}
    if not ns.dry_run:
        slides_p.write_text(remaining, encoding="utf-8")
        parked_p.write_text(phead + "".join(pblocks) + block, encoding="utf-8")
    res.text.append(("would park" if ns.dry_run else "parked") + f" {ns.slide}"
                    + (f" (returns after {after})" if after else " (it was first)"))
    res.add_next(["present", "deck", "build", repo.rel(art)], "rebuild without the parked slide", effect="write")
    return res


@leaf("deck", "unpark", summary="return a parked slide to slides.yaml at its recorded position",
      task="0030", configure=_configure_unpark,
      effects=Effects(writes=True, description="Edits src/slides.yaml and src/parked.yaml as text; --dry-run "
                      "writes nothing."))
def deck_unpark(ns, res: Result) -> Result:
    got = _deck_src(ns, res)
    if got is None:
        return res
    repo, art = got
    slides_p, parked_p = art / "src" / "slides.yaml", art / "src" / "parked.yaml"
    if not parked_p.is_file():
        return res.error("nothing_parked", f"{repo.rel(art)} has no src/parked.yaml.", repairable=False)
    phead, pblocks = split_entries(parked_p.read_text(encoding="utf-8"))
    pids = [entry_id(b) for b in pblocks]
    if ns.slide not in pids:
        return res.error("slide_not_parked", f"{ns.slide!r} is not parked; parked: {', '.join(str(i) for i in pids)}.",
                         repairable=True, candidates=[str(i) for i in pids])
    block = pblocks[pids.index(ns.slide)]
    m = re.search(r"^  restore_after:[ \t]*(\S+)[ \t]*$", block, re.M)
    anchor = ns.after or (m.group(1) if m else None)
    block = _RESTORE.sub("", block)
    head, blocks = split_entries(slides_p.read_text(encoding="utf-8"))
    ids = [entry_id(b) for b in blocks]
    if ns.slide in ids:
        return res.error("slide_exists", f"{ns.slide} is already in slides.yaml.", repairable=False)
    if anchor is None and not m and not ns.after:
        pos = None  # no restore data: the slide returns to the end, and the result says so
    elif anchor not in ids:
        return res.error("restore_anchor_missing", f"the slide it returns after ({anchor!r}) is not in slides.yaml; "
                         f"slides: {', '.join(str(i) for i in ids)}.", repairable=True,
                         next_argv=["present", "deck", "unpark", ns.slide, "--after", "<slide-id>"],
                         candidates=[str(i) for i in ids])
    else:
        pos = ids.index(anchor) + 1
    at = len(blocks) if pos is None else pos
    new_blocks = blocks[:at] + [block] + blocks[at:]
    rest = [b for b in pblocks if b is not pblocks[pids.index(ns.slide)]]
    res.data = {"deck": repo.rel(art), "slide": ns.slide, "after": anchor if pos is not None else None,
                "position": at, "dry_run": ns.dry_run}
    if not ns.dry_run:
        slides_p.write_text(head + "".join(new_blocks), encoding="utf-8")
        parked_p.write_text(phead + "".join(rest), encoding="utf-8")
    res.text.append(("would restore" if ns.dry_run else "restored") + f" {ns.slide} "
                    + (f"after {anchor}" if pos is not None else "at the end (no restore position recorded)"))
    res.add_next(["present", "deck", "build", repo.rel(art)], "rebuild with the restored slide", effect="write")
    return res
