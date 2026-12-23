"""Closable notes: the linked task is done but the note is still undispositioned (task 0083).

A note is *closable* when its ledger ``links.task`` resolves to a task file whose
frontmatter status is ``done`` while the note's own status is open, planned or
fix_candidate. Each one gets the closing sequence the CLI will accept:

1. ``verify SKILL ID --release X --test PATH[::node]`` -- concrete only when the
   task's evidence section names a test file that resolves the way ``verify``
   resolves it, and the skill's CHANGELOG has a dated release on or after the
   task's completion date; otherwise a template with ``<PLACEHOLDER>`` parts and
   the reasons it could not be filled.
2. ``triage ... --status fix_candidate`` for a planned note (planned -> resolved
   is an illegal transition).
3. ``triage ... --status resolved --receipt-id <RECEIPT_ID>`` with the id the
   verify step prints (resolved always needs a passing receipt).

Nothing here writes or resolves anything; closing stays an explicit act. Only
the task file (frontmatter and its evidence section) and the CHANGELOG are read,
never a note body.
"""

from __future__ import annotations

import hashlib
import re
import shlex
from pathlib import Path

from .inventory import changelog_releases, skill_changelog
from .model import FeedbackError
from .read_model import (
    LedgerIndex,
    TASK_DONE_STATUSES,
    TaskStatusResolver,
    _parse_entries,
    authoritative_entries,
)

CLOSABLE_STATUSES = ("open", "planned", "fix_candidate")
RELEASE_PLACEHOLDER = "<RELEASE>"
TEST_PLACEHOLDER = "<TEST_PATH[::NODE]>"
RECEIPT_PLACEHOLDER = "<RECEIPT_ID>"

_EVIDENCE_HEADING = re.compile(
    r"(?im)^##[ \t]+(?:completion evidence|evidence|verification)\b.*$"
)
_NEXT_HEADING = re.compile(r"(?m)^## ")
# A path whose file name is test_*.py or *_test.py, optionally with ::node parts.
_TEST_REF = re.compile(
    r"(?<![\w/.-])((?:/?[\w.-]+/)*(?:test_[\w-]*|[\w-]+_test)\.py(?:::[\w.]+)*)"
)
_TOP_UPDATED = re.compile(r"(?m)^updated:[ \t]*['\"]?(\d{4}-\d{2}-\d{2})")
_TRANSITION_ITEM = re.compile(r"(?m)^[ \t]*- ")
_TO_DONE = re.compile(r"\bto:[ \t]*['\"]?done\b")
_AT_DATE = re.compile(r"\bat:[ \t]*['\"]?(\d{4}-\d{2}-\d{2})")
_TASK_HINT = re.compile(r"(?<![\w/:-])(?:(?:[a-z][a-z0-9-]*):task-\d{4}|(?i:task)[ -]\d{4})(?![\w/])")
_SUPERSEDED = re.compile(r"(?m)^status:\s*['\"]?superseded['\"]?\s*$")
_TASK_ROLE = re.compile(r"(?m)^role:\s*['\"]?task['\"]?\s*$")
_SUCCESSOR = re.compile(r"(?m)^superseded_by:[ \t]*['\"]?([^'\"\s]+)")
_FORK_TASK_PATH = re.compile(r"~/Git/([a-z][a-z0-9-]*)/dev/docs/tasks/(\d{4})-[a-z0-9-]+\.md")


def is_closable(entry: dict, fields: dict) -> bool:
    return (
        entry.get("status") in CLOSABLE_STATUSES
        and fields.get("task_status") in TASK_DONE_STATUSES
    )


def _frontmatter_and_body(text: str) -> tuple[str, str]:
    if text.startswith("---"):
        end = text.find("\n---", 3)
        if end != -1:
            return text[3:end], text[end + 4 :]
    return "", text


def task_done_date(frontmatter: str) -> str | None:
    """The date of the last ``to: done`` transition, else the top-level ``updated``."""
    done = None
    marker = frontmatter.find("transitions:")
    if marker != -1:
        items = _TRANSITION_ITEM.split(frontmatter[marker:])[1:]
        for item in items:
            at = _AT_DATE.search(item)
            if _TO_DONE.search(item) and at:
                done = at.group(1)
    if done:
        return done
    updated = _TOP_UPDATED.search(frontmatter)
    return updated.group(1) if updated else None


