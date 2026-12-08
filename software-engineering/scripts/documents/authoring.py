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
from .contracts import DOCUMENT_ROLES, RECORD_ROLES
from .projection import allocation_summary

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
) -> DocumentAllocation:
    """Create one record after reserving its number in this shared directory.

    Reservations coordinate processes in one filesystem checkout. Separate branch
    worktrees allocate independently and still need duplicate-ID review at merge.
    An interrupted process can leave a reservation; later allocators skip that ID.

    ``anchor`` is the caller's working directory. When given, allocation refuses
    if an unadopted numbered tree for the same role sits at least as near to the
    anchor as the adopted one, instead of silently writing into the farther tree.
    """
    root = root.resolve()
    containment = _project_containment(root, docs_root)
    declaration = _declaration(policy, role)
    if declaration.index is None:
        raise ValueError(
            f"role {role!r} adopts no index; document new requires an adopted role "
            "index as its allocation anchor"
        )
    directory = _allocation_directory(root, declaration, containment=containment)
    if anchor is not None:
        _refuse_nearer_unadopted_trees(root, declaration, directory, anchor)
    moment = (now or datetime.now(UTC)).astimezone(UTC)
    selected_title = (title or f"New {_ROLE_LABELS[role]}").strip()
    if not selected_title:
        raise ValueError("document title must not be empty")
    if any(character in selected_title for character in "\r\n"):
        raise ValueError("document title must be a single line")
    slug = _slug(selected_title)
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
        relative = (Path(declaration.index).parent / f"{identifier}-{slug}.md").as_posix()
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
        rendered = _render(template, role, document_id, uid, selected_title, moment)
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
) -> DocumentAllocation:
    """Allocate an unnumbered role: the title slug is the role-local identity."""
    document_id = slug
    relative = (Path(declaration.index).parent / f"{slug}.md").as_posix()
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
    rendered = _render(template, role, document_id, uid, selected_title, moment)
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


def _allocation_directory(
    root: Path,
    declaration: DocumentRolePolicy,
    *,
    containment: DocumentContainment | None = None,
) -> Path:
    directory = (root / declaration.index).parent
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
        raise ValueError(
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
) -> str:
    rendered = template
    rendered = re.sub(
        r"^summary: .+$",
        lambda _: (
            f"summary: {json.dumps(allocation_summary(_ROLE_LABELS[role], title), ensure_ascii=False)}"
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
        numeric_id = identifier.removeprefix(f"{role}-")
        rendered = rendered.replace('  id: "NNNN"', f'  id: "{numeric_id}"', 1)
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
