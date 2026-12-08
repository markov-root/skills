"""`present deck merge <fragment.yaml>`: merge a builder's fragment into a deck (task 0026).

Replaces the pilot's hand-written merge scripts. The rules, and every refusal, live in
`deck/fragment.py`; this module is the command around them.
"""

from __future__ import annotations

import json
from pathlib import Path

from ..console import Effects, Result, leaf
from ..context import require_artifact, require_repo
from ..deck import fragment as fr
from .deck import component_errors

MARKER = ".present-workspace.json"


def in_workspace(path: Path) -> Path | None:
    """The workspace folder (holding the marker) that contains `path`, if any."""
    for cand in (path.resolve(), *path.resolve().parents):
        if (cand / MARKER).is_file():
            return cand
    return None


def _configure(p):
    p.add_argument("fragment", type=Path, help="the builder's fragment.yaml")
    p.add_argument(
        "--into",
        metavar="REF",
        help="the deck to merge into (<talk>/<module>); default: the workspace's origin, "
        "else the working directory's deck",
    )
    p.add_argument("--src", type=Path, help="the builder's deck src dir (default: `src:` in the fragment, else beside it)")
    p.add_argument("--replaces", help="comma-separated placeholder ids the fragment takes over")
    p.add_argument("--after", help="insert new slides after this id (when nothing is replaced)")
    p.add_argument("--dry-run", action="store_true", help="report what would change; write nothing")


@leaf(
    "deck",
    "merge",
    summary="merge a builder fragment (slides, custom module, data, images) into a deck",
    task="0026",
    configure=_configure,
    effects=Effects(
        writes=True,
        description="Rewrites the deck's src/slides.yaml (aliases off) and copies custom_<group>.py, "
        "data/ and img/ files from the builder's src. Refuses id collisions, missing placeholders and "
        "machine-local absolute paths, leaving the deck unchanged. --dry-run writes nothing.",
    ),
)
def deck_merge(ns, res: Result) -> Result:
    repo = require_repo(res)
    if repo is None:
        return res
    frag_path = ns.fragment.resolve()
    if not frag_path.is_file():
        return res.error("fragment_unreadable", f"{ns.fragment} does not exist.", repairable=True)
    ws = in_workspace(frag_path)
    ref = ns.into
    if ref is None and ws is not None:
        ref = json.loads((ws / MARKER).read_text()).get("ref")
    art = require_artifact(res, repo, ref, "deck")
    if art is None:
        return res
    if in_workspace(art) is not None:
        return res.error(
            "merge_into_workspace",
            f"{repo.rel_any(art)} is inside a builder workspace; merge into the real deck.",
            repairable=True,
            next="run `present deck merge` from the real repository, with --into <talk>/<module>",
        )
    src_dir = art / "src"
    try:
        frag = fr.load_fragment(frag_path)
        rel_src = ns.src or (Path(frag["src"]) if frag["src"] else None)
        if rel_src is not None and Path(rel_src).is_absolute() and not ns.src:
            raise fr.MergeRefused(
                "machine_local_path",
                "`src:` in a fragment must be relative to the fragment file.",
                [f"src: {rel_src}"],
            )
        builder_src = (
            Path(rel_src).resolve() if ns.src else (frag_path.parent / rel_src if rel_src else frag_path.parent / "src").resolve()
        )
        if not builder_src.is_dir():
            raise fr.MergeRefused("fragment_invalid", f"builder src {builder_src} is not a directory.")
        if not (src_dir / "slides.yaml").is_file():
            raise fr.MergeRefused("src_missing", f"{repo.rel_any(src_dir / 'slides.yaml')} does not exist.")
        frag = fr.resolve_entries(frag, builder_src)
        plan = fr.plan(
            src_dir,
            frag,
            builder_src,
            replaces=[x.strip() for x in (ns.replaces or "").split(",") if x.strip()],
            after=ns.after,
            validate=component_errors,
        )
    except fr.MergeRefused as exc:
        res.data = {"artifact": repo.rel_any(art), "problems": exc.problems}
        res.text += [f"  {p}" for p in exc.problems]
        return res.error(exc.code, exc.message, repairable=True, next=exc.next)
    res.data = {
        "artifact": repo.rel_any(art),
        "dry_run": ns.dry_run,
        "slides": len(plan.slides),
        **plan.summary(),
    }
    res.data["files"] = [str(t.relative_to(src_dir)) for _, t in plan.copies]
    res.data["file_actions"] = plan.actions(src_dir)
    verb = "would merge" if ns.dry_run else "merged"
    res.text.append(
        f"{verb} into {repo.rel_any(art)}: {len(plan.inserted)} new, {len(plan.replaced)} replaced in "
        f"place, {len(plan.removed)} placeholder(s) removed; {len(plan.copies)} file(s) copied."
    )
    for row in res.data["file_actions"]:
        res.text.append(f"  {row['action']:<14} {row['file']}")
    if not ns.dry_run:
        fr.apply(src_dir, plan)
    return res
