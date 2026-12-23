"""`cluster`: group a skill's open notes and draft proposed tasks (task 0036).

Read-only by default. ``--draft-tasks`` previews one proposed task per group;
``--apply`` writes those drafts into the skill's own task folder, never overwriting
a file and never approving or triaging anything. Grouping is deterministic (see
``cluster.py``); no model is called. Shared terms are body-derived, so they appear
only with ``--terms`` (ADR 0017: default reads carry no body-derived text).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path

from .cluster import (
    CLUSTER_VERSION,
    OPEN_STATUSES,
    PLANNED_STATUSES,
    cluster_notes,
    open_actionable,
)
from .inventory import known_skills
from .model import FeedbackError, UsageError, _now, _utc_now_dt, _validate_skill_name
from .read_model import (
    TaskStatusResolver,
    _parse_entries,
    authoritative_entries,
)
from .storage import LedgerIndexOnce
from .cli_options import (
    ParserSpec,
    _parser,
)
from .cluster import (
    DEFAULT_THRESHOLD,
)
from .model import (
    _positive_int,
)

_TASK_FILE = re.compile(r"^(\d{4})-.*\.md$")


def _candidates(entries: list[dict], *, include_tasked: bool) -> tuple[list[dict], int]:
    """Open notes without a task link; with include_tasked, also tasked and planned.

    Task 0077: planned notes are triaged, so they are never candidates by default
    and never counted as open; --include-tasked brings them back for re-grouping.
    """
    if include_tasked:
        return open_actionable(entries, OPEN_STATUSES + PLANNED_STATUSES), 0
    universe = open_actionable(entries)
    kept = [entry for entry in universe if not (entry.get("links") or {}).get("task")]
    return kept, len(universe) - len(kept)


def _chosen(entries: list[dict], ids: list[str]) -> list[dict]:
    """The notes named by --ids: each must be an open or planned actionable note."""
    eligible = {
        entry["id"]: entry
        for entry in open_actionable(entries, OPEN_STATUSES + PLANNED_STATUSES)
    }
    known = {entry["id"] for entry in entries}
    unknown = [i for i in ids if i not in known]
    if unknown:
        raise UsageError(f"--ids: unknown feedback id(s): {', '.join(unknown)}")
    ineligible = [i for i in ids if i not in eligible]
    if ineligible:
        raise UsageError(
            "--ids: not an open or planned friction/bug/wish/idea note: "
            + ", ".join(ineligible)
        )
    return [eligible[i] for i in dict.fromkeys(ids)]


def _next_number(directory: Path) -> int:
    highest = 0
    if directory.is_dir():
        for path in directory.iterdir():
            match = _TASK_FILE.match(path.name)
            if match:
                highest = max(highest, int(match.group(1)))
    return highest + 1


def _slug(group: dict, terms: bool) -> str:
    words: list[str] = []
    if group["features"]:
        words.append(group["features"][0])
    if terms:
        words.extend(group["terms"][:2])
    slug = re.sub(r"[^a-z0-9]+", "-", " ".join(words).lower()).strip("-")[:48]
    return f"feedback-cluster-{slug}" if slug else "feedback-cluster"


def _triage_command(skill: str, ids: list[str], number: str) -> str:
    return (
        f'for id in {" ".join(ids)}; do skill-feedback triage {skill} "$id" '
        f'--status planned --task task-{number} --note "Grouped into task {number}"; done'
    )


def _grouping_line(skill: str, threshold: float | None) -> str:
    if threshold is None:
        return (
            f"Chosen by note id with `skill-feedback cluster {skill} --ids ...` "
            f"(cluster v{CLUSTER_VERSION}; not a similarity group)."
        )
    return (
        f"Grouped by `skill-feedback cluster {skill}` (cluster v{CLUSTER_VERSION}, "
        f"cosine\nthreshold {threshold})."
    )


def _yaml_str(value: str) -> str:
    return json.dumps(value, ensure_ascii=False)


def _draft_text(
    *,
    skill: str,
    number: str,
    group: dict,
    notes: dict[str, dict],
    threshold: float,
    terms: bool,
) -> str:
    today = _now().strftime("%Y-%m-%d")
    # The uid ends in Z, so its stamp must be UTC (local time was mislabelled).
    stamp = _utc_now_dt().strftime("%Y%m%dT%H%M%S%f")
    digest = hashlib.sha256(" ".join(group["ids"]).encode()).hexdigest()[:8]
    uid = f"task-{stamp}Z-{digest}"
    label = group["features"][0] if group["features"] else "unlabelled feature"
    title = f"Feedback cluster: {label} ({group['count']} notes)"
    kinds = sorted({notes[i]["kind"] for i in group["ids"]})
    summary = (
        f"Proposed by skill-feedback cluster from {group['count']} open {skill} notes "
        f"({group['first_date']} to {group['last_date']}); not approved."
    )
    owner = f"{skill} maintainer"
    source_lines = "\n".join(
        f"- `{i}` ({notes[i]['date']}, {notes[i]['kind']}, "
        f"feature {notes[i].get('feature') or 'none'})"
        for i in group["ids"]
    )
    term_line = (
        f" Shared terms (body-derived): {', '.join(group['terms'])}."
        if terms and group["terms"]
        else ""
    )
    features = ", ".join(group["features"]) or "none recorded"
    return f"""---
