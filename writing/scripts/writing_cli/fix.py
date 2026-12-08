"""`writing fix`: apply chosen single-replacement fixes without ever corrupting a file.

ADR 0010 §8 / D8. The owner's requirement: "really really careful — documents
must not be corrupted or broken". Every guarantee here is mechanical:

Selection   only the finding ids given (no fix-all for model findings);
            --all-rule-fixes takes rule-engine fixes from the checks named by --check.
Preview     the default; nothing is written without --apply.
Pre         (all-or-nothing, exit 4, nothing written) each file's sha256 equals the
            run's; each finding's match is still at its offset; fixes do not
            overlap; no fix touches a hidden region (code, math, link target, front
            matter, HTML); prose checks only edit prose; no replacement adds a newline.
Post        (computed in memory before writing, exit 5, nothing written) bytes outside
            the fixed spans are identical; hidden regions are byte-identical and in
            the same order; the new text map builds; the document's structure
            signature (headings, list items, links, images, code blocks, tables,
            lines) is unchanged except what a markdown fix intends; rule fixes from
            LanguageTool are re-checked and must no longer fire at that spot.
Write       originals are copied to the fix run first; each file is replaced
            atomically (temp file in the same directory + fsync + rename, mode kept);
            a failure part-way restores every file already written.
Undo        `writing fix undo FIX_RUN` restores the originals only if each file still
            has the post-fix hash.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import shutil
import tempfile

from . import store, textmap
from .contract import (
    INTEGRITY,
    OK,
    REFUSED,
    USAGE,
    CliError,
    Diagnostic,
    Effect,
    NextHint,
    Result,
)


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def signature(tm: textmap.TextMap, include_heading_levels: bool = True) -> dict:
    """Structure that a prose fix must never change."""
    reasons = [s.reason for s in tm.segments if s.kind != textmap.TEXT]
    heads = []
    for line in tm.text.split("\n"):
        stripped = line.lstrip()
        if stripped.startswith("#"):
            level = len(stripped) - len(stripped.lstrip("#"))
            if 1 <= level <= 6 and (len(stripped) == level or stripped[level] in " \t"):
                heads.append(level)
    sig = {
        "headings": len(heads),
        "list_items": reasons.count("list-marker"),
        "link_targets": reasons.count("link-target"),
        "images": reasons.count("image"),
        "code_blocks": reasons.count("fenced-code") + reasons.count("indented-code"),
        "inline_code": reasons.count("inline-code"),
        "math": reasons.count("inline-math") + reasons.count("math-block"),
        "table_pipes": reasons.count("table-pipe"),
        "lines": tm.text.count("\n"),
        "carriage_returns": tm.text.count("\r"),
        "emphasis": reasons.count("emphasis"),
        "escapes": reasons.count("escape"),
        "entities": reasons.count("html-entity"),
    }
    if include_heading_levels:
        sig["heading_levels"] = heads
    return sig


def _kinds(tm: textmap.TextMap) -> list[int]:
    out = [textmap.TEXT] * len(tm.text)
    for s in tm.segments:
        if s.kind != textmap.TEXT:
            out[s.start:s.end] = [s.kind] * (s.end - s.start)
    return out


def _hidden_texts(tm: textmap.TextMap) -> list[str]:
    return [tm.text[s.start : s.end] for s in tm.segments if s.kind == textmap.HIDDEN]


def _plan_file(inp: dict, fixes: list[dict]) -> dict:
    """Validate and compute one file's new text. Raises CliError on any violation."""
    path = inp.get("abspath")
    if not path or not os.path.isfile(path):
        raise CliError(
            REFUSED,
            f"{inp['path']}: not a file on disk (fix applies to files only)",
            "fix-not-file",
        )
    if os.path.islink(path):
        raise CliError(REFUSED, f"{inp['path']}: is a symlink; fix edits regular files only (edit {os.path.realpath(path)})",
                       "fix-symlink")
    st = os.stat(path)
    if st.st_nlink > 1:
        raise CliError(REFUSED, f"{inp['path']}: has {st.st_nlink} hard links; a replace would split them",
                       "fix-hardlink")
    if not (st.st_mode & 0o222) or not os.access(path, os.W_OK):
        raise CliError(REFUSED, f"{inp['path']}: is read-only; refusing to overwrite", "fix-readonly")
    with open(path, "rb") as fh:
        raw = fh.read()
    if _sha(raw) != inp["sha256"]:
        raise CliError(
            REFUSED,
            f"{inp['path']}: changed since the run (sha256 differs); rerun first",
            "fix-stale",
            [f"writing rerun {inp.get('run_id', 'RUN')}"],
        )
    text = raw.decode("utf-8")
    hide_comments = (inp.get("comments") or {}).get("hidden", True)
    tm = textmap.build(text, inp.get("format", "md"), hide_comments)
    spans = []
    for f in fixes:
        fx = f["fix"]
        s, n, rep = fx["offset"], fx["length"], fx["replacement"]
        if text[s : s + n] != f["match"]:
            raise CliError(
                REFUSED,
                f"{f['id']}: the text at {inp['path']}:{f['line']}:{f['column']} no "
                f"longer matches {f['match']!r}",
                "fix-anchor",
            )
        if tm.overlaps_hidden(s, s + n) and n > 0:
            raise CliError(
                REFUSED,
                f"{f['id']}: touches code/math/link target/HTML; refusing",
                "fix-hidden",
            )
        if n == 0 and any(a < s < b for a, b in tm.hidden_regions()):
            raise CliError(
                REFUSED,
                f"{f['id']}: insertion inside a hidden region; refusing",
                "fix-hidden",
            )
        if f["check"] != "markdown" and not tm.is_prose_span(s, s + n):
            raise CliError(
                REFUSED,
                f"{f['id']}: a {f['check']} fix may only edit prose; this span "
                "includes markup",
                "fix-markup",
            )
        if "\n" in rep or "\r" in rep:
            raise CliError(
                REFUSED,
                f"{f['id']}: replacement adds a line break; refusing",
                "fix-newline",
            )
        spans.append((s, s + n, rep, f))
    spans.sort(key=lambda x: (x[0], x[1]))
    for (a1, b1, _r1, f1), (a2, b2, _r2, f2) in zip(spans, spans[1:]):
        if a2 < b1 or (a2 == b1 == a1 == b2):
            raise CliError(
                REFUSED,
                f"fixes {f1['id']} and {f2['id']} overlap; apply one, rerun, then the "
                "other",
                "fix-overlap",
            )
        if not re.search(r"\w", text[b1:a2]):
            # Adjacent tokens: each suggestion assumed the other unchanged ("This are" -> "These is").
            raise CliError(
                REFUSED,
                f"fixes {f1['id']} and {f2['id']} touch adjacent words and may be alternatives "
                "for one error; apply one, rerun, then decide on the other",
                "fix-adjacent",
            )
    new = text
    for s, e, rep, _f in reversed(spans):
        new = new[:s] + rep + new[e:]
    # ---- post-conditions (D8)
    pos_old, pos_new = 0, 0
    for s, e, rep, f in spans:
        if text[pos_old:s] != new[pos_new : pos_new + (s - pos_old)]:
            raise CliError(
                INTEGRITY,
                f"{inp['path']}: bytes outside the fixed spans would change",
                "fix-post-bytes",
            )
        pos_new += (s - pos_old) + len(rep)
        pos_old = e
    if text[pos_old:] != new[pos_new:]:
        raise CliError(
            INTEGRITY,
            f"{inp['path']}: bytes after the last fix would change",
            "fix-post-bytes",
        )
    try:
        ntm = textmap.build(new, tm.fmt, tm.comments_hidden)
    except textmap.TextMapIntegrityError as exc:
        raise CliError(
            INTEGRITY,
            f"{inp['path']}: fixed text fails the text-map invariants: {exc}",
            "fix-post-textmap",
        ) from exc
    ok_kinds, okind, nkind = True, _kinds(tm), _kinds(ntm)
    po, pn = 0, 0
    for s, e, rp, f in spans:
        if okind[po:s] != nkind[pn:pn + (s - po)]:
            ok_kinds = False
        seg_new = nkind[pn + (s - po):pn + (s - po) + len(rp)]
        if f["check"] != "markdown" and any(k != textmap.TEXT for k in seg_new):
            ok_kinds = False
        pn += (s - po) + len(rp)
        po = e
    if okind[po:] != nkind[pn:]:
        ok_kinds = False
    if not ok_kinds:
        raise CliError(INTEGRITY, f"{inp['path']}: the fix would change how text outside it is read "
                       "(emphasis, escape, link, code or URL boundaries); refusing", "fix-post-kinds")
    if _hidden_texts(tm) != _hidden_texts(ntm):
        raise CliError(
            INTEGRITY,
            f"{inp['path']}: a hidden region (code/math/link/HTML) would change",
            "fix-post-hidden",
        )
    md_fix = any(f["check"] == "markdown" for *_x, f in spans)
    if signature(tm, not md_fix) != signature(ntm, not md_fix):
        raise CliError(
            INTEGRITY,
            f"{inp['path']}: document structure would change "
            f"({signature(tm, not md_fix)} -> {signature(ntm, not md_fix)})",
            "fix-post-structure",
        )
    return {
        "input": inp,
        "path": path,
        "raw": raw,
        "old": text,
        "new": new,
        "spans": spans,
        "tm": ntm,
    }


