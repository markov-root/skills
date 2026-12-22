"""Read-only repository hygiene report: what could be removed, and the exact command to do it.

Nothing here deletes, moves or rewrites anything. Every removable item carries a command for a
human or agent to run after review; items that may still be live are listed as kept with a reason.
"""

from __future__ import annotations

import bisect
import fnmatch
import os
import re
import shlex
import stat
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..policy.project_root import resolve_explicit_project_root
from ..project.ignore_defaults import CRUFT_CATEGORIES, IGNORE_DEFAULTS, cruft_match
from ..project.repository_git import default_branch as _default_branch
from ..project.repository_git import git_output as _git
from ..project.repository_git import git_toplevel as _git_toplevel

SCHEMA_VERSION = 1
KEEP_DAYS = 7
MAX_SCRATCH_ENTRIES = 50_000
MAX_GIT_OUTPUT = 20_000_000
SKIPPED_WALK_NAMES = frozenset({".git", "node_modules"})
# Names agent runs leave in /tmp or $HOME: per-run uv caches and virtualenvs, throwaway
# checkouts, stderr captures, scratch folders, pytest's per-user base and mkdtemp folders.
SCRATCH_PATTERNS = (
    "uv-cache-*",
    "*-uv-cache",
    "venv-*",
    "*-venv",
    ".venv-*",
    "scratch-*",
    "*-scratch",
    "*-checkout",
    "*-clone",
    "*-worktree",
    "*.stderr",
    "pytest-of-*",
)
MKDTEMP_RE = re.compile(r"^tmp[a-z0-9_]{8}$")


@dataclass(frozen=True)
class HygieneItem:
    kind: str
    path: str
    action: str
    reason: str
    commands: tuple[str, ...] = ()
    bytes: int | None = None

    def to_dict(self) -> dict[str, Any]:
        value: dict[str, Any] = {
            "kind": self.kind,
            "path": self.path,
            "action": self.action,
            "reason": self.reason,
            "commands": list(self.commands),
        }
        if self.bytes is not None:
            value["bytes"] = self.bytes
        return value


class OpenPaths:
    """Paths held open (file descriptor or working directory) by processes this user can see."""

    def __init__(self, proc: Path = Path("/proc")) -> None:
        self.available = (proc / "self" / "fd").is_dir()
        paths: set[str] = set()
        if self.available:
            for entry in _scandir(proc):
                if not entry.name.isdigit():
                    continue
                pid = Path(entry.path)
                target = _readlink(pid / "cwd")
                if target and target != "/":
                    paths.add(target)
                for fd in _scandir(pid / "fd"):
                    target = _readlink(Path(fd.path))
                    if target and target.startswith("/"):
                        paths.add(target.removesuffix(" (deleted)"))
        self._sorted = sorted(paths)

    def holds(self, path: str | Path) -> bool:
        """True when a process holds the path itself or anything below it."""
        prefix = str(path).rstrip("/") or "/"
        index = bisect.bisect_left(self._sorted, prefix)
        while index < len(self._sorted):
            candidate = self._sorted[index]
            if candidate == prefix or candidate.startswith(prefix + "/"):
                return True
            if not candidate.startswith(prefix):
                return False
            index += 1
        return False


