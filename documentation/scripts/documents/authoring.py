"""Bounded, atomic allocation for explicitly adopted typed documents."""

from __future__ import annotations

import json
import os
import re
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import islice
from pathlib import Path

from ..policy.document_paths import DocumentContainment
from ..policy.manifest import DocsCurrencyPolicy, DocumentRolePolicy
from ..policy.path_matching import matches_any
from ..resources import template_path
from .contracts import DOCUMENT_ROLES, RECORD_ROLES, ROLE_CONTRACTS
from .frontmatter import closing_index, load_mapping
from .markdown import table_cells
from .projection import MAX_SUMMARY_CHARACTERS, allocation_summary, summary_is_valid

MAX_ROLE_DOCUMENTS = 2_000
MAX_ALLOCATION_ATTEMPTS = 100
_HEX8 = re.compile(r"^[0-9a-f]{8}$")
_ROLE_LABELS = {
    "adr": "ADR",
    "task": "Task",
    "lesson": "Lesson",
    "audit": "Audit",
    "research": "Research",
    "handoff": "Handoff",
    "plan": "Plan",
    "specification": "Specification",
    "knowledge": "Knowledge",
    "reference": "Reference",
    "standard": "Standard",
    "guide": "Guide",
    "roadmap": "Roadmap",
    "changelog": "Changelog",
    "runbook": "Runbook",
    "index": "Index",
    "template": "Template",
}


@dataclass(frozen=True)
class DocumentAllocation:
    role: str
    id: str
    uid: str
    title: str
    path: str
    created: str
    updated: str
    transition_history: str | None


