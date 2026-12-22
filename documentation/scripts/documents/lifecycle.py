"""Write what you validate: preview-first lifecycle edits for typed records (task 0020).

`plan_transition` moves one record to a new state and `plan_supersede` links a record to its
successor. Each edits only the lines it owns: the frontmatter `status`, `state` and `updated`
values, the transition history, relationships, the `supersedes`/`superseded_by` fields and the
role index's status cell. Every other byte, comments included, is kept. Nothing is written until
`apply_lifecycle`, which refuses a file that changed since the preview.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .contracts import ROLE_CONTRACTS
from .frontmatter import closing_index
from .markdown import heading_lines, prose_lines


@dataclass
class LifecyclePlan:
    edits: dict[str, tuple[str, str]] = field(default_factory=dict)
    changes: dict[str, list[str]] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def plan_transition(
    root: Path,
    records: Sequence[Any],
    declaration: Any,
    identifier: str,
    to_state: str,
    reason: str,
    today: str,
    *,
    evidence: str | None = None,
    plan: LifecyclePlan | None = None,
) -> LifecyclePlan:
    plan = plan or LifecyclePlan()
    role = declaration.name
    record = _find(records, role, identifier, plan)
    if record is None:
        return plan
    contract = ROLE_CONTRACTS[role]
    current = str(record.metadata.get("state"))
    if to_state not in contract.states:
        plan.errors.append(f"{to_state!r} is not a {role} state ({', '.join(contract.states)})")
        return plan
    if (current, to_state) not in contract.transitions:
        plan.errors.append(
            f"{role} {identifier}: {current} -> {to_state} is not a legal transition"
        )
        return plan
    if not reason.strip() or "\n" in reason:
        plan.errors.append("--reason must be one non-empty line")
        return plan
    relative = record.source
    text = _current(root, relative, plan)
    lines = text.splitlines(keepends=True)
    end = closing_index(lines)
    if end is None:
        plan.errors.append(f"{relative} has no frontmatter")
        return plan
    notes = plan.changes.setdefault(relative, [])
    lines = _set_scalar(lines, end, "status", to_state, 0, notes)
    lines = _set_scalar(lines, end, "state", to_state, 2, notes)
    lines = _set_scalar(lines, end, "updated", f'"{today}"', 0, notes)
    lines = _set_scalar(lines, end, "updated", f'"{today}"', 2, notes)
    history = str(record.metadata.get("transition_history"))
    transitions = record.metadata.get("transitions") or []
    if history == "complete" or (not transitions and current in contract.initial_states):
        if history != "complete":
            lines = _set_scalar(lines, end, "transition_history", "complete", 2, notes)
        entry = [
            f"from: {current}",
            f"to: {to_state}",
            f"at: '{today}'",
            f"reason: {json.dumps(reason, ensure_ascii=False)}",
        ]
        lines = _append_item(lines, "transitions", entry, notes)
    else:
        plan.notes.append(
            f"{relative}: transition history is {history} from a non-initial state, so the move "
            "is not recorded as an event (validate rejects asserted events under that history)"
        )
    text = "".join(lines)
    if role == "task" and to_state == "done":
        text = _with_evidence(text, evidence, today, notes, plan, relative)
    plan.edits[relative] = (_disk(root, relative), text)
    _update_index(root, declaration, relative, current, to_state, plan)
    return plan


def plan_supersede(
    root: Path,
    records: Sequence[Any],
    declaration: Any,
    identifier: str,
    successor: str,
    reason: str,
    today: str,
) -> LifecyclePlan:
    plan = LifecyclePlan()
    role = declaration.name
    old = _find(records, role, identifier, plan)
    new = _find(records, role, successor, plan)
    if old is None or new is None:
        return plan
    if identifier == successor:
        plan.errors.append("a record cannot supersede itself")
        return plan
    plan_transition(root, records, declaration, identifier, "superseded", reason, today, plan=plan)
    if plan.errors:
        return plan
    old_text = plan.edits[old.source][1]
    lines = old_text.splitlines(keepends=True)
    notes = plan.changes.setdefault(old.source, [])
    lines = _append_item(
        lines,
        "relationships",
        ["type: superseded-by", f"target: {role}:{successor}"],
        notes,
    )
    end = closing_index(lines) or 0
    lines = _set_scalar(lines, end, "superseded_by", f'"{successor}"', 0, notes)
    plan.edits[old.source] = (plan.edits[old.source][0], "".join(lines))
    before = _current(root, new.source, plan)
    lines = before.splitlines(keepends=True)
    end = closing_index(lines) or 0
    notes = plan.changes.setdefault(new.source, [])
    lines = _set_scalar(lines, end, "supersedes", f'"{identifier}"', 0, notes)
    lines = _set_scalar(lines, end, "updated", f'"{today}"', 0, notes)
    lines = _set_scalar(lines, end, "updated", f'"{today}"', 2, notes)
    plan.edits[new.source] = (_disk(root, new.source), "".join(lines))
    return plan


def apply_lifecycle(root: Path, plan: LifecyclePlan) -> None:
    if plan.errors:
        raise ValueError("lifecycle plan has errors; nothing was written")
    for relative, (before, _after) in plan.edits.items():
        if (root / relative).read_text(encoding="utf-8") != before:
            raise ValueError(f"{relative} changed since the preview; rerun the preview")
    for relative, (before, after) in plan.edits.items():
        if before != after:
            _atomic_write(root / relative, after)


def _find(records: Sequence[Any], role: str, identifier: str, plan: LifecyclePlan) -> Any:
    matches = [
        record
        for record in records
        if str(record.metadata.get("role")) == role and str(record.metadata.get("id")) == identifier
    ]
    if len(matches) != 1:
        plan.errors.append(f"expected one {role} record with id {identifier}, found {len(matches)}")
        return None
    return matches[0]


def _disk(root: Path, relative: str) -> str:
    return (root / relative).read_text(encoding="utf-8")


def _current(root: Path, relative: str, plan: LifecyclePlan) -> str:
    return plan.edits[relative][1] if relative in plan.edits else _disk(root, relative)


def _set_scalar(
    lines: list[str],
    end: int,
    key: str,
    value: str,
    indent: int,
    notes: list[str],
) -> list[str]:
    """Rewrite `key:` at exactly `indent` spaces inside the frontmatter; add it at top level."""
    pattern = re.compile(rf"^ {{{indent}}}{re.escape(key)}:(?P<rest>.*?)(?P<eol>\r?\n?)$")
    for index in range(1, end):
        match = pattern.match(lines[index])
        if match is None:
            continue
        rendered = value
        line = f"{' ' * indent}{key}: {rendered}{match.group('eol')}"
        if line != lines[index]:
            notes.append(f"{key}: {match.group('rest').strip()} -> {rendered}")
            lines = [*lines[:index], line, *lines[index + 1 :]]
        return lines
    if indent == 0 and key in {"supersedes", "superseded_by"}:
        newline = "\r\n" if lines[0].endswith("\r\n") else "\n"
        notes.append(f"{key}: added {value}")
        return [*lines[:end], f"{key}: {value}{newline}", *lines[end:]]
    return lines


def _append_item(lines: list[str], key: str, entry: list[str], notes: list[str]) -> list[str]:
    """Append one mapping item to the `engineering_document.<key>` list, matching its style."""
    end = closing_index(lines) or 0
    newline = "\r\n" if lines[0].endswith("\r\n") else "\n"
    for index in range(1, end):
        stripped = lines[index].rstrip("\r\n")
        if stripped == f"  {key}: []":
            item = [f"  - {entry[0]}", *(f"    {line}" for line in entry[1:])]
            block = [f"  {key}:{newline}", *(f"{line}{newline}" for line in item)]
            notes.append(f"{key}: added {'; '.join(entry)}")
            return [*lines[:index], *block, *lines[index + 1 :]]
        if stripped == f"  {key}:":
            last = index
            dash = None
            for probe in range(index + 1, end):
                text = lines[probe]
                if (
                    text.startswith("   ")
                    or text.lstrip().startswith("- ")
                    and text.startswith("  ")
                ):
                    if dash is None and text.lstrip().startswith("- "):
                        dash = len(text) - len(text.lstrip())
                    last = probe
                    continue
                break
            prefix = " " * (dash if dash is not None else 2)
            item = [
                f"{prefix}- {entry[0]}",
                *(f"{prefix}  {line}" for line in entry[1:]),
            ]
            notes.append(f"{key}: added {'; '.join(entry)}")
            return [
                *lines[: last + 1],
                *(f"{line}{newline}" for line in item),
                *lines[last + 1 :],
            ]
    return lines


_PLACEHOLDER = "Keep empty until evidence exists."


def _with_evidence(
    text: str,
    evidence: str | None,
    today: str,
    notes: list[str],
    plan: LifecyclePlan,
    relative: str,
) -> str:
    """Add `--evidence` under Completion evidence; refuse done with an empty section."""
    lines = text.splitlines(keepends=True)
    plain = [line.rstrip("\r\n") for line in lines]
    end = closing_index(plain) or 0
    masked = prose_lines(plain)
    headings = heading_lines(masked, end + 1)
    start = next((i for i, _l, t in headings if t.casefold() == "completion evidence"), None)
    if start is None:
        plan.errors.append(f"{relative} has no 'Completion evidence' section")
        return text
    stop = next((i for i, level, _t in headings if i > start and level <= 2), len(lines))
    section = [masked[i] for i in range(start + 1, stop)]
    body = " ".join(" ".join(section).split())
    if body.startswith(_PLACEHOLDER):
        # Drop the template's two-line prompt (task 0034 treats it as a placeholder).
        kept = [
            line
            for i, line in enumerate(lines)
            if not (start < i < stop and plain[i].strip() and not plain[i].startswith(("- ", "* ")))
        ]
        removed = len(lines) - len(kept)
        lines, stop = kept, stop - removed
        body = ""
        notes.append("Completion evidence: removed the template prompt")
    if evidence:
        newline = "\r\n" if lines[0].endswith("\r\n") else "\n"
        insert = stop
        while insert - 1 > start and not lines[insert - 1].strip():
            insert -= 1
        addition = [
            f"{newline}" if insert - 1 == start else "",
            f"- {today}: {evidence}{newline}",
        ]
        lines = [*lines[:insert], *[item for item in addition if item], *lines[insert:]]
        notes.append(f"Completion evidence: added '- {today}: {evidence}'")
        return "".join(lines)
    if not body:
        plan.errors.append(
            f"{relative}: Completion evidence is empty; pass --evidence TEXT or write it first"
        )
    return "".join(lines)


def _update_index(
    root: Path,
    declaration: Any,
    relative: str,
    current: str,
    to_state: str,
    plan: LifecyclePlan,
) -> None:
    if not declaration.index:
        return
    index = declaration.index
    path = root / index
    if not path.is_file():
        return
    text = _current(root, index, plan)
    name = Path(relative).name
    lines = text.splitlines(keepends=True)
    for number, line in enumerate(lines):
        if f"]({name}" not in line and f"]({Path(relative).as_posix()}" not in line:
            continue
        cells = line.split("|")
        for position, cell in enumerate(cells):
            if cell.strip() == current:
                width = len(cell)
                cells[position] = (
                    f" {to_state} ".ljust(width) if width > len(to_state) + 2 else f" {to_state} "
                )
                lines[number] = "|".join(cells)
                plan.changes.setdefault(index, []).append(
                    f"line {number + 1}: status cell {current} -> {to_state}"
                )
                break
        else:
            plan.notes.append(
                f"{index}:{number + 1}: no '{current}' cell to update; review the row"
            )
        break
    else:
        plan.notes.append(f"{index}: no row links {name}; register it by hand")
    after = "".join(lines)
    plan.edits[index] = (_disk(root, index), after)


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