def run_hygiene(
    start: str | Path,
    *,
    scratch_roots: Sequence[str | Path] = (),
    now: float | None = None,
    open_paths: OpenPaths | None = None,
) -> dict[str, Any]:
    """Report hygiene candidates for the repository at `start`; never mutate anything."""
    started = time.monotonic()
    resolution = resolve_explicit_project_root(start)
    root = resolution.root
    now = time.time() if now is None else now
    held = open_paths if open_paths is not None else OpenPaths()
    sections: dict[str, dict[str, Any]] = {}
    top = _git_toplevel(root)
    if top is None:
        reason = "the project root is not inside a Git work tree"
        for name in ("branches", "worktrees", "artifacts", "tracked"):
            sections[name] = _section("unavailable", (), reason=reason)
        default_branch = None
    else:
        default_branch = _default_branch(top)
        checked_out_branches, worktree_items, prune_dry_run = _worktrees(
            top, default_branch, held, now
        )
        sections["branches"] = _branches(top, default_branch, checked_out_branches)
        sections["worktrees"] = worktree_items
        sections["worktrees"]["prune_dry_run"] = prune_dry_run
        tracked = _tracked_files(top)
        if tracked is None:
            reason = "Git index inspection was unavailable or incomplete"
            sections["artifacts"] = _section("unavailable", (), reason=reason)
            sections["tracked"] = _section("unavailable", (), reason=reason)
        else:
            sections["artifacts"] = _artifact_cruft(top, tracked, held)
            sections["tracked"] = _tracked_cruft(top, tracked)
    if scratch_roots:
        sections["scratch"] = _scratch(scratch_roots, held, now)
    else:
        sections["scratch"] = _section(
            "not_requested",
            (),
            reason="pass --scratch-root PATH to report /tmp or $HOME scratch",
        )
    if not held.available:
        for section in sections.values():
            section.setdefault("limitations", []).append(
                "Open-file detection was unavailable (no /proc); every live-sensitive item is kept."
            )
    items = [item for section in sections.values() for item in section["items"]]
    removable = sum(item["action"] == "remove" for item in items)
    kept = sum(item["action"] == "keep" for item in items)
    unavailable = [name for name, section in sections.items() if section["status"] == "unavailable"]
    if top is None:
        status = "unavailable"
    elif removable:
        status = "review_required"
    else:
        status = "partial" if unavailable else "passed"
    return {
        "schema_version": SCHEMA_VERSION,
        "status": status,
        "root": str(root),
        "root_resolution": resolution.to_dict(),
        "mode": "hygiene",
        "profiles": ["hygiene"],
        "git_toplevel": str(top) if top else None,
        "default_branch": default_branch,
        "keep_rule": {
            "min_age_days": KEEP_DAYS,
            "held_open": "kept when any visible process has the path, or a path below it, open "
            "or as its working directory (the same signal `fuser` reports)",
            "open_file_detection": "proc" if held.available else "unavailable",
        },
        "deletes_performed": False,
        "commands_executed": False,
        "summary": {
            "removable": removable,
            "kept": kept,
            "sections_unavailable": unavailable,
            "duration_ms": round((time.monotonic() - started) * 1000),
        },
        "sections": sections,
        "limitations": [
            "This report never deletes; review each command before running it.",
            "Open-file detection sees only processes visible to the invoking user.",
            (
                "`git worktree remove` refuses a dirty worktree and `git branch -d` an unmerged "
                "branch; keep those refusals rather than forcing."
            ),
            "Artifact folders are directories holding a tracked SKILL.md.",
        ],
        "next_commands": ["engineering explain profile.inspect.hygiene"],
    }


def render_hygiene(report: dict[str, Any]) -> str:
    summary = report["summary"]
    lines = [
        "# Repository hygiene (read-only)",
        "",
        f"- Root: `{report['root']}`",
        f"- Default branch: `{report['default_branch'] or 'unknown'}`",
        f"- Removable: {summary['removable']}; kept: {summary['kept']}",
        (
            f"- Keep rule: newer than {report['keep_rule']['min_age_days']} days, or held open "
            f"(detection: {report['keep_rule']['open_file_detection']})"
        ),
        "- Nothing was deleted. Review, then run the commands yourself.",
    ]
    for name, section in report["sections"].items():
        lines.extend(("", f"## {name.title()} ({section['status']})", ""))
        if section.get("reason"):
            lines.append(f"- {section['reason']}")
        removable = [item for item in section["items"] if item["action"] == "remove"]
        kept = [item for item in section["items"] if item["action"] == "keep"]
        for item in removable:
            lines.append(f"- remove `{item['path']}` ({item['kind']}): {item['reason']}")
            lines.extend(f"  - `{command}`" for command in item["commands"])
        for item in kept:
            lines.append(f"- keep `{item['path']}` ({item['kind']}): {item['reason']}")
        if not section["items"] and not section.get("reason"):
            lines.append("- nothing to report")
        for line in section.get("prune_dry_run", []):
            lines.append(f"- `git worktree prune --dry-run`: {line}")
    lines.extend(("", "## Limitations", ""))
    lines.extend(f"- {item}" for item in report["limitations"])
    return "\n".join(lines)


def _section(
    status: str, items: Iterable[HygieneItem], *, reason: str = "", **extra: Any
) -> dict[str, Any]:
    value: dict[str, Any] = {
        "status": status,
        "items": [item.to_dict() for item in items],
        **extra,
    }
    if reason:
        value["reason"] = reason
    return value


def _merged_branches(top: Path, default_branch: str) -> set[str]:
    output = _git(
        top,
        "for-each-ref",
        "--merged",
        f"refs/heads/{default_branch}",
        "--format=%(refname:short)",
        "refs/heads",
    )
    return {line for line in (output or "").splitlines() if line and line != default_branch}


def _branches(top: Path, default_branch: str | None, checked_out: set[str]) -> dict[str, Any]:
    if default_branch is None:
        return _section("unavailable", (), reason="no default branch (origin/HEAD, main, master)")
    items = [
        HygieneItem(
            "merged-branch",
            name,
            "remove",
            f"fully merged into {default_branch} and not checked out in any worktree",
            (shlex.join(("git", "-C", str(top), "branch", "-d", name)),),
        )
        for name in sorted(_merged_branches(top, default_branch) - checked_out)
    ]
    return _section("passed", items)