def allocate_document(
    root: Path,
    policy: DocsCurrencyPolicy | None,
    role: str,
    *,
    title: str | None = None,
    now: datetime | None = None,
    random_hex: str | None = None,
    docs_root: Path | None = None,
    anchor: Path | None = None,
    summary: str | None = None,
    directory: str | None = None,
) -> DocumentAllocation:
    """Create one record after reserving its number in this shared directory.

    Reservations coordinate processes in one filesystem checkout. Separate branch
    worktrees allocate independently and still need duplicate-ID review at merge.
    An interrupted process can leave a reservation; later allocators skip that ID.

    ``anchor`` is the caller's working directory. When given, allocation refuses
    if an unadopted numbered tree for the same role sits at least as near to the
    anchor as the adopted one, instead of silently writing into the farther tree.

    Task 0021: the record goes into ``directory`` when given (any folder the role's include
    patterns select), else into the index's folder when the include selects it, else into
    the one literal folder the include patterns name.
    """
    root = root.resolve()
    # Tasks 0016/0020: a reviewed summary is checked against the validator's limit before any
    # write, instead of surfacing only at `validate`.
    if summary is not None and not summary_is_valid(summary):
        raise ValueError(
            f"--summary must be one sentence of 1-{MAX_SUMMARY_CHARACTERS} characters ending in "
            f". ! or ? ({len(summary)} given); nothing was written"
        )
    containment = _project_containment(root, docs_root)
    declaration = _declaration(policy, role)
    if declaration.index is None:
        raise ValueError(
            f"role {role!r} adopts no index; document new requires an adopted role "
            "index as its allocation anchor"
        )
    selected_title = (title or f"New {_ROLE_LABELS[role]}").strip()
    if not selected_title:
        raise ValueError("document title must not be empty")
    if any(character in selected_title for character in "\r\n"):
        raise ValueError("document title must be a single line")
    slug = _slug(selected_title)
    # Task 0032: the folder is chosen by testing the file name this title will produce, so
    # prefixed include globs such as tasks/task-[0-9][0-9][0-9][0-9]-*.md select their folder.
    folder = _allocation_folder(root, declaration, directory, slug)
    target_directory = _allocation_directory(root, declaration, folder, containment=containment)
    if anchor is not None and directory is None:
        _refuse_nearer_unadopted_trees(root, declaration, target_directory, anchor)
    moment = (now or datetime.now(UTC)).astimezone(UTC)
    suffix = random_hex or uuid.uuid4().hex[:8]
    if not _HEX8.fullmatch(suffix):
        raise ValueError(
            "document UID random suffix must be eight lowercase hexadecimal characters"
        )
    template = _template(role)

    if declaration.id_prefix_digits == 0:
        return _allocate_unnumbered(
            root,
            declaration,
            role,
            slug,
            suffix,
            selected_title,
            moment,
            template,
            containment=containment,
            summary=summary,
            folder=folder,
        )

    next_number = _next_number(root, declaration, containment=containment)
    limit = (10**declaration.id_prefix_digits) - 1
    for offset in range(MAX_ALLOCATION_ATTEMPTS):
        number = next_number + offset
        if number > limit:
            raise ValueError(
                f"role {role!r} exhausted its {declaration.id_prefix_digits}-digit number space"
            )
        identifier = f"{number:0{declaration.id_prefix_digits}d}"
        document_id = identifier if role in RECORD_ROLES else f"{role}-{identifier}"
        relative = (Path(folder) / f"{identifier}-{slug}.md").as_posix()
        if not matches_any(relative, declaration.include):
            raise ValueError(
                f"allocator path {relative!r} is not selected by role {role!r} include patterns"
            )
        target = root / relative
        if containment is not None:
            target = containment.require_project_path(
                target,
                purpose=f"{role} allocation target",
                must_exist=False,
            )
        uid = f"{role}-{moment:%Y%m%dT%H%M%S%fZ}-{suffix}"
        rendered = _render(template, role, document_id, uid, selected_title, moment, summary)
        reservation = target.parent / f".engineering-{role}-{identifier}.reserve"
        try:
            descriptor = os.open(reservation, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            continue
        try:
            os.close(descriptor)
            # A peer may have completed and removed its reservation since our
            # initial scan. Recheck while holding this numeric claim, regardless
            # of the peer's title/filename, before making the new record visible.
            if _next_number(root, declaration, containment=containment) > number:
                continue
            try:
                _write_exclusive(target, rendered)
            except FileExistsError:
                continue
        finally:
            reservation.unlink(missing_ok=True)
        return DocumentAllocation(
            role,
            document_id,
            uid,
            selected_title,
            relative,
            moment.date().isoformat(),
            moment.date().isoformat(),
            "unverified" if role in RECORD_ROLES else None,
        )
    raise ValueError(f"role {role!r} allocation collided {MAX_ALLOCATION_ATTEMPTS} times")


def _allocate_unnumbered(
    root: Path,
    declaration: DocumentRolePolicy,
    role: str,
    slug: str,
    suffix: str,
    selected_title: str,
    moment: datetime,
    template: str,
    *,
    containment: DocumentContainment | None = None,
    summary: str | None = None,
    folder: str,
) -> DocumentAllocation:
    """Allocate an unnumbered role: the title slug is the role-local identity."""
    document_id = slug
    relative = (Path(folder) / f"{slug}.md").as_posix()
    if not matches_any(relative, declaration.include):
        raise ValueError(
            f"allocator path {relative!r} is not selected by role {role!r} include patterns"
        )
    target = root / relative
    if containment is not None:
        target = containment.require_project_path(
            target,
            purpose=f"{role} allocation target",
            must_exist=False,
        )
    uid = f"{role}-{moment:%Y%m%dT%H%M%S%fZ}-{suffix}"
    rendered = _render(template, role, document_id, uid, selected_title, moment, summary)
    try:
        _write_exclusive(target, rendered)
    except FileExistsError as exc:
        raise ValueError(
            f"document {relative!r} already exists; unnumbered roles derive their "
            "identity from the title slug, so supply a distinct title"
        ) from exc
    return DocumentAllocation(
        role,
        document_id,
        uid,
        selected_title,
        relative,
        moment.date().isoformat(),
        moment.date().isoformat(),
        "unverified" if role in RECORD_ROLES else None,
    )


def _declaration(
    policy: DocsCurrencyPolicy | None,
    role: str,
) -> DocumentRolePolicy:
    if role not in DOCUMENT_ROLES:
        raise ValueError(f"unknown document role {role!r}")
    declarations = () if policy is None else policy.roles
    matching = [item for item in declarations if item.name == role and item.contract is not None]
    if len(matching) != 1:
        raise ValueError(
            f"document role {role!r} is not adopted exactly once with a typed contract"
        )
    return matching[0]


_GLOB_CHARACTERS = frozenset("*?[]{}!")


def _probe_name(declaration: DocumentRolePolicy, slug: str) -> str:
    """The file name the allocator writes for ``slug`` (numbered roles use a zero id)."""
    digits = declaration.id_prefix_digits
    return f"{'0' * digits}-{slug}.md" if digits else f"{slug}.md"


def _selects(declaration: DocumentRolePolicy, folder: str, slug: str) -> bool:
    probe = (Path(folder) / _probe_name(declaration, slug)).as_posix()
    return matches_any(probe, declaration.include)


def _allocation_folder(
    root: Path,
    declaration: DocumentRolePolicy,
    requested: str | None,
    slug: str,
) -> str:
    """Task 0021: the root-relative folder a new record is written to.

    An explicit ``requested`` folder must be one the role's include patterns select. Without
    it, the index's folder is used when the include selects it (the behaviour before 0021),
    else the single literal folder named by the include patterns. Several candidate folders,
    or none, refuse with the candidates so the caller can choose with ``--dir``.
    """
    role = declaration.name
    if requested is not None:
        candidate = Path(requested)
        if candidate.is_absolute():
            try:
                candidate = candidate.resolve().relative_to(root)
            except (OSError, ValueError) as exc:
                raise ValueError(f"--dir {requested!r} is outside the project root") from exc
        folder = candidate.as_posix().strip("/") or "."
        if folder.startswith("../") or folder == "..":
            raise ValueError(f"--dir {requested!r} is outside the project root")
        if not _selects(declaration, folder, slug):
            raise ValueError(
                f"--dir {requested!r} is not a folder role {role!r} include patterns select "
                f"({', '.join(declaration.include)}) for the file name "
                f"{_probe_name(declaration, slug)!r}; if the patterns carry a name prefix, "
                "start the title with it"
            )
        return folder
    index_folder = Path(declaration.index).parent.as_posix()
    if _selects(declaration, index_folder, slug):
        return index_folder
    candidates: list[str] = []
    literal: list[str] = []
    for pattern in declaration.include:
        if pattern.startswith("!"):
            continue
        parent = Path(pattern).parent.as_posix()
        if any(character in _GLOB_CHARACTERS for character in parent):
            continue
        if parent not in literal:
            literal.append(parent)
        if parent not in candidates and _selects(declaration, parent, slug):
            candidates.append(parent)
    if len(candidates) == 1:
        return candidates[0]
    if not candidates and literal:
        raise ValueError(
            f"role {role!r} include patterns ({', '.join(declaration.include)}) do not select "
            f"the file name {_probe_name(declaration, slug)!r} that this title produces in "
            + ", ".join(f"{item}/" for item in literal)
            + "; if the patterns carry a name prefix, start the title with it"
        )
    if not candidates:
        raise ValueError(
            f"role {role!r} include patterns ({', '.join(declaration.include)}) name no literal "
            f"folder and its index folder {index_folder}/ is not selected; pass --dir FOLDER"
        )
    raise ValueError(
        f"role {role!r} include patterns select several folders: "
        + ", ".join(f"{item}/" for item in candidates)
        + "; choose one with --dir FOLDER"
    )


def _allocation_directory(
    root: Path,
    declaration: DocumentRolePolicy,
    folder: str,
    *,
    containment: DocumentContainment | None = None,
) -> Path:
    directory = root / folder
    if containment is not None:
        resolved = containment.require_project_path(
            directory,
            purpose=f"{declaration.name} allocation directory",
        )
        if not resolved.is_dir():
            raise ValueError(f"role {declaration.name!r} allocation directory does not exist")
        return resolved
    try:
        resolved = directory.resolve()
        resolved.relative_to(root)
    except (OSError, RuntimeError, ValueError) as exc:
        raise ValueError(
            f"role {declaration.name!r} allocation directory escapes the project"
        ) from exc
    if not resolved.is_dir():
        raise ValueError(f"role {declaration.name!r} allocation directory does not exist")
    return resolved


_LINK = re.compile(r"\[([^\]]*)\]\(([^)\s]+)\)")


def register_in_index(
    root: Path,
    policy: DocsCurrencyPolicy | None,
    allocation: DocumentAllocation,
) -> int | None:
    """Task 0021: append an index row for ``allocation`` modelled on the index's last record row.

    The model row is the last Markdown table row whose link targets an existing record of the
    role. In the copy, the link points at the new record (its text becomes the new ID, or the
    file name when the model showed one), a cell equal to the model's title becomes the new
    title, a cell equal to the model's status becomes the new status, and every other cell is
    left empty for review. Returns the 1-based line written, or ``None`` when the index has no
    such row to model (the index is then left unchanged).
    """
    declaration = _declaration(policy, allocation.role)
    if declaration.index is None:
        return None
    root = root.resolve()
    index = (root / declaration.index).resolve()
    index.relative_to(root)
    lines = index.read_text(encoding="utf-8").splitlines(keepends=True)
    record = (root / allocation.path).resolve()
    new_fields = _record_fields(record)
    contract = ROLE_CONTRACTS[allocation.role]
    candidates: list[tuple[int, Path, dict[str, str]]] = []
    for number, line in enumerate(lines):
        if not line.lstrip().startswith("|"):
            continue
        for _label, target in _LINK.findall(line):
            candidate = (index.parent / target.split("#", 1)[0]).resolve()
            if not candidate.is_relative_to(root) or candidate == record:
                continue
            relative = candidate.relative_to(root).as_posix()
            if candidate.is_file() and matches_any(relative, declaration.include):
                candidates.append((number, candidate, _record_fields(candidate)))
    if not candidates:
        return None
    # Task 0035: model on the last row whose record shares the new status, else the last open
    # (unsettled) record's row, so a todo row never lands in a Superseded or Done table.
    status = new_fields.get("status", "")
    number, model_path, fields = next(
        (item for item in reversed(candidates) if item[2].get("status") == status),
        next(
            (
                item
                for item in reversed(candidates)
                if item[2].get("status") not in contract.settled_states
            ),
            candidates[-1],
        ),
    )
    link = Path(os.path.relpath(record, index.parent)).as_posix()
    model_line = lines[number].rstrip("\r\n")
    ending = lines[number][len(model_line) :] or "\n"
    cells = []
    for cell in table_cells(model_line):
        stripped = cell.strip()
        found = _LINK.search(stripped)
        target = None if found is None else found.group(2).split("#", 1)[0]
        if target is not None and (index.parent / target).resolve() == model_path:
            label = record.name if found.group(1) == model_path.name else allocation.id
            value = f"[{label}]({link})"
        elif stripped and stripped == fields.get("title"):
            value = allocation.title.replace("|", "\\|")
        elif stripped and _state_cell(stripped, fields.get("status"), contract.states):
            value = status
        else:
            value = ""
        cells.append(f" {value} " if value else " ")
    indent = model_line[: len(model_line) - len(model_line.lstrip())]
    lines[number] = model_line + ending
    # The new row closes the model's table, keeping an ID-ordered table in order (task 0035).
    last = number
    while last + 1 < len(lines) and lines[last + 1].lstrip().startswith("|"):
        last += 1
    if not lines[last].endswith(("\n", "\r")):
        lines[last] += ending
    lines.insert(last + 1, f"{indent}|{'|'.join(cells)}|{ending}")
    index.write_text("".join(lines), encoding="utf-8")
    return last + 2


def _record_fields(path: Path) -> dict[str, str]:
    """A record's title and status through the shared frontmatter loader (tasks 0014, 0035)."""
    lines = path.read_text(encoding="utf-8").splitlines()
    end = closing_index(lines)
    if end is None:
        return {}
    try:
        metadata = load_mapping("\n".join(lines[1:end]))
    except ValueError:
        return {}
    nested = metadata.get("engineering_document")
    nested = nested if isinstance(nested, dict) else {}
    return {
        key: str(value)
        for key, value in (
            ("title", metadata.get("title", nested.get("title"))),
            ("status", metadata.get("status", nested.get("state"))),
        )
        if value is not None
    }


def _state_cell(cell: str, model_status: str | None, states: tuple[str, ...]) -> bool:
    """A status cell: the model's status or any role state, ignoring case, spaces and hyphens."""
    normalized = re.sub(r"[\s-]+", "_", cell.strip("*_` ").casefold())
    return normalized == (model_status or "").casefold() or normalized in states


class UnadoptedTreeError(ValueError):
    """An unadopted numbered tree is at least as near the working directory as the adopted one."""


def _refuse_nearer_unadopted_trees(
    root: Path,
    declaration: DocumentRolePolicy,
    directory: Path,
    anchor: Path,
) -> None:
    """Refuse when the adopted tree is not the nearest same-shaped tree to ``anchor``.

    Walks from the anchor (or the root, when the anchor lies outside the project)
    up to the deepest ancestor that also contains the adopted directory. At each
    level it probes the trailing components of the adopted directory's path, so a
    role adopted at ``a/dev/docs/handoffs`` is compared with ``docs/handoffs`` and
    ``handoffs`` beside the anchor. A probe counts only if it holds numbered
    records that the role's include patterns do not select.
    """
    if declaration.id_prefix_digits == 0:
        return
    root = root.resolve()
    directory = directory.resolve()
    try:
        level = anchor.resolve()
    except OSError:
        level = root
    if not level.is_relative_to(root):
        level = root
    owner = level
    while not directory.is_relative_to(owner):
        owner = owner.parent
    parts = directory.relative_to(root).parts
    tails = [Path(*parts[-count:]) for count in range(1, len(parts) + 1)]
    numbered = re.compile(rf"^[0-9]{{{declaration.id_prefix_digits}}}-.+\.md$")
    competing: list[str] = []
    while True:
        for tail in tails:
            candidate = level / tail
            relative = candidate.relative_to(root).as_posix()
            if candidate == directory or relative in competing or not candidate.is_dir():
                continue
            records = [
                f"{relative}/{entry.name}"
                for entry in islice(candidate.iterdir(), MAX_ROLE_DOCUMENTS)
                if numbered.match(entry.name) and entry.is_file()
            ]
            if records and not any(matches_any(item, declaration.include) for item in records):
                competing.append(relative)
        if level == owner:
            break
        level = level.parent
    if competing:
        adopted = directory.relative_to(root).as_posix()
        raise UnadoptedTreeError(
            f"role {declaration.name!r} is adopted at {adopted}/, but unadopted numbered "
            f"{declaration.name} tree(s) lie at least as near the working directory: "
            + ", ".join(f"{item}/" for item in competing)
            + ". Refusing to guess. To allocate in the adopted tree, re-run from inside "
            f"{adopted}/; to allocate in another tree, adopt it for role "
            f"{declaration.name!r} in engineering.yaml (or as a manifest-v2 project selected "
            "with --project)."
        )


def _next_number(
    root: Path,
    declaration: DocumentRolePolicy,
    *,
    containment: DocumentContainment | None = None,
) -> int:
    numbers: list[int] = []
    selected: set[Path] = set()
    for pattern in declaration.include:
        if pattern.startswith("!"):
            continue
        paths = (
            containment.expand_project_glob(
                pattern,
                purpose=f"{declaration.name} allocator scan",
            )
            if containment is not None
            else root.glob(pattern)
        )
        for path in paths:
            if not path.is_file():
                continue
            relative = path.relative_to(root).as_posix()
            if matches_any(relative, declaration.include):
                selected.add(path)
            if len(selected) > MAX_ROLE_DOCUMENTS:
                raise ValueError(f"role {declaration.name!r} exceeds the allocator scan bound")
    for path in selected:
        prefix = path.name[: declaration.id_prefix_digits]
        if len(prefix) == declaration.id_prefix_digits and prefix.isdigit():
            numbers.append(int(prefix))
    return max(numbers, default=0) + 1


def _project_containment(
    root: Path,
    docs_root: Path | None,
) -> DocumentContainment | None:
    if docs_root is None:
        return None
    return DocumentContainment.for_project_docs(root, docs_root)


def _template(role: str) -> str:
    path = template_path(f"{role}.md")
    if not path.is_file():
        raise ValueError(f"bundled document template for role {role!r} is unavailable")
    return path.read_text(encoding="utf-8")


def _render(
    template: str,
    role: str,
    identifier: str,
    uid: str,
    title: str,
    moment: datetime,
    summary: str | None = None,
) -> str:
    rendered = template
    rendered = re.sub(
        r"^summary: .+$",
        lambda _: (
            f"summary: {json.dumps(summary or allocation_summary(_ROLE_LABELS[role], title), ensure_ascii=False)}"
        ),
        rendered,
        count=1,
        flags=re.MULTILINE,
    )
    rendered = re.sub(
        rf'^id: "(?:{re.escape(role)}-)?NNNN"$',
        f'id: "{identifier}"',
        rendered,
        count=1,
        flags=re.MULTILINE,
    )
    rendered = re.sub(
        rf'^uid: "?{re.escape(role)}-YYYYMMDDTHHMMSSffffffZ-RANDOM8"?$',
        f'uid: "{uid}"',
        rendered,
        count=1,
        flags=re.MULTILINE,
    )
    rendered = re.sub(
        r"^title: .+$",
        lambda _: f"title: {json.dumps(title, ensure_ascii=False)}",
        rendered,
        count=1,
        flags=re.MULTILINE,
    )
    if role in RECORD_ROLES:
        # Task 0023: the nested id is the top-level id. Stripping the role prefix here broke
        # unnumbered records whose title slug starts with the role name (`task-0061-x`).
        rendered = rendered.replace('  id: "NNNN"', f'  id: "{identifier}"', 1)
        rendered = rendered.replace(
            f"  uid: {role}-YYYYMMDDTHHMMSSffffffZ-RANDOM8",
            f"  uid: {uid}",
            1,
        )
        rendered = re.sub(
            r"^  title: .+$",
            lambda _: f"  title: {json.dumps(title, ensure_ascii=False)}",
            rendered,
            count=1,
            flags=re.MULTILINE,
        )
    day = moment.date().isoformat()
    rendered = rendered.replace('"YYYY-MM-DD"', f'"{day}"')
    rendered = rendered.replace(
        '"YYYY-MM-DDTHH:MM:SSZ"',
        f'"{moment:%Y-%m-%dT%H:%M:%SZ}"',
    )
    if role in RECORD_ROLES:
        rendered = re.sub(
            rf"^# {_ROLE_LABELS[role]} NNNN: .+$",
            lambda _: f"# {_ROLE_LABELS[role]} {identifier}: {title}",
            rendered,
            count=1,
            flags=re.MULTILINE,
        )
    else:
        rendered = re.sub(
            rf"^# {_ROLE_LABELS[role]}: TITLE$",
            lambda _: f"# {_ROLE_LABELS[role]}: {title}",
            rendered,
            count=1,
            flags=re.MULTILINE,
        )
    return rendered


def _slug(title: str) -> str:
    normalized = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", normalized).strip("-")[:80].rstrip("-")
    return slug or "record"


def _write_exclusive(path: Path, text: str) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException:
        path.unlink(missing_ok=True)
        raise
