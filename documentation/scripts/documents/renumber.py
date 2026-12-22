"""Preview-first renumbering of one numbered record role (task 0026).

Moves legacy names (`task-0001-a.md`, `2026-01-05-a.md`) onto the `NNNN-slug.md` layout and,
with `retire`, removes records and closes the gap they leave. Every reference the move breaks is
rewritten in one pass: frontmatter ids (always quoted, so YAML never reads `0057` as octal),
`depends_on` lists, `role:NNNN` relationship targets, `Label NNNN` prose mentions, relative
links and their `[NNNN]` link texts. Only touched files get a new `updated` date. Code blocks are
never rewritten. Nothing is written until `apply_renumber`.
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote

from .authoring import _ROLE_LABELS
from .markdown import prose_text

_DATE_NAME = re.compile(r"^(\d{4}-\d{2}-\d{2})-(.+)$")
_INLINE_LINK = re.compile(r"\[([^\]\n]*)\]\(([^)\s]+)((?:\s+\"[^\"]*\")?)\)")
_REFERENCE_LINK = re.compile(r"^(\s{0,3}\[[^\]\n]+\]:\s*)(\S+)(.*)$")
_SCHEME = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")


@dataclass(frozen=True)
class Rename:
    old_path: str
    new_path: str
    old_id: str
    new_id: str


@dataclass(frozen=True)
class RenumberFinding:
    code: str
    severity: str
    path: str
    line: int
    message: str


@dataclass
class RenumberPlan:
    role: str
    folder: str
    renames: list[Rename] = field(default_factory=list)
    retired: list[Rename] = field(default_factory=list)
    edits: dict[str, tuple[str, str]] = field(default_factory=dict)
    changes: dict[str, list[str]] = field(default_factory=dict)
    findings: list[RenumberFinding] = field(default_factory=list)
    dependency_diff: list[dict[str, object]] = field(default_factory=list)

    @property
    def refused(self) -> bool:
        return any(item.severity == "error" for item in self.findings)


@dataclass(frozen=True)
class _Entry:
    path: Path
    old_id: str
    number: int | None
    date: str | None
    slug: str


def plan_renumber(
    root: Path,
    folder: Path,
    role: str,
    digits: int,
    markdown_paths: Iterable[str],
    *,
    retire: Sequence[str] = (),
    keep_prose: bool = False,
    index: str | None = None,
    today: str,
) -> RenumberPlan:
    """Compute every rename and edit for one role folder without writing anything."""
    root = root.resolve()
    folder = folder.resolve()
    if digits <= 0:
        raise ValueError(f"role {role!r} is unnumbered (id_prefix_digits 0); nothing to renumber")
    plan = RenumberPlan(role, folder.relative_to(root).as_posix())
    entries = _entries(root, folder, digits, index, plan)
    by_number: dict[int, list[_Entry]] = {}
    for entry in entries:
        if entry.number is not None:
            by_number.setdefault(entry.number, []).append(entry)
    for number, group in sorted(by_number.items()):
        if len(group) > 1:
            names = ", ".join(item.path.name for item in group)
            plan.findings.append(
                _error(
                    root,
                    group[1].path,
                    f"{len(group)} records claim number {number}: {names}",
                )
            )
    wanted = {_padded(item, digits) for item in retire}
    known = {item.old_id for item in entries} | {
        f"{item.number:0{digits}d}" for item in entries if item.number is not None
    }
    for identifier in sorted(wanted - known):
        plan.findings.append(
            RenumberFinding(
                "renumber.retire-unknown",
                "error",
                plan.folder,
                1,
                f"no {role} record has id {identifier} to retire",
            )
        )

    numbered = sorted(
        (item for item in entries if item.number is not None),
        key=lambda item: (item.number, item.path.name),
    )
    dated = sorted(
        (item for item in entries if item.number is None),
        key=lambda item: (item.date or "", item.path.name),
    )
    retired_numbers = sorted(
        item.number
        for item in numbered
        if item.number is not None and f"{item.number:0{digits}d}" in wanted
    )
    assignments: list[tuple[_Entry, int]] = []
    for item in numbered:
        assert item.number is not None
        shift = sum(1 for number in retired_numbers if number < item.number)
        assignments.append((item, item.number - shift))
    next_number = max((number for _item, number in assignments), default=0) + 1
    for item in dated:
        assignments.append((item, next_number))
        next_number += 1
    limit = 10**digits - 1
    for item, number in assignments:
        if number > limit:
            plan.findings.append(
                _error(root, item.path, f"number {number} exceeds {digits} digits")
            )
            return plan

    id_map: dict[str, str] = {}
    path_map: dict[Path, Path] = {}
    for item, number in assignments:
        new_id = f"{number:0{digits}d}"
        new_path = folder / f"{new_id}-{item.slug}.md"
        rename = Rename(
            item.path.relative_to(root).as_posix(),
            new_path.relative_to(root).as_posix(),
            item.old_id,
            new_id,
        )
        is_retired = item.number is not None and f"{item.number:0{digits}d}" in wanted
        if is_retired:
            plan.retired.append(rename)
            continue
        if new_id != item.old_id:
            id_map[item.old_id] = new_id
            if item.number is not None and f"{item.number:0{digits}d}" != item.old_id:
                id_map[f"{item.number:0{digits}d}"] = new_id
        if new_path != item.path:
            path_map[item.path] = new_path
            plan.renames.append(rename)
    if not plan.renames and not plan.retired:
        return plan
    _check_collisions(
        root,
        plan,
        path_map,
        {folder / Path(item.old_path).name for item in plan.retired},
    )
    retired_paths = {(root / item.old_path).resolve() for item in plan.retired}
    retired_ids = {item.old_id for item in plan.retired}
    label = _ROLE_LABELS.get(role, role)

    before_deps: dict[str, list[str]] = {}
    sources = sorted(set(markdown_paths) | {item.relative_to(root).as_posix() for item in path_map})
    for relative in sources:
        path = (root / relative).resolve()
        if not path.is_file() or path in retired_paths:
            continue
        original = path.read_text(encoding="utf-8")
        notes: list[str] = []
        text = _rewrite_links(
            root, path, original, path_map, retired_paths, folder, plan, notes, index
        )
        if path.parent == folder or path in path_map:
            deps = _frontmatter_depends(text)
            record_id = _frontmatter_id(text)
            if record_id is not None and deps:
                before_deps[record_id] = deps
        own = path.parent == folder
        new_id = next((r.new_id for r in plan.renames if (root / r.old_path) == path), None)
        text = _rewrite_identifiers(
            text,
            id_map,
            role,
            label,
            notes,
            own_record=own,
            record_new_id=new_id,
            keep_prose=keep_prose,
        )
        if path in path_map or (path.parent == folder and _frontmatter_id(original)):
            text = _quote_ids(text, notes)
        if text != original:
            text = _bump_updated(text, today)
            plan.edits[relative] = (original, text)
            plan.changes[relative] = notes
        for line_number, line in enumerate(prose_text(text).splitlines(), 1):
            for identifier in sorted(retired_ids):
                if re.search(
                    rf"\b(?:{re.escape(role)}:|{re.escape(label)}\s+){identifier}\b",
                    line,
                    re.IGNORECASE,
                ):
                    plan.findings.append(
                        RenumberFinding(
                            "renumber.reference-to-retired",
                            "warning",
                            relative,
                            line_number,
                            f"mentions retired {role} {identifier}; review this reference by hand",
                        )
                    )
    for record_id, deps in sorted(before_deps.items()):
        after_id = id_map.get(record_id, record_id)
        after = [id_map.get(dep, dep) for dep in deps]
        for dep in deps:
            if dep in retired_ids:
                plan.findings.append(
                    RenumberFinding(
                        "renumber.dependency-on-retired",
                        "warning",
                        plan.folder,
                        1,
                        f"{role} {record_id} depends on retired {role} {dep}",
                    )
                )
        if after_id != record_id or after != deps:
            plan.dependency_diff.append(
                {
                    "record_before": record_id,
                    "record_after": after_id,
                    "depends_on_before": deps,
                    "depends_on_after": after,
                }
            )
    return plan


def apply_renumber(root: Path, plan: RenumberPlan) -> None:
    """Write the planned edits, then move files through temporary names; refuse a refused plan."""
    if plan.refused:
        raise ValueError("renumber plan has errors; nothing was written")
    root = root.resolve()
    for relative, (before, after) in plan.edits.items():
        path = root / relative
        if path.read_text(encoding="utf-8") != before:
            raise ValueError(f"{relative} changed since the preview; rerun the preview")
    for item in plan.retired:
        _require_committed(root / item.old_path)
    for relative, (_before, after) in plan.edits.items():
        _atomic_write(root / relative, after)
    staged: list[tuple[Path, Path]] = []
    for rename in plan.renames:
        source = root / rename.old_path
        temporary = source.with_name(f".renumber-{os.getpid()}-{source.name}")
        os.replace(source, temporary)
        staged.append((temporary, root / rename.new_path))
    for item in plan.retired:
        (root / item.old_path).unlink()
    for temporary, target in staged:
        if target.exists():
            raise ValueError(
                f"{target} appeared during renumbering; staged copy kept at {temporary}"
            )
        os.replace(temporary, target)


def _entries(
    root: Path, folder: Path, digits: int, index: str | None, plan: RenumberPlan
) -> list[_Entry]:
    numbered = re.compile(rf"^(\d{{{digits}}})-(.+)$")
    prefixed = re.compile(rf"^[A-Za-z][A-Za-z0-9_]*-(\d{{{digits}}})-(.+)$")
    index_path = (root / index).resolve() if index else None
    entries: list[_Entry] = []
    for path in sorted(folder.glob("*.md")):
        if path.name.casefold() == "readme.md" or path.resolve() == index_path:
            continue
        stem = path.stem
        frontmatter_id = _frontmatter_id(path.read_text(encoding="utf-8"))
        date = _DATE_NAME.match(stem)
        if date:
            entries.append(_Entry(path, frontmatter_id or stem, None, date.group(1), date.group(2)))
            continue
        match = numbered.match(stem) or prefixed.match(stem)
        if match:
            number = int(match.group(1))
            entries.append(
                _Entry(path, frontmatter_id or match.group(1), number, None, match.group(2))
            )
            continue
        plan.findings.append(
            RenumberFinding(
                "renumber.name-unrecognized",
                "warning",
                path.relative_to(root).as_posix(),
                1,
                "file name is neither NNNN-slug, ROLE-NNNN-slug nor YYYY-MM-DD-slug; left as is",
            )
        )
    return entries


def _check_collisions(
    root: Path, plan: RenumberPlan, path_map: Mapping[Path, Path], retired: set[Path]
) -> None:
    targets: dict[Path, Path] = {}
    moving = set(path_map)
    for source, target in path_map.items():
        if target in targets:
            plan.findings.append(
                _error(
                    root,
                    source,
                    f"{source.name} and {targets[target].name} both become {target.name}",
                )
            )
        targets[target] = source
        if target.exists() and target not in moving and target not in retired:
            plan.findings.append(
                _error(
                    root,
                    source,
                    f"{target.name} already exists and is not being renamed",
                )
            )


def _rewrite_links(
    root: Path,
    path: Path,
    text: str,
    path_map: Mapping[Path, Path],
    retired: set[Path],
    folder: Path,
    plan: RenumberPlan,
    notes: list[str],
    index: str | None,
) -> str:
    masked = prose_text(text).splitlines(keepends=True)
    lines = text.splitlines(keepends=True)
    relative = path.relative_to(root).as_posix()
    index_path = (root / index).resolve() if index else None
    out: list[str] = []
    for number, line in enumerate(lines):
        if number < len(masked) and not masked[number].strip():
            out.append(line)
            continue
        drop = False

        def replace_target(target: str, line_number: int = number + 1) -> str | None:
            nonlocal drop
            if _SCHEME.match(target) or target.startswith("#"):
                return None
            bare, _sep, anchor = target.partition("#")
            if not bare:
                return None
            resolved = (path.parent / unquote(bare)).resolve()
            if resolved in retired:
                if index_path is not None and path == index_path:
                    drop = True
                else:
                    plan.findings.append(
                        RenumberFinding(
                            "renumber.link-to-retired",
                            "warning",
                            relative,
                            line_number,
                            f"links to retired record {resolved.name}; review this link by hand",
                        )
                    )
                return None
            new = path_map.get(resolved)
            if new is None:
                if resolved.parent == folder and resolved.suffix == ".md" and not resolved.exists():
                    plan.findings.append(
                        RenumberFinding(
                            "renumber.link-unresolved",
                            "warning",
                            relative,
                            line_number,
                            f"link target {bare} does not exist; left unchanged",
                        )
                    )
                return None
            rewritten = bare[: len(bare) - len(Path(unquote(bare)).name)] + new.name
            return rewritten + (f"#{anchor}" if anchor else "")

        def inline(match: re.Match[str]) -> str:
            text_part, target, title = match.groups()
            new_target = replace_target(target)
            if new_target is None:
                return match.group(0)
            old_name = Path(unquote(target.partition("#")[0])).name
            new_name = Path(new_target.partition("#")[0]).name
            new_number = new_name.split("-", 1)[0]
            old_stem = Path(old_name).stem
            if text_part.isdigit() or (text_part == old_stem and _DATE_NAME.match(old_stem)):
                # An index row's id cell: `[0046]`, or a date-named record's stem id.
                text_part = new_number
            elif text_part == old_stem:
                text_part = Path(new_name).stem
            notes.append(f"link {target} -> {new_target}")
            return f"[{text_part}]({new_target}{title})"

        changed = _INLINE_LINK.sub(inline, line)
        reference = _REFERENCE_LINK.match(changed.rstrip("\n"))
        if reference:
            new_target = replace_target(reference.group(2))
            if new_target is not None:
                ending = "\n" if changed.endswith("\n") else ""
                changed = f"{reference.group(1)}{new_target}{reference.group(3)}{ending}"
                notes.append(f"link {reference.group(2)} -> {new_target}")
        if drop:
            notes.append(f"index row for a retired record removed: {line.strip()}")
            continue
        out.append(changed)
    return "".join(out)


def _rewrite_identifiers(
    text: str,
    id_map: Mapping[str, str],
    role: str,
    label: str,
    notes: list[str],
    *,
    own_record: bool,
    record_new_id: str | None = None,
    keep_prose: bool = False,
) -> str:
    if not id_map:
        return text
    alternation = "|".join(re.escape(item) for item in sorted(id_map, key=len, reverse=True))
    # `role:NNNN` targets are unambiguous; `Label NNNN` prose may name another project's
    # record, so --keep-prose leaves it for review.
    prefixes = re.escape(role) + ":" + ("" if keep_prose else rf"|{re.escape(label)}\s+")
    prose = re.compile(
        rf"(?<![\w/-])(?P<prefix>{prefixes})(?P<id>{alternation})(?![\w-])",
        re.IGNORECASE,
    )
    masked = prose_text(text).splitlines(keepends=True)
    lines = text.splitlines(keepends=True)
    frontmatter_end = _frontmatter_end(lines)
    in_depends = False
    depends_indent = 0
    out: list[str] = []
    for number, line in enumerate(lines):
        if number < len(masked) and not masked[number].strip() and number >= frontmatter_end:
            out.append(line)
            continue
        changed = prose.sub(
            lambda match: f"{match.group('prefix')}{id_map[_lookup(match.group('id'), id_map)]}",
            line,
        )
        if record_new_id is not None and number >= frontmatter_end and line.startswith("# "):
            # The record's own H1 (`# Task NNNN: Title`) follows its new id.
            changed = re.sub(
                rf"^(#\s+{re.escape(label)}\s+)[^\s:]+:",
                lambda match, new_id=record_new_id: f"{match.group(1)}{new_id}:",
                changed,
                count=1,
                flags=re.IGNORECASE,
            )
            record_new_id = None
        if own_record and number < frontmatter_end:
            changed, in_depends, depends_indent = _rewrite_frontmatter_line(
                changed, id_map, in_depends, depends_indent
            )
        if changed != line:
            notes.append(f"line {number + 1}: {line.strip()} -> {changed.strip()}")
        out.append(changed)
    return "".join(out)


def _lookup(identifier: str, id_map: Mapping[str, str]) -> str:
    return (
        identifier
        if identifier in id_map
        else next(key for key in id_map if key.casefold() == identifier.casefold())
    )


_ID_LINE = re.compile(
    r"^(?P<indent>(?:  )?)id:\s*(?P<quote>[\"']?)(?P<id>[^\"'\s#]+)(?P=quote)\s*$"
)
_DEPENDS_INLINE = re.compile(r"^(?P<head>\s*depends_on:\s*)\[(?P<items>[^\]]*)\](?P<tail>\s*)$")
_DEPENDS_BLOCK = re.compile(r"^(?P<indent>\s*)depends_on:\s*$")
_LIST_ITEM = re.compile(r"^(?P<indent>\s*)-\s*(?P<quote>[\"']?)(?P<id>[^\"'\s#]+)(?P=quote)\s*$")


def _rewrite_frontmatter_line(
    line: str, id_map: Mapping[str, str], in_depends: bool, depends_indent: int
) -> tuple[str, bool, int]:
    ending = "\n" if line.endswith("\n") else ""
    body = line.rstrip("\n")
    match = _ID_LINE.match(body)
    if match and match.group("id") in id_map:
        return (
            f'{match.group("indent")}id: "{id_map[match.group("id")]}"{ending}',
            False,
            0,
        )
    inline = _DEPENDS_INLINE.match(body)
    if inline:
        items = [
            item.strip().strip("\"'") for item in inline.group("items").split(",") if item.strip()
        ]
        rendered = ", ".join(f'"{id_map.get(item, item)}"' for item in items)
        return (
            f"{inline.group('head')}[{rendered}]{inline.group('tail')}{ending}",
            False,
            0,
        )
    block = _DEPENDS_BLOCK.match(body)
    if block:
        return line, True, len(block.group("indent"))
    if in_depends:
        item = _LIST_ITEM.match(body)
        if item and len(item.group("indent")) >= depends_indent:
            identifier = item.group("id")
            return (
                f'{item.group("indent")}- "{id_map.get(identifier, identifier)}"{ending}',
                True,
                depends_indent,
            )
        return line, False, 0
    return line, False, 0


def _quote_ids(text: str, notes: list[str]) -> str:
    """Quote unquoted numeric ids so YAML never reads 0057 as an octal integer."""
    lines = text.splitlines(keepends=True)
    end = _frontmatter_end(lines)
    for number in range(min(end, len(lines))):
        match = _ID_LINE.match(lines[number].rstrip("\n"))
        if match and not match.group("quote") and match.group("id").isdigit():
            ending = "\n" if lines[number].endswith("\n") else ""
            lines[number] = f'{match.group("indent")}id: "{match.group("id")}"{ending}'
            notes.append(f"line {number + 1}: quoted id {match.group('id')}")
    return "".join(lines)


def _bump_updated(text: str, today: str) -> str:
    lines = text.splitlines(keepends=True)
    end = _frontmatter_end(lines)
    pattern = re.compile(r"^(?P<indent>(?:  )?)updated:\s*\S.*$")
    for number in range(min(end, len(lines))):
        match = pattern.match(lines[number].rstrip("\n"))
        if match:
            ending = "\n" if lines[number].endswith("\n") else ""
            lines[number] = f'{match.group("indent")}updated: "{today}"{ending}'
    return "".join(lines)


def _frontmatter_end(lines: Sequence[str]) -> int:
    if not lines or lines[0].rstrip("\r\n") != "---":
        return 0
    for number, line in enumerate(lines[1:], 1):
        if line.rstrip("\r\n") == "---":
            return number
    return 0


def _frontmatter_id(text: str) -> str | None:
    """The top-level id, else the `engineering_document` id (two-space indent)."""
    lines = text.splitlines()
    nested = None
    for line in lines[1 : _frontmatter_end(lines)]:
        match = _ID_LINE.match(line)
        if match and not match.group("indent"):
            return match.group("id")
        if match and nested is None:
            nested = match.group("id")
    return nested


def _frontmatter_depends(text: str) -> list[str]:
    lines = text.splitlines()
    deps: list[str] = []
    in_block = False
    indent = 0
    for line in lines[1 : _frontmatter_end(lines)]:
        inline = _DEPENDS_INLINE.match(line)
        if inline:
            return [
                item.strip().strip("\"'")
                for item in inline.group("items").split(",")
                if item.strip()
            ]
        block = _DEPENDS_BLOCK.match(line)
        if block:
            in_block, indent = True, len(block.group("indent"))
            continue
        if in_block:
            item = _LIST_ITEM.match(line)
            if item and len(item.group("indent")) >= indent:
                deps.append(item.group("id"))
                continue
            break
    return deps


def _padded(identifier: str, digits: int) -> str:
    return identifier.zfill(digits) if identifier.isdigit() else identifier


def _error(root: Path, path: Path, message: str) -> RenumberFinding:
    return RenumberFinding(
        "renumber.collision", "error", path.relative_to(root).as_posix(), 1, message
    )


def _require_committed(path: Path) -> None:
    """Retiring removes a file; refuse unless Git holds an identical committed copy."""
    try:
        tracked = subprocess.run(
            ["git", "ls-files", "--error-unmatch", path.name],
            cwd=path.parent,
            capture_output=True,
            timeout=30,
            check=False,
        )
        clean = subprocess.run(
            ["git", "diff", "--quiet", "HEAD", "--", path.name],
            cwd=path.parent,
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ValueError(f"cannot confirm {path.name} is committed; refusing to retire it") from exc
    if tracked.returncode != 0 or clean.returncode != 0:
        raise ValueError(
            f"{path.name} is untracked or has uncommitted changes; commit it before retiring "
            "so Git keeps a copy"
        )


def _atomic_write(path: Path, content: str) -> None:
    handle, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="") as stream:
            stream.write(content)
        os.chmod(temporary, path.stat().st_mode & 0o7777)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise
