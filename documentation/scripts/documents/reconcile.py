"""Reconcile what records claim against the repository they describe (task 0081 AC-5).

`validate` proves a record's recorded shape; this module checks its claims: a done task's cited
paths and tests exist, an open task has not already shipped, ADR supersession agrees in both
directions, lessons and handoffs cite commits that exist, and release versions agree.

The module is pure apart from bounded file reads. Git is reached only through the injected
``GitOracle``; every Git question of one run is collected first and answered in one batch, so the
cost does not grow with one subprocess per record. Repairs are planned as exact line edits and are
applied by the command layer only on ``--apply``; this module never writes.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import unquote, urlsplit

from ..policy.document_paths import DocumentContainment
from ..policy.manifest import DocsCurrencyPolicy, DocumentRolePolicy, FitnessDeclaration
from .currency import _PLACEHOLDERS
from .frontmatter import closing_index, load_mapping
from .markdown import table_cells
from .validation import _expand_role

ROLE_CHOICES = ("tasks", "adrs", "lessons", "handoffs", "release", "all")
RECORD_ROLES = {
    "tasks": "task",
    "adrs": "adr",
    "lessons": "lesson",
    "handoffs": "handoff",
}
ALL_ROLES = ("tasks", "adrs", "lessons", "handoffs", "release")
OPEN_TASK_STATES = frozenset({"todo", "partial", "in_progress"})
DEFAULT_EVIDENCE_HEADINGS = (
    "Completion evidence",
    "Evidence",
    "Delivered",
    "Implemented",
    "Verification",
)
MAX_DOCUMENT_BYTES = 1_000_000
# Template guidance left in an evidence section ("Keep empty until evidence exists. Before
# changing state to `done`, link ...") is a placeholder, not evidence.
_PLACEHOLDER_PROSE = re.compile(
    r"^(keep empty|populate before|none yet|n/a\b|not (yet )?(implemented|executed|started|run)|"
    r"task preparation only|pending\b|tbd\b|todo\b)|before (marking|changing (the )?state to) `?done"
)
_EXTRA_PLACEHOLDERS = frozenset({"keep empty until evidence exists.", "none yet.", "none."})

_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_FENCE = re.compile(r"^\s*(```|~~~)")
_BACKTICK = re.compile(r"`([^`\n]+)`")
_LINK = re.compile(r"\[[^\]\n]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
# A commit cited in prose: hexadecimal, 7 to 40 characters, with at least one digit and one
# letter so dates (20261215) and words (deadbeef-free English) are not mistaken for commits.
_SHA = re.compile(r"(?<![0-9A-Za-z_./-])([0-9a-f]{7,40})(?![0-9A-Za-z_-])")
_VERSION = re.compile(r"(?<![\w.])v?(\d+\.\d+\.\d+(?:-[0-9A-Za-z.]+)?)(?![\w.]*\d)")
_VERSION_HEADING = re.compile(r"^#{2,3}\s+\[?v?(\d+\.\d+\.\d+(?:-[0-9A-Za-z.]+)?)\]?(?P<rest>.*)$")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_LINE_SUFFIX = re.compile(r"(?::\d+(?:[-:]\d+)?|#L\d+(?:-L?\d+)?)$")
_TASK_CITATION = re.compile(r"\(\s*tasks?\s*:?\s*([^)]*)\)", re.IGNORECASE)
_TASK_RANGE = re.compile(r"(?<![\w-])(\d{4})(?:\s*[–-]\s*(\d{4}))?(?![\w-])")
# A citation qualified like this does not claim the task shipped.
_NOT_SHIPPED = re.compile(
    r"\b(partial|partly|pending|deferred|groundwork|started|begins?|prep|follow-?up|"
    r"in progress|wip|remaining|part of|towards?|ac-\d)",
    re.IGNORECASE,
)
# A line describing a removal names paths that are expected to be gone.
_HISTORICAL = re.compile(
    r"\b(remov\w*|delet\w*|retir\w*|renam\w*|moved|moves|dropped|replac\w*|no longer|"
    r"deprecat\w*|formerly|instead of|rather than)\b",
    re.IGNORECASE,
)
# Paths a command produces in a test or a consuming project ("allocates `docs/0001-outline.md`"),
# not paths of this repository.
_NOT_REPOSITORY = re.compile(
    r"\b(allocat\w*|tmp_path|temporary|scaffold\w*|in the talk|consuming|another repository)\b",
    re.IGNORECASE,
)
_ENFORCING = re.compile(
    r"\b(enforc\w*|fitness|guard\w*|checked by|asserted by|tested by|test\w*)\b",
    re.IGNORECASE,
)
# Words or tokens that make an open task's evidence section read as a record of shipped work.
_EVIDENCE_SIGNAL = re.compile(
    r"\b(passed|passes|shipped|released|landed|merged|committed|verified|installed|implemented in|"
    r"done in|fixed in)\b|::|\b[0-9a-f]{7,40}\b"
)
_MIRROR = re.compile(r"\b(github|gitlab|codeberg|public|mirror|upstream)\b", re.IGNORECASE)
_RELEASE_VERBS = re.compile(r"\b(released?|shipped|ships|installed|published)\b", re.IGNORECASE)
_FILE_EXTENSIONS = frozenset(
    [
        "py",
        "md",
        "json",
        "yaml",
        "yml",
        "toml",
        "sh",
        "bash",
        "zsh",
        "txt",
        "js",
        "mjs",
        "cjs",
        "ts",
        "tsx",
        "jsx",
        "css",
        "html",
        "htm",
        "svg",
        "png",
        "jpg",
        "jpeg",
        "webp",
        "gif",
        "pdf",
        "lock",
        "cfg",
        "ini",
        "csv",
        "tsv",
        "xml",
        "sql",
        "rs",
        "go",
        "rb",
        "ipynb",
        "pptx",
        "docx",
        "xlsx",
        "j2",
        "jinja",
        "tmpl",
        "mdx",
        "jsonl",
    ]
)
_REJECT_CHARACTERS = frozenset("*?<>{}$|=(),'\"[];!@#%^&+ \t…")
_STATE_ALIASES = {"in progress": "in_progress", "in-progress": "in_progress"}


class GitOracle(Protocol):
    """Batch access to one Git repository; implemented by the command layer."""

    toplevel: Path
    # Names records use for this repository (checkout and remote names, casefolded).
    names: frozenset[str]

    def resolve(self, objects: Collection[str]) -> Mapping[str, bool]:
        """Map each object name (``SHA`` or ``SHA:path``) to whether it exists."""

    def read_blobs(self, objects: Collection[str]) -> Mapping[str, bytes | None]:
        """Map each ``REV:path`` to its blob bytes, or ``None`` when absent."""

    def tracked(self) -> frozenset[str]:
        """Repository-relative paths of every tracked file."""


@dataclass(frozen=True)
class Edit:
    """One exact line replacement; applied only when the line still reads ``before``."""

    path: str
    line: int
    before: str
    after: str


@dataclass(frozen=True)
class ReconcileFinding:
    code: str
    severity: str
    role: str
    path: str
    line: int
    message: str
    repair: str
    evidence: Mapping[str, Any]
    edit: Edit | None = None
    project: str | None = None


@dataclass(frozen=True)
class ReconcileScope:
    """One project to reconcile: its record policy, root and optional v2 containment."""

    project: str | None
    root: Path
    policy: DocsCurrencyPolicy | None
    containment: DocumentContainment | None = None
    fitness: tuple[FitnessDeclaration, ...] = ()
    checks: Mapping[str, Any] = field(default_factory=dict)
    manifest_dir: Path | None = None


@dataclass(frozen=True)
class ReconcileReport:
    findings: tuple[ReconcileFinding, ...]
    records: dict[str, int]
    units: tuple[str, ...]
    git_objects: int
    git_available: bool


@dataclass
class _Record:
    source: str
    path: Path
    role: str
    meta: Mapping[str, Any]
    front: Mapping[str, Any]
    lines: list[str]
    body_start: int

    @property
    def state(self) -> str:
        return str(self.meta.get("state") or self.front.get("status") or "")

    @property
    def identifier(self) -> str:
        value = self.meta.get("id") or self.front.get("id") or self.path.name[:4]
        # YAML reads an unquoted `id: 0001` as the integer 1.
        return f"{value:04d}" if isinstance(value, int) else str(value)


@dataclass(frozen=True)
class _GitClaim:
    obj: str
    finding: ReconcileFinding


@dataclass(frozen=True)
class _VersionClaim:
    blob: str
    version: str
    finding: ReconcileFinding


class _TrackedIndex:
    """Tracked files by name, built once per run on first use."""

    def __init__(self, git: GitOracle | None) -> None:
        self.git = git
        self._by_name: dict[str, list[str]] | None = None
        self._directories: frozenset[str] = frozenset()

    def match(self, path: str) -> bool:
        """Whether some tracked file is ``path`` or ends with ``/path``, or lies under it."""
        if self._by_name is None:
            by_name: dict[str, list[str]] = {}
            directories: set[str] = set()
            for item in self.git.tracked() if self.git is not None else ():
                by_name.setdefault(item.rsplit("/", 1)[-1], []).append(item)
                parts = item.split("/")[:-1]
                for start in range(len(parts)):
                    directories.add("/".join(parts[start:]))
            self._by_name = by_name
            self._directories = frozenset(directories)
        if not path:
            return False
        name = path.rsplit("/", 1)[-1]
        if any(item == path or item.endswith(f"/{path}") for item in self._by_name.get(name, ())):
            return True
        return any(
            item == path or item.endswith(f"/{path}") for item in self._directories if name in item
        )


@dataclass
class _Context:
    scan_root: Path
    scope: ReconcileScope
    git: GitOracle | None
    findings: list[ReconcileFinding] = field(default_factory=list)
    git_claims: list[_GitClaim] = field(default_factory=list)
    version_claims: list[_VersionClaim] = field(default_factory=list)
    tracked: _TrackedIndex = field(default_factory=lambda: _TrackedIndex(None))

    def add(self, finding: ReconcileFinding) -> None:
        self.findings.append(finding)

    def finding(
        self,
        code: str,
        severity: str,
        role: str,
        path: str,
        line: int,
        message: str,
        repair: str,
        evidence: Mapping[str, Any],
        edit: Edit | None = None,
    ) -> ReconcileFinding:
        return ReconcileFinding(
            code,
            severity,
            role,
            path,
            line,
            message,
            repair,
            evidence,
            edit,
            self.scope.project,
        )

    @property
    def repo_root(self) -> Path:
        return self.git.toplevel if self.git is not None else self.scan_root

    def tracked_match(self, path: str) -> bool:
        return self.tracked.match(path)

    def relative(self, path: Path) -> str:
        resolved = path.resolve()
        for base in (self.scan_root, self.repo_root):
            if resolved.is_relative_to(base):
                return resolved.relative_to(base).as_posix()
        return path.as_posix()


def expand_roles(roles: Sequence[str]) -> tuple[str, ...]:
    selected: list[str] = []
    for role in roles:
        for item in ALL_ROLES if role == "all" else (role,):
            if item not in selected:
                selected.append(item)
    return tuple(selected)


def reconcile(
    scan_root: Path,
    scopes: Sequence[ReconcileScope],
    roles: Sequence[str],
    git: GitOracle | None,
) -> ReconcileReport:
    """Check every selected role in every scope and return evidence-backed findings.

    Raises ``RuntimeError`` when a claim needs Git and no repository is available.
    """
    scan_root = scan_root.resolve()
    selected = expand_roles(roles)
    findings: list[ReconcileFinding] = []
    record_counts: dict[str, int] = {}
    units: list[Path] = []
    git_claims: list[_GitClaim] = []
    version_claims: list[_VersionClaim] = []
    tracked = _TrackedIndex(git)
    for scope in scopes:
        context = _Context(scan_root, scope, git, tracked=tracked)
        records = _load_records(scan_root, scope)
        for record in records:
            record_counts[record.role] = record_counts.get(record.role, 0) + 1
        by_role: dict[str, list[_Record]] = {}
        for record in records:
            by_role.setdefault(record.role, []).append(record)
        scope_units = _units(context, records)
        for unit in scope_units:
            if unit not in units:
                units.append(unit)
        declarations = {role.name: role for role in scope.policy.roles} if scope.policy else {}
        for name in selected:
            if name == "release":
                for unit in scope_units:
                    _reconcile_release(context, unit)
                continue
            role = RECORD_ROLES[name]
            role_records = by_role.get(role, [])
            if name == "tasks":
                _reconcile_tasks(context, role_records)
            elif name == "adrs":
                _reconcile_adrs(context, role_records)
            elif name == "lessons":
                _reconcile_lessons(context, role_records)
            elif name == "handoffs":
                _reconcile_handoffs(context, role_records, by_role.get("task", []))
            _reconcile_mirrors(context, role, role_records)
            declaration = declarations.get(role)
            if declaration is not None:
                _reconcile_index(context, role, declaration, role_records)
        findings.extend(context.findings)
        git_claims.extend(context.git_claims)
        version_claims.extend(context.version_claims)

    objects = {claim.obj for claim in git_claims}
    blobs = {claim.blob for claim in version_claims}
    if (objects or blobs) and git is None:
        raise RuntimeError(
            f"{len(objects) + len(blobs)} commit claims need Git, but the project is not inside "
            "a Git repository or git is not installed"
        )
    if git is not None and objects:
        existing = git.resolve(objects)
        findings.extend(claim.finding for claim in git_claims if not existing.get(claim.obj))
    if git is not None and blobs:
        contents = git.read_blobs(blobs)
        for claim in version_claims:
            content = contents.get(claim.blob)
            if content is None:
                continue
            found = _skill_version(content.decode("utf-8", errors="replace"))
            if found is not None and found != claim.version:
                findings.append(
                    _with_evidence(claim.finding, {"version_at_commit": found}),
                )
    repo_root = git.toplevel if git is not None else scan_root
    unique: dict[tuple[str, str, int, str], ReconcileFinding] = {}
    for item in findings:
        unique.setdefault((item.code, item.path, item.line, item.message), item)
    ordered = sorted(unique.values(), key=lambda item: (item.path, item.line, item.code))
    return ReconcileReport(
        tuple(ordered),
        record_counts,
        tuple(
            _display(scan_root if unit.is_relative_to(scan_root) else repo_root, unit)
            for unit in units
        ),
        len(objects) + len(blobs),
        git is not None,
    )


def _with_evidence(finding: ReconcileFinding, extra: Mapping[str, Any]) -> ReconcileFinding:
    return ReconcileFinding(
        finding.code,
        finding.severity,
        finding.role,
        finding.path,
        finding.line,
        f"{finding.message}; the commit records {extra.get('version_at_commit')!r}",
        finding.repair,
        {**finding.evidence, **extra},
        finding.edit,
        finding.project,
    )


def _display(root: Path, path: Path) -> str:
    try:
        relative = path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()
    return relative or "."


# Records -------------------------------------------------------------------------------------


def _load_records(scan_root: Path, scope: ReconcileScope) -> list[_Record]:
    """Every file a contract role selects, including records `validate` rejects.

    A record whose metadata fails its schema still makes claims about the repository, so it is
    read here from its own frontmatter rather than dropped (validate reports the schema problem).
    """
    if scope.policy is None:
        return []
    records: list[_Record] = []
    seen: set[Path] = set()
    ignored: list[Any] = []
    for declaration in scope.policy.roles:
        contract = declaration.contract
        if contract is None:
            continue
        key = getattr(contract, "metadata_key", "engineering_document") or "engineering_document"
        for path, _patterns in _expand_role(
            scan_root, declaration, ignored, containment=scope.containment
        ):
            if path in seen:
                continue
            seen.add(path)
            lines = _read_lines(path)
            front, body_start = _frontmatter(lines)
            block = front.get(key)
            meta = block if isinstance(block, dict) else front
            records.append(
                _Record(
                    path.relative_to(scan_root).as_posix(),
                    path,
                    contract.role,
                    meta,
                    front,
                    lines,
                    body_start,
                )
            )
    return records


def _read_lines(path: Path) -> list[str]:
    try:
        data = path.read_bytes()[:MAX_DOCUMENT_BYTES]
    except OSError:
        return []
    return data.decode("utf-8", errors="replace").splitlines()


def _frontmatter(lines: Sequence[str]) -> tuple[Mapping[str, Any], int]:
    """The shared splitter and loader (task 0014); unreadable frontmatter reads as {}."""
    index = closing_index(lines)
    if index is None:
        return {}, 0
    try:
        return load_mapping("\n".join(lines[1:index])), index + 1
    except ValueError:
        return {}, index + 1


def _sections(
    record: _Record, headings: Iterable[str], *, loose: bool = False
) -> list[tuple[int, int]]:
    """0-based [start, end) line ranges of the bodies under any of ``headings``.

    ``loose`` (used when the project declares no evidence headings) also accepts any heading that
    mentions evidence or a closure, such as `## Evidence so far` or `## Closure 2026-12-02`.
    """
    wanted = {heading.strip().casefold() for heading in headings}
    marks: list[tuple[int, int, str]] = []
    fenced = False
    for index in range(record.body_start, len(record.lines)):
        line = record.lines[index]
        if _FENCE.match(line):
            fenced = not fenced
            continue
        if fenced:
            continue
        if match := _HEADING.match(line):
            marks.append((index, len(match.group(1)), match.group(2).strip().casefold()))
    ranges: list[tuple[int, int]] = []
    for position, (index, level, text) in enumerate(marks):
        # `## Completion evidence (2026-08-16)` still names the evidence section.
        named = any(
            text == item or re.match(rf"{re.escape(item)}\s*[(:—–-]", text) for item in wanted
        )
        loosely = (
            loose and level > 1 and re.search(r"\bevidence\b|^(closure|outcome|results?)\b", text)
        )
        if not named and not loosely:
            continue
        end = len(record.lines)
        for later_index, later_level, _text in marks[position + 1 :]:
            if later_level <= level:
                end = later_index
                break
        ranges.append((index + 1, end))
    return ranges


def _evidence_text(record: _Record, ranges: Sequence[tuple[int, int]]) -> str:
    """The evidence sections' text, without comments and template placeholder prose."""
    texts: list[str] = []
    for start, end in ranges:
        body = "\n".join(record.lines[start:end])
        without_comments = re.sub(r"<!--.*?-->", "", body, flags=re.DOTALL)
        normalized = " ".join(without_comments.casefold().split())
        if (
            not normalized
            or normalized in _PLACEHOLDERS
            or normalized in _EXTRA_PLACEHOLDERS
            or _PLACEHOLDER_PROSE.search(normalized)
        ):
            continue
        texts.append(normalized)
    return "\n".join(texts)


