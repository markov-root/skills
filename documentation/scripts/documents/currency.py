"""Opt-in, read-only documentation currency validation."""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, replace
from pathlib import Path
from urllib.parse import unquote, urlsplit

from markdown_it import MarkdownIt

from ..policy.document_paths import DocumentContainment, DocumentContainmentError
from ..policy.manifest import (
    DocsCurrencyPolicy,
    DocumentRolePolicy,
    TaskInventoryPolicy,
    excluded_by,
    positive_patterns,
)
from .markdown import DocFinding, table_cells
from .query import inventory

MAX_DOCUMENT_BYTES = 1_000_000
MAX_DOCUMENTS = 2_000
MARKDOWN = MarkdownIt("commonmark").enable("table")
_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_PLACEHOLDERS = {
    "populate before marking done.",
    "populate before marking `done`.",
    "todo",
    "tbd",
}


@dataclass(frozen=True)
class CurrencyFinding(DocFinding):
    severity: str
    rationale: str
    repair: str
    ci_blocking: bool = True


_RULES = {
    "currency.current-missing": (
        "warning",
        "an adopted current-record role requires exactly one authoritative record",
        "mark exactly one indexed record with the configured current state",
    ),
    "currency.current-multiple": (
        "error",
        "multiple current records make continuation authority ambiguous",
        "retain one current record and mark the older records with an inactive state",
    ),
    "currency.done-evidence-missing": (
        "warning",
        "a done task requires durable completion evidence rather than status alone",
        "add a configured evidence section with concrete verification or change the task status",
    ),
    "currency.duplicate-id": (
        "error",
        "duplicate identifiers make role records and links ambiguous",
        "renumber the newer record and update its reviewed references",
    ),
    "currency.index-entry-missing": (
        "warning",
        "an adopted role index must cover every configured record",
        "add one link to the record in the configured role index",
    ),
    "currency.index-missing": (
        "error",
        "a configured role index is required to establish current navigation authority",
        "create the declared index or repair its repository-relative path",
    ),
    "currency.index-target-duplicate": (
        "warning",
        "duplicate index targets obscure whether records are intentionally represented twice",
        "retain one authoritative index link for the record",
    ),
    "currency.record-id-missing": (
        "warning",
        "configured records require an extractable role-local identifier",
        "rename the record or repair the role id_pattern",
    ),
    "currency.required-pointer-missing": (
        "warning",
        "declared current-truth entry points must remain available",
        "restore the declared document or remove the policy after maintainer review",
    ),
    "currency.role-gitignored": (
        "warning",
        "records in a folder Git ignores exist only in this checkout; a fresh clone validates none",
        "track the folder in Git, or declare the role distribution: local if it is meant to be",
    ),
    "currency.role-empty": (
        "warning",
        "an adopted document role should not silently select no records",
        "repair the role include patterns, remove the unused role, or declare allow_empty: true",
    ),
    "currency.source-outside-root": (
        "error",
        "documentation policy may not follow sources outside the repository",
        "replace the escaping symlink or repair the declared path",
    ),
    "currency.source-truncated": (
        "warning",
        "bounded validation cannot establish currency for uninspected content",
        "reduce the configured scope or split oversized documents",
    ),
    "currency.state-missing": (
        "warning",
        "every indexed record in a stateful role needs an explicit recognized state",
        "add a state matching the role state_pattern to the record's index entry",
    ),
}


def validate_currency(
    root: Path,
    policy: DocsCurrencyPolicy | None,
    *,
    docs_root: Path | None = None,
) -> tuple[CurrencyFinding, ...]:
    """Validate only explicitly adopted currency invariants."""
    if policy is None:
        return ()
    root = root.resolve()
    containment = (
        None if docs_root is None else DocumentContainment.for_project_docs(root, docs_root)
    )
    findings: list[CurrencyFinding] = []
    for role in policy.roles:
        if role_absent_locally(root, role):
            continue
        _validate_role(root, role, findings, containment=containment)
        if role.distribution != "local":
            _report_ignored_folders(root, role, findings)
    for pointer in policy.required_current_truth:
        _validate_required_pointer(root, pointer, findings, containment=containment)
    for pointer in policy.local_current_truth:
        if (root / pointer).exists():
            _validate_required_pointer(root, pointer, findings, containment=containment)
    if policy.done_task_evidence is not None:
        _validate_done_task_evidence(root, policy, findings, containment=containment)
    return tuple(sorted(findings, key=lambda item: (item.path, item.line, item.code, item.message)))