def _recheck(plan: dict, ctx) -> list[str]:
    """With LanguageTool running, a fix must not leave its rule firing, nor add a new issue.

    Applies to every fix (model ones too): grammar matches overlapping the fixed
    spot after the change must already have been there before it.
    """
    try:
        from .engines import languagetool as ltmod
        from .inputs import Document

        got = ltmod.acquire(ctx["cfg"])  # per-run lease; released when the command ends
        if not got.get("ok"):
            return [f"recheck skipped: LanguageTool unavailable ({got.get('error', 'not running')})"]
        new = plan["new"]
        doc = Document(
            plan["input"]["path"],
            None,
            new,
            plan["tm"].fmt,
            plan["tm"],
            _sha(new.encode()),
            0,
            len(new),
        )
        matches, _ = ltmod.matches_for(doc, ctx)
        old = plan["old"]
        odoc = Document(
            plan["input"]["path"],
            None,
            old,
            plan["tm"].fmt,
            textmap.build(old, plan["tm"].fmt, plan["tm"].comments_hidden),
            _sha(old.encode()),
            0,
            len(old),
        )
        before, _ = ltmod.matches_for(odoc, ctx)
    except Exception as exc:  # recheck is extra assurance; report, do not guess
        return [f"recheck skipped: {exc}"]
    shift, problems = 0, []
    for s, e, rep, f in plan["spans"]:
        ns = s + shift
        ne = ns + len(rep)
        shift += len(rep) - (e - s)
        had = {
            m["rule"]["id"] for m in before if m["_start"] < e + 1 and m["_end"] > s - 1
        }
        for m in matches:
            rid = m["rule"]["id"]
            if rid.startswith("MORFOLOGIK") or not (
                m["_start"] < ne + 1 and m["_end"] > ns - 1
            ):
                continue
            if rid == f["rule"]:
                problems.append(f"{f['id']}: {f['rule']} still fires after the fix")
            elif rid not in had:
                problems.append(
                    f"{f['id']}: the fix introduces a new issue ({rid}: "
                    f"{m.get('message', '')[:80]})"
                )
    if problems:
        raise CliError(INTEGRITY, "; ".join(problems), "fix-post-recheck")
    return []