def _substantive(record: _Record, ranges: Sequence[tuple[int, int]]) -> bool:
    return bool(_evidence_text(record, ranges))


def _evidence_headings(context: _Context) -> tuple[str, ...]:
    policy = context.scope.policy
    if policy is not None and policy.done_task_evidence is not None:
        return policy.done_task_evidence.headings
    return DEFAULT_EVIDENCE_HEADINGS


# Units: the release boundary a record belongs to (a skill, or a project with a CHANGELOG) ------


def _units(context: _Context, records: Sequence[_Record]) -> list[Path]:
    units: list[Path] = []
    starts = [context.scope.root.resolve(), *(record.path.parent for record in records)]
    cache: dict[Path, Path | None] = {}
    for start in starts:
        unit = _unit_for(start, context.repo_root, cache)
        if unit is not None and unit not in units:
            units.append(unit)
    return units


def _unit_for(start: Path, boundary: Path, cache: dict[Path, Path | None]) -> Path | None:
    """The nearest ancestor that ships a SKILL.md, else the nearest one with a CHANGELOG."""
    if start in cache:
        return cache[start]
    chain: list[Path] = []
    current = start
    skill: Path | None = None
    changelog: Path | None = None
    while True:
        chain.append(current)
        if (current / "public" / "SKILL.md").is_file():
            skill = current
            break
        if (current / "SKILL.md").is_file():
            skill = current.parent if current.name == "public" else current
            break
        if changelog is None and _changelog(current) is not None:
            changelog = current
        if current == boundary or current.parent == current or not current.is_relative_to(boundary):
            break
        current = current.parent
    found = skill or changelog
    for item in chain:
        cache[item] = found
    return found


def _skill_file(unit: Path) -> Path | None:
    for candidate in (unit / "public" / "SKILL.md", unit / "SKILL.md"):
        if candidate.is_file():
            return candidate
    return None


def _changelog(unit: Path) -> Path | None:
    for candidate in (
        unit / "public" / "CHANGELOG.md",
        unit / "CHANGELOG.md",
        unit / "dev" / "CHANGELOG.md",
    ):
        if candidate.is_file():
            return candidate
    return None


def _skill_version(text: str) -> str | None:
    lines = text.splitlines()
    front, _start = _frontmatter(lines)
    metadata = front.get("metadata")
    if isinstance(metadata, dict) and metadata.get("version") is not None:
        return str(metadata["version"])
    if front.get("version") is not None:
        return str(front["version"])
    return None


def _skill_name(text: str) -> str | None:
    front, _start = _frontmatter(text.splitlines())
    name = front.get("name")
    return str(name) if name else None


@dataclass(frozen=True)
class _Heading:
    version: str
    line: int
    dated: bool


def _changelog_headings(path: Path) -> list[_Heading]:
    headings: list[_Heading] = []
    fenced = False
    for index, line in enumerate(_read_lines(path)):
        if _FENCE.match(line):
            fenced = not fenced
            continue
        if fenced:
            continue
        if match := _VERSION_HEADING.match(line):
            headings.append(_Heading(match.group(1), index + 1, bool(_DATE.search(match["rest"]))))
    return headings


def _changelog_task_citations(path: Path) -> dict[str, tuple[int, str, str, str]]:
    """Task IDs a released section cites as shipped -> (line, version, date, text), newest first."""
    cited: dict[str, tuple[int, str, str, str]] = {}
    version: str | None = None
    released = ""
    fenced = False
    for index, line in enumerate(_read_lines(path)):
        if _FENCE.match(line):
            fenced = not fenced
            continue
        if fenced:
            continue
        if line.startswith("#"):
            match = _VERSION_HEADING.match(line)
            version = match.group(1) if match else None
            date = _DATE.search(match["rest"]) if match else None
            released = date.group(0) if date else ""
            continue
        if version is None:
            continue
        for citation in _TASK_CITATION.finditer(line):
            content = citation.group(1)
            if _NOT_SHIPPED.search(content):
                continue
            for identifier in _citation_ids(content):
                cited.setdefault(identifier, (index + 1, version, released, line.strip()))
    return cited


def _citation_ids(content: str) -> list[str]:
    identifiers: list[str] = []
    for segment in re.split(r"[,;]|\band\b", content):
        segment = segment.strip()
        # A segment naming another namespace (`skill-feedback 0058`, `research 0004`) is not
        # one of this unit's tasks.
        if re.search(r"[A-Za-z]", re.sub(r"^tasks?\s*:?", "", segment, flags=re.IGNORECASE)):
            continue
        for match in _TASK_RANGE.finditer(segment):
            first = int(match.group(1))
            last = int(match.group(2)) if match.group(2) else first
            if last < first or last - first > 50:
                last = first
            identifiers.extend(f"{number:04d}" for number in range(first, last + 1))
    return identifiers


# Path and test claims ------------------------------------------------------------------------


@dataclass(frozen=True)
class _PathClaim:
    token: str
    path: str
    test: str | None
    line: int
    link: bool


_LIST_ITEM = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s")


def _blocks(record: _Record, start: int, end: int) -> dict[int, str]:
    """Each line's paragraph or list item, so context words on a wrapped line still count."""
    blocks: dict[int, str] = {}
    current: list[int] = []

    def flush() -> None:
        text = " ".join(record.lines[index] for index in current)
        for index in current:
            blocks[index] = text
        current.clear()

    for index in range(start, end):
        line = record.lines[index]
        if not line.strip() or _HEADING.match(line) or _LIST_ITEM.match(line) or _FENCE.match(line):
            flush()
        if line.strip():
            current.append(index)
    flush()
    return blocks


def _path_claims(
    record: _Record, start: int, end: int, *, only_enforcing: bool
) -> list[_PathClaim]:
    claims: list[_PathClaim] = []
    blocks = _blocks(record, start, end)
    fenced = False
    for index in range(start, end):
        line = record.lines[index]
        if _FENCE.match(line):
            fenced = not fenced
            continue
        # Context words are read from the prose only, not from the cited paths themselves.
        block = _BACKTICK.sub(" ", _LINK.sub(" ", blocks.get(index, line)))
        if fenced or _HISTORICAL.search(block) or _NOT_REPOSITORY.search(block):
            continue
        if only_enforcing and not _ENFORCING.search(block):
            continue
        for match in _LINK.finditer(line):
            target = match.group(1)
            split = urlsplit(target)
            if split.scheme or not split.path or target.startswith("#"):
                continue
            claims.append(_PathClaim(target, unquote(split.path), None, index + 1, True))
        without_links = _LINK.sub("", line)
        for match in _BACKTICK.finditer(without_links):
            claim = _classify_token(match.group(1).strip(), index + 1)
            if claim is not None:
                claims.append(claim)
    return claims


def _classify_token(token: str, line: int) -> _PathClaim | None:
    if not token or "://" in token or token.startswith(("-", "http", "git@")):
        return None
    test: str | None = None
    if "::" in token:
        token_path, test = token.split("::", 1)
        test = re.sub(r"\[.*$", "", test.split("::")[-1]).strip()
        if not token_path.endswith(".py") or not re.fullmatch(r"[A-Za-z_]\w*", test or ""):
            return None
    else:
        token_path = token
    token_path = _LINE_SUFFIX.sub("", token_path)
    if not token_path or any(character in _REJECT_CHARACTERS for character in token_path):
        return None
    if ".." in token_path.replace("../", "").replace("/..", ""):
        return None
    # A bare file name (`result.json`) names an artifact, not a repository path; only a path
    # with a directory part is a checkable claim.
    if "/" not in token_path.rstrip("/") and test is None:
        return None
    name = token_path.rstrip("/").rsplit("/", 1)[-1]
    if token_path.endswith("/"):
        if "/" not in token_path.rstrip("/"):
            return None
    else:
        if "." not in name:
            return None
        extension = name.rsplit(".", 1)[1].casefold()
        if extension not in _FILE_EXTENSIONS:
            return None
    return _PathClaim(token, token_path, test, line, False)


def _check_path_claims(
    context: _Context,
    record: _Record,
    claims: Sequence[_PathClaim],
    *,
    role: str,
    code_prefix: str,
    severity: str,
) -> None:
    unit = _unit_for(record.path.parent, context.repo_root, {})
    for claim in claims:
        resolved = _resolve_claim(context, record, unit, claim)
        if resolved is False:
            context.add(
                context.finding(
                    f"{code_prefix}.path-missing",
                    severity,
                    role,
                    record.source,
                    claim.line,
                    f"{record.role} {record.identifier} cites {claim.path!r}, which does not exist",
                    "correct the reference to the current path, or record why the path is gone",
                    {"kind": "path", "value": claim.path, "link": claim.link},
                )
            )
            continue
        if claim.test is None or resolved is None:
            continue
        if not _defines(resolved, claim.test):
            context.add(
                context.finding(
                    f"{code_prefix}.test-missing",
                    severity,
                    role,
                    record.source,
                    claim.line,
                    f"{record.role} {record.identifier} cites test {claim.test!r}, which "
                    f"{context.relative(resolved)} does not define",
                    "cite the test's current name, or record why it was removed",
                    {"kind": "test", "value": f"{claim.path}::{claim.test}"},
                )
            )


def _resolve_claim(
    context: _Context, record: _Record, unit: Path | None, claim: _PathClaim
) -> Path | None | bool:
    """The existing file a claim names; ``None`` when unresolvable here; ``False`` when missing."""
    raw = claim.path
    if raw.startswith("~"):
        candidate = Path(raw).expanduser()
        if not candidate.is_relative_to(context.repo_root):
            return None
        return candidate if candidate.exists() else False
    if raw.startswith("/"):
        candidate = Path(raw)
        if not candidate.is_relative_to(context.repo_root):
            return None
        return candidate if candidate.exists() else False
    bases: list[Path] = [record.path.parent]
    if not claim.link:
        bases.extend([context.scope.root, context.scan_root])
        if unit is not None:
            bases.extend([unit, unit / "public", unit / "dev"])
        bases.append(context.repo_root)
    for base in bases:
        candidate = base / raw
        try:
            if candidate.exists():
                return candidate
        except OSError:
            continue
    if claim.link:
        return False
    normalized = raw
    while normalized.startswith(("./", "../")):
        normalized = normalized.split("/", 1)[1]
    normalized = normalized.rstrip("/")
    if context.tracked_match(normalized):
        return None
    # A path whose first segment exists under none of the bases belongs to another project (a
    # consuming repository, a talk, a scratch area): it cannot be checked here.
    prefix = raw.split("/")
    anchor: list[str] = []
    for part in prefix:
        anchor.append(part)
        if part not in {".", ".."}:
            break
    anchored = "/".join(anchor)
    if not any((base / anchored).exists() for base in bases):
        return None
    return False


def _defines(path: Path, name: str) -> bool:
    if path.is_dir():
        return True
    text = "\n".join(_read_lines(path))
    definition = (
        rf"^\s*(?:(?:async\s+)?(?:def|class)\s+{re.escape(name)}\b|{re.escape(name)}\s*[:=])"
    )
    return re.search(definition, text, re.MULTILINE) is not None


# tasks ---------------------------------------------------------------------------------------


def _reconcile_tasks(context: _Context, records: Sequence[_Record]) -> None:
    headings = _evidence_headings(context)
    citations: dict[Path, dict[str, tuple[int, str, str]]] = {}
    for record in records:
        ranges = _sections(record, headings, loose=headings == DEFAULT_EVIDENCE_HEADINGS)
        state = record.state
        if state == "done":
            if not _substantive(record, ranges):
                line = ranges[0][0] if ranges else record.body_start + 1
                context.add(
                    context.finding(
                        "reconcile.task.done-without-evidence",
                        "error",
                        "tasks",
                        record.source,
                        line,
                        f"task {record.identifier} is done but has no substantive "
                        f"{' or '.join(repr(heading) for heading in headings)} section",
                        "record the evidence that the acceptance criteria are met, or reopen the task",
                        {"kind": "section", "value": list(headings)},
                    )
                )
            for start, end in ranges:
                _check_path_claims(
                    context,
                    record,
                    _path_claims(record, start, end, only_enforcing=False),
                    role="tasks",
                    code_prefix="reconcile.task",
                    severity="warning",
                )
            continue
        if state not in OPEN_TASK_STATES:
            continue
        unit = _unit_for(record.path.parent, context.repo_root, {})
        changelog = _changelog(unit) if unit is not None else None
        if changelog is not None:
            if changelog not in citations:
                citations[changelog] = _changelog_task_citations(changelog)
            cited = citations[changelog].get(_numeric_id(record.identifier))
            # A partial task is expected to be cited; a task updated on or after the citing
            # release was reviewed with that release in view, so its open status is deliberate.
            updated = str(record.meta.get("updated") or "")
            if (
                cited is not None
                and state != "partial"
                and not (cited[2] and updated and updated >= cited[2])
            ):
                line, version, _released, text = cited
                context.add(
                    context.finding(
                        "reconcile.task.open-but-shipped",
                        "warning",
                        "tasks",
                        record.source,
                        record.body_start + 1,
                        f"task {record.identifier} is {state}, but "
                        f"{context.relative(changelog)}:{line} cites it under release {version}",
                        "review the task: close it with evidence if the work shipped, or correct "
                        "the CHANGELOG citation (reconcile never changes a status)",
                        {
                            "kind": "changelog",
                            "path": context.relative(changelog),
                            "line": line,
                            "version": version,
                            "text": text[:200],
                        },
                    )
                )
                continue
        evidence = _evidence_text(record, ranges)
        if state == "todo" and evidence and _EVIDENCE_SIGNAL.search(evidence):
            context.add(
                context.finding(
                    "reconcile.task.open-has-evidence",
                    "info",
                    "tasks",
                    record.source,
                    ranges[0][0] if ranges else record.body_start + 1,
                    f"task {record.identifier} is todo but already records completion evidence",
                    "review whether the work shipped; close the task or move the text out of the "
                    "evidence section",
                    {"kind": "section", "value": list(headings)},
                )
            )


def _numeric_id(identifier: str) -> str:
    match = re.match(r"(?:task[-:])?(\d{4})", identifier)
    return match.group(1) if match else identifier


# adrs ----------------------------------------------------------------------------------------


def _targets(value: Any) -> list[str]:
    if value is None:
        return []
    items = value if isinstance(value, list) else re.split(r"[,\s]+", str(value))
    targets: list[str] = []
    for item in items:
        text = str(item).strip()
        if not text:
            continue
        text = re.sub(r"^(?:adr[:-]|ADR\s*)", "", text, flags=re.IGNORECASE)
        targets.append(text)
    return targets


def _same_id(left: str, right: str) -> bool:
    if left == right:
        return True
    return left.isdigit() and right.isdigit() and int(left) == int(right)