def _worktrees(
    top: Path, default_branch: str | None, held: OpenPaths, now: float
) -> tuple[set[str], dict[str, Any], list[str]]:
    porcelain = _git(top, "worktree", "list", "--porcelain")
    if porcelain is None:
        return set(), _section("unavailable", (), reason="git worktree list failed"), []
    records: list[dict[str, str]] = []
    for block in porcelain.strip().split("\n\n"):
        record: dict[str, str] = {}
        for line in block.splitlines():
            key, _, value = line.partition(" ")
            record[key] = value
        if "worktree" in record:
            records.append(record)
    merged = _merged_branches(top, default_branch) if default_branch else set()
    items: list[HygieneItem] = []
    for record in records[1:]:
        path = record["worktree"]
        branch = record.get("branch", "").removeprefix("refs/heads/")
        if "prunable" in record:
            commands = [shlex.join(("git", "-C", str(top), "worktree", "prune"))]
            if branch and branch in merged:
                commands.append(shlex.join(("git", "-C", str(top), "branch", "-d", branch)))
            items.append(
                HygieneItem(
                    "missing-worktree",
                    path,
                    "remove",
                    f"worktree metadata is stale: {record['prunable'] or 'path is missing'}",
                    tuple(commands),
                )
            )
            continue
        if not branch or branch not in merged:
            continue
        reason = f"branch {branch} is fully merged into {default_branch}"
        keep = _keep_reason(Path(path), held, now, activity=_worktree_activity(Path(path)))
        if "locked" in record:
            keep = f"locked: {record['locked'] or 'no reason given'}"
        if keep:
            items.append(HygieneItem("merged-worktree", path, "keep", f"{reason}; kept: {keep}"))
            continue
        items.append(
            HygieneItem(
                "merged-worktree",
                path,
                "remove",
                reason,
                (
                    shlex.join(("git", "-C", str(top), "worktree", "remove", path)),
                    shlex.join(("git", "-C", str(top), "branch", "-d", branch)),
                ),
            )
        )
    # Git reports what prune would remove on stderr.
    dry_run = _git(top, "worktree", "prune", "--dry-run", "--verbose", stderr=True)
    prune_lines = [line for line in (dry_run or "").splitlines() if line.strip()]
    # A branch held by any worktree (even a missing one, until pruned) is reported with that
    # worktree, whose commands delete it after `worktree remove` or `worktree prune`.
    checked_out = {
        record["branch"].removeprefix("refs/heads/") for record in records if "branch" in record
    }
    return checked_out, _section("passed", items), prune_lines


def _worktree_activity(path: Path) -> float | None:
    """Newest mtime of the worktree's own Git metadata (HEAD, index, reflog)."""
    try:
        pointer = (path / ".git").read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not pointer.startswith("gitdir:"):
        return None
    gitdir = Path(pointer.removeprefix("gitdir:").strip())
    if not gitdir.is_absolute():
        gitdir = (path / gitdir).resolve()
    times = []
    for name in ("HEAD", "index", "logs/HEAD"):
        try:
            times.append((gitdir / name).stat().st_mtime)
        except OSError:
            continue
    return max(times, default=None)


def _keep_reason(path: Path, held: OpenPaths, now: float, *, activity: float | None) -> str | None:
    if not held.available:
        return "open-file detection unavailable"
    if held.holds(path):
        return "held open by a running process (fd or working directory)"
    if activity is None:
        return None
    age_days = (now - activity) / 86_400
    if age_days < KEEP_DAYS:
        return f"modified {age_days:.1f} days ago (< {KEEP_DAYS} days; may be live)"
    return None


def _tracked_files(top: Path) -> list[str] | None:
    output = _git(top, "ls-files", "-z", max_output=MAX_GIT_OUTPUT)
    if output is None:
        return None
    return [item for item in output.split("\0") if item]


def _tracked_cruft(top: Path, tracked: list[str]) -> dict[str, Any]:
    groups: dict[str, tuple[str, int]] = {}
    for path in tracked:
        match = cruft_match(path)
        if match is None:
            continue
        default, prefix = match
        entry, count = groups.get(prefix, (default.entry, 0))
        groups[prefix] = (entry, count + 1)
    items = [
        HygieneItem(
            "tracked-ignorable",
            prefix,
            "remove",
            f"{count} tracked file(s) a language-default ignore ({entry}) would exclude; "
            "untrack, then add the ignore entry",
            (shlex.join(("git", "-C", str(top), "rm", "-r", "--cached", "--", prefix)),),
        )
        for prefix, (entry, count) in sorted(groups.items())
    ]
    return _section("passed", items)


