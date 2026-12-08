"""`present outline check|sign` (task 0034): the outline locks before prose.

The protocol says the outline locks before any script is written (`knowledge/protocol.md`); this
makes the lock checkable. `check` reads the outline record (`docs/NNNN-outline.md`) and reports, per
declared module, whether every beat has a time budget and a reason: lenient on format (a table with a
Minutes column, or bullets that say `N min`), strict on presence. `sign` records who locked it, as
data, beside the outline in `docs/outline-signoff.yaml`: an append-only list whose entries carry the
SHA-256 of the outline body (front matter excluded, so the engineering document system bumping
`updated` never breaks a signature). An edit to the body after signing shows as `changed`.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

import yaml

from ..console import Effects, Result, leaf
from ..context import TALK_FILE, Repo, load_talk, now_iso, require_repo, require_talk

SIGNOFF = "outline-signoff.yaml"
MINUTES = re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:min(?:utes?)?\b|m\b|')", re.I)
EMPTY = {"", "-", "—", "–", "tbd", "todo", "?", "n/a"}
REASON_WORDS = 3  # without a Why column the beat text is its own reason; a bare label shorter than this is a warning


def outline_path(talk: Path) -> Path | None:
    docs = talk / "docs"
    for pat in ("[0-9][0-9][0-9][0-9]-outline*.md", "*outline*.md"):
        found = sorted(docs.glob(pat))
        if found:
            return found[0]
    return None


def body_of(text: str) -> str:
    """The outline without its YAML front matter."""
    if text.startswith("---\n"):
        end = text.find("\n---\n", 4)
        if end >= 0:
            return text[end + 5:]
    return text


def body_sha256(path: Path) -> str:
    return hashlib.sha256(body_of(path.read_text(encoding="utf-8")).encode("utf-8")).hexdigest()


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _is_sep(cells: list[str]) -> bool:
    return bool(cells) and all(re.fullmatch(r":?-{2,}:?", c) for c in cells)


def _clean(s: str) -> str:
    return re.sub(r"[`*_]", "", s).strip()


def _sections(body: str, ids: list[str]) -> dict[str, str]:
    """module id → the text of the heading section that names it; one module may use the whole body."""
    lines = body.splitlines()
    marks = [(i, m.group(1)) for i, ln in enumerate(lines) if (m := re.match(r"^#{2,4}\s+(.*)$", ln))]
    out: dict[str, str] = {}
    for n, (i, title) in enumerate(marks):
        for mid in ids:
            if mid in title and mid not in out:
                end = next((j for j, _ in marks[n + 1:] if re.match(r"^#{2,4}\s", lines[j]) and
                            any(x in lines[j] for x in ids)), len(lines))
                out[mid] = "\n".join(lines[i + 1:end])
    if not out and len(ids) == 1:
        out[ids[0]] = body
    return out


def parse_beats(section: str) -> tuple[list[dict[str, Any]], list[str]]:
    """(beats, structural notes) of one module's section: tables first, then bullets."""
    beats: list[dict[str, Any]] = []
    notes: list[str] = []
    lines = section.splitlines()
    i = 0
    while i < len(lines):
        if lines[i].lstrip().startswith("|") and i + 1 < len(lines) and _is_sep(_cells(lines[i + 1])):
            head = [h.lower() for h in _cells(lines[i])]
            tcol = next((k for k, h in enumerate(head) if "min" in h or h in ("time", "duration")), None)
            rcol = next((k for k, h in enumerate(head) if re.search(r"why|reason|purpose|point", h)), None)
            bcol = next((k for k, h in enumerate(head) if re.search(r"beat|topic|section|segment", h)), 0)
            j = i + 2
            while j < len(lines) and lines[j].lstrip().startswith("|"):
                c = _cells(lines[j])
                c += [""] * (len(head) - len(c))
                if c[bcol].strip() and not any(x.strip() for k, x in enumerate(c) if k != bcol):
                    j += 1  # a heading row (only the beat cell filled, e.g. "Part 2"): groups beats, is not one
                    continue
                mins = None
                if tcol is not None:
                    m = re.search(r"\d+(?:[.,]\d+)?", c[tcol])
                    mins = float(m.group(0).replace(",", ".")) if m else None
                beats.append({"text": _clean(c[bcol]), "minutes": mins,
                              "reason": _clean(c[rcol]) if rcol is not None else None,
                              "has_reason_column": rcol is not None, "has_time_column": tcol is not None})
                j += 1
            if j == i + 2:
                notes.append("empty beat table")
            i = j
            continue
        i += 1
    if beats:
        return beats, notes
    for ln in lines:
        m = re.match(r"^\s*(?:[-*]|\d+[.)])\s+(.*)$", ln)
        if m:
            t = m.group(1)
            mm = MINUTES.search(t)
            beats.append({"text": _clean(MINUTES.sub("", t)), "minutes": float(mm.group(1).replace(",", ".")) if mm else None,
                          "reason": None, "has_reason_column": False, "has_time_column": True})
    return beats, notes