def _reconcile_adrs(context: _Context, records: Sequence[_Record]) -> None:
    by_id = {record.identifier: record for record in records}

    def lookup(target: str) -> _Record | None:
        for identifier, record in by_id.items():
            uid = str(record.meta.get("uid") or "")
            # Targets may name the ID (`adr:0006`) or the UID, with or without its role prefix.
            if _same_id(identifier, target) or target in {uid, uid.removeprefix("adr-")}:
                return record
        return None

    def same(record: _Record, target: str) -> bool:
        return lookup(target) is record

    for record in records:
        relationships = record.meta.get("relationships") or ()
        successors = [
            *_targets(record.front.get("superseded_by")),
            *(
                target
                for item in relationships
                if isinstance(item, dict) and item.get("type") == "superseded-by"
                for target in _targets(item.get("target"))
            ),
        ]
        successors = list(dict.fromkeys(successors))
        if successors and record.state != "superseded":
            context.add(
                context.finding(
                    "reconcile.adr.superseded-state",
                    "error",
                    "adrs",
                    record.source,
                    1,
                    f"ADR {record.identifier} names successor {', '.join(successors)} but its "
                    f"state is {record.state!r}",
                    "set the state to superseded through a reviewed transition, or remove the "
                    "successor",
                    {"kind": "supersession", "superseded_by": successors},
                )
            )
        if record.state == "superseded" and not successors:
            context.add(
                context.finding(
                    "reconcile.adr.successor-missing",
                    "warning",
                    "adrs",
                    record.source,
                    1,
                    f"ADR {record.identifier} is superseded but names no successor",
                    "record the superseding ADR in superseded_by and a superseded-by relationship",
                    {"kind": "supersession", "superseded_by": []},
                )
            )
        for target in successors:
            successor = lookup(target)
            if successor is None:
                context.add(
                    context.finding(
                        "reconcile.adr.successor-unknown",
                        "error",
                        "adrs",
                        record.source,
                        1,
                        f"ADR {record.identifier} is superseded by {target!r}, which is not an "
                        "ADR in this project",
                        "point superseded_by at an existing ADR",
                        {"kind": "supersession", "target": target},
                    )
                )
                continue
            back = _targets(successor.front.get("supersedes"))
            if "supersedes" in successor.front and not any(same(record, item) for item in back):
                context.add(
                    context.finding(
                        "reconcile.adr.back-link-missing",
                        "warning",
                        "adrs",
                        successor.source,
                        1,
                        f"ADR {record.identifier} says ADR {successor.identifier} supersedes it, "
                        f"but ADR {successor.identifier} supersedes {back or 'nothing'}",
                        f"add adr:{record.identifier} to supersedes on ADR {successor.identifier}",
                        {"kind": "supersession", "from": record.source},
                    )
                )
        for target in _targets(record.front.get("supersedes")):
            predecessor = lookup(target)
            if predecessor is None:
                context.add(
                    context.finding(
                        "reconcile.adr.predecessor-unknown",
                        "error",
                        "adrs",
                        record.source,
                        1,
                        f"ADR {record.identifier} supersedes {target!r}, which is not an ADR in "
                        "this project",
                        "point supersedes at an existing ADR",
                        {"kind": "supersession", "target": target},
                    )
                )
                continue
            forward = _targets(predecessor.front.get("superseded_by")) + [
                target
                for item in predecessor.meta.get("relationships") or ()
                if isinstance(item, dict) and item.get("type") == "superseded-by"
                for target in _targets(item.get("target"))
            ]
            if not any(same(record, item) for item in forward):
                context.add(
                    context.finding(
                        "reconcile.adr.forward-link-missing",
                        "warning",
                        "adrs",
                        predecessor.source,
                        1,
                        f"ADR {record.identifier} supersedes ADR {predecessor.identifier}, but ADR "
                        f"{predecessor.identifier} does not name it in superseded_by",
                        f"set superseded_by: adr:{record.identifier} and state superseded on ADR "
                        f"{predecessor.identifier}",
                        {"kind": "supersession", "from": record.source},
                    )
                )
        if record.state == "accepted":
            _check_path_claims(
                context,
                record,
                _path_claims(record, record.body_start, len(record.lines), only_enforcing=True),
                role="adrs",
                code_prefix="reconcile.adr.enforcing",
                severity="warning",
            )
    _reconcile_fitness(context, records)


def _reconcile_fitness(context: _Context, records: Sequence[_Record]) -> None:
    """Fitness rules that cite an ADR must name a declared check whose scripts exist."""
    base = context.scope.manifest_dir or context.scan_root
    by_path = {record.path.resolve(): record for record in records}
    for declaration in context.scope.fitness:
        cited = [
            by_path[(base / reference).resolve()]
            for reference in declaration.references
            if (base / reference).resolve() in by_path
        ]
        if not cited:
            continue
        check = context.scope.checks.get(declaration.check)
        names = ", ".join(f"ADR {record.identifier}" for record in cited)
        if check is None:
            context.add(
                context.finding(
                    "reconcile.adr.enforcing-check-missing",
                    "error",
                    "adrs",
                    cited[0].source,
                    1,
                    f"fitness rule {declaration.name!r} enforces {names} through check "
                    f"{declaration.check!r}, which engineering.yaml does not declare",
                    "declare the check under checks:, or point the fitness rule at one that exists",
                    {
                        "kind": "check",
                        "fitness": declaration.name,
                        "check": declaration.check,
                    },
                )
            )
            continue
        cwd = base / str(getattr(check, "cwd", ".") or ".")
        for argument in getattr(check, "command", ()):
            if not re.search(r"\.(py|sh|js|mjs|ts)$", argument) or "/" not in argument:
                continue
            if not (cwd / argument).exists():
                context.add(
                    context.finding(
                        "reconcile.adr.enforcing-script-missing",
                        "error",
                        "adrs",
                        cited[0].source,
                        1,
                        f"check {declaration.check!r} enforcing {names} runs {argument!r}, which "
                        "does not exist",
                        "fix the check's command path in engineering.yaml",
                        {"kind": "check", "check": declaration.check, "path": argument},
                    )
                )


# lessons -------------------------------------------------------------------------------------


def _commit_claims(record: _Record, start: int, end: int) -> list[tuple[str, int]]:
    """Commits cited in prose: backticked hashes, or hashes right after the word commit."""
    found: list[tuple[str, int]] = []
    fenced = False
    for index in range(start, end):
        line = record.lines[index]
        if _FENCE.match(line):
            fenced = not fenced
            continue
        if fenced:
            continue
        candidates = [match.group(1) for match in _BACKTICK.finditer(line)]
        candidates += re.findall(r"\bcommits?\s+([0-9a-f]{7,40})\b", line, re.IGNORECASE)
        for candidate in candidates:
            match = _SHA.fullmatch(candidate.strip())
            if match and _looks_like_sha(match.group(1)):
                found.append((match.group(1), index + 1))
    return found


def _looks_like_sha(value: str) -> bool:
    return bool(re.search(r"\d", value)) and bool(re.search(r"[a-f]", value))


def _reconcile_lessons(context: _Context, records: Sequence[_Record]) -> None:
    for record in records:
        details = record.meta.get("details") or {}
        commit = details.get("change_commit") if isinstance(details, dict) else None
        if commit:
            commit = str(commit)
            context.git_claims.append(
                _GitClaim(
                    commit,
                    context.finding(
                        "reconcile.lesson.change-missing",
                        "error",
                        "lessons",
                        record.source,
                        _key_line(record, "change_commit"),
                        f"lesson {record.identifier} records change commit {commit}, which is "
                        "not in this repository",
                        "point change_commit at the commit that carried the change",
                        {"kind": "commit", "value": commit},
                    ),
                )
            )
            change_file = details.get("change_file")
            if change_file:
                context.git_claims.append(
                    _GitClaim(
                        f"{commit}:{change_file}",
                        context.finding(
                            "reconcile.lesson.change-file-missing",
                            "warning",
                            "lessons",
                            record.source,
                            _key_line(record, "change_file"),
                            f"lesson {record.identifier} records {change_file} at {commit[:12]}, "
                            "but that commit's tree has no such file",
                            "check change_file: it is repository-relative",
                            {"kind": "commit-path", "value": f"{commit}:{change_file}"},
                        ),
                    )
                )
        for sha, line in _commit_claims(record, record.body_start, len(record.lines)):
            context.git_claims.append(
                _GitClaim(
                    sha,
                    context.finding(
                        "reconcile.lesson.commit-missing",
                        "warning",
                        "lessons",
                        record.source,
                        line,
                        f"lesson {record.identifier} cites commit {sha}, which is not in this "
                        "repository",
                        "correct the commit, or name the repository it belongs to",
                        {"kind": "commit", "value": sha},
                    ),
                )
            )