schema_version: 2
id: "{number}"
uid: {uid}
title: {_yaml_str(title)}
role: task
status: todo
summary: {_yaml_str(summary)}
created: "{today}"
updated: "{today}"
owner: {owner}
supersedes: ""
superseded_by: ""
engineering_document:
  version: 1
  contract_tier: full
  role: task
  id: "{number}"
  uid: {uid}
  title: {_yaml_str(title)}
  state: todo
  authority:
    kind: work-state
    owner: {owner}
    scope: Task {number} of {skill}
  created: "{today}"
  updated: "{today}"
  transition_history: unverified
  transitions: []
  relationships: []
  details:
    criteria: [criterion:AC-1]
---

# Task {number}: {title}

**Proposed {today} by `skill-feedback cluster`, not approved.** A deterministic
word-overlap group of open feedback notes. The owner reads the notes, rewrites
Problem, Scope and Done when, then approves or deletes this draft; it stays
unapproved until then (its state is `todo`, the only initial task state the
engineering document contract allows; this banner is what marks it proposed).

## Source

{group["count"]} open notes for `{skill}`, {group["first_date"]} to {group["last_date"]}
(kinds: {", ".join(kinds)}; features: {features}):

{source_lines}

{_grouping_line(skill, threshold)}{term_line} After review, link the notes to this task:

```bash
{_triage_command(skill, group["ids"], number)}
```

## Problem

{group["count"]} open notes recur between {group["first_date"]} and {group["last_date"]}.
Read them with `skill-feedback review {skill} --open --text` and state the shared
defect here.

## Scope

To be written by the owner after reading the source notes.

## Out of scope

To be written by the owner.

## Done when

- AC-1: (placeholder) the recurring problem in the source notes no longer reproduces;
  the owner makes this measurable before approval.

## Completion evidence

