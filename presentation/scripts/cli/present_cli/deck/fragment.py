"""Builder fragments and their merge into a deck (task 0026).

A *fragment* is the hand-back of one builder working in a private workspace: slides.yaml entries
plus the files they need (`custom_<group>.py`, `data/`, `img/`). `plan()` decides, without
touching anything, what merging it into a deck's `src/` would do, or why it is refused; `apply()`
carries a plan out. Nothing here auto-resolves a conflict: any conflict is a named refusal and the
deck is left exactly as it was.

Fragment file (YAML)::

    replaces: [placeholder-a, placeholder-b]   # deck ids the fragment takes over (or `after: id`)
    src: repo/talk/modules/01-main/deck/src    # the builder's src dir, relative to this file
    entries: [ {id: ..., component: ...}, ... ] # in deck order

A bare list is also accepted (then `replaces`/`after` come from the command line). Merge rules:

- an entry whose id is in `replaces` takes that slide's place (in place);
- an entry with a new id is inserted where the first placeholder stood (or after `after`);
- placeholders in `replaces` that no entry names are removed;
- an entry whose id already exists in the deck and is not in `replaces` is a collision: refused;
- machine-local absolute paths in an entry or in a copied text file are refused.

This module imports no brand and no deck engine; it is safe in the CLI process.
"""

from __future__ import annotations

import filecmp
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from .. import formats

FROM_SRC = "from-src"
ID_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
# A path that only makes sense on one machine: a home or mount prefix, a drive letter, file://,
# `~/`, or a bare absolute path with no spaces and at least two segments.
LOCAL_PATH = re.compile(
    r"(/home/[\w.-]+/|/Users/[\w.-]+/|/root/|/tmp/|/var/tmp/|/mnt/|/media/|file://|~/|[A-Za-z]:\\)"
    r"|^/[\w.-]+/[\w./-]+$"
)
TEXT_SUFFIXES = {
    ".py",
    ".csv",
    ".json",
    ".yaml",
    ".yml",
    ".md",
    ".txt",
    ".tsv",
    ".toml",
}
TEXT_LIMIT = 5_000_000
SKIP_DIRS = {"__pycache__"}
SKIP_SUFFIXES = {".pyc", ".pyo"}


class MergeRefused(Exception):
    """A named refusal. `code` is stable; `problems` lists every offence found."""

    def __init__(
        self,
        code: str,
        message: str,
        problems: list[str] | None = None,
        next: str | None = None,
    ):
        super().__init__(message)
        self.code, self.message, self.problems, self.next = (
            code,
            message,
            problems or [],
            next,
        )


@dataclass
class Plan:
    slides: list[dict[str, Any]]  # the merged slides.yaml entries
    header: str  # leading comment block of the current slides.yaml, kept verbatim
    inserted: list[str] = field(default_factory=list)
    replaced: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    copies: list[tuple[Path, Path]] = field(
        default_factory=list
    )  # (from, to), files only
    groups: list[str] = field(default_factory=list)
    identical: list[Path] = field(
        default_factory=list
    )  # destinations already byte-identical: skipped

    def actions(self, deck_src: Path) -> list[dict[str, str]]:
        """Every file the merge looked at: `copy` or `identical-skip` (conflicts refuse the merge)."""
        rows = [{"file": str(t.relative_to(deck_src)), "action": "copy"} for _, t in self.copies]
        rows += [{"file": str(t.relative_to(deck_src)), "action": "identical-skip"} for t in self.identical]
        return sorted(rows, key=lambda r: r["file"])

    def summary(self) -> dict[str, Any]:
        return {
            "inserted": self.inserted,
            "replaced": self.replaced,
            "removed": self.removed,
            "groups": self.groups,
            "files": [str(t) for _, t in self.copies],
        }


# --------------------------------------------------------------------------- reading