def _key_line(record: _Record, key: str) -> int:
    for index in range(min(record.body_start, len(record.lines))):
        if re.match(rf"^\s*{re.escape(key)}\s*:", record.lines[index]):
            return index + 1
    return 1


# handoffs ------------------------------------------------------------------------------------


def _reconcile_handoffs(
    context: _Context, records: Sequence[_Record], tasks: Sequence[_Record]
) -> None:
    current = [record for record in records if record.state == "current"]
    if len(current) > 1:
        names = ", ".join(record.source for record in current)
        for record in current[1:]:
            context.add(
                context.finding(
                    "reconcile.handoff.multiple-current",
                    "error",
                    "handoffs",
                    record.source,
                    1,
                    f"{len(current)} handoffs are current: {names}",
                    "keep the newest handoff current and mark the others superseded",
                    {"kind": "state", "current": [item.source for item in current]},
                )
            )
    repo_names = _repository_names(context)
    tasks_by_id = {_numeric_id(task.identifier): task for task in tasks}
    for record in records:
        details = record.meta.get("details") or {}
        if not isinstance(details, dict):
            continue
        repository = str(details.get("repository") or "")
        multi = bool(re.search(r"\+|;|\band\b", repository))
        # A handoff captured in another repository names revisions that cannot be checked here.
        foreign = bool(repository.strip()) and not any(
            name in repository.casefold() for name in repo_names
        )
        revision = "" if foreign else str(details.get("revision") or "")
        line = _key_line(record, "revision")
        unit = _unit_for(record.path.parent, context.repo_root, {})
        skill = _skill_file(unit) if unit is not None else None
        for segment in re.split(r"[;,+]", revision):
            if multi and not any(name in segment.casefold() for name in repo_names):
                continue
            # A published mirror's commit (`public GitHub 559cb61`) lives in another repository.
            if _MIRROR.search(segment) and not any(
                name in segment.casefold() for name in repo_names
            ):
                continue
            for match in _SHA.finditer(segment):
                sha = match.group(1)
                if not _looks_like_sha(sha):
                    continue
                context.git_claims.append(
                    _GitClaim(
                        sha,
                        context.finding(
                            "reconcile.handoff.commit-missing",
                            "error",
                            "handoffs",
                            record.source,
                            line,
                            f"handoff {record.identifier} records revision {sha}, which is not "
                            "in this repository",
                            "correct the revision the handoff was captured at",
                            {"kind": "commit", "value": sha},
                        ),
                    )
                )
                version = re.match(r"\s*\(\s*v?(\d+\.\d+\.\d+)\s*\)", segment[match.end() :])
                if version and skill is not None:
                    relative = skill.relative_to(context.repo_root).as_posix()
                    context.version_claims.append(
                        _VersionClaim(
                            f"{sha}:{relative}",
                            version.group(1),
                            context.finding(
                                "reconcile.handoff.version-mismatch",
                                "error",
                                "handoffs",
                                record.source,
                                line,
                                f"handoff {record.identifier} says {sha} is {version.group(1)}",
                                "correct the version or the commit in revision",
                                {
                                    "kind": "version",
                                    "commit": sha,
                                    "claimed": version.group(1),
                                    "source": relative,
                                },
                            ),
                        )
                    )
        _check_released_versions(context, record, unit)
        if record.state != "current":
            continue
        completed = details.get("completed") or []
        if not isinstance(completed, list):
            continue
        for item in completed:
            match = re.fullmatch(r"(?:task[:-])?(\d{4})", str(item).strip())
            if not match:
                continue
            task = tasks_by_id.get(match.group(1))
            if task is None or task.state in {"done", "superseded", "declined"}:
                continue
            context.add(
                context.finding(
                    "reconcile.handoff.completed-task-open",
                    "warning",
                    "handoffs",
                    record.source,
                    _key_line(record, "completed"),
                    f"current handoff {record.identifier} lists task {match.group(1)} as "
                    f"completed, but the task is {task.state}",
                    "close the task with evidence, or correct the handoff's completed list",
                    {"kind": "task", "task": task.source, "state": task.state},
                )
            )


def _repository_names(context: _Context) -> frozenset[str]:
    if context.git is not None:
        return context.git.names
    return frozenset({context.repo_root.name.casefold()})


def _check_released_versions(context: _Context, record: _Record, unit: Path | None) -> None:
    """A version the title says was released must be a CHANGELOG heading."""
    changelog = _changelog(unit) if unit is not None else None
    if changelog is None:
        return
    title = str(record.meta.get("title") or "")
    if not _RELEASE_VERBS.search(title):
        return
    skill = _skill_file(unit) if unit is not None else None
    name = _skill_name("\n".join(_read_lines(skill))) if skill is not None else None
    headings = {heading.version for heading in _changelog_headings(changelog)}
    allowed_before = {
        "",
        "v",
        "version",
        "release",
        "released",
        "shipped",
        "ships",
        "is",
        "and",
    }
    if name:
        allowed_before.add(name.casefold())
    for match in _VERSION.finditer(title):
        before = title[: match.start()].rstrip().rsplit(" ", 1)[-1].strip(",;:()").casefold()
        if before not in allowed_before:
            continue
        version = match.group(1)
        if version in headings:
            continue
        context.add(
            context.finding(
                "reconcile.handoff.version-unreleased",
                "warning",
                "handoffs",
                record.source,
                _key_line(record, "title"),
                f"handoff {record.identifier} title cites release {version}, which "
                f"{context.relative(changelog)} has no heading for",
                "correct the version, or add the missing CHANGELOG entry",
                {
                    "kind": "version",
                    "claimed": version,
                    "changelog": context.relative(changelog),
                },
            )
        )


# release -------------------------------------------------------------------------------------