_GLOB_CHARACTERS = frozenset("*?[]{}!")


def _report_ignored_folders(
    root: Path, role: DocumentRolePolicy, findings: list[CurrencyFinding]
) -> None:
    """Task 0021 AC-3: an adopted record folder that Git ignores is advisory, never silent.

    Probes a new record name in each literal folder the role names (its include parents and its
    index folder), so a fresh clone that would carry none of them is reported once per folder.
    """
    folders: list[str] = []
    for pattern in (*positive_patterns(role.include), role.index or ""):
        parent = Path(pattern).parent.as_posix() if pattern else ""
        literal = parent and not any(char in _GLOB_CHARACTERS for char in parent)
        if literal and parent not in folders and (root / parent).is_dir():
            folders.append(parent)
    if not folders:
        return
    probes = [f"{folder}/0000-engineering-probe.md" for folder in folders]
    try:
        completed = subprocess.run(
            ["git", "check-ignore", "--stdin"],
            cwd=root,
            input="\n".join(probes) + "\n",
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return
    if completed.returncode not in (0, 1):
        return  # not a Git work tree, or Git failed: nothing reliable to report
    ignored = set(completed.stdout.splitlines())
    for folder, probe in zip(folders, probes, strict=True):
        if probe in ignored:
            findings.append(
                replace(
                    _finding(
                        "currency.role-gitignored",
                        folder,
                        1,
                        f"role {role.name!r} folder {folder}/ is ignored by Git, so its records "
                        "are local to this checkout",
                    ),
                    ci_blocking=False,
                )
            )


def role_absent_locally(root: Path, role: DocumentRolePolicy) -> bool:
    """A `distribution: local` role with neither its index nor any include match on disk.

    Task 0016: a fresh clone does not carry local (gitignored) roles, so they are skipped there;
    wherever any of their files exist they are validated in full.
    """
    if role.distribution != "local":
        return False
    if role.index is not None and (root / role.index).exists():
        return False
    return not any(
        any(root.glob(pattern)) for pattern in role.include if not pattern.startswith("!")
    )


def _validate_role(
    root: Path,
    role: DocumentRolePolicy,
    findings: list[CurrencyFinding],
    *,
    containment: DocumentContainment | None = None,
) -> None:
    documents = tuple(
        path
        for path in _expand(
            root, positive_patterns(role.include), findings, containment=containment
        )
        if not excluded_by(_relative_to(root, path), role.include)
    )
    index = (
        _contained_path(root, role.index, findings, containment=containment)
        if role.index is not None
        else None
    )
    documents = tuple(path for path in documents if index is None or path != index)
    if not documents and not role.allow_empty:
        findings.append(
            _finding(
                "currency.role-empty",
                role.index or role.include[0],
                1,
                f"role {role.name!r} matched no record documents",
            )
        )

    identifiers: dict[str, list[str]] = {}
    if role.id_prefix_digits:
        for document in documents:
            relative = document.relative_to(root).as_posix()
            identifier = document.name[: role.id_prefix_digits]
            if len(identifier) != role.id_prefix_digits or not identifier.isdigit():
                findings.append(
                    _finding(
                        "currency.record-id-missing",
                        relative,
                        1,
                        f"role {role.name!r} requires a {role.id_prefix_digits}-digit filename prefix",
                    )
                )
                continue
            identifiers.setdefault(identifier, []).append(relative)

    for identifier, sources in sorted(identifiers.items()):
        if len(sources) < 2:
            continue
        collision = ", ".join(sources)
        for source in sources:
            findings.append(
                _finding(
                    "currency.duplicate-id",
                    source,
                    1,
                    f"role {role.name!r} ID {identifier!r} is declared by: {collision}",
                )
            )

    if index is None:
        return
    if not index.is_file():
        findings.append(
            _finding(
                "currency.index-missing",
                role.index,
                1,
                f"role {role.name!r} index does not exist",
            )
        )
        return

    index_text = _read(index, root, findings)
    links = _local_links(root, index, index_text, findings, containment=containment)
    document_set = set(documents)
    indexed: dict[Path, tuple[int, str]] = {}
    for target, line, source_line in links:
        if target not in document_set:
            continue
        if target in indexed:
            findings.append(
                _finding(
                    "currency.index-target-duplicate",
                    role.index,
                    line,
                    f"role {role.name!r} target {target.relative_to(root).as_posix()} is repeated",
                )
            )
            continue
        indexed[target] = (line, source_line)

    for document in documents:
        if document not in indexed:
            findings.append(
                _finding(
                    "currency.index-entry-missing",
                    document.relative_to(root).as_posix(),
                    1,
                    f"role {role.name!r} record is absent from {role.index}",
                )
            )

    if role.states and role.current_state is not None:
        current: list[tuple[Path, int]] = []
        for document, (line, source_line) in indexed.items():
            cells = {cell.strip() for cell in table_cells(source_line)}
            matched_states = [state for state in role.states if state in cells]
            if len(matched_states) != 1:
                findings.append(
                    _finding(
                        "currency.state-missing",
                        role.index,
                        line,
                        f"role {role.name!r} target "
                        f"{document.relative_to(root).as_posix()} has no single recognized state",
                    )
                )
                continue
            if matched_states[0] == role.current_state:
                current.append((document, line))
        if not current:
            findings.append(
                _finding(
                    "currency.current-missing",
                    role.index,
                    1,
                    f"role {role.name!r} has no {role.current_state!r} index entry",
                )
            )
        elif len(current) > 1:
            paths = ", ".join(path.relative_to(root).as_posix() for path, _line in current)
            findings.append(
                _finding(
                    "currency.current-multiple",
                    role.index,
                    current[1][1],
                    f"role {role.name!r} has {len(current)} current entries: {paths}",
                )
            )


def _validate_required_pointer(
    root: Path,
    relative: str,
    findings: list[CurrencyFinding],
    *,
    containment: DocumentContainment | None = None,
) -> None:
    path = _contained_path(root, relative, findings, containment=containment)
    if path is not None and not path.is_file():
        findings.append(
            _finding(
                "currency.required-pointer-missing",
                relative,
                1,
                "declared current-truth pointer does not exist",
            )
        )


def _validate_done_task_evidence(
    root: Path,
    policy: DocsCurrencyPolicy,
    findings: list[CurrencyFinding],
    *,
    containment: DocumentContainment | None = None,
) -> None:
    declaration = policy.done_task_evidence
    if declaration is None:
        return
    report = inventory(
        root,
        TaskInventoryPolicy(include=declaration.include, handoffs=(), decisions=()),
        docs_root=None if containment is None else containment.docs_root,
    )
    for issue in report["findings"]:
        if issue["code"] == "source.outside-root":
            findings.append(
                _finding(
                    "currency.source-outside-root",
                    issue["provenance"]["path"],
                    issue["provenance"]["line"],
                    issue["message"],
                )
            )
        elif issue["code"] in {"source.truncated", "source.document-truncated"}:
            findings.append(
                _finding(
                    "currency.source-truncated",
                    issue["provenance"]["path"],
                    issue["provenance"]["line"],
                    issue["message"],
                )
            )
    for task in report["tasks"]:
        if task["status"] != "done":
            continue
        relative = task["provenance"]["path"]
        path = _contained_path(root, relative, findings, containment=containment)
        if path is None or not path.is_file():
            continue
        text = _read(path, root, findings)
        if not _has_substantive_section(text, declaration.headings):
            findings.append(
                _finding(
                    "currency.done-evidence-missing",
                    relative,
                    task["provenance"]["line"],
                    f"done task {task['id']} lacks a substantive configured evidence section",
                )
            )


def _has_substantive_section(text: str, headings: tuple[str, ...]) -> bool:
    lines = text.splitlines()
    accepted = {heading.strip().casefold() for heading in headings}
    found: list[tuple[int, int]] = []
    heading_lines: list[tuple[str, int, int]] = []
    for index, line in enumerate(lines):
        if match := _HEADING.match(line):
            heading_lines.append((match.group(2).strip().casefold(), index, len(match.group(1))))
    for index, (heading, start, level) in enumerate(heading_lines):
        if heading not in accepted:
            continue
        # Task 0029: a section ends at the next heading of the same or a higher level, so
        # nested subsections are part of its body.
        end = next(
            (line for _text, line, other in heading_lines[index + 1 :] if other <= level),
            len(lines),
        )
        found.append((start + 1, end))
    for start, end in found:
        body = "\n".join(line for line in lines[start:end] if not _HEADING.match(line)).strip()
        without_comments = re.sub(r"<!--.*?-->", "", body, flags=re.DOTALL)
        normalized = " ".join(without_comments.casefold().split())
        if normalized and normalized not in _PLACEHOLDERS:
            return True
    return False


def _expand(
    root: Path,
    patterns: tuple[str, ...],
    findings: list[CurrencyFinding],
    *,
    containment: DocumentContainment | None = None,
) -> tuple[Path, ...]:
    found: set[Path] = set()
    for pattern in patterns:
        if containment is not None:
            try:
                candidates = containment.expand_project_glob(
                    pattern,
                    purpose="currency source",
                )
            except DocumentContainmentError as exc:
                findings.append(
                    _finding(
                        "currency.source-outside-root",
                        pattern,
                        1,
                        str(exc),
                    )
                )
                continue
        else:
            candidates = root.glob(pattern)
        for candidate in candidates:
            if not candidate.is_file():
                continue
            resolved = _contained_candidate(
                root,
                candidate,
                findings,
                containment=containment,
            )
            if resolved is None:
                continue
            found.add(resolved)
            if len(found) >= MAX_DOCUMENTS:
                findings.append(
                    _finding(
                        "currency.source-truncated",
                        ".",
                        1,
                        f"currency source scan stopped at {MAX_DOCUMENTS} documents",
                    )
                )
                return tuple(sorted(found))
    return tuple(sorted(found))


def _contained_path(
    root: Path,
    relative: str,
    findings: list[CurrencyFinding],
    *,
    containment: DocumentContainment | None = None,
) -> Path | None:
    return _contained_candidate(
        root,
        root / relative,
        findings,
        containment=containment,
    )


def _contained_candidate(
    root: Path,
    candidate: Path,
    findings: list[CurrencyFinding],
    *,
    containment: DocumentContainment | None = None,
) -> Path | None:
    if containment is not None:
        try:
            return containment.require_project_path(
                candidate,
                purpose="configured documentation source",
                must_exist=False,
            )
        except (DocumentContainmentError, OSError, RuntimeError, ValueError):
            try:
                relative = candidate.relative_to(root).as_posix()
            except ValueError:
                relative = "."
            findings.append(
                _finding(
                    "currency.source-outside-root",
                    relative,
                    1,
                    "configured documentation source resolves outside the selected docs_root",
                )
            )
            return None
    try:
        resolved = candidate.resolve()
        resolved.relative_to(root)
    except (OSError, RuntimeError, ValueError):
        try:
            relative = candidate.relative_to(root).as_posix()
        except ValueError:
            relative = "."
        findings.append(
            _finding(
                "currency.source-outside-root",
                relative,
                1,
                "configured documentation source resolves outside the project",
            )
        )
        return None
    return resolved


def _read(path: Path, root: Path, findings: list[CurrencyFinding]) -> str:
    data = path.read_bytes()
    if len(data) > MAX_DOCUMENT_BYTES:
        findings.append(
            _finding(
                "currency.source-truncated",
                path.relative_to(root).as_posix(),
                1,
                f"document was truncated at {MAX_DOCUMENT_BYTES} bytes",
            )
        )
        data = data[:MAX_DOCUMENT_BYTES]
    return data.decode("utf-8", errors="replace")


def _local_links(
    root: Path,
    index: Path,
    text: str,
    findings: list[CurrencyFinding],
    *,
    containment: DocumentContainment | None = None,
) -> tuple[tuple[Path, int, str], ...]:
    lines = text.splitlines()
    found: list[tuple[Path, int, str]] = []
    for token in MARKDOWN.parse(text):
        if token.type != "inline":
            continue
        line = token.map[0] + 1 if token.map else 1
        source_line = lines[line - 1] if line <= len(lines) else ""
        for child in token.children or ():
            if child.type != "link_open":
                continue
            destination = child.attrGet("href")
            if not destination:
                continue
            split = urlsplit(destination)
            if split.scheme or not split.path:
                continue
            candidate = index.parent / unquote(split.path)
            if containment is not None:
                resolved = _contained_candidate(
                    root,
                    candidate,
                    findings,
                    containment=containment,
                )
                if resolved is None:
                    continue
                found.append((resolved, line, source_line))
                continue
            candidate = candidate.resolve()
            try:
                candidate.relative_to(root)
            except ValueError:
                continue
            found.append((candidate, line, source_line))
    return tuple(found)


def _finding(code: str, path: str, line: int, message: str) -> CurrencyFinding:
    severity, rationale, repair = _RULES[code]
    return CurrencyFinding(path, line, code, message, severity, rationale, repair)


def _relative_to(root: Path, path: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.as_posix()