def evidence_tests(body: str) -> list[str]:
    """Test ids named in the task's evidence section(s), in order, deduplicated."""
    found: list[str] = []
    for heading in _EVIDENCE_HEADING.finditer(body):
        following = _NEXT_HEADING.search(body, heading.end())
        section = body[heading.end() : following.start() if following else len(body)]
        for match in _TEST_REF.finditer(section):
            if match.group(1) not in found:
                found.append(match.group(1))
    return found


def _workspace(changelog: Path | None, task_file: Path) -> Path:
    """The skill workspace ``verify`` resolves a relative test against."""
    if changelog is not None:
        artifact = changelog.parent
        return artifact.parent if artifact.name == "public" else artifact
    # <workspace>/dev/docs/tasks/N.md or <workspace>/docs/tasks/N.md
    root = task_file.parent.parent.parent
    return root.parent if root.name == "dev" else root


def _resolves(test_id: str, workspace: Path) -> bool:
    """Mirror verify's lookup, minus the cwd-relative candidate (not reproducible)."""
    file_part = Path(test_id.split("::", 1)[0])
    if file_part.is_absolute():
        return file_part.is_file()
    return any(
        candidate.is_file()
        for candidate in (workspace / file_part, workspace / "dev" / file_part)
    )


def _release_on_or_after(releases: list[dict], done: str) -> str | None:
    """The earliest dated release on or after *done* (newest of that day)."""
    eligible = [item for item in releases if item["date"] >= done]
    if not eligible:
        return None
    earliest = min(item["date"] for item in eligible)
    return next(item["version"] for item in eligible if item["date"] == earliest)


class ClosingPlanner:
    """Builds closing commands; caches task files and CHANGELOG reads per skill."""

    def __init__(self, tasks: TaskStatusResolver) -> None:
        self.tasks = tasks
        self._releases: dict[str, tuple[Path | None, list[dict] | None]] = {}

    def _changelog(self, skill: str) -> tuple[Path | None, list[dict] | None]:
        if skill not in self._releases:
            try:
                path = skill_changelog(skill)
            except FeedbackError:
                path = None
            releases = None
            if path is not None:
                try:
                    releases = changelog_releases(path.read_text(encoding="utf-8"))
                except (OSError, UnicodeDecodeError):
                    releases = None
            self._releases[skill] = (path, releases)
        return self._releases[skill]

    def plan(self, entry: dict, fields: dict) -> dict:
        skill, feedback_id = entry["skill"], entry["id"]
        project, number = self.tasks.location(skill, fields["task"])
        task_file = fields.get("_task_file") or (
            self.tasks.task_file(project, number) if number else None
        )
        external = project != skill or fields.get("link_basis") == "superseded_chain"
        frontmatter, body = "", ""
        if task_file is not None:
            try:
                text = task_file.read_text(encoding="utf-8", errors="replace")
            except OSError:
                text = ""
            frontmatter, body = _frontmatter_and_body(text)
        done = task_done_date(frontmatter)
        changelog, releases = self._changelog(skill)
        reasons: list[str] = []

        test = None
        named = evidence_tests(body)
        if fields.get("link_basis") == "free_text":
            reasons.append("free_text_task_requires_review")
        if external:
            # verify's automatic evidence lookup is scoped to the note's skill.
            # A release/test from the other project must not be presented as ready.
            reasons.append("external_task_evidence_requires_review")
        elif not named:
            reasons.append("no_test_named")
        elif task_file is not None:
            workspace = _workspace(changelog, task_file)
            test = next((item for item in named if _resolves(item, workspace)), None)
            if test is None:
                reasons.append("test_not_found")

        release = None
        if external:
            pass  # Leave the release unbound until an operator verifies the cross-project fix.
        elif releases is None:
            reasons.append("no_changelog")
        elif done is None:
            reasons.append("no_done_date")
        else:
            release = _release_on_or_after(releases, done)
            if release is None:
                reasons.append("no_release_after_done")

        q = shlex.quote
        verify = (
            f"skill-feedback verify {q(skill)} {q(feedback_id)} "
            f"--release {q(release) if release else RELEASE_PLACEHOLDER} "
            f"--test {q(test) if test else TEST_PLACEHOLDER}"
        )
        steps = [verify]
        if entry["status"] == "planned":
            steps.append(
                f"skill-feedback triage {q(skill)} {q(feedback_id)} --status fix_candidate "
                f"--note {q(f'Task {number} is done; verifying.')}"
            )
        shipped = f" in {release}" if release else ""
        steps.append(
            f"skill-feedback triage {q(skill)} {q(feedback_id)} --status resolved "
            f"--receipt-id {RECEIPT_PLACEHOLDER} "
            f"--note {q(f'Task {number} done; test passes{shipped}.')}"
        )
        return {
            "ready": not reasons,
            "reason": reasons[0] if reasons else None,
            "reasons": reasons,
            "task_done_on": done,
            "release": release,
            "test": test,
            "command": verify,
            "steps": steps,
        }


