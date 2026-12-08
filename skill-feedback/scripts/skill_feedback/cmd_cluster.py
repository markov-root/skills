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

_TASK_FILE = re.compile(r"^(\d{4})-.*\.md$")


def _candidates(entries: list[dict], *, include_tasked: bool) -> tuple[list[dict], int]:
    universe = open_actionable(entries)
    if include_tasked:
        return universe, 0
    kept = [entry for entry in universe if not (entry.get("links") or {}).get("task")]
    return kept, len(universe) - len(kept)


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

Grouped by `skill-feedback cluster {skill}` (cluster v{CLUSTER_VERSION}, cosine
threshold {threshold}).{term_line} After review, link the notes to this task:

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
    candidates, tasked = _candidates(entries, include_tasked=args.include_tasked)
    notes = {entry["id"]: entry for entry in candidates}
    groups = cluster_notes(candidates, threshold=args.threshold)
    shown = [group for group in groups if group["count"] >= args.min_size]
    report = {
        "skill": skill,
        "open": len(universe),
        "oldest_open": min((entry["date"] for entry in universe), default=None),
        "tasked_skipped": tasked,
        "candidates": len(candidates),
        "groups": [],
        "ungrouped": sum(
            group["count"] for group in groups if group["count"] < args.min_size
        ),
    }
    directory = resolver.task_dirs(skill)[0] if resolver.task_dirs(skill) else None
    next_number = _next_number(directory) if directory is not None else 1
    for group in shown:
        item = {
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
                        threshold=args.threshold,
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
    skills = [_validate_skill_name(args.skill)] if args.skill else known_skills()
    ledger = LedgerIndexOnce()
    resolver = TaskStatusResolver()
    reports: list[dict] = []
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
            f"oldest={report['oldest_open'] or '-':<10} groups={len(report['groups'])} "
            f"(>= {args.min_size} notes) ungrouped={report['ungrouped']} "
            f"tasked-skipped={report['tasked_skipped']}"
        )
        if args.all and not args.draft_tasks:
            continue
        for number, group in enumerate(report["groups"], start=1):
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
        groups = sum(len(report["groups"]) for report in reports)
        print(
            f"\nportfolio: {total} open actionable notes, {groups} groups, "
            f"{len(reports)} skills with open notes"
        )
    if args.draft_tasks and not args.apply:
        print("\ndry run: nothing written; add --apply to write the drafts")
    for name, message in errors.items():
        print(f"warning: {name}: {message}", file=sys.stderr)
    return 0 if not errors else 1