def _beat_findings(mid: str, beats: list[dict[str, Any]], notes: list[str]) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []

    def add(code: str, msg: str, sev: str = "blocking") -> None:
        out.append({"code": code, "severity": sev, "module": mid, "message": msg})

    if not beats:
        add("no_beats", f"{mid}: the outline lists no beats yet" + (f" ({'; '.join(notes)})" if notes else "") + ".")
    for n, b in enumerate(beats, 1):
        label = f"{mid} beat {n} ({b['text'][:40] or 'empty'})"
        if b["text"].lower() in EMPTY:
            add("beat_empty", f"{label}: no beat text.")
            continue
        if not b["has_time_column"]:
            add("beat_no_time", f"{label}: the beat table has no Minutes column.")
        elif b["minutes"] is None or b["minutes"] <= 0:
            add("beat_no_time", f"{label}: no time budget (a number of minutes).")
        if b["has_reason_column"]:
            if (b["reason"] or "").lower() in EMPTY:
                add("beat_no_reason", f"{label}: the reason column is empty.")
        elif len(b["text"].split()) < REASON_WORDS:
            add("beat_no_reason", f"{label}: a bare label states no reason; say what it is for "
                f"(at least {REASON_WORDS} words) or add a Why column.", "warning")
    return out


def analyse(talk: Path, data: dict[str, Any]) -> dict[str, Any]:
    """The outline check as data: path, per-module beats and findings, blocking flag."""
    path = outline_path(talk)
    out: dict[str, Any] = {"talk": talk.name, "path": None, "modules": [], "findings": [], "ok": False,
                           "body_sha256": None}
    if path is None:
        out["findings"].append({"code": "outline_missing", "severity": "blocking", "module": None,
                                "message": f"{talk.name}/docs has no outline record (docs/0001-outline.md)."})
        return out
    out["path"] = f"{talk.name}/docs/{path.name}"
    out["body_sha256"] = body_sha256(path)
    body = body_of(path.read_text(encoding="utf-8"))
    declared = [m for m in data["modules"] if m.get("script") or m.get("deck")]
    secs = _sections(body, [m["id"] for m in declared])
    for m in declared:
        mid = m["id"]
        if mid not in secs:
            out["findings"].append({"code": "module_not_in_outline", "severity": "blocking", "module": mid,
                                    "message": f"{mid} has no section in the outline (a heading naming `{mid}`)."})
            continue
        beats, notes = parse_beats(secs[mid])
        fs = _beat_findings(mid, beats, notes)
        total = sum(b["minutes"] or 0 for b in beats)
        if beats and m.get("minutes") and abs(total - float(m["minutes"])) > 0.01 and not fs:
            fs.append({"code": "time_differs_from_module", "severity": "warning", "module": mid,
                       "message": f"{mid}: beats total {total:g} min; talk.yaml says {m['minutes']} "
                                  "(timing is advisory; cut beats here, never mid-script)."})
        out["modules"].append({"id": mid, "beats": len(beats), "minutes": total, "findings": fs})
        out["findings"] += fs
    out["ok"] = not any(f["severity"] == "blocking" for f in out["findings"])
    return out


def signoff_state(talk: Path) -> dict[str, Any]:
    """`missing` (no outline) | `unsigned` | `signed` | `changed` (edited after the last signature)."""
    path = outline_path(talk)
    if path is None:
        return {"state": "missing", "signed_by": None, "signed_on": None}
    sign = talk / "docs" / SIGNOFF
    sigs: list[dict[str, Any]] = []
    if sign.is_file():
        try:
            loaded = yaml.safe_load(sign.read_text(encoding="utf-8")) or {}
            sigs = list(loaded.get("signatures") or [])
        except (yaml.YAMLError, AttributeError):
            sigs = []
    if not sigs:
        return {"state": "unsigned", "signed_by": None, "signed_on": None}
    last = sigs[-1]
    state = "signed" if last.get("body_sha256") == body_sha256(path) else "changed"
    return {"state": state, "signed_by": last.get("signed_by"), "signed_on": last.get("signed_on"),
            "signatures": len(sigs)}


