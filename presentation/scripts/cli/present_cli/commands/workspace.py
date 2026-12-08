"""`present workspace new|list|clean`: private builder workspaces (task 0027).

A workspace is a trimmed private copy of one deck, a starter `fragment.yaml` and a generated
brief, so a fresh builder agent goes from one command to a previewing builder; `present deck
merge` takes its hand-back. The mechanics live in `deck/workspace.py`.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from .. import SKILL_ROOT
from ..console import Effects, Result, leaf
from ..context import require_artifact, require_repo
from ..deck import fragment as fr
from ..deck import workspace as wsm

TEMPLATE = SKILL_ROOT / "assets" / "templates" / "builder-brief.md"
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def _configure_new(p):
    p.add_argument("ref", nargs="?", help="<talk>/<module>; default from the working directory")
    p.add_argument("--group", required=True, help="the custom group (`with.group`) this builder owns")
    p.add_argument("--ids", help="extra slide ids to include (comma-separated)")
    p.add_argument("--name", help="workspace folder name (default <talk>-<module>-<group>)")
    p.add_argument("--out", type=Path, help="workspace folder (default: under ~/.cache/present/workspaces/)")
    p.add_argument("--brief-extra", type=Path, help="a text file appended to the brief (talk-specific rules)")
    p.add_argument("--dry-run", action="store_true", help="say what would be created; write nothing")


@leaf(
    "workspace",
    "new",
    summary="create a private builder workspace: trimmed deck copy, starter fragment.yaml, brief",
    task="0027",
    configure=_configure_new,
    effects=Effects(
        writes=True,
        description="Creates one folder under ~/.cache/present/workspaces/ (or --out) and registers it; "
        "never writes inside the repository or /tmp. --dry-run writes nothing.",
    ),
)
def workspace_new(ns, res: Result) -> Result:
    repo = require_repo(res)
    if repo is None:
        return res
    art = require_artifact(res, repo, ns.ref, "deck")
    if art is None:
        return res
    talk, module = art.parent.parent.parent, art.parent.name
    ref = f"{talk.name}/{module}"
    if not (talk / "audience" / "talk.yaml").is_file():
        return res.error("talk_legacy", f"{talk.name} is not a standard-1 talk.", repairable=False)
    sy = art / "src" / "slides.yaml"
    if not sy.is_file():
        return res.error("src_missing", f"{repo.rel(sy)} does not exist (a build.py deck has no slides to split).",
                         repairable=True)
    name = ns.name or f"{talk.name}-{module}-{ns.group}"
    if not NAME_RE.match(name):
        return res.error("usage", f"workspace name {name!r} must be letters, digits, '.', '_' or '-'.", repairable=True)
    if ns.out is not None:
        ws = ns.out.expanduser().resolve()
        if ws == repo.root.resolve() or repo.root.resolve() in ws.parents:
            return res.error("workspace_inside_repository", f"{ws} is inside the repository.", repairable=True)
        tmp = {Path("/tmp").resolve(), Path("/var/tmp").resolve()}
        if any(t == ws or t in ws.parents for t in tmp):
            return res.error("workspace_in_tmp", f"{ws} is under /tmp; workspaces are never kept there.",
                             repairable=True, next="omit --out, or pass a folder under $HOME")
    else:
        ws = (wsm.root() / name).resolve()
    if ws.exists():
        return res.error("workspace_exists", f"{ws} already exists.", repairable=True,
                         next="present workspace clean " + ws.name + "  (or pass --name)")
    slides, _ = fr.read_slides(sy)
    try:
        selected, context = wsm.select_slides(
            slides, ns.group, [x.strip() for x in (ns.ids or "").split(",") if x.strip()]
        )
    except wsm.WorkspaceError as exc:
        return res.error(exc.code, exc.message, repairable=True, next=exc.next)
    ids = [s["id"] for s in selected]
    res.data = {"workspace": str(ws), "ref": ref, "group": ns.group, "ids": ids,
                "context": [s["id"] for s in context], "dry_run": ns.dry_run}
    if ns.dry_run:
        res.text.append(f"would create {ws}: {len(selected)} slide(s) ({', '.join(ids)}) of group {ns.group!r}")
        return res
    extra = ns.brief_extra.read_text(encoding="utf-8") if ns.brief_extra else ""
    try:
        made = wsm.build(
            ws=ws, repo_root=repo.root, manifest=repo.manifest, talk=talk, module=module, art=art, ref=ref,
            group=ns.group, selected=selected, context=context,
            present_bin=str(SKILL_ROOT / "scripts" / "present"), schemas_dir=str(SKILL_ROOT / "assets" / "schemas" / "components"),
            extra=extra, template=TEMPLATE,
        )
    except OSError as exc:
        return res.error("workspace_failed", f"{type(exc).__name__}: {exc}", repairable=False)
    res.data.update(made)
    res.text.append(f"created {ws} ({wsm.human(made['bytes'])}): {len(selected)} slide(s) of group {ns.group!r}")
    res.text.append(f"brief: {made['brief']}")
    res.text.append(
        f"preview: cd {ws}/repo && {SKILL_ROOT / 'scripts' / 'present'} deck build {ref} --dry-run "
        f"--only {','.join(ids)} --out {ws}/preview"
    )
    return res


# --------------------------------------------------------------------------- list


@leaf(
    "workspace",
    "list",
    summary="list the builder workspaces on disk: path, group, size, age, state",
    task="0027",
    configure=lambda p: None,
    effects=Effects(description="Reads the workspace root and its index; measures disk. Writes nothing."),
)
def workspace_list(ns, res: Result) -> Result:
    rows = wsm.inventory()
    total = sum(r["bytes"] for r in rows)
    res.data = {"root": str(wsm.root()), "workspaces": rows, "bytes": total}
    if not rows:
        res.text.append(f"no workspaces under {wsm.root()}")
        return res
    for r in rows:
        age = f"{r['age_days']}d" if r["age_days"] is not None else "-"
        res.text.append(
            f"  {r['name']:<40} {r['state']:<14} {str(r.get('group') or '-'):<14} "
            f"{wsm.human(r['bytes']):>9} {age:>6}  {r['path']}"
        )
    res.text.append(f"{len(rows)} folder(s), {wsm.human(total)} under {wsm.root()}")
    odd = [r for r in rows if r["state"] in ("missing", "marker_mismatch", "unregistered", "foreign")]
    for r in odd:
        res.warn(f"workspace_{r['state']}", f"{r['path']}: {r['state']}; `clean` leaves it alone"
                 + (" (index entry is pruned)" if r["state"] == "missing" else ""), repairable=False)
    return res


# --------------------------------------------------------------------------- clean


def _configure_clean(p):
    p.add_argument("names", nargs="*", help="workspace names or paths to remove")
    p.add_argument("--all", action="store_true", help="every workspace present created")
    p.add_argument("--older-than", type=float, metavar="DAYS", help="only those at least this old")
    p.add_argument("--dry-run", action="store_true", help="name what would be removed; delete nothing")


@leaf(
    "workspace",
    "clean",
    summary="remove builder workspaces present created (never anything else)",
    task="0027",
    configure=_configure_clean,
    effects=Effects(
        writes=True,
        description="Deletes whole workspace folders that `present workspace new` created and "
        "registered, after checking their marker; prunes index entries for folders already gone. "
        "Folders without a matching marker are never touched. --dry-run deletes nothing.",
    ),
)
def workspace_clean(ns, res: Result) -> Result:
    if not ns.names and not ns.all:
        return res.error("usage", "name the workspace(s) to remove, or pass --all.", repairable=True,
                         next="present workspace list")
    rows = wsm.inventory()
    want = {os.path.abspath(n) for n in ns.names} | set(ns.names)
    picked, skipped, gone = [], [], []
    for r in rows:
        chosen = ns.all or r["name"] in want or r["path"] in want or os.path.abspath(r["path"]) in want
        if not chosen:
            continue
        if ns.older_than is not None and (r["age_days"] is None or r["age_days"] < ns.older_than):
            continue
        if r["state"] == "ok":
            picked.append(r)
        elif r["state"] == "missing":
            gone.append(r)
        else:
            skipped.append(r)
    named = {r["name"] for r in rows} | {r["path"] for r in rows} | {os.path.abspath(r["path"]) for r in rows}
    unknown = [n for n in ns.names if n not in named and os.path.abspath(n) not in named]
    for n in unknown:
        res.warn("workspace_unknown", f"{n}: not a workspace present created; left alone.", repairable=False)
    for r in skipped:
        res.warn("workspace_not_ours", f"{r['path']}: {r['state']}; left alone.", repairable=False)
    freed = sum(r["bytes"] for r in picked)
    res.data = {"dry_run": ns.dry_run, "removed": [r["path"] for r in picked],
                "pruned": [r["path"] for r in gone], "skipped": [r["path"] for r in skipped],
                "bytes": freed}
    verb = "would remove" if ns.dry_run else "removed"
    for r in picked:
        res.text.append(f"  {verb} {r['path']} ({wsm.human(r['bytes'])})")
    if not ns.dry_run:
        for r in picked:
            try:
                wsm.remove(r)
            except wsm.WorkspaceError as exc:
                res.warn(exc.code, exc.message, repairable=False)
                res.data["removed"].remove(r["path"])
        wsm.prune_index({r["path"] for r in picked} | {r["path"] for r in gone})
    res.text.append(f"{verb} {len(picked)} workspace(s), {wsm.human(freed)}")
    return res
