"""Task state counts for every task folder under a root, adopted or not (task 0004).

Read-only. A task folder is any directory named ``tasks``. Each Markdown file in it (and in its
``done/`` subfolder) other than an index counts once, with the state taken from the first source
that declares one: frontmatter ``status``/``state``, a body ``Status:`` line, or the ``done/``
folder. The source is reported so a reader can judge how far to trust each count.
"""

from __future__ import annotations

import os
import re
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ..policy.path_matching import matches_any
from .markdown import prose_lines
from .query import _STATUS, _frontmatter, _typed_metadata

TASK_FOLDER_NAME = "tasks"
DONE_FOLDER_NAME = "done"
_INDEX_NAMES = frozenset({"readme.md", "index.md", "catalog.md"})
_PRUNED = frozenset({"node_modules", "__pycache__", "venv", "site-packages"})
_LEADING_TOKEN = re.compile(r"[A-Za-z_-]+")
_FRONTMATTER_STATUS = re.compile(r"^status\s*:\s*(.+?)\s*$")
MAX_FOLDERS = 500
MAX_FILES_PER_FOLDER = 2_000
# How far each state source can be trusted when the folder is not adopted.
CONFIDENCE = {
    "frontmatter": "high",
    "frontmatter-line": "medium",
    "body-line": "medium",
    "done-folder": "medium",
    "none": "none",
}


def task_folder_counts(root: Path, adopted_include: Sequence[str] = ()) -> dict[str, Any]:
    root = root.resolve()
    folders = []
    truncated = False
    for directory in _task_folders(root):
        if len(folders) >= MAX_FOLDERS:
            truncated = True
            break
        report = _folder_report(root, directory, adopted_include)
        if report["files"]:  # a code directory named tasks holds no task records
            folders.append(report)
    totals: Counter[str] = Counter()
    for folder in folders:
        totals.update(folder["counts"])
    return {
        "view": "all-folders",
        "folder_count": len(folders),
        "truncated": truncated,
        "totals": dict(sorted(totals.items())),
        "folders": folders,
        "confidence_by_source": CONFIDENCE,
    }


def _task_folders(root: Path) -> list[Path]:
    found = []
    for current, directories, _files in os.walk(root):
        directories[:] = sorted(
            name for name in directories if not name.startswith(".") and name not in _PRUNED
        )
        if Path(current).name == TASK_FOLDER_NAME and Path(current) != root:
            found.append(Path(current))
    return found


def _folder_report(root: Path, directory: Path, adopted_include: Sequence[str]) -> dict[str, Any]:
    counts: Counter[str] = Counter()
    sources: Counter[str] = Counter()
    adopted = 0
    files = 0
    for path, in_done in _task_files(directory):
        relative = path.relative_to(root).as_posix()
        files += 1
        if adopted_include and matches_any(relative, adopted_include):
            adopted += 1
        state, source = _state(path, in_done)
        counts[state] += 1
        sources[source] += 1
    return {
        "path": directory.relative_to(root).as_posix(),
        "files": files,
        "adopted_files": adopted,
        "adopted": files > 0 and adopted == files,
        "counts": dict(sorted(counts.items())),
        "sources": dict(sorted(sources.items())),
        "confidence": _confidence(sources),
    }


def _task_files(directory: Path) -> list[tuple[Path, bool]]:
    entries: list[tuple[Path, bool]] = []
    for folder, in_done in ((directory, False), (directory / DONE_FOLDER_NAME, True)):
        if not folder.is_dir():
            continue
        for path in sorted(folder.iterdir())[:MAX_FILES_PER_FOLDER]:
            if path.is_file() and path.suffix == ".md" and path.name.lower() not in _INDEX_NAMES:
                entries.append((path, in_done))
    return entries


def _state(path: Path, in_done: bool) -> tuple[str, str]:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return "unknown", "none"
    lines = text.splitlines()
    frontmatter, body_start = _frontmatter(lines)
    typed = _typed_metadata(frontmatter)
    declared = typed.get("state", frontmatter.get("status"))
    if isinstance(declared, str) and (token := _token(declared)):
        return token, "frontmatter"
    if not frontmatter and body_start:
        # Frontmatter YAML that does not parse (an unquoted `: ` in a summary is common) still
        # carries a readable `status:` line; report it as its own, less trusted source.
        for line in lines[1 : body_start - 1]:
            if (match := _FRONTMATTER_STATUS.match(line)) and (token := _token(match.group(1))):
                return token, "frontmatter-line"
    for line in prose_lines(lines[body_start:]):
        if (match := _STATUS.match(line)) and (token := _token(match.group(1))):
            return token, "body-line"
    if in_done:
        return "done", "done-folder"
    return "unknown", "none"


def _token(value: str) -> str | None:
    match = _LEADING_TOKEN.search(value.strip().strip("*_`").lower())
    return match.group(0).replace("-", "_") if match else None


def _confidence(sources: Counter[str]) -> str:
    levels = {CONFIDENCE[source] for source in sources}
    if not levels:
        return "none"
    return levels.pop() if len(levels) == 1 else "mixed"


def render_task_folders(report: dict[str, Any]) -> str:
    lines = [
        "# Task states across task folders",
        "",
        f"- Folders: {report['folder_count']}" + (" (truncated)" if report["truncated"] else ""),
        "- Totals: " + (", ".join(f"{k}={v}" for k, v in report["totals"].items()) or "none"),
        "",
        "| Folder | Adopted | Files | States | Sources | Confidence |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for folder in report["folders"]:
        states = ", ".join(f"{k}={v}" for k, v in folder["counts"].items()) or "-"
        sources = ", ".join(f"{k}={v}" for k, v in folder["sources"].items()) or "-"
        adopted = "yes" if folder["adopted"] else ("partly" if folder["adopted_files"] else "no")
        lines.append(
            f"| {folder['path']} | {adopted} | {folder['files']} | {states} | {sources} "
            f"| {folder['confidence']} |"
        )
    return "\n".join(lines) + "\n"
