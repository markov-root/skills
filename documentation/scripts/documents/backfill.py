"""Atomic, body-preserving migration of existing Markdown to the v2 core."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import yaml

from ..policy.document_paths import DocumentContainment
from ..policy.manifest import DocsCurrencyPolicy
from ..policy.path_matching import matches_any
from .authoring import _HEX8, _ROLE_LABELS, _slug, _template
from .contracts import RECORD_ROLES, ROLE_CONTRACTS
from .frontmatter import closing_index, is_delimiter, load_mapping
from .validation import frontmatter_placeholders


@dataclass(frozen=True)
class DocumentBackfill:
    path: str
    role: str
    id: str
    uid: str
    created: str
    updated: str
    added_keys: tuple[str, ...]


def backfill_document(
    root: Path,
    source: str | Path,
    *,
    role: str | None = None,
    title: str | None = None,
    summary: str | None = None,
    status: str | None = None,
    now: datetime | None = None,
    random_hex: str | None = None,
    policy: DocsCurrencyPolicy | None = None,
    docs_root: Path | None = None,
    owner: str | None = None,
) -> DocumentBackfill:
    """Add or derive the v2 core while preserving the Markdown body bytes exactly."""
    root = root.resolve()
    target = _contained_file(root, source, docs_root=docs_root)
    original = target.read_bytes()
    metadata, body = _split_document(original)
    layout = _frontmatter_layout(original)
    extension = metadata.get("engineering_document")
    if extension is not None and not isinstance(extension, Mapping):
        raise ValueError("engineering_document must be a mapping when present")
    nested: Mapping[str, Any] = extension or {}

    resolved_role = _resolve("role", role, metadata.get("role"), nested.get("role"))
    resolved_title = _resolve("title", title, metadata.get("title"), nested.get("title"))
    # Task 0009: an explicit --summary is the reviewed value and replaces the existing one.
    resolved_summary = summary if summary is not None else metadata.get("summary")
    if not metadata:
        missing = [
            name
            for name, value in (
                ("role", resolved_role),
                ("title", resolved_title),
                ("summary", resolved_summary),
            )
            if value is None
        ]
        if missing:
            raise ValueError(
                "document without frontmatter requires reviewed input for " + ", ".join(missing)
            )
    if resolved_role not in _ROLE_LABELS:
        raise ValueError(f"unknown document role {resolved_role!r}")
    declaration = None
    if policy is not None:
        adopted = [item for item in policy.roles if item.name == resolved_role and item.contract]
        if len(adopted) != 1:
            raise ValueError(f"document role {resolved_role!r} is not adopted exactly once")
        declaration = adopted[0]
    resolved_title = _single_line("title", resolved_title)
    resolved_summary = _single_line("summary", resolved_summary)
    if len(resolved_summary) > 150:
        raise ValueError("document summary must be at most 150 characters")

    moment = (now or datetime.now(UTC)).astimezone(UTC)
    suffix = random_hex or uuid.uuid4().hex[:8]
    if not _HEX8.fullmatch(suffix):
        raise ValueError(
            "document UID random suffix must be eight lowercase hexadecimal characters"
        )
    day = moment.date().isoformat()
    contract = ROLE_CONTRACTS[resolved_role]
    default_status = contract.initial_states[0] if contract.initial_states else "current"
    resolved_status = (
        _resolve(
            "status",
            status,
            metadata.get("status"),
            metadata.get("state"),
            nested.get("state"),
        )
        or default_status
    )
    _reject_contradictory_inline_status(body, str(resolved_status))
    resolved_created = _date_text(
        metadata.get("created")
        or nested.get("created")
        or _evidence_created(root, target, body)
        or day
    )
    existing_id = metadata.get("id") or nested.get("id")
    if (
        existing_id is not None
        and extension is None
        and declaration is not None
        and declaration.id_prefix_digits
        and not str(existing_id).isdigit()
    ):
        # Task 0023: a light-frontmatter slug id (`task-0001-x`) yields to the numeric id the
        # role declares, which validate compares with the filename prefix.
        existing_id = None
    identifier = str(
        existing_id
        or (
            _configured_numeric_id(root, target, declaration)
            if declaration is not None and declaration.id_prefix_digits
            else _slug(resolved_title)
        )
    )
    uid = str(
        metadata.get("uid")
        or nested.get("uid")
        or f"{resolved_role}-{moment:%Y%m%dT%H%M%S%fZ}-{suffix}"
    )

    additions = {
        "schema_version": 2,
        "id": identifier,
        "uid": uid,
        "title": resolved_title,
        "role": resolved_role,
        "status": str(resolved_status),
        "summary": resolved_summary,
        "created": resolved_created,
        "updated": day,
    }
    resolved_owner = _single_line("owner", owner) if owner is not None else None
    if resolved_owner is not None:
        additions["owner"] = resolved_owner
    if (
        extension is None
        and declaration is not None
        and declaration.contract is not None
        and resolved_role in RECORD_ROLES
    ):
        additions["engineering_document"] = _record_extension(
            resolved_role,
            identifier=identifier,
            uid=uid,
            title=resolved_title,
            state=str(resolved_status),
            created=resolved_created,
            updated=day,
            body=body,
            owner=resolved_owner or _existing_owner(metadata),
            root=root,
            target=target,
        )
    # Task 0034: carry the extra top-level fields the profile requires or that neighbouring
    # records of the same role carry, empty where no value is known.
    for field in _expected_extra_fields(target, resolved_role, declaration):
        if field not in metadata and field not in additions:
            additions[field] = ""
    added_keys = tuple(key for key in additions if key not in metadata)
    if layout is None:
        migrated = dict(metadata)
        for key, value in reversed(tuple(additions.items())):
            if key in migrated:
                migrated[key] = value
            else:
                migrated = {key: value, **migrated}
        rendered = _render(migrated, body)
        if original.startswith(_BOM) or b"\r\n" in original.split(b"\n", 1)[0] + b"\n":
            frontmatter = rendered[: len(rendered) - len(body)]
            if body.split(b"\n", 1)[0].endswith(b"\r"):
                frontmatter = frontmatter.replace(b"\n", b"\r\n")
            bom = _BOM if original.startswith(_BOM) else b""
            rendered = bom + frontmatter + body
    else:
        rendered = _render_preserving(layout, metadata, additions)
    if rendered != original:
        _atomic_replace(target, rendered, original_mode=target.stat().st_mode & 0o777)
    return DocumentBackfill(
        target.relative_to(root).as_posix(),
        resolved_role,
        identifier,
        uid,
        resolved_created,
        day,
        added_keys,
    )


_DATE_LINE = re.compile(
    rb"^\s*(?:[-*]\s+)?\**(?:date|created)\**\s*:\s*\**\s*(\d{4}-\d{2}-\d{2})\b",
    re.IGNORECASE | re.MULTILINE,
)


def _evidence_created(root: Path, target: Path, body: bytes) -> str | None:
    """The record's own date line, else the date of the commit that added the file."""
    match = _DATE_LINE.search(body)
    if match is not None:
        text = match.group(1).decode("ascii")
        try:
            return date.fromisoformat(text).isoformat()
        except ValueError:
            pass
    try:
        completed = subprocess.run(
            ["git", "log", "--follow", "--diff-filter=A", "--format=%as", "--", target.name],
            cwd=target.parent,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    dates = completed.stdout.split() if completed.returncode == 0 else []
    return dates[-1] if dates else None


def _record_extension(
    role: str,
    *,
    identifier: str,
    uid: str,
    title: str,
    state: str,
    created: str,
    updated: str,
    body: bytes,
    owner: str | None = None,
    root: Path | None = None,
    target: Path | None = None,
) -> dict[str, Any]:
    """Build the engineering_document extension validate requires, from the role template.

    History is `legacy-unknown`: backfill never invents transitions it has no evidence for.
    Template placeholders are replaced (task 0034): the owner from `--owner` or the record,
    dates from the record's created date, repository and revision from Git, and anything the
    record cannot supply with an explicit `unrecorded` marker rather than a template token.
    """
    template, _body = _split_document(_template(role).encode("utf-8"))
    extension = dict(template["engineering_document"])
    authority = dict(extension.get("authority") or {})
    authority["owner"] = owner or "unassigned"
    authority["scope"] = title
    extension["details"] = _filled_details(
        role,
        dict(extension.get("details") or {}),
        title=title,
        created=created,
        owner=authority["owner"],
        root=root,
        target=target,
    )
    extension.update(
        {
            "id": identifier,
            "uid": uid,
            "title": title,
            "state": state,
            "authority": authority,
            "created": created,
            "updated": updated,
            "transition_history": "legacy-unknown",
            "transitions": [],
            "relationships": [],
        }
    )
    if role == "task":
        criteria = sorted({int(number) for number in re.findall(rb"\bAC-(\d+)\b", body)})
        if criteria:
            details = dict(extension.get("details") or {})
            details["criteria"] = [f"criterion:AC-{number}" for number in criteria]
            extension["details"] = details
    return extension


_UNRECORDED = "unrecorded (backfilled; review)"


def _existing_owner(metadata: Mapping[str, Any]) -> str | None:
    value = metadata.get("owner")
    return str(value) if isinstance(value, str) and value.strip() else None


def _git_value(directory: Path | None, *arguments: str) -> str | None:
    if directory is None:
        return None
    try:
        completed = subprocess.run(
            ["git", *arguments],
            cwd=directory,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    value = completed.stdout.strip() if completed.returncode == 0 else ""
    return value or None


def _filled_details(
    role: str,
    details: dict[str, Any],
    *,
    title: str,
    created: str,
    owner: str,
    root: Path | None,
    target: Path | None,
) -> dict[str, Any]:
    """Replace every template placeholder in a role's details with a known or explicit value."""
    directory = target.parent if target is not None else root
    toplevel = _git_value(directory, "rev-parse", "--show-toplevel")
    known: dict[str, Any] = {
        "decision_date": created,
        "deciders": [owner],
        "captured_at": f"{created}T00:00:00Z",
        "repository": Path(toplevel).name if toplevel else (root.name if root else _UNRECORDED),
        "revision": _git_value(directory, "rev-parse", "--short", "HEAD") or _UNRECORDED,
        "objective": title,
        "open_work": [],
        "completed": [],
        "blockers": [],
        "authority_refs": (
            [target.relative_to(root).as_posix()] if target is not None and root else [_UNRECORDED]
        ),
        "as_of": created,
        "observed_at": created,
        "started": created,
        "subjects": [title],
        "question": title,
    }
    placeholders = {
        path.split(".", 1)[0].removesuffix("[]") for path, _ in frontmatter_placeholders(details)
    }
    for key in placeholders:
        if key in known:
            details[key] = known[key]
        elif isinstance(details[key], list):
            details[key] = [_UNRECORDED]
        else:
            details[key] = _UNRECORDED
    return details


def _expected_extra_fields(target: Path, role: str, declaration: Any | None) -> tuple[str, ...]:
    """Top-level fields the profile requires, plus those every same-role neighbour carries."""
    fields: list[str] = list(getattr(declaration, "required_fields", ()) or ())
    shared: list[str] | None = None
    for sibling in sorted(target.parent.glob("*.md")):
        if sibling == target or not sibling.is_file():
            continue
        try:
            metadata, _body = _split_document(sibling.read_bytes())
        except (OSError, ValueError):
            continue
        if metadata.get("role") != role:
            continue
        shared = list(metadata) if shared is None else [key for key in shared if key in metadata]
    fields.extend(shared or ())
    return tuple(dict.fromkeys(field for field in fields if field not in _CORE_KEYS))


_CORE_KEYS = frozenset(
    {
        "schema_version",
        "id",
        "uid",
        "title",
        "role",
        "status",
        "summary",
        "created",
        "updated",
        "engineering_document",
    }
)


def _contained_file(
    root: Path,
    source: str | Path,
    *,
    docs_root: Path | None = None,
) -> Path:
    if docs_root is not None:
        containment = DocumentContainment.for_project_docs(root, docs_root)
        candidate = containment.require_project_path(
            source,
            purpose="document backfill source",
        )
        if not candidate.is_file():
            raise ValueError(f"document backfill source is not a file: {source}")
        return candidate
    candidate = (
        (root / source).resolve() if not Path(source).is_absolute() else Path(source).resolve()
    )
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise ValueError("document backfill path escapes the project") from exc
    if not candidate.is_file():
        raise ValueError(f"document backfill source is not a file: {source}")
    return candidate


_BOM = b"\xef\xbb\xbf"


@dataclass(frozen=True)
class _FrontmatterLayout:
    """The original bytes of an existing frontmatter block, kept for textual edits (task 0015)."""

    bom: bytes
    newline: bytes
    opening: bytes
    lines: tuple[bytes, ...]
    rest: bytes


def _frontmatter_layout(content: bytes) -> _FrontmatterLayout | None:
    bom = _BOM if content.startswith(_BOM) else b""
    lines = content[len(bom) :].splitlines(keepends=True)
    closing = closing_index(lines)
    if closing is None:
        return None
    newline = b"\r\n" if lines[0].endswith(b"\r\n") else b"\n"
    return _FrontmatterLayout(
        bom, newline, lines[0], tuple(lines[1:closing]), b"".join(lines[closing:])
    )


def _same_value(existing: Any, wanted: Any) -> bool:
    if isinstance(existing, (date, datetime)):
        return _date_text(existing) == str(wanted)
    return existing == wanted


class _DoubleQuotingDumper(yaml.SafeDumper):
    """Task 0034: quote strings with double quotes, as `new` and the templates do."""

    def choose_scalar_style(self) -> str:
        style = super().choose_scalar_style()
        return '"' if style == "'" else style


def _dump(data: Mapping[str, Any]) -> str:
    """YAML for frontmatter: double-quoted where quoting is needed and never line-wrapped."""
    return yaml.dump(
        dict(data),
        Dumper=_DoubleQuotingDumper,
        sort_keys=False,
        allow_unicode=True,
        default_flow_style=False,
        width=1_000_000,
    )


def _key_line(key: str, value: Any, newline: bytes, *, double_quoted: bool = False) -> bytes:
    if double_quoted and isinstance(value, str):
        text = f"{key}: {json.dumps(value, ensure_ascii=False)}\n"
    else:
        text = _dump({key: value})
    return text.rstrip("\n").replace("\n", newline.decode()).encode("utf-8") + newline


def _render_preserving(
    layout: _FrontmatterLayout,
    metadata: Mapping[str, Any],
    additions: Mapping[str, Any],
) -> bytes:
    """Insert missing keys and rewrite only changed top-level scalars, keeping every other byte."""
    lines = list(layout.lines)
    for key, value in additions.items():
        if key not in metadata or _same_value(metadata[key], value):
            continue
        pattern = re.compile(rb"^" + re.escape(key.encode()) + rb":[ \t]*[^\s#|>][^\r\n]*\r?$")
        for index, line in enumerate(lines):
            if pattern.match(line.rstrip(b"\n")):
                quoted = line.split(b":", 1)[1].lstrip().startswith(b'"')
                lines[index] = _key_line(key, value, layout.newline, double_quoted=quoted)
                break
        else:
            raise ValueError(
                f"existing frontmatter key {key!r} is not a one-line scalar; update it by hand"
            )
    inserted = [
        _key_line(key, value, layout.newline)
        for key, value in additions.items()
        if key not in metadata
    ]
    return layout.bom + layout.opening + b"".join(inserted) + b"".join(lines) + layout.rest


def _split_document(content: bytes) -> tuple[dict[str, Any], bytes]:
    content = content.removeprefix(_BOM)
    lines = content.splitlines(keepends=True)
    if not lines or not is_delimiter(lines[0]):
        return {}, content
    closing = closing_index(lines)
    if closing is None:
        raise ValueError("document frontmatter is unclosed")
    try:
        raw = b"".join(lines[1:closing]).decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"document frontmatter is invalid: {exc}") from exc
    return load_mapping(raw), b"".join(lines[closing + 1 :])


def _resolve(name: str, supplied: Any, *existing: Any) -> Any:
    observed = next((value for value in existing if value is not None), None)
    if supplied is not None and observed is not None and str(supplied) != str(observed):
        raise ValueError(f"reviewed {name} conflicts with existing metadata")
    return supplied if supplied is not None else observed


def _single_line(name: str, value: Any) -> str:
    if value is None:
        raise ValueError(f"document {name} is unavailable; supply reviewed --{name}")
    text = str(value).strip()
    if not text or any(character in text for character in "\r\n"):
        raise ValueError(f"document {name} must be a non-empty single line")
    return text


def _date_text(value: Any) -> str:
    if isinstance(value, (date, datetime)):
        return value.date().isoformat() if isinstance(value, datetime) else value.isoformat()
    text = str(value)
    try:
        date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"document created date is invalid: {text!r}") from exc
    return text