def load_fragment(path: Path) -> dict[str, Any]:
    """The fragment as a mapping {entries, replaces, after, src}; a bare list is accepted."""
    try:
        raw = formats.loads_yaml(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise MergeRefused("fragment_unreadable", f"{path}: {exc}") from exc
    if isinstance(raw, list):
        raw = {"entries": raw}
    ents = raw.get("entries") if isinstance(raw, dict) else None
    if not (ents == FROM_SRC or (isinstance(ents, list) and ents)):
        raise MergeRefused(
            "fragment_invalid",
            f"{path.name}: expected a list of slide entries (or a mapping with `entries:` a list "
            f"or `{FROM_SRC}`).",
        )
    if isinstance(ents, list):
        bad = [i for i, e in enumerate(ents) if not isinstance(e, dict) or "id" not in e]
        if bad:
            raise MergeRefused("fragment_invalid", f"{path.name}: entries {bad} are not mappings with an `id`.")
    repl = raw.get("replaces") or []
    if isinstance(repl, str):
        repl = [repl]
    return {
        "entries": ents,
        "context": [str(x) for x in (raw.get("context") or [])],
        "replaces": [str(x) for x in repl],
        "after": raw.get("after"),
        "src": raw.get("src"),
    }


def resolve_entries(frag: dict[str, Any], builder_src: Path) -> dict[str, Any]:
    """Expand `entries: from-src` to the builder's own slides.yaml entries, minus the `context:`
    ids (the slides a workspace keeps only so its preview builds, such as the title slide). One
    source of truth: the builder edits slides.yaml and the fragment cannot drift from it."""
    if frag["entries"] != FROM_SRC:
        return frag
    sy = builder_src / "slides.yaml"
    if not sy.is_file():
        raise MergeRefused("fragment_invalid", f"`entries: {FROM_SRC}` but {sy} does not exist.")
    ents, _ = read_slides(sy)
    drop = set(frag.get("context") or [])
    ents = [e for e in ents if str(e.get("id")) not in drop]
    if not ents:
        raise MergeRefused("fragment_invalid", "the builder's slides.yaml holds no slides beyond `context:`.")
    return {**frag, "entries": ents}


def read_slides(slides_yaml: Path) -> tuple[list[dict[str, Any]], str]:
    """(entries, leading comment block) of a slides.yaml."""
    text = slides_yaml.read_text(encoding="utf-8")
    header: list[str] = []
    for line in text.split("\n"):
        if line.startswith("#"):
            header.append(line)
        else:
            break
    return (formats.loads_yaml(text) or []), "\n".join(header)


def dump_slides(slides: list[dict[str, Any]], header: str) -> str:
    """YAML with aliases off (no `&id001` anchors that collide across merges) and key order kept."""

    class NoAlias(yaml.SafeDumper):
        def ignore_aliases(self, data: Any) -> bool:  # noqa: ARG002
            return True

    body = yaml.dump(
        slides, Dumper=NoAlias, sort_keys=False, allow_unicode=True, width=100
    )
    return (header + "\n" if header else "") + body


# --------------------------------------------------------------------------- checks


def local_paths(value: Any, where: str = "") -> list[str]:
    """Every string in `value` that names a machine-local absolute path, as `where: string`."""
    found: list[str] = []
    if isinstance(value, str):
        if re.match(r"^[a-z][a-z0-9+.-]*://", value) and not value.startswith("file://"):
            return []  # a web address, never a local path
        if LOCAL_PATH.search(value):
            found.append(f"{where}: {value[:80]}")
    elif isinstance(value, dict):
        for k, v in value.items():
            found += local_paths(v, f"{where}.{k}" if where else str(k))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            found += local_paths(v, f"{where}[{i}]")
    return found


def _is_text(p: Path) -> bool:
    return p.suffix.lower() in TEXT_SUFFIXES and p.stat().st_size <= TEXT_LIMIT


HOME_IN_TEXT = re.compile(r"/home/[\w.-]+/|/Users/[\w.-]+/|file://|[A-Za-z]:\\\\")


def file_local_paths(p: Path) -> list[str]:
    try:
        text = p.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        if HOME_IN_TEXT.search(line):
            out.append(f"{p.name}:{n}: {line.strip()[:80]}")
    return out


def _group_of(entry: dict[str, Any]) -> str | None:
    g = (entry.get("with") or {}).get("group")
    return g if entry.get("component") == "custom" and g else None


def _walk(root: Path):
    if root.is_dir():
        for p in sorted(root.rglob("*")):
            if (
                p.is_file()
                and p.suffix not in SKIP_SUFFIXES
                and not (set(p.relative_to(root).parts) & SKIP_DIRS)
            ):
                yield p


# --------------------------------------------------------------------------- plan


def plan(
    deck_src: Path,
    frag: dict[str, Any],
    builder_src: Path,
    *,
    replaces: list[str] | None = None,
    after: str | None = None,
    validate=None,
) -> Plan:
    """What merging `frag` (with files from `builder_src`) into `deck_src` would do, or raise
    MergeRefused. `validate(slides) -> list[str]` is the schema check, run on the merged result."""
    entries = frag["entries"]
    replaces = list(dict.fromkeys((replaces or []) + frag["replaces"]))
    after = after or frag.get("after")
    slides, header = read_slides(deck_src / "slides.yaml")
    deck_ids = [s["id"] for s in slides]
    problems: list[str] = []

    ids = [str(e["id"]) for e in entries]
    problems += [
        f"id {i!r} appears twice in the fragment"
        for i in dict.fromkeys(ids)
        if ids.count(i) > 1
    ]
    if problems:
        raise MergeRefused(
            "fragment_duplicate_id", "the fragment repeats a slide id.", problems
        )
    bad_ids = [i for i in ids if not ID_RE.match(i)]
    if bad_ids:
        raise MergeRefused(
            "fragment_invalid",
            "slide ids are kebab-case.",
            [f"bad id {i!r}" for i in bad_ids],
        )

    missing = [r for r in replaces if r not in deck_ids]
    if missing:
        raise MergeRefused(
            "placeholder_missing",
            "the deck has no slide with the id(s) the fragment replaces (already merged, or a typo?).",
            [f"no slide {r!r} in slides.yaml" for r in missing],
        )
    if after is not None and after not in deck_ids:
        raise MergeRefused(
            "placeholder_missing", f"`after: {after}` is not a slide in the deck."
        )
    collisions = [i for i in ids if i in deck_ids and i not in replaces]
    if collisions:
        raise MergeRefused(
            "id_collision",
            "fragment ids already exist in the deck and are not listed in `replaces`.",
            [
                f"slide {i!r} exists; list it under `replaces:` to overwrite it"
                for i in collisions
            ],
            next="rename the fragment's slide, or list the id under `replaces:` if it should take that slide's place",
        )
    new_ids = [i for i in ids if i not in deck_ids]
    if new_ids and not replaces and after is None:
        raise MergeRefused(
            "no_anchor",
            "the fragment adds new slide ids but says where: set `replaces:` (placeholder ids) or `after:`.",
            [f"new: {', '.join(new_ids)}"],
        )

    for e in entries:
        problems += local_paths(e, str(e["id"]))
    if problems:
        raise MergeRefused(
            "machine_local_path",
            "the fragment holds machine-local absolute paths; use repository- or src-relative paths "
            "(data/..., img/...) or a source URL.",
            problems,
        )

    by_id = {str(e["id"]): e for e in entries}
    anchor = replaces[0] if replaces else after
    out: list[dict[str, Any]] = []
    removed: list[str] = []
    replaced: list[str] = []
    for s in slides:
        sid = s["id"]
        if sid in by_id:
            out.append(by_id[sid])
            replaced.append(sid)
        elif sid in replaces:
            removed.append(sid)
        else:
            out.append(s)
        if sid == anchor:  # new entries go where the first placeholder stood (or after `after`)
            out.extend(by_id[i] for i in new_ids)

    # --- files
    owned_groups = {g for e in entries if (g := _group_of(e))}
    deck_groups_elsewhere = {
        g for s in out if str(s["id"]) not in by_id and (g := _group_of(s))
    }
    copies: list[tuple[Path, Path]] = []
    file_problems: list[str] = []
    conflicts: list[str] = []
    identical: list[Path] = []
    for g in sorted(owned_groups):
        mod = builder_src / f"custom_{g}.py"
        if not mod.is_file():
            file_problems.append(
                f"entries use custom group {g!r} but {mod.name} is not in the builder's src"
            )
    for p in builder_src.glob("custom_*.py"):
        g = p.stem[len("custom_") :]
        dst = deck_src / p.name
        if dst.is_file() and filecmp.cmp(p, dst, shallow=False):
            identical.append(dst)
            continue
        if dst.is_file() and g in deck_groups_elsewhere:
            conflicts.append(
                f"{p.name} differs and other deck slides still use group {g!r}"
            )
            continue
        if g not in owned_groups and dst.is_file():
            conflicts.append(
                f"{p.name} differs but the fragment has no slide in group {g!r}"
            )
            continue
        copies.append((p, dst))
    for sub in ("data", "img"):
        for p in _walk(builder_src / sub):
            rel = p.relative_to(builder_src)
            dst = deck_src / rel
            if dst.is_file() and filecmp.cmp(p, dst, shallow=False):
                identical.append(dst)
                continue
            if dst.is_file() and rel.parts[1:2] and rel.parts[1] not in owned_groups:
                conflicts.append(
                    f"{rel.as_posix()} differs from the deck's and is not in a group the fragment owns"
                )
                continue
            copies.append((p, dst))
    for p, _ in copies:
        if _is_text(p):
            file_problems_local = file_local_paths(p)
            if file_problems_local:
                problems += file_problems_local
    if problems:
        raise MergeRefused(
            "machine_local_path",
            "files to copy hold machine-local absolute paths (provenance comments included).",
            problems[:20],
        )
    if file_problems:
        raise MergeRefused(
            "custom_missing", "the fragment's files are incomplete.", file_problems
        )
    if conflicts:
        raise MergeRefused(
            "file_conflict",
            "files in the builder's src differ from the deck's; not overwritten.",
            conflicts,
        )
    if validate is not None:
        errs = validate(out)
        if errs:
            raise MergeRefused(
                "slides_invalid", "the merged slides.yaml does not validate.", errs[:20]
            )
    return Plan(
        slides=out,
        header=header,
        inserted=[i for i in new_ids],
        replaced=replaced,
        removed=removed,
        copies=copies,
        groups=sorted(owned_groups),
        identical=identical,
    )


# --------------------------------------------------------------------------- apply


def apply(deck_src: Path, p: Plan) -> None:
    """Carry out a plan: copy the files, then replace slides.yaml (atomically)."""
    for src, dst in p.copies:
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dst)
    text = dump_slides(p.slides, p.header)
    with tempfile.NamedTemporaryFile(
        "w",
        encoding="utf-8",
        dir=deck_src,
        prefix=".slides-",
        suffix=".yaml",
        delete=False,
    ) as fh:
        fh.write(text)
        tmp = Path(fh.name)
    tmp.replace(deck_src / "slides.yaml")
