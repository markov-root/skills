"""Builder workspaces (task 0027): private, trimmed copies a builder previews and hands back from.

Layout under `<root>/<name>/` (root: `$PRESENT_WORKSPACES`, default `~/.cache/present/workspaces`,
never `/tmp`)::

    .present-workspace.json   marker: what created it (nonce, ref, group, ids, origin)
    BRIEF.md                  the generated brief, with its boundaries block
    fragment.yaml             the hand-back (merged by `present deck merge`)
    repo/                     a one-talk mini repository: presentations.toml, the brand (a
                              symlink, read-only reference), the talk's metadata, the deck's src
                              trimmed to the context slide(s) and the group's slides
    preview/                  where the builder's `--dry-run --out` previews go

`$root/.index.json` lists every workspace `present` created, with its nonce. `inventory()` is
what the disk says (index and a scan of the root), so it cannot claim a workspace that is gone
or hide one that is there; `remove()` deletes only a registered folder whose marker and nonce match.

No brand or deck-engine imports: safe in the CLI process.
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import secrets
import shutil
from pathlib import Path
from typing import Any

import yaml

from . import fragment as fr

MARKER = ".present-workspace.json"
INDEX = ".index.json"
SKIP_SRC = {"slides.yaml", "parked.yaml", "imported.pptx", "__pycache__"}


class WorkspaceError(Exception):
    def __init__(self, code: str, message: str, next: str | None = None):
        super().__init__(message)
        self.code, self.message, self.next = code, message, next


def root() -> Path:
    env = os.environ.get("PRESENT_WORKSPACES")
    return Path(env).expanduser() if env else Path.home() / ".cache" / "present" / "workspaces"


def now() -> _dt.datetime:
    return _dt.datetime.now(_dt.timezone.utc)


# --------------------------------------------------------------------------- index


def _index_path() -> Path:
    return root() / INDEX


def read_index() -> list[dict[str, Any]]:
    p = _index_path()
    if not p.is_file():
        return []
    try:
        return list(json.loads(p.read_text())["workspaces"])
    except (OSError, ValueError, KeyError):
        return []


def write_index(rows: list[dict[str, Any]]) -> None:
    root().mkdir(parents=True, exist_ok=True)
    tmp = _index_path().with_suffix(".tmp")
    tmp.write_text(json.dumps({"schema": 1, "workspaces": rows}, indent=2) + "\n")
    tmp.replace(_index_path())


def read_marker(ws: Path) -> dict[str, Any] | None:
    try:
        return json.loads((ws / MARKER).read_text())
    except (OSError, ValueError):
        return None


# --------------------------------------------------------------------------- measuring


def disk_bytes(path: Path) -> int:
    """Bytes under `path`, never following symlinks (a workspace's brand link is not its weight)."""
    total = 0
    for dirpath, dirnames, filenames in os.walk(path, followlinks=False):
        for name in (*filenames, *dirnames):
            try:
                st = os.lstat(os.path.join(dirpath, name))
            except OSError:
                continue
            if not os.path.isdir(os.path.join(dirpath, name)) or os.path.islink(os.path.join(dirpath, name)):
                total += st.st_size
    return total


def inventory() -> list[dict[str, Any]]:
    """Every workspace the disk and the index know about, each with its state:
    ok | missing (indexed, gone) | marker_mismatch | unregistered (marked, not in the index) |
    foreign (an unmarked folder in the root; reported, never touched)."""
    rows: list[dict[str, Any]] = []
    seen: set[Path] = set()
    for e in read_index():
        ws = Path(e["path"])
        seen.add(ws.resolve() if ws.exists() else ws)
        row: dict[str, Any] = {"name": e.get("name", ws.name), "path": str(ws), "group": e.get("group"),
                               "ref": e.get("ref"), "created": e.get("created")}
        marker = read_marker(ws) if ws.is_dir() and not ws.is_symlink() else None
        if not ws.exists():
            row.update(state="missing", bytes=0)
        elif marker is None or marker.get("nonce") != e.get("nonce"):
            row.update(state="marker_mismatch", bytes=disk_bytes(ws))
        else:
            row.update(state="ok", bytes=disk_bytes(ws))
        rows.append(row)
    r = root()
    if r.is_dir():
        for d in sorted(r.iterdir()):
            if not d.is_dir() or d.is_symlink() or d.resolve() in seen:
                continue
            marker = read_marker(d)
            rows.append({
                "name": d.name, "path": str(d),
                "group": (marker or {}).get("group"), "ref": (marker or {}).get("ref"),
                "created": (marker or {}).get("created"),
                "state": "unregistered" if marker else "foreign", "bytes": disk_bytes(d),
            })
    for row in rows:
        c = row.get("created")
        row["age_days"] = round((now() - _dt.datetime.fromisoformat(c)).total_seconds() / 86400, 1) if c else None
    return rows


def remove(row: dict[str, Any]) -> None:
    """Delete one registered, verified workspace; refuse anything else."""
    ws = Path(row["path"])
    entry = next((e for e in read_index() if e["path"] == row["path"]), None)
    marker = read_marker(ws)
    if row.get("state") != "ok" or entry is None or marker is None or marker.get("nonce") != entry.get("nonce"):
        raise WorkspaceError("not_ours", f"{ws} is not a workspace `present` created; left alone.")
    if ws.is_symlink() or not ws.is_dir():
        raise WorkspaceError("not_ours", f"{ws} is not a plain directory; left alone.")
    shutil.rmtree(ws)  # symlinks inside (the brand link) are removed, never followed


def prune_index(drop_paths: set[str]) -> None:
    write_index([e for e in read_index() if e["path"] not in drop_paths])


# --------------------------------------------------------------------------- creating


def human(n: int) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB"):
        if size < 1024:
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def select_slides(slides: list[dict[str, Any]], group: str, ids: list[str]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(selected, context): the group's slides (and any named ids), and the title slide kept so
    the preview deck builds like a deck."""
    want = set(ids)
    selected = [s for s in slides if (s.get("with") or {}).get("group") == group or s["id"] in want]
    missing = want - {s["id"] for s in slides}
    if missing:
        raise WorkspaceError("slide_not_found", f"no slide(s) {', '.join(sorted(missing))} in slides.yaml.")
    if not selected:
        raise WorkspaceError(
            "group_empty",
            f"no slide in slides.yaml has `with.group: {group}` (and no --ids given).",
            next="check the group name, or pass --ids <id,id>",
        )
    sel_ids = {s["id"] for s in selected}
    first = slides[0] if slides else None
    context = [first] if first and first.get("component") == "title_slide" and first["id"] not in sel_ids else []
    return selected, context


def copy_talk_context(talk: Path, dest: Path) -> list[str]:
    """Copy the talk's `docs/` (the outline) and `research/claims.md` into the workspace's mini
    repo as read-only context (F6). They are never merged back: `deck merge` reads only `src/`.
    Returns the copied paths relative to the talk."""
    copied: list[str] = []
    docs = talk / "docs"
    if docs.is_dir():
        shutil.copytree(docs, dest / "docs", ignore=shutil.ignore_patterns("__pycache__"))
    claims = talk / "research" / "claims.md"
    if claims.is_file():
        (dest / "research").mkdir(parents=True, exist_ok=True)
        shutil.copy2(claims, dest / "research" / "claims.md")
    for base in (dest / "docs", dest / "research"):
        for p in sorted(base.rglob("*")) if base.is_dir() else []:
            if p.is_file():
                p.chmod(0o444)
                copied.append(p.relative_to(dest).as_posix())
    return copied


def context_note(talk_name: str, files: list[str]) -> str:
    if not files:
        return "none: this talk has no `docs/` or `research/claims.md` to copy."
    return (
        f"the talk's outline and claims ledger are copied under `{talk_name}/` in your repo "
        "(`docs/`, `research/claims.md`). They are read-only context for what to build and which figures are "
        "verified; they are never merged back, so a change there is lost. Copied: "
        + ", ".join(f"`{f}`" for f in files[:12])
        + (f" and {len(files) - 12} more" if len(files) > 12 else "")
        + "."
    )


def build(*, ws: Path, repo_root: Path, manifest: dict[str, Any], talk: Path, module: str, art: Path,
          ref: str, group: str, selected: list[dict[str, Any]], context: list[dict[str, Any]],
          present_bin: str, schemas_dir: str, extra: str, template: Path) -> dict[str, Any]:
    """Create the workspace folder tree (the caller has checked it does not exist)."""
    nonce = secrets.token_hex(8)
    created = now().isoformat(timespec="seconds")
    ws.mkdir(parents=True)
    try:
        mini = ws / "repo"
        deck_rel = Path(talk.name) / "modules" / module / "deck"
        src = mini / deck_rel / "src"
        src.mkdir(parents=True)
        (ws / "preview").mkdir()
        shutil.copy2(repo_root / "presentations.toml", mini / "presentations.toml")
        tokens = (manifest.get("brand") or {}).get("tokens")
        if tokens:  # the brand is read-only reference: files copied, folders linked, templates left out
            brand_dir = (repo_root / tokens).parent
            dest = mini / brand_dir.relative_to(repo_root)
            dest.mkdir(parents=True)
            for child in sorted(brand_dir.iterdir()):
                if child.name == "templates":
                    continue
                if child.is_dir():  # a link keeps the copy small; rel() paths stay inside the mini repo
                    (dest / child.name).symlink_to(child.resolve(), target_is_directory=True)
                else:
                    shutil.copy2(child, dest / child.name)
        (mini / talk.name / "audience").mkdir(parents=True)
        shutil.copy2(talk / "audience" / "talk.yaml", mini / talk.name / "audience" / "talk.yaml")
        context_files = copy_talk_context(talk, mini / talk.name)
        dm = yaml.safe_load((art / "deck.yaml").read_text(encoding="utf-8")) or {}
        dm["script"] = "none"  # notes come from the script; a preview needs none
        if dm.get("visuals"):  # visual pins resolve inside the talk: link its visuals read-only
            vis = talk / "visuals"
            if vis.is_dir():
                (mini / talk.name / "visuals").symlink_to(vis.resolve(), target_is_directory=True)
        (mini / deck_rel / "deck.yaml").write_text(yaml.safe_dump(dm, sort_keys=False), encoding="utf-8")
        lib = repo_root / str((manifest.get("library") or {}).get("root", "library"))
        if lib.is_dir() and (any("use" in s for s in (*selected, *context)) or dm.get("library")):
            shutil.copytree(lib, mini / lib.relative_to(repo_root))
        # src: the dispatcher, the group's module, its data and images
        s_art = art / "src"
        if (s_art / "custom.py").is_file():
            shutil.copy2(s_art / "custom.py", src / "custom.py")
        if (s_art / f"custom_{group}.py").is_file():
            shutil.copy2(s_art / f"custom_{group}.py", src / f"custom_{group}.py")
        for sub in ("data", "img"):
            d = s_art / sub
            if not d.is_dir():
                continue
            (src / sub).mkdir()
            for p in d.iterdir():
                if p.name in SKIP_SRC:
                    continue
                if p.is_file():
                    shutil.copy2(p, src / sub / p.name)
                elif p.name == group:
                    shutil.copytree(p, src / sub / p.name, ignore=shutil.ignore_patterns("__pycache__"))
        _, header = fr.read_slides(s_art / "slides.yaml")
        trimmed = [*context, *selected]
        (src / "slides.yaml").write_text(fr.dump_slides(trimmed, header), encoding="utf-8")
        ids = [s["id"] for s in selected]
        ctx_ids = [s["id"] for s in context]
        rel_src = (Path("repo") / deck_rel / "src").as_posix()
        frag_text = (
            f"# Hand-back for {ref}, group {group}. `entries: from-src` takes every entry of\n"
            f"# {rel_src}/slides.yaml except the `context` slides, so edit slides.yaml, not this list.\n"
            "# `replaces` names the placeholder ids this fragment takes over in the real deck;\n"
            "# new ids are inserted where the first one stood.\n"
            + yaml.safe_dump(
                {"replaces": ids, "src": rel_src, "context": ctx_ids, "entries": fr.FROM_SRC},
                sort_keys=False,
            )
        )
        (ws / "fragment.yaml").write_text(frag_text, encoding="utf-8")
        brief = template.read_text(encoding="utf-8")
        for k, v in {
            "group": group, "ref": ref, "ws": str(ws), "repo": str(mini),
            "src": str(src), "ids": ", ".join(ids), "only": ",".join(ids) or f"group:{group}",
            "context": ", ".join(ctx_ids) or "none", "present": present_bin, "schemas": schemas_dir,
            "talk_context": context_note(talk.name, context_files),
            "extra": ("\n" + extra.strip() + "\n") if extra.strip() else "",
        }.items():
            brief = brief.replace("{{" + k + "}}", v)
        (ws / "BRIEF.md").write_text(brief, encoding="utf-8")
        marker = {"schema": 1, "created_by": "present deck workspace", "nonce": nonce, "created": created,
                  "ref": ref, "group": group, "ids": ids, "context": ctx_ids, "origin": str(repo_root)}
        (ws / MARKER).write_text(json.dumps(marker, indent=2) + "\n")
        write_index([*read_index(), {"name": ws.name, "path": str(ws), "nonce": nonce, "created": created,
                                     "ref": ref, "group": group}])
    except BaseException:
        shutil.rmtree(ws, ignore_errors=True)  # a half-made workspace is never left behind
        raise
    return {"path": str(ws), "ids": ids, "context": ctx_ids, "brief": str(ws / "BRIEF.md"),
            "fragment": str(ws / "fragment.yaml"), "bytes": disk_bytes(ws), "nonce": nonce}