def _reconcile_release(context: _Context, unit: Path) -> None:
    skill = _skill_file(unit)
    changelog = _changelog(unit)
    version = name = None
    if skill is not None:
        text = "\n".join(_read_lines(skill))
        version = _skill_version(text)
        name = _skill_name(text)
    headings = _changelog_headings(changelog) if changelog is not None else []
    newest = headings[0] if headings else None
    if skill is not None and version is not None and changelog is not None:
        if newest is None:
            context.add(
                context.finding(
                    "reconcile.release.changelog-empty",
                    "error",
                    "release",
                    context.relative(changelog),
                    1,
                    f"{context.relative(changelog)} has no version heading, but "
                    f"{context.relative(skill)} declares {version}",
                    "add a dated heading for the current version",
                    {"kind": "version", "skill": version},
                )
            )
        elif newest.version != version:
            context.add(
                context.finding(
                    "reconcile.release.changelog-mismatch",
                    "error",
                    "release",
                    context.relative(skill),
                    _metadata_version_line(skill),
                    f"{context.relative(skill)} declares {version}, but the newest heading in "
                    f"{context.relative(changelog)} is {newest.version} (line {newest.line})",
                    "bump metadata.version and the CHANGELOG together",
                    {
                        "kind": "version",
                        "skill": version,
                        "changelog": newest.version,
                        "changelog_line": newest.line,
                    },
                )
            )
    for heading in headings:
        if heading.dated:
            continue
        context.add(
            context.finding(
                "reconcile.release.heading-undated",
                "warning",
                "release",
                context.relative(changelog) if changelog else "",
                heading.line,
                f"CHANGELOG heading {heading.version} carries no YYYY-MM-DD date",
                "add the release date to the heading",
                {"kind": "heading", "version": heading.version},
            )
        )
    if skill is None or version is None or name is None:
        return
    catalog = _catalog_for(unit, context.repo_root)
    if catalog is None:
        return
    row = _catalog_version(catalog, name)
    if row is None:
        return
    line, catalog_version = row
    if catalog_version != version:
        context.add(
            context.finding(
                "reconcile.release.catalog-mismatch",
                "error",
                "release",
                context.relative(catalog),
                line,
                f"{context.relative(catalog)} lists {name} at {catalog_version}, but "
                f"{context.relative(skill)} declares {version}",
                "update the catalog row in the same change as the version bump",
                {"kind": "version", "skill": version, "catalog": catalog_version},
            )
        )


def _metadata_version_line(skill: Path) -> int:
    for index, line in enumerate(_read_lines(skill)):
        if re.match(r"^\s+version\s*:", line):
            return index + 1
    return 1


def _catalog_for(unit: Path, boundary: Path) -> Path | None:
    current = unit
    while True:
        candidate = current / "docs" / "catalog.md"
        if candidate.is_file():
            return candidate
        if current == boundary or current.parent == current or not current.is_relative_to(boundary):
            return None
        current = current.parent


def _catalog_version(catalog: Path, name: str) -> tuple[int, str] | None:
    version_column: int | None = None
    for index, line in enumerate(_read_lines(catalog)):
        if not line.lstrip().startswith("|"):
            version_column = None if not line.strip() else version_column
            continue
        cells = [cell.strip() for cell in table_cells(line)]
        lowered = [cell.casefold() for cell in cells]
        if "version" in lowered:
            version_column = lowered.index("version")
            continue
        if version_column is None or version_column >= len(cells):
            continue
        if cells and cells[0].strip("`* ") == name:
            return index + 1, cells[version_column].strip("`* ")
    return None


# Mechanical repairs: index status cells and the frontmatter `updated` mirror ------------------


def _reconcile_mirrors(context: _Context, role: str, records: Sequence[_Record]) -> None:
    group = next(name for name, value in RECORD_ROLES.items() if value == role)
    for record in records:
        mirror = record.front.get("updated")
        authority = record.meta.get("updated")
        if mirror is None or authority is None or str(mirror) == str(authority):
            continue
        line = _top_level_line(record, "updated")
        if line is None:
            continue
        before = record.lines[line - 1]
        quote = "'" if "'" in before else '"' if '"' in before else ""
        after = f"updated: {quote}{authority}{quote}"
        context.add(
            context.finding(
                "reconcile.record.updated-mirror-drift",
                "warning",
                group,
                record.source,
                line,
                f"top-level updated {str(mirror)!r} differs from engineering_document.updated "
                f"{str(authority)!r}",
                "re-sync the top-level mirror from engineering_document (mechanical; --apply)",
                {"kind": "mirror", "mirror": str(mirror), "authority": str(authority)},
                Edit(record.source, line, before, after),
            )
        )


def _top_level_line(record: _Record, key: str) -> int | None:
    for index in range(1, max(record.body_start - 1, 1)):
        if re.match(rf"^{re.escape(key)}\s*:", record.lines[index]):
            return index + 1
    return None


def _cell_spans(line: str) -> list[tuple[int, int]]:
    """Character spans of each table cell's content between unescaped pipes."""
    pipes = [
        index
        for index, character in enumerate(line)
        if character == "|" and (index == 0 or line[index - 1] != "\\")
    ]
    return [(pipes[index] + 1, pipes[index + 1]) for index in range(len(pipes) - 1)]


def _normalize_state(value: str) -> str:
    """The leading state word of an index cell: `**todo** — note` reads as `todo`."""
    text = re.sub(r"[*`]", "", value).strip().strip("_ ").casefold()
    for alias, state in _STATE_ALIASES.items():
        if text.startswith(alias):
            return state
    match = re.match(r"[a-z][a-z_]*", text)
    return match.group(0) if match else text


def _reconcile_index(
    context: _Context,
    role: str,
    declaration: DocumentRolePolicy,
    records: Sequence[_Record],
) -> None:
    if declaration.index is None or not records:
        return
    group = next(name for name, value in RECORD_ROLES.items() if value == role)
    index_path = (context.scan_root / declaration.index).resolve()
    if not index_path.is_file():
        return
    by_path = {record.path.resolve(): record for record in records}
    known_states = {record.state for record in records} | set(declaration.states)
    lines = _read_lines(index_path)
    source = context.relative(index_path)
    status_column: int | None = None
    previous = ""
    for number, line in enumerate(lines, start=1):
        stripped = line.strip()
        if not stripped.startswith("|"):
            status_column = None
            previous = ""
            continue
        spans = _cell_spans(stripped)
        cells = [stripped[start:end] for start, end in spans]
        if re.fullmatch(r"\|?(\s*:?-{3,}:?\s*\|)+\s*:?-*:?\s*\|?", stripped):
            header = [cell.strip().casefold() for cell in table_cells(previous)]
            status_column = next(
                (position for position, cell in enumerate(header) if cell in {"status", "state"}),
                None,
            )
            previous = line
            continue
        previous = line
        if status_column is None or status_column >= len(cells):
            continue
        record = None
        for match in _LINK.finditer(line):
            target = urlsplit(match.group(1))
            if target.scheme or not target.path:
                continue
            candidate = (index_path.parent / unquote(target.path)).resolve()
            if candidate in by_path:
                record = by_path[candidate]
                break
        if record is None or not record.state:
            continue
        cell = cells[status_column]
        shown = _normalize_state(cell)
        if shown == record.state:
            continue
        edit = None
        if shown in known_states:
            offset = len(line) - len(line.lstrip())
            start, end = spans[status_column]
            content = f" {record.state} "
            width = end - start
            if len(content) < width:
                content = content.ljust(width)
            after = line[: offset + start] + content + line[offset + end :]
            edit = Edit(source, number, line, after)
        context.add(
            context.finding(
                "reconcile.index.status-mismatch",
                "warning",
                group,
                source,
                number,
                f"{source} lists {record.source} as {cell.strip()!r}, but the record's status "
                f"is {record.state!r}",
                (
                    "regenerate the index row from the record (mechanical; --apply)"
                    if edit is not None
                    else "rewrite the index row's status cell from the record by hand"
                ),
                {"kind": "index", "record": record.source, "shown": cell.strip()},
                edit,
            )
        )