def has_script_version(talk: Path) -> bool:
    from .. import store

    mods = talk / "modules"
    if not mods.is_dir():
        return False
    for m in sorted(p for p in mods.iterdir() if p.is_dir()):
        try:
            if (m / "script").is_dir() and store.latest(m / "script") is not None:
                return True
        except Exception:
            continue
    return False


def _configure(p):
    p.add_argument("talk", nargs="?", help="talk folder; default the talk containing the working directory")


@leaf("outline", "check", summary="the outline exists and every beat has a time budget and a reason",
      task="0034", configure=_configure,
      effects=Effects(description="Reads docs/NNNN-outline.md and docs/outline-signoff.yaml."))
def outline_check(ns, res: Result) -> Result:
    repo = require_repo(res)
    if repo is None:
        return res
    talk = require_talk(res, repo, ns.talk)
    if talk is None:
        return res
    data = load_talk(res, talk)
    if data is None:
        return res
    rep = analyse(talk, data)
    sig = signoff_state(talk)
    res.data = {**rep, "signoff": sig}
    res.text.append(f"{talk.name}: outline {rep['path'] or 'missing'}; "
                    f"{'ok' if rep['ok'] else 'not ready'}; sign-off {sig['state']}"
                    + (f" by {sig['signed_by']} on {sig['signed_on']}" if sig["signed_by"] else ""))
    for m in rep["modules"]:
        res.text.append(f"  {m['id']:<24} {m['beats']} beat(s), {m['minutes']:g} min")
    for f in rep["findings"]:
        res.text.append(f"  [{f['severity']}] {f['code']}: {f['message']}")
    if not rep["ok"]:
        return res.error("outline_not_ready", f"{sum(f['severity'] == 'blocking' for f in rep['findings'])} "
                         "blocking outline finding(s).", repairable=True,
                         next=f"present outline check {talk.name}")
    if sig["state"] in ("unsigned", "changed"):
        res.add_next(["present", "outline", "sign", talk.name, "--by", "<name>"],
                     "lock the outline before prose" if sig["state"] == "unsigned"
                     else "the outline changed after it was signed; sign the new text")
    return res


def _configure_sign(p):
    _configure(p)
    p.add_argument("--by", required=True, metavar="NAME", help="who locks the outline (the maintainer)")
    p.add_argument("--dry-run", action="store_true")


@leaf("outline", "sign", summary="record the outline sign-off as data (who, when, which text)",
      task="0034", configure=_configure_sign,
      effects=Effects(writes=True, description="Appends one signature to docs/outline-signoff.yaml; "
                      "refuses an outline that does not pass `outline check`. --dry-run writes nothing."))
def outline_sign(ns, res: Result) -> Result:
    repo = require_repo(res)
    if repo is None:
        return res
    talk = require_talk(res, repo, ns.talk)
    if talk is None:
        return res
    data = load_talk(res, talk)
    if data is None:
        return res
    name = ns.by.strip()
    if not name:
        return res.error("argument_invalid", "--by needs a name.", repairable=True)
    rep = analyse(talk, data)
    if not rep["ok"]:
        for f in rep["findings"]:
            res.text.append(f"  [{f['severity']}] {f['code']}: {f['message']}")
        return res.error("outline_not_ready", "the outline does not pass `outline check`; it cannot be signed.",
                         repairable=True, next=f"present outline check {talk.name}")
    sig = signoff_state(talk)
    res.data = {"talk": talk.name, "outline": rep["path"], "body_sha256": rep["body_sha256"], "dry_run": ns.dry_run}
    if sig["state"] == "signed":
        res.data["signed_by"], res.data["written"] = sig["signed_by"], False
        res.text.append(f"{talk.name}: already signed by {sig['signed_by']} on {sig['signed_on']}; nothing to do")
        return res
    entry = {"signed_by": name, "signed_on": now_iso(), "outline": rep["path"], "body_sha256": rep["body_sha256"]}
    path = talk / "docs" / SIGNOFF
    sigs: list[dict[str, Any]] = []
    if path.is_file():
        sigs = list((yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("signatures") or [])
    res.data.update({"signed_by": name, "written": not ns.dry_run})
    if not ns.dry_run:
        doc = {"schema_version": 1, "signatures": [*sigs, entry]}
        path.write_text("# Written by `present outline sign`; append-only. Never edit by hand.\n"
                        + yaml.safe_dump(doc, sort_keys=False, allow_unicode=True), encoding="utf-8")
    res.text.append(("would sign" if ns.dry_run else "signed") + f" {rep['path']} as {name}")
    return res