def _rationale_task(entry: dict, index: LedgerIndex) -> str | None:
    """Use a single unambiguous hint from a ledger-verified rationale, not note text."""
    if entry.get("_integrity") != "verified":
        return None
    disposition = index.dispositions.get(entry["id"])
    prose = (entry.get("_status_projection") or {}).get("note")
    if not isinstance(prose, str) or not disposition:
        return None
    if hashlib.sha256(prose.encode()).hexdigest() != disposition.rationale_sha256:
        return None
    refs = {ref.lower().replace(" ", "-") for ref in _TASK_HINT.findall(prose)}
    return refs.pop() if len(refs) == 1 else None


def _chain_head(path: Path) -> str:
    try:
        with path.open(encoding="utf-8", errors="replace") as handle:
            head, _ = _frontmatter_and_body(handle.read(8192))
            return head
    except OSError:
        return ""


def _superseded_task_file(tasks: TaskStatusResolver, project: str, number: str) -> Path | None:
    active = tasks.task_file(project, number)
    if active is not None:
        return active
    for root in tasks.task_dirs(project):
        archive = root.with_name("archive")
        for path in sorted(archive.glob(f"{number}-*.md")):
            if _TASK_ROLE.search(_chain_head(path)):
                return path
    return None


def _done_successor(tasks: TaskStatusResolver, skill: str, ref: str) -> tuple[str, Path] | None:
    """Follow typed task links, never an arbitrary path, with a bounded cycle check."""
    project, number = tasks.location(skill, ref)
    path = _superseded_task_file(tasks, project, number) if number else None
    seen = set()
    for _ in range(12):
        if path is None or path in seen:
            return None
        seen.add(path)
        head = _chain_head(path)
        if len(seen) > 1 and re.search(r"(?m)^status:\s*['\"]?done['\"]?\s*$", head):
            return ref, path
        successor = _SUCCESSOR.search(head) if _SUPERSEDED.search(head) else None
        if successor is None:
            return None
        ref = successor.group(1)
        fork = _FORK_TASK_PATH.fullmatch(ref)
        if fork:
            root = Path.home() / "Git" / fork.group(1) / "dev/docs/tasks"
            candidate = root / Path(ref).name
            if candidate.resolve() != candidate or not candidate.is_file():
                return None
            project = fork.group(1)
            path, ref = candidate, f"{project}:task-{fork.group(2)}"
        else:
            if "/" in ref:
                return None
            project, number = tasks.location(project, ref)
            path = _superseded_task_file(tasks, project, number) if number else None
    return None


def closable_entries(
    skill: str, tasks: TaskStatusResolver, *, index=None
) -> list[tuple[dict, dict]]:
    """``(entry, task fields)`` for one skill's closable notes, oldest first."""
    if index is None:
        index = LedgerIndex.read()
    entries = authoritative_entries(_parse_entries(skill), index=index)
    found = []
    for entry in entries:
        if entry["status"] not in CLOSABLE_STATUSES:
            continue
        fields = tasks.fields(entry)
        if not fields["task"] and (hint := _rationale_task(entry, index)):
            fields = tasks.fields({**entry, "links": {"task": hint}})
            fields["link_basis"] = "free_text"
        elif fields["task"] and fields["task_status"] != "done":
            successor = _done_successor(tasks, skill, fields["task"])
            if successor:
                target, path = successor
                fields.update(task=target, task_status="done", link_basis="superseded_chain", _task_file=path)
        if is_closable(entry, fields):
            found.append((entry, fields))
    found.sort(key=lambda pair: (pair[0]["date"], pair[0]["time"], pair[0]["id"]))
    return found


def closable_count(skills: list[str]) -> int:
    """How many notes are closable across *skills*; unknown names count zero."""
    tasks = TaskStatusResolver()
    total = 0
    for skill in skills:
        try:
            total += len(closable_entries(skill, tasks))
        except (FeedbackError, OSError, ValueError):
            continue
    return total