def _artifact_cruft(top: Path, tracked: list[str], held: OpenPaths) -> dict[str, Any]:
    tracked_set = set(tracked)
    artifact_roots = sorted(
        {str(Path(path).parent) for path in tracked if Path(path).name == "SKILL.md"}
    )
    cruft_names = {
        name
        for default in IGNORE_DEFAULTS
        if default.category in CRUFT_CATEGORIES
        for name in default.names
    }
    items: list[HygieneItem] = []
    for relative_root in artifact_roots:
        base = top / relative_root
        for directory, dirnames, filenames in os.walk(base):
            rel_dir = Path(directory).relative_to(top).as_posix()
            for name in sorted(dirnames):
                child = f"{rel_dir}/{name}"
                is_venv = (Path(directory) / name / "pyvenv.cfg").is_file()
                if name not in cruft_names and not is_venv:
                    continue
                if any(path.startswith(f"{child}/") for path in tracked_set):
                    continue  # tracked content is reported by the tracked section
                items.append(_artifact_item(top, child, "virtualenv" if is_venv else name, held))
            dirnames[:] = [
                name
                for name in dirnames
                if name not in SKIPPED_WALK_NAMES
                and name not in cruft_names
                and not (Path(directory) / name / "pyvenv.cfg").is_file()
            ]
            for name in sorted(filenames):
                child = f"{rel_dir}/{name}"
                if child in tracked_set or cruft_match(child) is None:
                    continue
                items.append(_artifact_item(top, child, name, held))
    return _section("passed", items, artifact_roots=artifact_roots)


def _artifact_item(top: Path, relative: str, label: str, held: OpenPaths) -> HygieneItem:
    absolute = top / relative
    reason = f"untracked or ignored {label} inside a shipped artifact folder"
    if held.available and held.holds(absolute):
        return HygieneItem("artifact-cruft", relative, "keep", f"{reason}; kept: held open")
    if not held.available:
        return HygieneItem(
            "artifact-cruft",
            relative,
            "keep",
            f"{reason}; kept: open-file detection unavailable",
        )
    return HygieneItem(
        "artifact-cruft",
        relative,
        "remove",
        reason,
        (shlex.join(("rm", "-rf", "--", str(absolute))),),
    )


def _scratch_match(name: str) -> bool:
    return bool(MKDTEMP_RE.match(name)) or any(
        fnmatch.fnmatchcase(name, pattern) for pattern in SCRATCH_PATTERNS
    )


def _scratch(roots: Sequence[str | Path], held: OpenPaths, now: float) -> dict[str, Any]:
    items: list[HygieneItem] = []
    scanned: list[str] = []
    uid = os.getuid()
    for raw in roots:
        root = Path(raw).expanduser()
        if not root.is_dir():
            continue
        scanned.append(str(root.resolve()))
        for entry in sorted(_scandir(root), key=lambda item: item.name):
            if not _scratch_match(entry.name):
                continue
            try:
                info = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if info.st_uid != uid:
                continue
            path = Path(entry.path)
            newest, size, complete = _tree_age(path, info)
            keep = _keep_reason(path, held, now, activity=newest)
            if keep is None and not complete:
                keep = f"more than {MAX_SCRATCH_ENTRIES} entries; age not proven"
            kind = "scratch"
            if keep:
                items.append(HygieneItem(kind, str(path), "keep", f"kept: {keep}", bytes=size))
                continue
            age = (now - newest) / 86_400 if newest is not None else 0
            items.append(
                HygieneItem(
                    kind,
                    str(path),
                    "remove",
                    f"matches agent scratch pattern; newest entry {age:.0f} days old",
                    (shlex.join(("rm", "-rf", "--", str(path))),),
                    bytes=size,
                )
            )
    return _section(
        "passed",
        items,
        scanned_roots=scanned,
        patterns=[*SCRATCH_PATTERNS, MKDTEMP_RE.pattern],
    )


def _tree_age(path: Path, info: os.stat_result) -> tuple[float, int, bool]:
    """Newest mtime and total size below a path, bounded; never follows symlinks."""
    newest = info.st_mtime
    size = info.st_size
    if not stat.S_ISDIR(info.st_mode):
        return newest, size, True
    seen = 0
    stack = [path]
    while stack:
        current = stack.pop()
        for entry in _scandir(current):
            seen += 1
            if seen > MAX_SCRATCH_ENTRIES:
                return newest, size, False
            try:
                child = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            newest = max(newest, child.st_mtime)
            size += child.st_size
            if stat.S_ISDIR(child.st_mode):
                stack.append(Path(entry.path))
    return newest, size, True


def _scandir(path: Path) -> list[os.DirEntry[str]]:
    try:
        with os.scandir(path) as entries:
            return list(entries)
    except OSError:
        return []


def _readlink(path: Path) -> str | None:
    try:
        return os.readlink(path)
    except OSError:
        return None