Keep empty until evidence exists.
"""


def _write_new(directory: Path, number: int, slug: str, render) -> tuple[Path, str]:
    """Create the draft with O_EXCL, moving to the next number on collision."""
    directory.mkdir(parents=True, exist_ok=True)
    for _ in range(100):
        text_number = f"{number:04d}"
        path = directory / f"{text_number}-{slug}.md"
        clash = any(
            _TASK_FILE.match(p.name) and p.name.startswith(f"{text_number}-")
            for p in directory.iterdir()
        )
        if not clash:
            try:
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
            except FileExistsError:
                number += 1
                continue
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(render(text_number))
            return path, text_number
        number += 1
    raise FeedbackError(f"could not find a free task number in {directory}")


def _skill_report(
    skill: str,
    entries: list[dict],
    args: argparse.Namespace,
    resolver: TaskStatusResolver,
) -> dict:
    universe = open_actionable(entries)
    chosen = getattr(args, "ids", None)
    if chosen:
        candidates, tasked = _chosen(entries, chosen), 0
        groups = cluster_notes(candidates, one_group=True)
        shown = groups
    else:
        candidates, tasked = _candidates(entries, include_tasked=args.include_tasked)
        groups = cluster_notes(candidates, threshold=args.threshold)
        shown = [group for group in groups if group["count"] >= args.min_size]
    # Each group keeps its listing number, so `--group N` names the group that
    # `cluster SKILL` (same options) printed as group N (task 0092 AC-4).
    numbered = list(enumerate(shown, start=1))
    selected = getattr(args, "group", None)
    if selected is not None:
        if selected > len(shown):
            raise UsageError(
                f"--group {selected}: {skill} lists {len(shown)} group(s) with these "
                "options; run `skill-feedback cluster "
                f"{skill}` to see their numbers"
            )
        numbered = [numbered[selected - 1]]
    notes = {entry["id"]: entry for entry in candidates}
    report = {
        "skill": skill,
        "open": len(universe),
        "planned": len(open_actionable(entries, PLANNED_STATUSES)),
        "oldest_open": min((entry["date"] for entry in universe), default=None),
        "tasked_skipped": tasked,
        "candidates": len(candidates),
        "groups": [],
        "ungrouped": 0
        if chosen
        else sum(group["count"] for group in groups if group["count"] < args.min_size),
        **({"chosen_ids": list(dict.fromkeys(chosen))} if chosen else {}),
        **({"selected_group": selected} if selected is not None else {}),
    }
    directory = resolver.task_dirs(skill)[0] if resolver.task_dirs(skill) else None
    next_number = _next_number(directory) if directory is not None else 1
    for position, group in numbered:
        item = {
            "group": position,
            "ids": group["ids"],
            "count": group["count"],
            "first_date": group["first_date"],
            "last_date": group["last_date"],
            "features": group["features"],
            "kinds": sorted({notes[i]["kind"] for i in group["ids"]}),
        }
        if args.terms:
            item["terms"] = group["terms"]
        if args.draft_tasks:
            if directory is None:
                item["draft"] = {"error": "no task folder resolvable for this skill"}
            else:
                slug = _slug(group, args.terms)

                def render(number: str, group=group) -> str:
                    return _draft_text(
                        skill=skill,
                        number=number,
                        group=group,
                        notes=notes,
                        threshold=None if chosen else args.threshold,
                        terms=args.terms,
                    )

                if args.apply:
                    path, number = _write_new(directory, next_number, slug, render)
                    next_number = int(number) + 1
                    written = True
                else:
                    number = f"{next_number:04d}"
                    path = directory / f"{number}-{slug}.md"
                    next_number += 1
                    written = False
                item["draft"] = {
                    "number": number,
                    "path": str(path),
                    "written": written,
                    "state": "todo",
                    "proposed": True,
                    "approved": False,
                    "next": _triage_command(skill, group["ids"], number),
                }
        report["groups"].append(item)
    return report


def cmd_cluster(args: argparse.Namespace) -> int:
    if bool(args.skill) == bool(args.all):
        raise UsageError("give exactly one of SKILL or --all")
    if args.apply and not args.draft_tasks:
        raise UsageError("--apply requires --draft-tasks")
    if args.apply and args.all:
        raise UsageError(
            "--apply writes drafts for one skill at a time; name the SKILL"
        )
    if args.min_size < 2:
        raise UsageError("--min-size must be at least 2")
    if not 0 < args.threshold <= 1:
        raise UsageError("--threshold must be in (0, 1]")
    if args.ids is not None:
        args.ids = [item.strip() for item in args.ids.split(",") if item.strip()]
        if not args.ids:
            raise UsageError("--ids needs at least one feedback id (a,b,c)")
        if not args.skill:
            raise UsageError("--ids names notes of one skill; give SKILL, not --all")
        if args.include_tasked:
            raise UsageError("--ids already chooses the notes; drop --include-tasked")
    if getattr(args, "group", None) is not None:
        if not args.skill:
            raise UsageError("--group selects a group of one skill; give SKILL")
        if args.ids is not None:
            raise UsageError("--group and --ids both choose the notes; give one")
    skills = [_validate_skill_name(args.skill)] if args.skill else known_skills()
    ledger = LedgerIndexOnce()
    resolver = TaskStatusResolver()
    reports: list[dict] = []
    planned_total = 0
    errors: dict[str, str] = {}
    for skill in skills:
        try:
            entries = authoritative_entries(_parse_entries(skill), index=ledger.get())
        except (FeedbackError, OSError) as exc:
            if args.skill:
                raise
            errors[skill] = str(exc)
            continue
        report = _skill_report(skill, entries, args, resolver)
        planned_total += report["planned"]
        if args.skill or report["open"]:
            reports.append(report)
    payload = {
        "version": 1,
        "ok": not errors,
        "cluster_version": CLUSTER_VERSION,
        "threshold": args.threshold,
        "min_size": args.min_size,
        "include_tasked": args.include_tasked,
        "terms_included": args.terms,
        "skills": reports,
        "errors": errors,
    }
    if args.json:
        print(json.dumps(payload, indent=2))
        return 0 if not errors else 1
    for report in reports:
        print(
            f"{report['skill']:<24} open={report['open']:<4} "
            f"planned={report['planned']:<4} "
            f"oldest={report['oldest_open'] or '-':<10} groups={len(report['groups'])} "
            f"(>= {args.min_size} notes) ungrouped={report['ungrouped']} "
            f"tasked-skipped={report['tasked_skipped']}"
        )
        if args.all and not args.draft_tasks:
            continue
        for group in report["groups"]:
            number = group["group"]
            features = ", ".join(group["features"]) or "none"
            print(
                f"  group {number} · {group['count']} notes · "
                f"{group['first_date']}..{group['last_date']} · "
                f"kinds {', '.join(group['kinds'])} · features {features}"
            )
            print(f"    ids: {' '.join(group['ids'])}")
            if "terms" in group:
                print(f"    terms (body-derived): {', '.join(group['terms'])}")
            draft = group.get("draft")
            if draft and "error" in draft:
                print(f"    draft: {draft['error']}")
            elif draft:
                verb = "wrote" if draft["written"] else "would write"
                print(f"    draft: {verb} {draft['path']} (proposed, not approved)")
                print(f"    next: {draft['next']}")
    if args.all:
        total = sum(report["open"] for report in reports)
        planned = planned_total
        groups = sum(len(report["groups"]) for report in reports)
        print(
            f"\nportfolio: {total} open actionable notes ({planned} planned, "
            f"not counted), {groups} groups, "
            f"{len(reports)} skills with open notes"
        )
    if args.draft_tasks and not args.apply:
        print("\ndry run: nothing written; add --apply to write the drafts")
    for name, message in errors.items():
        print(f"warning: {name}: {message}", file=sys.stderr)
    return 0 if not errors else 1


# ---------------------------------------------------------------------------
# Parser specs (task 0087): this family's parsers live beside its handlers;
# `commands` collects PARSER_SPECS into the one command registry.
# ---------------------------------------------------------------------------


def _build_cluster(prog: str) -> argparse.ArgumentParser:
    p = _parser(
        prog,
        "Group a skill's open friction/bug/wish/idea notes by feature and word overlap; "
        "optionally draft one proposed task per group.",
    )
    p.add_argument("skill", nargs="?", help="skill to cluster")
    p.add_argument(
        "--all", action="store_true", help="every skill: one portfolio line each"
    )
    p.add_argument(
        "--include-tasked",
        action="store_true",
        help="also cluster notes already linked to a task, planned ones included",
    )
    p.add_argument(
        "--threshold",
        type=float,
        default=DEFAULT_THRESHOLD,
        help=f"cosine similarity joining two notes (default {DEFAULT_THRESHOLD})",
    )
    p.add_argument(
        "--min-size",
        type=int,
        default=2,
        help="smallest group reported or drafted (default 2)",
    )
    p.add_argument(
        "--terms",
        action="store_true",
        help="show each group's shared terms (body-derived; opt-in per ADR 0017)",
    )
    p.add_argument(
        "--draft-tasks",
        action="store_true",
        help="draft one proposed task per group (dry run unless --apply)",
    )
    p.add_argument(
        "--apply",
        action="store_true",
        help="with --draft-tasks: write the drafts (never overwrites, never triages)",
    )
    p.add_argument(
        "--ids",
        metavar="ID,ID,...",
        help="form one group from these open or planned notes of SKILL, whatever "
        "their similarity (with --draft-tasks: draft one task from them)",
    )
    p.add_argument(
        "--group",
        type=_positive_int,
        metavar="N",
        help="only group N as numbered by `cluster SKILL` with the same options "
        "(with --draft-tasks: draft that group alone)",
    )
    p.add_argument("--json", action="store_true")
    return p


PARSER_SPECS: dict[str, ParserSpec] = {
    "cluster": ParserSpec(_build_cluster),
}
