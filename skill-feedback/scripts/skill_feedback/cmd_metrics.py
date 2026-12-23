"""`digest`, `lesson new` and `lessons` (tasks 0060/0062, ADR 0023 D5-D7).

Read-only over the ledger and note files, numbers only: no qualitative label is
printed (a test holds the digest text to a deny-list). ``lesson new`` is the one
writer here: it creates a new lesson file and never edits an existing one.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from .cluster import cluster_notes, open_actionable
from .inventory import feedback_dir, known_skills
from .lessons import (
    commit_date,
    lessons_dir,
    list_files,
    new_uid,
    parse,
    render,
    repo_root,
    resolve_change,
    write_new,
)
from .model import FeedbackError, NotFound, UsageError, _validate_skill_name
from .read_common import _latest_dispositions, _timestamp
from .read_metrics import (
    COLLAPSE_WINDOW_DAYS,
    LEVEL_BY_CODE,
    latest_ratings,
    legacy_praise_report,
    new_note_counts,
    rating_effect,
    rating_summary,
    split_legacy_praise,
    usage_collapse,
)
from .read_model import (
    TaskStatusResolver,
    _parse_entries,
    authoritative_entries,
)
from .storage import _read_events
from .cli_options import (
    ParserSpec,
    _parser,
)
from .read_metrics import (
    EFFECT_MINIMUM_RATINGS,
)

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
DIGEST_VERSION = 1
MIN_GROUP = 2


def _date(value: str, flag: str) -> datetime:
    if not _DATE.fullmatch(value or ""):
        raise UsageError(f"{flag} must be a date YYYY-MM-DD")
    try:
        return datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise UsageError(f"{flag} {value!r} is not a calendar date") from exc


def _events(include_test: bool) -> list[dict]:
    events = _read_events()
    if include_test:
        return events
    return [event for event in events if event.get("origin") != "test"]


def _in(event: dict, since: datetime, until: datetime) -> bool:
    occurred = _timestamp(event["occurred_at"])
    return since <= occurred < until


# ---- digest --------------------------------------------------------------------


def _skill_digest(
    skill: str,
    *,
    entries: list[dict] | None,
    ratings: list[dict],
    notes: dict[str, int],
    dispositions: dict[str, dict],
    collapsed: list[dict],
    resolver: TaskStatusResolver,
    since: datetime,
    until: datetime,
) -> dict:
    rated = rating_summary(
        [
            event
            for event in ratings
            if (event.get("skill") or {}).get("name") == skill
            and _in(event, since, until)
        ]
    )
    follow = {"resolved": 0, "acted_upon": 0, "tasked_open": 0, "task_done": 0}
    groups = {"new": 0, "grown": 0, "new_ids": []}
    since_day = since.date().isoformat()
    until_day = until.date().isoformat()
    if entries is not None:
        for entry in entries:
            fields = resolver.fields(entry)
            if entry.get("status") in ("open", "planned") and fields["task"]:
                follow["tasked_open"] += 1
            if fields["task_status"] == "done":
                follow["task_done"] += 1
            disposition = dispositions.get(entry["id"])
            if disposition is None or not _in(disposition, since, until):
                continue
            if entry.get("status") == "resolved":
                follow["resolved"] += 1
            if fields["acted_upon"]:
                follow["acted_upon"] += 1
        for group in cluster_notes(open_actionable(entries)):
            if group["count"] < MIN_GROUP or not group["last_date"]:
                continue
            if not since_day <= group["last_date"] < until_day:
                continue
            if group["first_date"] >= since_day:
                groups["new"] += 1
                groups["new_ids"].append(group["ids"])
            else:
                groups["grown"] += 1
    return {
        "skill": skill,
        "new_notes": {"total": sum(notes.values()), **dict(sorted(notes.items()))},
        "ratings": {
            "count": rated["ratings"],
            "unknown": rated["unknown"],
            "median": rated["median"],
            "median_code": rated["median_code"],
            "median_withheld": rated["median_withheld"],
            "by_source": {
                source: {
                    "count": part["ratings"],
                    "unknown": part["unknown"],
                    "median": part["median"],
                    "median_code": part["median_code"],
                }
                for source, part in rated["by_source"].items()
            },
        },
        "follow_through": follow,
        "note_groups": groups,
        "usage_collapse": collapsed,
        "notes_readable": entries is not None,
    }


def _active(report: dict) -> bool:
    return bool(
        report["new_notes"]["total"]
        or report["ratings"]["count"]
        or report["follow_through"]["resolved"]
        or report["follow_through"]["acted_upon"]
        or report["note_groups"]["new"]
        or report["note_groups"]["grown"]
        or report["usage_collapse"]
    )


def build_digest(args: argparse.Namespace) -> dict:
    since = _date(args.since, "--since")
    until = _date(args.until, "--until") if args.until else datetime.now(timezone.utc)
    if since >= until:
        raise UsageError("--since must be earlier than --until")
    skills = [_validate_skill_name(name) for name in args.skill or []]
    events = _events(args.include_test)
    # Task 0085: pre-ADR-0023 praise stays out of the note counts by default.
    include_legacy = getattr(args, "include_legacy_praise", False)
    kept, legacy = split_legacy_praise(events)
    if not include_legacy:
        events = kept
    ratings = latest_ratings(events)
    notes = new_note_counts(events, after=since, before=until)
    dispositions = _latest_dispositions(events)
    collapse = usage_collapse(events, until=until)
    resolver = TaskStatusResolver()
    names = skills or sorted(
        set(known_skills())
        | set(notes)
        | set(collapse)
        | {(event.get("skill") or {}).get("name") for event in ratings} - {None}
    )
    reports: list[dict] = []
    errors: dict[str, str] = {}
    for skill in names:
        try:
            entries = authoritative_entries(_parse_entries(skill))
        except (FeedbackError, OSError) as exc:
            if skills:
                raise
            entries = None
            errors[skill] = str(exc)
        report = _skill_digest(
            skill,
            entries=entries,
            ratings=ratings,
            notes=notes.get(skill, {}),
            dispositions=dispositions,
            collapsed=collapse.get(skill, []),
            resolver=resolver,
            since=since,
            until=until,
        )
        if skills or _active(report):
            reports.append(report)
    resolved = {
        report["skill"]: report["follow_through"]["resolved"]
        for report in reports
        if report["follow_through"]["resolved"]
    }
    return {
        "version": DIGEST_VERSION,
        "ok": True,
        "since_inclusive": since.date().isoformat(),
        "until_exclusive": until.isoformat().replace("+00:00", "Z"),
        "collapse_window_days": COLLAPSE_WINDOW_DAYS,
        "skills": reports,
        "resolved_since": {"total": sum(resolved.values()), "by_skill": resolved},
        "note_errors": errors,
        "excluded": {
            "legacy_praise": legacy_praise_report(
                legacy,
                included=include_legacy,
                skills=set(skills),
                after=since,
                before=until,
            )
        },
        "rules": {
            "origin": "test-origin events excluded unless --include-test",
            "ratings": "latest rating per session; lower median; unknown counted apart; "
            "by_source per source tier, blended median withheld when sources differ",
            "follow_through": "resolved/acted_upon: latest disposition inside the "
            "window; tasked_open/task_done: current counts",
            "note_groups": f"cluster groups of >= {MIN_GROUP} open notes whose newest "
            "note is in the window; new = first note also in the window",
            "usage_collapse": f"features with uses before the last {COLLAPSE_WINDOW_DAYS} "
            "days of the window and none inside them",
        },
    }


def resolved_line(digest: dict) -> str:
    resolved = digest["resolved_since"]
    parts = ", ".join(f"{name} {count}" for name, count in resolved["by_skill"].items())
    return (
        f"skill-feedback: {resolved['total']} reported note(s) resolved since "
        f"{digest['since_inclusive']}" + (f" ({parts})" if parts else "")
    )


def _digest_text(digest: dict) -> list[str]:
    lines = [
        f"digest {digest['since_inclusive']} .. {digest['until_exclusive']} "
        "(test origin excluded unless --include-test)"
    ]
    for report in digest["skills"]:
        lines.append(report["skill"])
        notes = report["new_notes"]
        kinds = ", ".join(
            f"{kind} {count}" for kind, count in notes.items() if kind != "total"
        )
        lines.append(
            f"  new notes: {notes['total']}" + (f" ({kinds})" if kinds else "")
        )
        rated = report["ratings"]
        median = (
            f"{rated['median']} ({LEVEL_BY_CODE[rated['median_code']].signed})"
            if rated["median"]
            else "-"
        )
        lines.append(
            f"  ratings: {rated['count']} (unknown {rated['unknown']}), median {median}"
            + (f" [withheld: {rated['median_withheld']}]" if rated["median_withheld"] else "")
        )
        for source, part in rated["by_source"].items():
            part_median = (
                f"{part['median']} ({LEVEL_BY_CODE[part['median_code']].signed})"
                if part["median"]
                else "-"
            )
            lines.append(
                f"    {source}: {part['count']} (unknown {part['unknown']}), "
                f"median {part_median}"
            )
        follow = report["follow_through"]
        lines.append(
            f"  follow-through: resolved {follow['resolved']}, acted upon "
            f"{follow['acted_upon']} (in window); tasked open {follow['tasked_open']}, "
            f"task done {follow['task_done']} (current)"
        )
        groups = report["note_groups"]
        lines.append(
            f"  open note groups (>= {MIN_GROUP} notes): new {groups['new']}, "
            f"grown {groups['grown']}"
        )
        for item in report["usage_collapse"]:
            lines.append(
                f"  zero uses in the last {digest['collapse_window_days']} days: "
                f"{item['feature']} ({item['uses_before']} earlier uses, last "
                f"{item['last_used']})"
            )
        if not report["notes_readable"]:
            lines.append("  notes: unreadable (see --json note_errors)")
    if not digest["skills"]:
        lines.append("no recorded activity in the window")
    legacy = digest["excluded"]["legacy_praise"]
    if legacy["count"]:
        lines.append(
            f"excluded: {legacy['count']} praise note(s) recorded before "
            f"{legacy['cutoff_exclusive']} (--include-legacy-praise restores them)"
        )
    lines.append(resolved_line(digest))
    return lines


def cmd_digest(args: argparse.Namespace) -> int:
    digest = build_digest(args)
    if args.json:
        print(json.dumps(digest, indent=2))
        return 0
    if args.brief:
        print(resolved_line(digest))
        return 0
    print("\n".join(_digest_text(digest)))
    for name, message in digest["note_errors"].items():
        print(f"warning: {name}: {message}", file=sys.stderr)
    return 0


# ---- lessons -------------------------------------------------------------------


def _docs(skill: str) -> Path:
    return feedback_dir(skill).parent


def cmd_lesson(args: argparse.Namespace) -> int:
    skill = _validate_skill_name(args.skill)
    capability = args.capability or skill
    observations = list(
        dict.fromkeys(
            part.strip() for part in args.observations.split(",") if part.strip()
        )
    )
    if not observations:
        raise UsageError("--observations needs at least one observation id")
    title = " ".join(args.title.split())
    if not title:
        raise UsageError("--title must not be empty")
    events = _read_events()
    known = {
        (event.get("payload") or {}).get("feedback_id"): (event.get("skill") or {}).get(
            "name"
        )
        for event in events
        if event.get("event_type") == "observation.recorded"
    }
    missing = [item for item in observations if item not in known]
    if missing:
        raise NotFound("observation id(s) not in the ledger: " + ", ".join(missing))
    directory = lessons_dir(_docs(skill))
    repo = repo_root(directory.parent if directory.parent.is_dir() else Path.cwd())
    change = resolve_change(repo, args.change)
    owner = args.owner or os.environ.get("SKILL_FEEDBACK_BY") or "agent"
    uid = new_uid()
    today = datetime.now(timezone.utc).date().isoformat()

    def render_for(number: str) -> str:
        return render(
            number=number,
            uid=uid,
            title=title,
            skill=skill,
            capability=capability,
            observations=observations,
            change=change,
            owner=owner,
            today=today,
        )

    path, number = write_new(directory, title, render_for)
    result = {
        "version": 1,
        "ok": True,
        "skill": skill,
        "lesson": {
            "id": number,
            "uid": uid,
            "path": str(path),
            "title": title,
            "capability": capability,
            "observations": observations,
            "observation_skills": {item: known[item] for item in observations},
            "change": change,
        },
        "next": [f"skill-feedback lessons {skill}"],
    }
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"wrote lesson {number}: {path}")
        print(f"  observations: {', '.join(observations)}")
        print(
            f"  change: {change['file']} @ {change['commit'][:12]} ({change['commit_date']})"
        )
    return 0


def _lesson_effect(
    lesson: dict, ratings: list[dict], minimum: int, repo: Path | None
) -> dict:
    change = lesson["change"]
    if not change or not lesson["capability"]:
        return {"state": "no_linked_change"}
    date = commit_date(repo, change["commit"]) if repo is not None else None
    source = "git"
    if date is None:
        date, source = change.get("commit_date"), "record"
    if not date:
        return {"state": "no_commit_date"}
    try:
        at = _timestamp(date)
    except (ValueError, FeedbackError):
        return {"state": "no_commit_date"}
    effect = rating_effect(
        ratings, capability=lesson["capability"], at=at, minimum=minimum
    )
    return {**effect, "split_at": date, "date_source": source}


def cmd_lessons(args: argparse.Namespace) -> int:
    skill = _validate_skill_name(args.skill)
    if args.minimum < 1:
        raise UsageError("--minimum must be at least 1")
    directory = lessons_dir(_docs(skill))
    try:
        repo = repo_root(directory.parent) if directory.parent.is_dir() else None
    except NotFound:
        repo = None
    ratings = latest_ratings(_events(args.include_test))
    items = []
    for path in list_files(directory):
        lesson = parse(path)
        lesson["effect"] = _lesson_effect(lesson, ratings, args.minimum, repo)
        items.append(lesson)
    result = {
        "version": 1,
        "ok": True,
        "skill": skill,
        "directory": str(directory),
        "minimum_ratings_per_side": args.minimum,
        "lessons": items,
    }
    if args.json:
        print(json.dumps(result, indent=2))
        return 0
    if not items:
        print(f"no lessons in {directory}")
        return 0
    for lesson in items:
        print(f"{lesson['id']}  {lesson['title']}")
        effect = lesson["effect"]
        if effect["state"] == "no_linked_change":
            print("  effect: no linked change")
            continue
        if effect["state"] == "no_commit_date":
            print("  effect: commit date unavailable")
            continue
        before, after = effect["before"], effect["after"]
        state = (
            "measured"
            if effect["state"] == "measured"
            else f"not yet measurable (needs {effect['minimum_ratings_per_side']} "
            "rated per side)"
        )
        print(
            f"  {lesson['capability']} around {effect['split_at']}: before "
            f"{before['rated']} rated, median {before['median'] or '-'}; after "
            f"{after['rated']} rated, median {after['median'] or '-'}: {state}"
        )
    return 0


# ---------------------------------------------------------------------------
# Parser specs (task 0087): this family's parsers live beside its handlers;
# `commands` collects PARSER_SPECS into the one command registry.
# ---------------------------------------------------------------------------


def _build_digest(prog: str) -> argparse.ArgumentParser:
    p = _parser(
        prog,
        "Counts since a date per skill: new notes by kind, ratings and median level, "
        "notes resolved or acted upon, new open-note groups, and features whose use "
        "stopped. Numbers only.",
    )
    p.add_argument("--since", required=True, help="inclusive start date YYYY-MM-DD")
    p.add_argument("--until", help="exclusive end date YYYY-MM-DD (default: now)")
    p.add_argument("--skill", action="append", help="limit to these skills")
    p.add_argument(
        "--include-test",
        action="store_true",
        help="include events whose origin is test (excluded by default)",
    )
    p.add_argument(
        "--include-legacy-praise",
        action="store_true",
        help="count praise recorded before ADR 0023 (2026-11-21); excluded by default "
        "and reported under excluded.legacy_praise",
    )
    p.add_argument(
        "--brief",
        action="store_true",
        help="print one 'N reported notes resolved since DATE' line (SessionStart hook)",
    )
    p.add_argument("--json", action="store_true")
    return p


def _build_lesson(prog: str) -> argparse.ArgumentParser:
    p = _parser(
        prog,
        "Write a lesson record (ADR 0023 D7): a new file in the skill's docs/lessons/ "
        "linking observation ids and the change (FILE@COMMIT) it led to.",
    )
    p.add_argument("action", choices=("new",))
    p.add_argument("skill")
    p.add_argument("--title", required=True)
    p.add_argument(
        "--observations", required=True, help="comma-separated observation ids (fb-...)"
    )
    p.add_argument(
        "--change",
        required=True,
        help="FILE@COMMIT in the skill's git repository (read-only git)",
    )
    p.add_argument(
        "--capability",
        help="capability whose ratings measure the effect (default: SKILL)",
    )
    p.add_argument(
        "--owner", help="lesson owner (default: $SKILL_FEEDBACK_BY or agent)"
    )
    p.add_argument("--json", action="store_true")
    return p


def _build_lessons(prog: str) -> argparse.ArgumentParser:
    p = _parser(
        prog,
        "List a skill's lessons with the measured effect: the linked capability's "
        "rating distribution before and after the change's commit date, or "
        "'not yet measurable'.",
    )
    p.add_argument("skill")
    p.add_argument(
        "--minimum",
        type=int,
        default=EFFECT_MINIMUM_RATINGS,
        help=f"rated (non-unknown) ratings needed on each side (default "
        f"{EFFECT_MINIMUM_RATINGS})",
    )
    p.add_argument(
        "--include-test",
        action="store_true",
        help="include events whose origin is test (excluded by default)",
    )
    p.add_argument("--json", action="store_true")
    return p


PARSER_SPECS: dict[str, ParserSpec] = {
    "digest": ParserSpec(_build_digest),
    "lesson": ParserSpec(_build_lesson),
    "lessons": ParserSpec(_build_lessons),
}