def _configured_numeric_id(root: Path, target: Path, declaration: Any) -> str:
    relative = target.relative_to(root).as_posix()
    if not matches_any(relative, declaration.include):
        raise ValueError(f"document path {relative!r} is not selected by role {declaration.name!r}")
    digits = declaration.id_prefix_digits
    stem = target.stem
    prefix = stem[:digits]
    if (
        len(prefix) != digits
        or not prefix.isdigit()
        or (len(stem) > digits and stem[digits].isdigit())
    ):
        raise ValueError(
            f"document filename must start with a {digits}-digit {declaration.name!r} ID"
        )
    return prefix


def _reject_contradictory_inline_status(body: bytes, resolved_status: str) -> None:
    pattern = re.compile(rb"^\s*[-*]\s+Status\s*:\s*(.+?)\s*$", re.IGNORECASE | re.MULTILINE)
    expected = resolved_status.strip().casefold()
    for match in pattern.finditer(body):
        remainder = match.group(1).decode("utf-8", errors="replace")
        # Task 0023: compare only the leading status token of a compound line such as
        # `Status: accepted · Date: 2026-11-24`.
        observed = re.split(r"\s*[·,;]\s*|\s+\(", remainder, maxsplit=1)[0].strip()
        if observed.casefold() != expected:
            line = body.count(b"\n", 0, match.start()) + 1
            raise ValueError(
                f"legacy inline Status at body line {line} conflicts with frontmatter status "
                f"{resolved_status!r}; remove or reconcile the inline metadata"
            )


def _render(metadata: Mapping[str, Any], body: bytes) -> bytes:
    frontmatter = _dump(metadata).encode("utf-8")
    return b"---\n" + frontmatter + b"---\n" + body


def _atomic_replace(path: Path, content: bytes, *, original_mode: int) -> None:
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        os.fchmod(descriptor, original_mode)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        directory = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    except BaseException:
        try:
            os.close(descriptor)
        except OSError:
            pass
        temporary.unlink(missing_ok=True)
        raise
