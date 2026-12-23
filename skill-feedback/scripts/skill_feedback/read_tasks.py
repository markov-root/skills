"""Task follow-through: a note's linked task and that task file's own status word.

Body-free: only a task file's frontmatter ``status`` is read (tasks 0036, 0041).
Split out of read_model (task 0090); read_model re-exports every name here.
"""

from __future__ import annotations

import re
from pathlib import Path

from .inventory import SKILLS_HOME, _working_tree_root, feedback_dir
from .model import FeedbackError


ACTED_UPON_STATUSES = ("fix_candidate", "resolved", "preserve")
TASK_DONE_STATUSES = ("done",)
_TASK_NUMBER_REF = re.compile(r"(?i)^(?:task)?[\s:#_-]*(\d{1,4})$")
_TASK_PATH_REF = re.compile(r"(?:^|/)(?:task-)?(\d{4})-[^/]*\.md$")
_QUALIFIED_TASK_REF = re.compile(r"([a-z][a-z0-9-]{0,63}):task-(\d{4})")
_SAFE_TASK_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/:#-]{0,127}")
_FRONTMATTER_STATUS = re.compile(
    r"(?m)^status:[ \t]*['\"]?([A-Za-z_-]{1,32})['\"]?[ \t]*$"
)


class TaskStatusResolver:
    """Resolve a note's ``links.task`` to that task file's own status (task 0036/0041).

    A reference such as ``task-0048``, ``0048``, ``task:0048`` or a
    ``docs/tasks/0048-slug.md`` path names the skill's ``<NNNN>-*.md`` or
    ``task-<NNNN>-*.md`` task (also in a ``done/`` subfolder) under
    ``<skill>/dev/docs/tasks`` or ``<skill>/docs/tasks``. Only the frontmatter
    ``status`` word is read, so this stays body-free metadata. Results are cached
    for the command's lifetime.
    """

    def __init__(self) -> None:
        self._dirs: dict[str, list[Path]] = {}
        self._status: dict[tuple[str, str], str] = {}

    def task_dirs(self, skill: str) -> list[Path]:
        if skill not in self._dirs:
            dirs: list[Path] = []
            checkout = _working_tree_root(Path.cwd())
            if skill == "portfolio":
                # A catalog distinguishes the portfolio from another repository's docs.
                if checkout is None or not (checkout / "docs/catalog.md").is_file():
                    checkout = SKILLS_HOME
                dirs.append(checkout / "docs/tasks")
                self._dirs[skill] = dirs
                return dirs
            if checkout is not None:
                active = checkout / skill / "dev/docs/tasks"
                if active.is_dir():
                    self._dirs[skill] = [active]
                    return [active]
            source = SKILLS_HOME / skill / "dev/docs/tasks"
            if source.is_dir():
                dirs.append(source)
            try:
                docs = feedback_dir(skill).parent
            except FeedbackError:
                docs = None
            if docs is not None:
                dirs.append(docs / "tasks")
                root = docs.parent
                if root.name == "dev":
                    dirs.append(root.parent / "docs" / "tasks")
                else:
                    dirs.append(root / "dev" / "docs" / "tasks")
            self._dirs[skill] = list(dict.fromkeys(dirs))
        return self._dirs[skill]

    @staticmethod
    def number(ref: str) -> str | None:
        ref = ref.strip()
        match = _TASK_NUMBER_REF.match(ref) or _TASK_PATH_REF.search(ref)
        return f"{int(match.group(1)):04d}" if match else None

    @classmethod
    def location(cls, skill: str, ref: str) -> tuple[str, str | None]:
        """Return the project and number without accepting a path as a qualifier."""
        qualified = _QUALIFIED_TASK_REF.fullmatch(ref.strip())
        if qualified:
            return qualified.group(1), qualified.group(2)
        return skill, cls.number(ref)

    def task_file(self, skill: str, number: str) -> Path | None:
        """The task file a number names: ``NNNN-*.md`` or ``task-NNNN-*.md``.

        Each task folder is searched, then its ``done/`` subfolder (finished tasks
        moved aside); the first folder with a match wins (task 0077 AC-3).
        """
        for base in self.task_dirs(skill):
            for directory in (base, base / "done"):
                candidates: list[Path] = []
                for pattern in (f"{number}-*.md", f"task-{number}-*.md"):
                    try:
                        candidates.extend(directory.glob(pattern))
                    except OSError:
                        continue
                if candidates:
                    return sorted(candidates)[0]
        return None

    def status(self, skill: str, number: str) -> str:
        key = (skill, number)
        if key not in self._status:
            found = "not_found"
            path = self.task_file(skill, number)
            if path is not None:
                found = "unknown"
                try:
                    head = path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    head = ""
                head = head[:8192]
                if head.startswith("---"):
                    end = head.find("\n---", 3)
                    block = head[3:end] if end != -1 else head
                    match = _FRONTMATTER_STATUS.search(block)
                    if match:
                        found = match.group(1).lower()
            self._status[key] = found
        return self._status[key]

    def fields(self, entry: dict) -> dict:
        """``task``, ``task_status`` and ``acted_upon`` for one reconciled entry."""
        raw = (entry.get("links") or {}).get("task")
        task = task_status = task_status_reason = None
        if isinstance(raw, str) and raw.strip():
            project, number = self.location(entry["skill"], raw)
            if number is not None:
                qualified = _QUALIFIED_TASK_REF.fullmatch(raw.strip()) is not None
                task = f"{project}:task-{number}" if qualified else f"task-{number}"
                if qualified and not any(path.is_dir() for path in self.task_dirs(project)):
                    task_status, task_status_reason = "unknown", "task_folder_missing"
                else:
                    task_status = self.status(project, number)
                    if qualified and task_status in ("not_found", "unknown"):
                        task_status_reason = (
                            "task_not_found" if task_status == "not_found" else "task_status_unreadable"
                        )
            else:
                ref = raw.strip()
                task = ref if _SAFE_TASK_REF.fullmatch(ref) else "unrecognized"
                task_status = "not_found"
        acted = entry.get("status") in ACTED_UPON_STATUSES or (
            task_status in TASK_DONE_STATUSES
        )
        return {
            "task": task,
            "task_status": task_status,
            "task_status_reason": task_status_reason,
            "acted_upon": acted,
        }


def task_portfolio(
    entries: list[dict], resolver: TaskStatusResolver
) -> dict[str, dict]:
    """Per-skill follow-through counts over reconciled entries (body-free).

    ``open``: status open. ``tasked``: open or planned with a task link.
    ``task_done``: the linked task's status is done. ``acted_upon``: status
    fix_candidate/resolved/preserve, or the linked task is done. ``untouched``:
    status open with no link of any kind.
    """
    summary: dict[str, dict] = {}
    for entry in entries:
        counts = summary.setdefault(
            entry["skill"],
            {"open": 0, "tasked": 0, "task_done": 0, "acted_upon": 0, "untouched": 0},
        )
        fields = resolver.fields(entry)
        status = entry.get("status")
        if status == "open":
            counts["open"] += 1
            if not entry.get("links"):
                counts["untouched"] += 1
        if status in ("open", "planned") and fields["task"]:
            counts["tasked"] += 1
        if fields["task_status"] in TASK_DONE_STATUSES:
            counts["task_done"] += 1
        if fields["acted_upon"]:
            counts["acted_upon"] += 1
    return dict(sorted(summary.items()))