def _atomic_write(path: str, data: bytes, expect_sha: str | None = None) -> None:
    """Replace `path` atomically; refuse if its bytes changed since they were validated."""
    d = os.path.dirname(path) or "."
    st = os.stat(path)
    fd, tmp = tempfile.mkstemp(prefix=".writing-fix-", dir=d)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, st.st_mode & 0o7777)
        if expect_sha is not None:
            with open(path, "rb") as cur:
                if _sha(cur.read()) != expect_sha:
                    raise CliError(REFUSED, f"{path}: changed while fix was running; not overwriting",
                                   "fix-stale")
        os.replace(tmp, path)
        dfd = os.open(d, os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def run(args, ctx) -> Result:
    if args.run == "undo":
        if not args.ids:
            raise CliError(USAGE, "usage: writing fix undo FIX_RUN", "usage")
        return undo(args.ids[0])
    record, findings = store.load(args.run)
    if "cfg" not in ctx:
        from . import config as cfgmod

        first = next(
            (i.get("abspath") for i in record["inputs"] if i.get("abspath")), None
        )
        ctx["cfg"] = cfgmod.load(ctx.get("config"), first)
        # recheck with the language the run was checked in, not a re-detection
        lang = (record.get("language") or {}).get("language")
        if lang:
            ctx["cfg"].with_language(lang)
        elif ctx["cfg"].get("language") == "auto":
            ctx["cfg"].with_language("en-US")  # runs older than 0.17.0
    ids = list(args.ids or []) + [
        i for grp in (args.ids_flag or []) for i in grp.split(",")
    ]
    by_id = {f["id"]: f for f in findings}
    chosen, skipped = [], []
    for i in dict.fromkeys(ids):
        f = by_id.get(i)
        if f is None:
            skipped.append({"id": i, "reason": "not in this run"})
        elif not f.get("fix"):
            skipped.append({"id": i, "reason": "no single unambiguous replacement"})
        else:
            chosen.append(f)
    if args.all_rule_fixes:
        if not args.check:
            raise CliError(
                USAGE,
                "--all-rule-fixes needs --check naming rule checks (e.g. --check grammar)",
                "usage",
            )
        for f in findings:
            if (
                f["check"] in args.check
                and f.get("fix")
                and f["confidence"] in ("rule", "agreed")
                and f not in chosen
            ):
                chosen.append(f)
    if not chosen:
        raise CliError(
            USAGE,
            "nothing to fix: give finding ids that carry a `fix`",
            "fix-nothing",
            [f"writing findings {record['run_id']}"],
        )
    inputs_by_path = {
        i["path"]: dict(i, run_id=record["run_id"]) for i in record["inputs"]
    }
    # Group by the real file: one file reached under two paths must become ONE plan,
    # or the second write would silently discard the first.
    groups: dict = {}
    for f in chosen:
        inp = inputs_by_path.get(f["path"])
        if inp is None or not inp.get("abspath"):
            raise CliError(REFUSED, f"{f['path']}: not a file input of run {record['run_id']}", "fix-not-file")
        real = os.path.realpath(inp["abspath"])
        g = groups.setdefault(real, {"inp": inp, "fixes": {}})
        if g["inp"]["sha256"] != inp["sha256"]:
            raise CliError(REFUSED, f"{real}: reached under two paths with different contents in the run",
                           "fix-stale")
        key = (f["fix"]["offset"], f["fix"]["length"], f["fix"]["replacement"])
        g["fixes"].setdefault(key, f)
    plans = [_plan_file(g["inp"], list(g["fixes"].values())) for g in groups.values()]
    notes = []
    for p in plans:
        notes += _recheck(p, ctx)
    diff = "".join(
        "".join(
            difflib.unified_diff(
                p["old"].splitlines(True),
                p["new"].splitlines(True),
                f"a/{p['input']['path']}",
                f"b/{p['input']['path']}",
            )
        )
        for p in plans
    )
    applied = [
        {
            "id": f["id"],
            "path": f["path"],
            "line": f["line"],
            "from": f["match"],
            "to": f["fix"]["replacement"],
            "check": f["check"],
        }
        for p in plans
        for *_x, f in p["spans"]
    ]
    data = {
        "run_id": record["run_id"],
        "applied" if args.apply else "would_apply": applied,
        "skipped": skipped,
        "diff": diff,
        "notes": notes,
        "written": False,
    }
    diags = [
        Diagnostic("fix-skipped", "warning", f"{s['id']}: {s['reason']}")
        for s in skipped
    ]
    if not args.apply:
        res = Result(
            OK,
            data,
            diags,
            [
                NextHint(
                    (
                        "writing",
                        "fix",
                        record["run_id"],
                        "--ids",
                        ",".join(a["id"] for a in applied),
                        "--apply",
                    ),
                    "write these changes",
                    "W",
                )
            ],
        )
        res.text = (
            diff + f"\n# preview only: {len(applied)} fix(es); add --apply to write"
        )
        return res
    fix_id = "fix-" + store.new_run_id()
    fdir = store.run_path(fix_id)
    os.makedirs(os.path.join(fdir, "backup"), exist_ok=True)
    manifest = {
        "kind": "fix",
        "fix_run": fix_id,
        "of_run": record["run_id"],
        "files": [],
    }
    for n, p in enumerate(plans):
        bpath = os.path.join(fdir, "backup", f"{n}.orig")
        with open(bpath, "wb") as fh:
            fh.write(p["raw"])
        newb = p["new"].encode("utf-8")
        manifest["files"].append(
            {
                "path": p["path"],
                "backup": bpath,
                "sha_before": _sha(p["raw"]),
                "sha_after": _sha(newb),
            }
        )
    with open(os.path.join(fdir, "manifest.json"), "w", encoding="utf-8") as fh:
        json.dump({**manifest, "applied": applied}, fh, indent=1)
    # Re-validate every file just before writing anything (the re-check can take minutes).
    for p in plans:
        with open(p["path"], "rb") as fh:
            if _sha(fh.read()) != _sha(p["raw"]):
                raise CliError(REFUSED, f"{p['path']}: changed while fix was running; nothing written",
                               "fix-stale")
    written = []
    try:
        for p, m in zip(plans, manifest["files"]):
            _atomic_write(p["path"], p["new"].encode("utf-8"), expect_sha=m["sha_before"])
            written.append((p, m))
    except BaseException as exc:
        restored, stuck = [], []
        for p, m in written:
            try:
                _atomic_write(p["path"], p["raw"], expect_sha=m["sha_after"])
                restored.append(p["path"])
            except BaseException:
                stuck.append(p["path"])
        code = REFUSED if isinstance(exc, CliError) and exc.code == REFUSED and not stuck else INTEGRITY
        msg = f"write failed ({exc}); restored {restored}"
        if stuck:
            msg += f"; COULD NOT RESTORE {stuck} — originals are in {fdir}/backup"
        raise CliError(code, msg, "fix-write") from exc
    data.update({"written": True, "fix_run": fix_id})
    res = Result(
        OK,
        data,
        diags,
        [
            NextHint(
                ("writing", "rerun", record["run_id"]),
                "confirm fixed / new / persisting",
                "S",
            ),
            NextHint(("writing", "fix", "undo", fix_id), "restore the originals", "W"),
        ],
        Effect(
            "W",
            reads=[p["path"] for p in plans],
            writes=[p["path"] for p in plans] + [fdir],
            writes_user_files=True,
        ),
    )
    res.text = (
        diff + f"\n# applied {len(applied)} fix(es); undo: writing fix undo {fix_id}"
    )
    return res


def undo(fix_id: str) -> Result:
    fdir = store.run_path(fix_id)
    try:
        with open(os.path.join(fdir, "manifest.json"), encoding="utf-8") as fh:
            manifest = json.load(fh)
    except FileNotFoundError as exc:
        raise CliError(USAGE, f"no fix run {fix_id!r}", "no-such-run") from exc
    for m in manifest["files"]:
        with open(m["path"], "rb") as fh:
            cur = fh.read()
        if _sha(cur) != m["sha_after"]:
            raise CliError(
                REFUSED,
                f"{m['path']} changed after the fix; not restoring over newer edits",
                "undo-stale",
            )
    origs = {}
    for m in manifest["files"]:
        with open(m["backup"], "rb") as fh:
            origs[m["path"]] = fh.read()
        if _sha(origs[m["path"]]) != m["sha_before"]:
            raise CliError(INTEGRITY, f"backup for {m['path']} is corrupt", "undo-backup")
    done = []
    for m in manifest["files"]:
        try:
            _atomic_write(m["path"], origs[m["path"]], expect_sha=m["sha_after"])
            done.append(m["path"])
        except BaseException as exc:
            raise CliError(INTEGRITY, f"undo stopped at {m['path']} ({exc}); restored {done}; "
                           f"originals remain in {fdir}/backup", "undo-partial") from exc
    res = Result(
        OK,
        {"fix_run": fix_id, "restored": [m["path"] for m in manifest["files"]]},
        effect=Effect(
            "W", writes=[m["path"] for m in manifest["files"]], writes_user_files=True
        ),
    )
    res.text = f"restored {len(manifest['files'])} file(s)"
    return res
