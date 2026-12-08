"""Lesson records tied to observations and a change (task 0062, ADR 0023 D7).

A lesson is a Markdown file with the portfolio's lesson frontmatter in the skill's
``docs/lessons/`` folder, not a ledger event. ``engineering_document.details`` links
the observation ids, the capability whose ratings measure the effect, and the change
(a file and the commit that changed it). The measured effect is computed at read time
from the ledger (``read_metrics.rating_effect``) and never stored in the file.

Git is read only: ``rev-parse``, ``log -1`` and ``cat-file``/``diff-tree``.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from .model import FeedbackError, NotFound, UsageError

_LESSON_FILE = re.compile(r"^(\d{4})-.*\.md$")
_DETAIL = re.compile(
    r"(?m)^    (capability|observations|change_file|change_commit|change_commit_date): (.+)$"
)
_TOP = re.compile(r"(?m)^(id|title|status|summary): (.+)$")
SUMMARY_LIMIT = 150


def lessons_dir(docs: Path) -> Path:
    return docs / "lessons"


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0"}
    try:
        return subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            env=env,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise FeedbackError(f"git is not available: {exc}") from exc


def repo_root(path: Path) -> Path:
    result = _git(path, "rev-parse", "--show-toplevel")
    if result.returncode:
        raise NotFound(f"{path} is not inside a git repository")
    return Path(result.stdout.strip())


def commit_date(repo: Path, commit: str) -> str | None:
    """Committer date (ISO 8601) of *commit*, or None when git cannot resolve it."""
    result = _git(repo, "log", "-1", "--format=%cI", commit, "--")
    if result.returncode or not result.stdout.strip():
        return None
    return result.stdout.strip()


def resolve_change(repo: Path, change: str) -> dict:
    """Validate ``FILE@COMMIT`` against *repo*; returns file, full sha and date."""
    if "@" not in change:
        raise UsageError("--change must be FILE@COMMIT")
    file_part, commit = change.rsplit("@", 1)
    if not file_part or not commit:
        raise UsageError("--change must be FILE@COMMIT")
    path = Path(file_part)
    if path.is_absolute():
        try:
            path = path.resolve().relative_to(repo.resolve())
        except ValueError as exc:
            raise UsageError(f"{file_part} is outside the repository {repo}") from exc
    relative = path.as_posix()
    resolved = _git(repo, "rev-parse", "--verify", "--quiet", f"{commit}^{{commit}}")
    if resolved.returncode or not resolved.stdout.strip():
        raise NotFound(f"commit {commit!r} not found in {repo}")
    sha = resolved.stdout.strip()
    present = _git(repo, "cat-file", "-e", f"{sha}:{relative}").returncode == 0
    if not present:
        touched = _git(repo, "diff-tree", "--no-commit-id", "--name-only", "-r", sha)
        present = relative in touched.stdout.split("\n")
    if not present:
        raise NotFound(f"{relative} is neither in nor changed by commit {sha[:12]}")
    date = commit_date(repo, sha)
    if date is None:
        raise FeedbackError(f"could not read the date of commit {sha[:12]}")
    return {"file": relative, "commit": sha, "commit_date": date}


def next_number(directory: Path) -> int:
    numbers = []
    if directory.is_dir():
        for path in directory.iterdir():
            match = _LESSON_FILE.match(path.name)
            if match:
                numbers.append(int(match.group(1)))
    return max(numbers, default=0) + 1


def slug(title: str) -> str:
    text = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return (text[:60].rstrip("-")) or "lesson"


def _q(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def render(
    *,
    number: str,
    uid: str,
    title: str,
    skill: str,
    capability: str,
    observations: list[str],
    change: dict,
    owner: str,
    today: str,
) -> str:
    summary = f"Lesson on {capability} from {len(observations)} observation(s): {title}"
    if len(summary) > SUMMARY_LIMIT:
        summary = summary[: SUMMARY_LIMIT - 3].rstrip() + "..."
    relationships = "\n".join(
        f"    - type: derived-from\n      target: {_q(item)}" for item in observations
    )
    lines = [
        "---",
        "schema_version: 2",
        f'id: "{number}"',
        f"uid: {uid}",
        f"title: {_q(title)}",
        "role: lesson",
        "status: current",
        f"summary: {_q(summary)}",
        f'created: "{today}"',
        f'updated: "{today}"',
        f"owner: {_q(owner)}",
        'supersedes: ""',
        'superseded_by: ""',
        "engineering_document:",
        "  version: 1",
        "  role: lesson",
        f'  id: "{number}"',
        f"  uid: {uid}",
        f"  title: {_q(title)}",
        "  state: current",
        "  authority:",
        "    kind: reusable-inference",
        f"    owner: {_q(owner)}",
        f"    scope: {_q(f'Lesson from feedback observations on {capability}')}",
        f'  created: "{today}"',
        f'  updated: "{today}"',
        "  transition_history: unverified",
        "  transitions: []",
        "  relationships:",
        relationships,
        "  details:",
        f"    capability: {_q(capability)}",
        f"    observations: {json.dumps(observations)}",
        f"    change_file: {_q(change['file'])}",
        f"    change_commit: {_q(change['commit'])}",
        f"    change_commit_date: {_q(change['commit_date'])}",
        "---",
        "",
        f"# Lesson {number}: {title}",
        "",
        "## Observations",
        "",
        *[f"- `{item}`" for item in observations],
        "",
        "## Change",
        "",
        f"`{change['file']}` at commit `{change['commit'][:12]}` ({change['commit_date']}).",
        "",
        "## Measured effect",
        "",
        f"Computed at read time, not stored: `skill-feedback lessons {skill}` compares "
        f"the {capability} rating distribution before and after the commit date.",
        "",
    ]
    return "\n".join(lines)


def write_new(directory: Path, title: str, render_for) -> tuple[Path, str]:
    """Create the next free ``NNNN-<slug>.md`` (never overwrites)."""
    directory.mkdir(parents=True, exist_ok=True)
    number = next_number(directory)
    for _ in range(1000):
        text_number = f"{number:04d}"
        path = directory / f"{text_number}-{slug(title)}.md"
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        except FileExistsError:
            number += 1
            continue
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(render_for(text_number))
        return path, text_number
    raise FeedbackError(f"could not find a free lesson number in {directory}")


def new_uid(now: datetime | None = None) -> str:
    now = now or datetime.now(timezone.utc)
    return f"lesson-{now:%Y%m%dT%H%M%S%f}Z-{secrets.token_hex(4)}"


def _value(raw: str):
    raw = raw.strip()
    try:
        return json.loads(raw)
    except ValueError:
        return raw.strip("'\"")


def parse(path: Path) -> dict:
    """Frontmatter fields of one lesson file; details are None when absent."""
    text = path.read_text(encoding="utf-8", errors="replace")
    block = ""
    if text.startswith("---"):
        end = text.find("\n---", 3)
        block = text[3:end] if end != -1 else ""
    top = {key: _value(value) for key, value in _TOP.findall(block)}
    details = {key: _value(value) for key, value in _DETAIL.findall(block)}
    observations = details.get("observations")
    return {
        "id": str(top.get("id") or path.name[:4]),
        "title": top.get("title"),
        "status": top.get("status"),
        "path": str(path),
        "capability": details.get("capability"),
        "observations": observations if isinstance(observations, list) else [],
        "change": {
            "file": details.get("change_file"),
            "commit": details.get("change_commit"),
            "commit_date": details.get("change_commit_date"),
        }
        if details.get("change_commit")
        else None,
    }


def list_files(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    return sorted(path for path in directory.iterdir() if _LESSON_FILE.match(path.name))
