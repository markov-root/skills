"""Body-free projections and isolated body handles; re-exports the statistics and evaluation builders."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import tomllib
from pathlib import Path

from .read_common import (
    _latest_dispositions,
    _reconcile_entries,
)
from .read_evaluation import (
    DECISION_ESTIMATOR_POLICY_VERSION as DECISION_ESTIMATOR_POLICY_VERSION,
    DECISION_PROFILE_VERSION as DECISION_PROFILE_VERSION,
    DEFAULT_TARGET_POLICY as DEFAULT_TARGET_POLICY,
    ESTIMATORS as ESTIMATORS,
    EVALUATION_MANIFEST_VERSION as EVALUATION_MANIFEST_VERSION,
    READINESS_POLICY_VERSION as READINESS_POLICY_VERSION,
    STRATUM_CONTRACT_VERSION as STRATUM_CONTRACT_VERSION,
    TARGET_POLICIES as TARGET_POLICIES,
    build_decision_strata as build_decision_strata,
    build_estimator_evaluation as build_estimator_evaluation,
    build_evaluation_manifest as build_evaluation_manifest,
    build_readiness as build_readiness,
    evaluate_promotion as evaluate_promotion,
    load_decision_profile as load_decision_profile,
)
from .read_stats import (
    COMPARISON_READINESS_POLICY_VERSION as COMPARISON_READINESS_POLICY_VERSION,
    OBSERVATION_KINDS as OBSERVATION_KINDS,
    OUTCOMES as OUTCOMES,
    build_activation_receipts as build_activation_receipts,
    build_closeout as build_closeout,
    build_stats as build_stats,
)
from .inventory import (
    _declared_name,
    _path_is_writable,
    _repo_root,
    _resolve_feedback_root,
    _version_order,
    feedback_dir,
    known_skills,
)
from .model import (
    BodyHandle,
    BodyInspectionRequest,
    BodyInspectionUnavailable,
    DELIVERY_STATES,
    FeedbackError,
    UnknownEventType,
    MetadataView,
    QUALITATIVE_PRIVACY_SCANNER_VERSION,
    ScopedBodyInput,
    _body_v1,
    _default_signal,
    _empty_managed_note_file,
    _entry_sha256,
    _validate_event,
    _validate_skill_name,
    _without_matches,
    DeliveryBlocked,
    PromotionAuthorization,
)
from .privacy import (
    _privacy_findings_sha256,
    _stored_privacy_review_matches,
    _text_privacy_findings,
)
from .storage import (
    FEEDBACK_HOME,
    EventLedger,
    LedgerIndex,
    LedgerIndexOnce,
    _event_lock_path,
    _event_path,
    _file_lock,
    _managed_note_records,
    _note_outbox_dir,
    _notes_lock_path,
    _read_delivery_sidecar,
    _read_object_sidecar,
    _write_text_atomic,
)

GROUP_DIMENSIONS = (
    "skill",
    "origin",
    "source",
    "feature",
    "version",
    "task-class",
    "requested-router",
    "requested-provider",
    "requested-model",
    "requested-effort",
    "actual-router",
    "actual-provider",
    "actual-model",
    "actual-effort",
    "day",
)


class SkillEntriesOnce:
    """Parse each skill's notes at most once per read-only command (task 0044).

    doctor inspects note storage, sidecar dispositions, and qualitative privacy;
    each used to re-parse every skill. Results (or the parse error) are kept for
    the command's lifetime and handed out as fresh lists of the same entries,
    which no consumer mutates.
    """

    def __init__(self) -> None:
        self._results: dict[str, list[dict] | FeedbackError | OSError] = {}

    def get(self, name: str, *, locked: bool = True) -> list[dict]:
        if name not in self._results:
            try:
                self._results[name] = (
                    _parse_entries(name) if locked else _parse_entries_unlocked(name)
                )
            except (FeedbackError, OSError) as exc:
                self._results[name] = exc
        result = self._results[name]
        if isinstance(result, (FeedbackError, OSError)):
            raise result
        return list(result)


def reconcile_disposition_status(
    events: list[dict], *, parsed: SkillEntriesOnce | None = None
) -> list[dict]:
    """Flag any feedback whose editable sidecar status is a closed/verified state
    (`resolved`/`preserve`) not backed by a matching latest ledger disposition
    (ADR 0019 D7).

    The append-only ledger is authoritative; `.status.json` is a rebuildable cache.
    The C2 triage commit writes the sidecar under the notes lock and appends the
    ledger event after releasing it (to avoid nesting the event lock), so a torn
    two-phase commit -- or an out-of-band sidecar edit -- can leave the sidecar
    asserting a closure the ledger does not back. Diagnostics are content-free
    (feedback id, skill, and enum statuses only) and typed (task 0045)."""
    latest = _latest_dispositions(events)
    diagnostics: list[dict] = []
    if parsed is None:
        parsed = SkillEntriesOnce()
    for skill in known_skills():
        try:
            entries = parsed.get(skill, locked=False)
        except (FeedbackError, OSError):
            continue
        for entry in entries:
            status = entry.get("status")
            if status not in ("resolved", "preserve"):
                continue
            disposition = latest.get(entry["id"])
            ledger_status = (
                disposition["payload"].get("status") if disposition else None
            )
            if ledger_status != status:
                diagnostics.append(
                    {
                        "code": "sidecar_status_unbacked",
                        "severity": "error",
                        "id": entry["id"],
                        "field": "status",
                        "skill": skill,
                        "message": (
                            f"feedback {entry['id']} ({skill}) sidecar status "
                            f"{status!r} is not backed by the ledger "
                            f"(ledger latest: {ledger_status!r})"
                        ),
                    }
                )
    return diagnostics


def _actor_type_for_source(source: str | None) -> str:
    if source in {"explicit_user", "observed_user"}:
        return "user"
    if source == "automation":
        return "automation"
    return "agent"


def authoritative_entries(
    entries: list[dict], *, index: LedgerIndex | None = None
) -> list[dict]:
    reconciled, _, _, _ = _reconcile_entries(entries, index=index)
    return reconciled


ACTED_UPON_STATUSES = ("fix_candidate", "resolved", "preserve")
TASK_DONE_STATUSES = ("done",)
_TASK_NUMBER_REF = re.compile(r"(?i)^(?:task)?[\s:#_-]*(\d{1,4})$")
_TASK_PATH_REF = re.compile(r"(?:^|/)(\d{4})-[^/]*\.md$")
_SAFE_TASK_REF = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/:#-]{0,127}")
_FRONTMATTER_STATUS = re.compile(
    r"(?m)^status:[ \t]*['\"]?([A-Za-z_-]{1,32})['\"]?[ \t]*$"
)


class TaskStatusResolver:
    """Resolve a note's ``links.task`` to that task file's own status (task 0036/0041).

    A reference such as ``task-0048``, ``0048``, ``task:0048`` or a
    ``docs/tasks/0048-slug.md`` path names the skill's ``<NNNN>-*.md`` task under
    ``<skill>/dev/docs/tasks`` or ``<skill>/docs/tasks``. Only the frontmatter
    ``status`` word is read, so this stays body-free metadata. Results are cached
    for the command's lifetime.
    """

    def __init__(self) -> None:
        self._dirs: dict[str, list[Path]] = {}
        self._status: dict[tuple[str, str], str] = {}

    def task_dirs(self, skill: str) -> list[Path]:
        if skill not in self._dirs:
            dirs: list[Path] = []
            try:
                docs = feedback_dir(skill).parent
            except FeedbackError:
                docs = None
            if docs is not None:
                dirs.append(docs / "tasks")
                root = docs.parent
                if root.name == "dev":
                    dirs.append(root.parent / "docs" / "tasks")
                else:
                    dirs.append(root / "dev" / "docs" / "tasks")
            self._dirs[skill] = list(dict.fromkeys(dirs))
        return self._dirs[skill]

    @staticmethod
    def number(ref: str) -> str | None:
        ref = ref.strip()
        match = _TASK_NUMBER_REF.match(ref) or _TASK_PATH_REF.search(ref)
        return f"{int(match.group(1)):04d}" if match else None

    def status(self, skill: str, number: str) -> str:
        key = (skill, number)
        if key not in self._status:
            found = "not_found"
            for directory in self.task_dirs(skill):
                try:
                    candidates = sorted(directory.glob(f"{number}-*.md"))
                except OSError:
                    candidates = []
                if not candidates:
                    continue
                found = "unknown"
                try:
                    head = candidates[0].read_text(encoding="utf-8", errors="replace")
                except OSError:
                    break
                head = head[:8192]
                if head.startswith("---"):
                    end = head.find("\n---", 3)
                    block = head[3:end] if end != -1 else head
                    match = _FRONTMATTER_STATUS.search(block)
                    if match:
                        found = match.group(1).lower()
                break
            self._status[key] = found
        return self._status[key]

    def fields(self, entry: dict) -> dict:
        """``task``, ``task_status`` and ``acted_upon`` for one reconciled entry."""
        raw = (entry.get("links") or {}).get("task")
        task = task_status = None
        if isinstance(raw, str) and raw.strip():
            number = self.number(raw)
            if number is not None:
                task = f"task-{number}"
                task_status = self.status(entry["skill"], number)
            else:
                ref = raw.strip()
                task = ref if _SAFE_TASK_REF.fullmatch(ref) else "unrecognized"
                task_status = "not_found"
        acted = entry.get("status") in ACTED_UPON_STATUSES or (
            task_status in TASK_DONE_STATUSES
        )
        return {"task": task, "task_status": task_status, "acted_upon": acted}


def task_portfolio(
    entries: list[dict], resolver: TaskStatusResolver
) -> dict[str, dict]:
    """Per-skill follow-through counts over reconciled entries (body-free).

    ``open``: status open. ``tasked``: open or planned with a task link.
    ``task_done``: the linked task's status is done. ``acted_upon``: status
    fix_candidate/resolved/preserve, or the linked task is done. ``untouched``:
    status open with no link of any kind.
    """
    summary: dict[str, dict] = {}
    for entry in entries:
        counts = summary.setdefault(
            entry["skill"],
            {"open": 0, "tasked": 0, "task_done": 0, "acted_upon": 0, "untouched": 0},
        )
        fields = resolver.fields(entry)
        status = entry.get("status")
        if status == "open":
            counts["open"] += 1
            if not entry.get("links"):
                counts["untouched"] += 1
        if status in ("open", "planned") and fields["task"]:
            counts["tasked"] += 1
        if fields["task_status"] in TASK_DONE_STATUSES:
            counts["task_done"] += 1
        if fields["acted_upon"]:
            counts["acted_upon"] += 1
    return dict(sorted(summary.items()))


def metadata_view(
    entry: dict,
    authority: dict | None = None,
    *,
    tasks: TaskStatusResolver | None = None,
) -> MetadataView:
    """Project an internal parsed entry onto the body-free public contract."""
    authority = authority or {}
    source = authority.get("source", entry.get("source"))
    payload = authority.get("payload") or {}
    signal = payload.get("signal") or entry.get("signal") or "mixed"
    actor_type = entry.get("_actor_type") or (authority.get("actor") or {}).get("type")
    actor_type = actor_type or _actor_type_for_source(source)
    review_state = "reviewed" if entry.get("privacy_reviewed") else "unreviewed"
    source_summary = " · ".join(
        (
            f"source-class={source or 'unknown'}",
            f"signal={signal}",
            f"actor-type={actor_type}",
            f"review-state={review_state}",
        )
    )
    follow_through = (tasks or TaskStatusResolver()).fields(entry)
    return MetadataView(
        id=entry["id"],
        skill=entry["skill"],
        date=entry["date"],
        time=entry["time"],
        kind=entry["kind"],
        status=entry["status"],
        feature=entry.get("feature"),
        source_summary=source_summary,
        integrity=entry.get("_integrity", "unverified"),
        author=entry.get("author", "unknown"),
        session=entry.get("session"),
        invocation_id=entry.get("invocation_id"),
        signal=signal,
        source=source,
        impact=entry.get("impact"),
        outcome=entry.get("outcome"),
        privacy_reviewed=bool(entry.get("privacy_reviewed")),
        updated=entry.get("updated"),
        delivery=entry["delivery"],
        delivery_conflict=bool(entry.get("delivery_conflict")),
        entry_sha256=entry["entry_sha256"],
        note_sha256=entry["note_sha256"],
        task=follow_through["task"],
        task_status=follow_through["task_status"],
        acted_upon=follow_through["acted_upon"],
        skill_version=entry.get("skill_version"),
        artifact_copy=entry.get("artifact_copy"),
        installed_version=entry.get("installed_version"),
        installed_stale=_installed_stale(
            entry.get("skill_version"), entry.get("installed_version")
        ),
        recorder=entry.get("recorder"),
    )


def _installed_stale(source: str | None, installed: str | None) -> bool | None:
    """True when a separate installed copy is older than the recorded source."""
    newer, older = _version_order(source), _version_order(installed)
    if newer is None or older is None:
        return None
    return older < newer


def metadata_views(
    entries: list[dict], *, tasks: TaskStatusResolver | None = None
) -> list[dict]:
    """Serialize entries without retaining a path to body-bearing values."""
    if not all(entry.get("_authority_reconciled") for entry in entries):
        entries, _, _, _ = _reconcile_entries(entries)
    tasks = tasks or TaskStatusResolver()
    return [metadata_view(entry, tasks=tasks).to_dict() for entry in entries]


_BODY_HANDLE_LOCATORS: dict[BodyHandle, tuple[str, dict[str, str]]] = {}
_PATH_ENV_KEYS = (
    "HOME",
    "SKI_REGISTRY",
    "SKILLS_HOME",
    "SKI_CLAUDE_SKILLS",
    "SKI_AGENTS_SKILLS",
    "SKI_CODEX_SKILLS",
    "CODEX_HOME",
    "SKILL_FEEDBACK_HOME",
    "XDG_STATE_HOME",
    "LOCALAPPDATA",
)


def _environment_path(value: str, environment: dict[str, str]) -> Path:
    if value == "~":
        return Path(environment.get("HOME", str(Path.home())))
    if value.startswith("~/"):
        return Path(environment.get("HOME", str(Path.home()))) / value[2:]
    return Path(value)


def _feedback_home_for_environment(environment: dict[str, str]) -> Path:
    explicit = environment.get("SKILL_FEEDBACK_HOME")
    if explicit:
        return _environment_path(explicit, environment)
    home = Path(environment.get("HOME", str(Path.home())))
    legacy = home / "Skills" / "exported-data" / "skill-feedback"
    if legacy.exists():
        return legacy
    state = Path(environment.get("XDG_STATE_HOME", home / ".local" / "state"))
    return state / "skill-feedback"


def _body_directories(skill: str, environment: dict[str, str]) -> list[Path]:
    """Resolve candidate stores using only path-related environment values."""
    directories: list[Path] = []

    def add(path: Path) -> None:
        if path not in directories:
            directories.append(path)

    skills_home = _environment_path(
        environment.get("SKILLS_HOME", "~/Skills"), environment
    )
    if skills_home.is_dir():
        try:
            repositories = sorted(
                path for path in skills_home.iterdir() if path.is_dir()
            )
        except OSError:
            repositories = []
        for repo in repositories:
            if _declared_name(repo) == skill:
                add(_resolve_feedback_root(repo))

    registry_value = environment.get("SKI_REGISTRY")
    if registry_value:
        registry = _environment_path(registry_value, environment)
        try:
            manifests = sorted(registry.glob("*.toml")) if registry.is_dir() else []
        except OSError:
            manifests = []
        for manifest_path in manifests:
            try:
                manifest = tomllib.loads(manifest_path.read_text())
            except (OSError, tomllib.TOMLDecodeError):
                continue
            if manifest.get("name", manifest_path.stem) != skill:
                continue
            raw = manifest.get("skill_dir") or manifest.get("claude_skill_dir")
            if raw:
                source = _environment_path(str(raw), environment)
                if not source.is_absolute():
                    source = (manifest_path.parent / source).resolve()
                add(_resolve_feedback_root(_repo_root(source)))

    home = Path(environment.get("HOME", str(Path.home())))
    installed_roots = (
        environment.get("SKI_CLAUDE_SKILLS", str(home / ".claude" / "skills")),
        environment.get("SKI_AGENTS_SKILLS", str(home / ".agents" / "skills")),
        environment.get(
            "SKI_CODEX_SKILLS",
            str(Path(environment.get("CODEX_HOME", home / ".codex")) / "skills"),
        ),
    )
    for raw_root in installed_roots:
        candidate = _environment_path(str(raw_root), environment) / skill
        if candidate.exists():
            add(_resolve_feedback_root(candidate.resolve()))

    add(
        _feedback_home_for_environment(environment)
        / "note-outbox"
        / skill
        / "docs"
        / "feedback"
    )
    return directories


def _body_records(skill: str, environment: dict[str, str]) -> dict[str, list[tuple[str, str]]]:
    """Every managed entry's ``(body, entry_sha256)`` keyed by feedback id, in one scan."""
    records: dict[str, list[tuple[str, str]]] = {}
    for directory in _body_directories(skill, environment):
        if not directory.is_dir():
            continue
        try:
            paths = sorted(directory.glob("*.md"))
        except OSError:
            continue
        for path in paths:
            try:
                text = path.read_text()
            except OSError as exc:
                raise FeedbackError(
                    f"cannot read feedback notes for {skill}"
                ) from exc
            for match in re.finditer(
                r"(?ms)^### (?P<header>[^\n]+)\n\n(?P<body>.*?)(?=^### |\Z)",
                text,
            ):
                header = match.group("header")
                body = match.group("body").strip()
                metadata = {
                    key: value
                    for part in (piece.strip() for piece in header.split("·")[3:])
                    if "=" in part
                    for key, value in [part.split("=", 1)]
                }
                feedback_id = metadata.get("id")
                if feedback_id:
                    records.setdefault(feedback_id, []).append(
                        (body, _entry_sha256(header, body))
                    )
    return records


def _unique_body(
    records: dict[str, list[tuple[str, str]]], feedback_id: str
) -> tuple[str, str]:
    unique = list(dict.fromkeys(records.get(feedback_id, [])))
    if len(unique) != 1:
        raise FeedbackError(
            f"body handle requires exactly one immutable entry for {feedback_id!r}"
        )
    return unique[0]


def _body_record(
    skill: str, feedback_id: str, environment: dict[str, str]
) -> tuple[str, str]:
    return _unique_body(_body_records(skill, environment), feedback_id)


def body_handle_for(
    *,
    skill: str,
    feedback_id: str,
    environment: dict[str, str] | None = None,
) -> BodyHandle:
    """Create an opaque handle without retaining body bytes in the handle."""
    _validate_skill_name(skill)
    environment = dict(os.environ if environment is None else environment)
    _, entry_sha256 = _body_record(skill, feedback_id, environment)
    handle = BodyHandle(feedback_id=feedback_id, entry_sha256=entry_sha256)
    safe_environment = {
        key: environment[key] for key in _PATH_ENV_KEYS if key in environment
    }
    _BODY_HANDLE_LOCATORS[handle] = (skill, safe_environment)
    return handle


def inspect_body(handle: BodyHandle, *, provider=None):
    """Redeem a handle exactly once through an injected isolation provider."""
    if provider is None or not callable(getattr(provider, "inspect", None)):
        raise BodyInspectionUnavailable(
            "body inspection is unavailable without an isolation provider"
        )
    locator = _BODY_HANDLE_LOCATORS.pop(handle, None)
    if locator is None:
        raise BodyInspectionUnavailable("body handle is unknown or already redeemed")
    skill, environment = locator
    body, entry_sha256 = _body_record(skill, handle.feedback_id, environment)
    if entry_sha256 != handle.entry_sha256:
        raise FeedbackError("body changed after the handle was issued")
    return _render_isolated(handle, body, provider)


def _render_isolated(handle: BodyHandle, body: str, provider):
    """Hand exactly one scoped, read-only body to *provider* and vet its result."""
    fd, raw_path = tempfile.mkstemp(prefix="skill-feedback-body-", suffix=".txt")
    scoped_path = Path(raw_path)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(body)
            stream.flush()
            os.fsync(stream.fileno())
        scoped_path.chmod(0o400)
        request = BodyInspectionRequest(
            body_handle=handle,
            scoped_inputs=(
                ScopedBodyInput(feedback_id=handle.feedback_id, path=str(scoped_path)),
            ),
        )
        inspection = provider.inspect(request)
    finally:
        scoped_path.unlink(missing_ok=True)

    if getattr(inspection, "untrusted", None) is not True:
        raise FeedbackError("isolation provider did not mark body output untrusted")
    for field in ("authorization", "capability", "receipt", "token"):
        if getattr(inspection, field, None) is not None:
            raise FeedbackError("isolation provider returned mutation authority")
    return inspection


def inspect_bodies(
    skill: str,
    feedback_ids: list[str],
    *,
    provider,
    environment: dict[str, str] | None = None,
) -> dict[str, object]:
    """Render several bodies, one isolated request each, after a single store scan.

    Same contract as issuing and redeeming one handle per id (ADR 0017 R7): every
    provider request carries exactly one read-only body. The result maps each id to
    the provider's untrusted inspection, or to the ``FeedbackError`` explaining why
    that body is unavailable; a failure for one note never reveals another.
    """
    if provider is None or not callable(getattr(provider, "inspect", None)):
        raise BodyInspectionUnavailable(
            "body inspection is unavailable without an isolation provider"
        )
    _validate_skill_name(skill)
    environment = dict(os.environ if environment is None else environment)
    records = _body_records(skill, environment)
    results: dict[str, object] = {}
    for feedback_id in feedback_ids:
        try:
            body, entry_sha256 = _unique_body(records, feedback_id)
            handle = BodyHandle(feedback_id=feedback_id, entry_sha256=entry_sha256)
            results[feedback_id] = _render_isolated(handle, body, provider)
        except FeedbackError as exc:
            results[feedback_id] = exc
    return results


def _iter_feedback_files(name: str) -> list[Path]:
    files: list[Path] = []
    try:
        d = feedback_dir(name)
    except FeedbackError:
        d = None
    if d is not None and d.is_dir():
        files.extend(d.glob("*.md"))
    outbox = _note_outbox_dir(name)
    if outbox.is_dir():
        files.extend(outbox.glob("*.md"))
    return sorted(set(files))


def _delivery_states(name: str) -> dict[str, dict]:
    try:
        path = feedback_dir(name) / ".delivery.json"
    except FeedbackError:
        return {}
    return _read_delivery_sidecar(path)


def _curated_entry(
    name: str,
    path: Path,
    text: str,
    statuses: dict[str, dict],
    pending: bool,
) -> dict:
    explicit_ids = re.findall(
        r"(?mi)^\s*<!--\s*feedback-id\s*:\s*(.*?)\s*-->\s*$",
        text,
    )
    if len(explicit_ids) > 1:
        raise FeedbackError(
            f"curated feedback {path} has multiple explicit feedback IDs"
        )
    if explicit_ids and not re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}", explicit_ids[0]
    ):
        raise FeedbackError(
            f"curated feedback {path} has an invalid explicit feedback ID"
        )
    body = re.sub(r"(?m)^# [^\n]+\n+", "", text, count=1)
    body = re.sub(r"(?ms)<!--.*?-->", "", body).strip()
    digest = hashlib.sha256(f"{path.name}:{body}".encode()).hexdigest()[:8]
    feedback_id = (
        explicit_ids[0]
        if explicit_ids
        else f"{path.stem.replace('-', '')}-curated-{digest}"
    )
    disposition = statuses.get(feedback_id, {})
    body_hash = hashlib.sha256(body.encode()).hexdigest()
    privacy_review = disposition.get("privacy_review")
    privacy_reviewed = _stored_privacy_review_matches(
        disposition,
        entry_sha256=body_hash,
        findings=_text_privacy_findings(body),
    )
    return {
        "id": feedback_id,
        "skill": name,
        "date": path.stem,
        "time": "",
        "kind": "curated",
        "author": "unknown",
        "session": None,
        "tags": [],
        "feature": None,
        "invocation_id": None,
        "signal": "mixed",
        "source": None,
        "impact": "unknown",
        "outcome": "unknown",
        "status": disposition.get("status", "open"),
        "resolution": disposition.get("note"),
        "privacy_reviewed": privacy_reviewed,
        "privacy_review": privacy_review,
        "resolution_privacy_reviewed": disposition.get("privacy_reviewed", False),
        "links": disposition.get("links", {}),
        "updated": disposition.get("updated"),
        "text": body,
        "file": str(path),
        "entry_sha256": body_hash,
        "note_sha256": body_hash,
        "delivery": "pending" if pending else "source",
        "delivery_conflict": False,
        "_status_projection": disposition,
        "_privacy_header_claim": False,
        "_legacy_note_sha256": body_hash,
    }


def _parse_entries_unlocked(name: str) -> list[dict]:
    files = _iter_feedback_files(name)
    if not files:
        return []
    statuses_by_directory = {
        path.parent: _read_object_sidecar(
            path.parent / ".status.json", "feedback status"
        )
        for path in files
    }
    delivery_states = _delivery_states(name)
    entries: list[dict] = []
    for path in files:
        try:
            text = path.read_text()
        except OSError as exc:
            raise FeedbackError(f"cannot read feedback note {path}: {exc}") from exc
        statuses = statuses_by_directory[path.parent]
        pending = path.parent == _note_outbox_dir(name)
        matches = list(
            re.finditer(
                r"(?ms)^### (?P<header>[^\n]+)\n\n(?P<body>.*?)(?=^### |\Z)",
                text,
            )
        )
        if not matches:
            if _empty_managed_note_file(text):
                continue
            entries.append(_curated_entry(name, path, text, statuses, pending))
            continue
        unmanaged = _without_matches(text, matches)
        if not _empty_managed_note_file(unmanaged):
            entries.append(_curated_entry(name, path, unmanaged, statuses, pending))
        for index, match in enumerate(matches, start=1):
            header = match.group("header")
            raw_body = match.group("body")
            # Blocks end "\n\n" before the next block; since task 0070 the last
            # block of a file ends with a single newline.
            if raw_body.endswith("\n\n"):
                raw_note = raw_body[:-2]
            elif raw_body.endswith("\n"):
                raw_note = raw_body[:-1]
            else:
                raw_note = raw_body
            body = raw_body.strip()
            parts = [part.strip() for part in header.split("·")]
            metadata = {
                key: value
                for part in parts[3:]
                if "=" in part
                for key, value in [part.split("=", 1)]
            }
            feedback_id = metadata.get("id")
            if not feedback_id:
                digest = hashlib.sha256(
                    f"{path.name}:{index}:{header}:{body}".encode()
                ).hexdigest()[:8]
                feedback_id = f"{path.stem.replace('-', '')}-{index:03d}-{digest}"
            disposition = statuses.get(feedback_id, {})
            kind = parts[1] if len(parts) > 1 else "unknown"
            status = disposition.get("status", "open")
            if not disposition and kind == "praise":
                status = "observed"
            entry_hash = _entry_sha256(header, body)
            privacy_review = disposition.get("privacy_review")
            privacy_reviewed = metadata.get(
                "privacy-reviewed"
            ) == "true" or _stored_privacy_review_matches(
                disposition,
                entry_sha256=entry_hash,
                findings=_text_privacy_findings(body),
            )
            delivery = "pending" if pending else "source"
            delivery_conflict = False
            if not pending and feedback_id in delivery_states:
                state = delivery_states[feedback_id]
                if state.get("entry_sha256") == entry_hash:
                    delivery = "delivered"
                else:
                    delivery_conflict = True
            entries.append(
                {
                    "id": feedback_id,
                    "skill": name,
                    "date": path.stem,
                    "time": parts[0] if parts else "",
                    "kind": kind,
                    "author": parts[2] if len(parts) > 2 else "unknown",
                    "session": metadata.get("session"),
                    "tags": [tag for tag in metadata.get("tags", "").split(",") if tag],
                    "feature": metadata.get("feature"),
                    "invocation_id": metadata.get("invocation"),
                    "signal": metadata.get("signal") or _default_signal(kind),
                    "source": metadata.get("source"),
                    "impact": metadata.get("impact"),
                    "outcome": metadata.get("outcome"),
                    "status": status,
                    "resolution": disposition.get("note"),
                    "privacy_reviewed": privacy_reviewed,
                    "privacy_review": privacy_review,
                    "resolution_privacy_reviewed": disposition.get(
                        "privacy_reviewed", False
                    ),
                    "links": disposition.get("links", {}),
                    "updated": disposition.get("updated"),
                    "text": body,
                    "file": str(path),
                    "entry_sha256": entry_hash,
                    "note_sha256": hashlib.sha256(body.encode()).hexdigest(),
                    "delivery": delivery,
                    "delivery_conflict": delivery_conflict,
                    "skill_version": metadata.get("version"),
                    "artifact_copy": metadata.get("copy"),
                    "installed_version": metadata.get("installed-version"),
                    "recorder": {
                        "harness": metadata.get("harness"),
                        "model": metadata.get("model"),
                        "sandbox": metadata.get("sandbox"),
                    },
                    "_status_projection": disposition,
                    "_privacy_header_claim": metadata.get("privacy-reviewed") == "true",
                    "_legacy_note_sha256": hashlib.sha256(
                        raw_note.encode()
                    ).hexdigest(),
                }
            )
    by_id: dict[str, list[dict]] = {}
    for entry in entries:
        by_id.setdefault(entry["id"], []).append(entry)

    result: list[dict] = []
    for duplicates in by_id.values():
        if len(duplicates) == 1:
            result.extend(duplicates)
            continue
        fingerprints = {
            (
                entry["entry_sha256"],
                entry["status"],
                entry["resolution"],
                entry["resolution_privacy_reviewed"],
                json.dumps(entry["privacy_review"], sort_keys=True),
                json.dumps(entry["links"], sort_keys=True),
                entry["updated"],
            )
            for entry in duplicates
        }
        if len(fingerprints) == 1:
            # A retry can persist the destination before pruning the outbox.
            # Prefer the canonical copy, but only when the immutable record and
            # disposition are exact matches.
            chosen = max(
                duplicates,
                key=lambda entry: DELIVERY_STATES.index(entry["delivery"]),
            )
            if chosen["delivery"] != "delivered" and any(
                entry["delivery"] == "pending" for entry in duplicates
            ):
                chosen["delivery"] = "pending"
            result.append(chosen)
            continue
        for entry in duplicates:
            entry["delivery_conflict"] = True
        result.extend(duplicates)
    return result


def _parse_entries(name: str) -> list[dict]:
    lock = _notes_lock_path()
    if not lock.exists():
        return _parse_entries_unlocked(name)
    with _file_lock(lock, shared=True, private=True):
        return _parse_entries_unlocked(name)


def _delivery_plan_for_skill(name: str) -> tuple[dict, dict]:
    outbox = _note_outbox_dir(name)
    destination = feedback_dir(name)
    outbox_records, outbox_contents, unmanaged_outbox = _managed_note_records(outbox)
    source_records, source_contents, unmanaged_source = _managed_note_records(
        destination
    )
    outbox_status_path = outbox / ".status.json"
    source_status_path = destination / ".status.json"
    delivery_path = destination / ".delivery.json"
    outbox_statuses = _read_object_sidecar(outbox_status_path, "feedback status")
    source_statuses = _read_object_sidecar(source_status_path, "feedback status")
    delivery_states = _read_delivery_sidecar(delivery_path)

    conflicts: list[str] = []
    conflicts.extend(f"unmanaged outbox record: {item}" for item in unmanaged_outbox)
    duplicate_outbox = {
        feedback_id: items
        for feedback_id, items in outbox_records.items()
        if len(items) != 1
    }
    for feedback_id in duplicate_outbox:
        conflicts.append(f"{feedback_id}: duplicate id in outbox")
    duplicate_source = {
        feedback_id: items
        for feedback_id, items in source_records.items()
        if len(items) != 1
    }
    for feedback_id in duplicate_source:
        conflicts.append(f"{feedback_id}: duplicate id in canonical source")

    entries = []
    for feedback_id, outbox_items in sorted(outbox_records.items()):
        if len(outbox_items) != 1:
            continue
        record = outbox_items[0]
        existing_items = source_records.get(feedback_id, [])
        note_action = "copy"
        if existing_items:
            if len(existing_items) != 1:
                continue
            existing = existing_items[0]
            if (
                existing["entry_sha256"] != record["entry_sha256"]
                or existing["filename"] != record["filename"]
            ):
                conflicts.append(
                    f"{feedback_id}: canonical source contains a different record"
                )
                continue
            note_action = "already_present"
        target_path = destination / record["filename"]
        if note_action == "copy" and target_path.exists():
            target_text = source_contents.get(target_path, "")
            if not _empty_managed_note_file(target_text) and not source_records:
                conflicts.append(
                    f"{feedback_id}: destination file is not managed feedback format"
                )
                continue
            if str(target_path) in unmanaged_source:
                conflicts.append(
                    f"{feedback_id}: destination file contains unmanaged feedback"
                )
                continue

        pending_status = outbox_statuses.get(feedback_id)
        canonical_status = source_statuses.get(feedback_id)
        if (
            pending_status is not None
            and canonical_status is not None
            and pending_status != canonical_status
        ):
            conflicts.append(f"{feedback_id}: disposition differs at destination")
            continue
        status_action = (
            "copy"
            if pending_status is not None and canonical_status is None
            else "unchanged"
        )

        expected_state = {
            "from": f"note-outbox/{name}/docs/feedback/{record['filename']}",
            "to": f"docs/feedback/{record['filename']}",
            "entry_sha256": record["entry_sha256"],
            "note_sha256": record["note_sha256"],
        }
        existing_state = delivery_states.get(feedback_id)
        if existing_state is not None and any(
            existing_state.get(key) != value for key, value in expected_state.items()
        ):
            conflicts.append(f"{feedback_id}: delivery state differs from record")
            continue
        entries.append(
            {
                "id": feedback_id,
                "filename": record["filename"],
                "entry_sha256": record["entry_sha256"],
                "note_sha256": record["note_sha256"],
                "note_action": note_action,
                "status_action": status_action,
                "delivery_action": (
                    "unchanged" if existing_state is not None else "record"
                ),
            }
        )

    ready = not conflicts and (not entries or _path_is_writable(destination))
    blocked_reason = None
    if entries and not _path_is_writable(destination):
        blocked_reason = f"canonical feedback directory is not writable: {destination}"
    public = {
        "skill": name,
        "source": str(destination),
        "outbox": str(outbox),
        "pending": len(outbox_records),
        "ready": ready,
        "blocked_reason": blocked_reason,
        "conflicts": conflicts,
        "entries": entries,
    }
    transaction = {
        "destination": destination,
        "outbox": outbox,
        "outbox_records": outbox_records,
        "source_records": source_records,
        "outbox_contents": outbox_contents,
        "source_contents": source_contents,
        "outbox_status_path": outbox_status_path,
        "source_status_path": source_status_path,
        "delivery_path": delivery_path,
        "outbox_statuses": outbox_statuses,
        "source_statuses": source_statuses,
        "delivery_states": delivery_states,
    }
    return public, transaction


def _env_feedback_home(environment: dict[str, str]) -> Path:
    return _feedback_home_for_environment(environment)


def _env_records(directory: Path, feedback_id: str) -> list[dict]:
    records, _, _ = _managed_note_records(directory)
    return records.get(feedback_id, [])


def _locate_record(
    skill: str, feedback_id: str, environment: dict[str, str]
) -> dict | None:
    """Locate the pending note by scanning the actual write-target directories
    (mirrors the AC-3-green `_body_record` locator), preferring the outbox. The
    delivery source MUST resolve to the outbox record, never to an already-promoted
    destination copy (else recovery would prune the wrong file)."""
    outbox = (
        _feedback_home_for_environment(environment)
        / "note-outbox"
        / skill
        / "docs"
        / "feedback"
    )
    ordered = [outbox] + [
        directory
        for directory in _body_directories(skill, environment)
        if directory != outbox
    ]
    for directory in ordered:
        if not directory.is_dir():
            continue
        try:
            paths = sorted(directory.glob("*.md"))
        except OSError:
            continue
        for path in paths:
            try:
                text = path.read_text()
            except OSError:
                continue
            for match in re.finditer(
                r"(?ms)^### (?P<header>[^\n]+)\n\n(?P<body>.*?)(?=^### |\Z)",
                text,
            ):
                header = match.group("header")
                body = match.group("body").strip()
                parts = [piece.strip() for piece in header.split("·")]
                metadata = {
                    key: value
                    for part in parts[3:]
                    if "=" in part
                    for key, value in [part.split("=", 1)]
                }
                if metadata.get("id") == feedback_id:
                    return {
                        "path": path,
                        "filename": path.name,
                        "header": header,
                        "body": body,
                        "block": f"### {header}\n\n{body}\n\n",
                        "start": match.start(),
                        "end": match.end(),
                        "text": text,
                        "entry_sha256": _entry_sha256(header, body),
                    }
    return None


def authorize_delivery(
    *,
    skill: str,
    feedback_id: str,
    environment: dict[str, str] | None = None,
) -> PromotionAuthorization:
    """Authenticate one outbox record against its immutable origin event (R6).

    Fails closed (raises ``DeliveryBlocked`` with a typed, content-free
    diagnostic) unless: exactly one origin event names the record; the body-v1
    digest and every header provenance field equal the event authority (new
    records also the canonical ``entry_sha256``); status/review projections
    reconcile; and the *current* privacy scanner approves the exact candidate
    bytes (review findings require a capability-backed acknowledgement). The
    returned authorization pins the exact source bytes and the ledger head so
    ``storage.apply_delivery`` can re-close the TOCTOU window at promotion.
    """
    _validate_skill_name(skill)
    environment = dict(os.environ if environment is None else environment)
    feedback_home = _env_feedback_home(environment)
    ledger_path = feedback_home / "events.jsonl"
    event_lock = feedback_home / ".events.lock"
    notes_lock = feedback_home / ".notes.lock"
    outbox_dir = feedback_home / "note-outbox" / skill / "docs" / "feedback"
    outbox_status_path = outbox_dir / ".status.json"
    directories = _body_directories(skill, environment)
    destination = directories[0] if directories else outbox_dir
    destination_status_path = destination / ".status.json"
    delivery_path = destination / ".delivery.json"

    with _file_lock(event_lock, shared=True, private=True):
        events = EventLedger(ledger_path)._read_unlocked()
    index = LedgerIndex.from_events(events)
    origins = index.origins_for(feedback_id)
    if not origins:
        raise DeliveryBlocked(feedback_id, "note_event_orphan", "event")
    if len(origins) > 1:
        raise DeliveryBlocked(feedback_id, "origin_event_ambiguous", "event")
    origin = origins[0]

    record = _locate_record(skill, feedback_id, environment)
    if record is None:
        raise DeliveryBlocked(feedback_id, "note_event_orphan", "source")
    body = record["body"]
    header = record["header"]
    entry_sha256 = _entry_sha256(header, body)

    # Body digest vs origin authority (never trust on-disk hashes as proof).
    if origin.body_sha256 is not None:
        if hashlib.sha256(_body_v1(body).encode()).hexdigest() != origin.body_sha256:
            raise DeliveryBlocked(feedback_id, "delivery_origin_conflict", "body")
    else:
        # Legacy origin attributes the whole-note hash; accept only when the
        # parsed body is byte-identical to that note.
        if hashlib.sha256(body.encode()).hexdigest() != origin.note_sha256:
            raise DeliveryBlocked(feedback_id, "delivery_origin_conflict", "body")
    if origin.entry_sha256 and entry_sha256 != origin.entry_sha256:
        raise DeliveryBlocked(feedback_id, "delivery_origin_conflict", "metadata")

    # Header provenance fields must equal the event authority.
    parts = [piece.strip() for piece in header.split("·")]
    metadata = {
        key: value
        for part in parts[3:]
        if "=" in part
        for key, value in [part.split("=", 1)]
    }
    kind = parts[1] if len(parts) > 1 else "unknown"
    author = parts[2] if len(parts) > 2 else "unknown"
    claims = (
        ("kind", kind, origin.kind),
        ("author", author, origin.author),
        ("source", metadata.get("source"), origin.source),
        ("signal", metadata.get("signal") or _default_signal(kind), origin.signal),
        ("impact", metadata.get("impact"), origin.impact),
        ("outcome", metadata.get("outcome"), origin.outcome),
        ("feature", metadata.get("feature"), origin.feature),
    )
    for field, claimed, expected in claims:
        if claimed != expected:
            raise DeliveryBlocked(feedback_id, "delivery_origin_conflict", field)

    # Status/review sidecars reconcile to authority (display-only caches).
    outbox_statuses = _read_object_sidecar(outbox_status_path, "feedback status")
    pending_status = outbox_statuses.get(feedback_id)
    if pending_status is not None:
        disposition = index.dispositions.get(feedback_id)
        if disposition is not None:
            if pending_status.get("status") != disposition.status:
                raise DeliveryBlocked(feedback_id, "delivery_origin_conflict", "status")
            rationale_sha = hashlib.sha256(
                str(pending_status.get("note") or "").encode()
            ).hexdigest()
            if (
                pending_status.get("note")
                and disposition.rationale_sha256
                and rationale_sha != disposition.rationale_sha256
            ):
                raise DeliveryBlocked(
                    feedback_id, "delivery_origin_conflict", "rationale"
                )

    # Current privacy scanner on the exact candidate bytes (R6: re-screen).
    findings = _text_privacy_findings(body)
    findings_sha = _privacy_findings_sha256(findings)
    blocked = any(item["severity"] == "block" for item in findings)
    review = [item for item in findings if item["severity"] == "review"]
    review_required = bool(review)
    if blocked:
        raise DeliveryBlocked(feedback_id, "privacy_block", "privacy")
    if review_required:
        authority = index.reviews.get(feedback_id)
        if not (
            authority is not None
            and authority.entry_sha256 == entry_sha256
            and authority.findings_sha256 == findings_sha
            and authority.scanner_version == QUALITATIVE_PRIVACY_SCANNER_VERSION
        ):
            raise DeliveryBlocked(feedback_id, "privacy_review_required", "privacy")

    # Destination presence decides copy vs already-present; a differing record
    # is a conflict (fails closed, never overwrites).
    note_action = "copy"
    existing = _env_records(destination, feedback_id)
    if existing:
        if len(existing) != 1 or existing[0]["entry_sha256"] != entry_sha256:
            raise DeliveryBlocked(
                feedback_id, "delivery_origin_conflict", "destination"
            )
        note_action = "already_present"

    destination_statuses = _read_object_sidecar(
        destination_status_path, "feedback status"
    )
    status_action = (
        "copy"
        if pending_status is not None
        and destination_statuses.get(feedback_id) != pending_status
        else "unchanged"
    )

    source_path = record["path"]
    source_original = record["text"]
    source_sha256 = hashlib.sha256(source_original.encode()).hexdigest()
    ledger_head = (
        ""
        if not ledger_path.is_file()
        else hashlib.sha256(ledger_path.read_bytes()).hexdigest()
    )
    return PromotionAuthorization(
        feedback_id=feedback_id,
        skill=skill,
        filename=record["filename"],
        source_path=str(source_path),
        destination_dir=str(destination),
        outbox_status_path=str(outbox_status_path),
        destination_status_path=str(destination_status_path),
        delivery_path=str(delivery_path),
        source_original=source_original,
        source_sha256=source_sha256,
        ledger_head=ledger_head,
        ledger_path=str(ledger_path),
        notes_lock_path=str(notes_lock),
        block=record["block"],
        entry_sha256=entry_sha256,
        note_sha256=hashlib.sha256(body.encode()).hexdigest(),
        origin_event_id=origin.event_id,
        privacy_scanner_version=QUALITATIVE_PRIVACY_SCANNER_VERSION,
        privacy_review_required=review_required,
        note_action=note_action,
        status_action=status_action,
        start=record["start"],
        end=record["end"],
        pending_status=pending_status,
    )


_EVENT_TYPE_LABEL = re.compile(r"[a-z0-9][a-z0-9._-]{0,63}")


def _inspect_event_ledger(
    unknown_types: dict[str, int] | None = None,
) -> tuple[list[dict], list[dict]]:
    """Validated known events plus per-line typed diagnostics (task 0045).

    Events of a type this release does not know (written by a newer release) are
    neither events nor errors: they are skipped and, when *unknown_types* is given,
    counted into it by (sanitized) type name (task 0027)."""
    path = _event_path()
    if not path.exists():
        return [], []
    with _file_lock(_event_lock_path(), shared=True, private=True):
        try:
            lines = path.read_text().splitlines()
        except OSError as exc:
            return [], [
                {
                    "code": "ledger_unreadable",
                    "severity": "error",
                    "message": f"cannot read event ledger: {exc}",
                }
            ]
    events = []
    errors = []
    for line_number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            event = json.loads(line)
            _validate_event(event, reading=True)
        except UnknownEventType:
            if unknown_types is not None:
                raw = event.get("event_type")
                label = raw if _EVENT_TYPE_LABEL.fullmatch(raw) else "<invalid>"
                unknown_types[label] = unknown_types.get(label, 0) + 1
            continue
        except (json.JSONDecodeError, FeedbackError) as exc:
            errors.append(
                {
                    "code": "ledger_line_invalid",
                    "severity": "error",
                    "field": "line",
                    "line": line_number,
                    "message": f"line {line_number}: {exc}",
                }
            )
            continue
        events.append(event)
    return events, errors


def _inspect_note_storage(
    ledger: LedgerIndexOnce | None = None, parsed: SkillEntriesOnce | None = None
) -> dict:
    if ledger is None:
        ledger = LedgerIndexOnce()
    if parsed is None:
        parsed = SkillEntriesOnce()
    try:
        index = ledger.get()
        index_error = None
    except (FeedbackError, OSError) as exc:
        index = LedgerIndex.from_events([])
        index_error = str(exc)

    def inspect() -> dict:
        counts = {state: 0 for state in DELIVERY_STATES}
        conflicts = 0
        errors: dict[str, str] = {}
        if index_error is not None:
            errors["ledger"] = index_error
        orphan_delivery_states: dict[str, list[str]] = {}
        delivery_state_conflicts: dict[str, list[str]] = {}
        all_entries: list[dict] = []
        for skill in known_skills():
            try:
                entries = parsed.get(skill, locked=False)
                all_entries.extend(entries)
                for entry in entries:
                    counts[entry["delivery"]] += 1
                    conflicts += int(entry["delivery_conflict"])
                source_entries: dict[str, list[dict]] = {}
                for entry in entries:
                    if entry["delivery"] in {"source", "delivered"}:
                        source_entries.setdefault(entry["id"], []).append(entry)
                states = _delivery_states(skill)
                orphaned = sorted(set(states) - set(source_entries))
                if orphaned:
                    orphan_delivery_states[skill] = orphaned
                invalid = []
                for feedback_id, state in states.items():
                    candidates = source_entries.get(feedback_id, [])
                    if len(candidates) != 1:
                        continue
                    entry = candidates[0]
                    if (
                        state["entry_sha256"] != entry["entry_sha256"]
                        or state["note_sha256"] != entry["note_sha256"]
                        or state["to"] != f"docs/feedback/{Path(entry['file']).name}"
                    ):
                        invalid.append(feedback_id)
                if invalid:
                    delivery_state_conflicts[skill] = sorted(invalid)
            except (FeedbackError, OSError) as exc:
                errors[skill] = str(exc)
        _, integrity_conflicts, orphans, reconciled = _reconcile_entries(
            all_entries,
            index=index,
            include_event_orphans=not errors,
        )
        return {
            "ok": (
                not errors
                and not conflicts
                and not orphan_delivery_states
                and not delivery_state_conflicts
                and not integrity_conflicts
                and not orphans
            ),
            "counts": counts,
            "delivery_conflicts": conflicts,
            "orphan_delivery_states": orphan_delivery_states,
            "delivery_state_conflicts": delivery_state_conflicts,
            "integrity_conflicts": integrity_conflicts,
            "orphans": orphans,
            "reconciled": reconciled,
            "ledger_authoritative": True,
            "errors": errors,
            "outbox_root": str(FEEDBACK_HOME / "note-outbox"),
        }

    lock = _notes_lock_path()
    if not lock.exists():
        return inspect()
    with _file_lock(lock, shared=True, private=True):
        return inspect()


def _inspect_qualitative_privacy(
    skill: str | None = None,
    *,
    ledger: LedgerIndexOnce | None = None,
    parsed: SkillEntriesOnce | None = None,
) -> dict:
    """Audit parsed observation and disposition prose without returning content."""
    skills = [_validate_skill_name(skill)] if skill else known_skills()
    if ledger is None:
        ledger = LedgerIndexOnce()
    if parsed is None:
        parsed = SkillEntriesOnce()
    findings = []
    errors = {}
    entries_scanned = 0
    for name in skills:
        try:
            entries = authoritative_entries(parsed.get(name), index=ledger.get())
        except (FeedbackError, OSError) as exc:
            errors[name] = str(exc)
            continue
        entries_scanned += len(entries)
        for entry in entries:
            parts = (
                (
                    "observation",
                    entry.get("text"),
                    bool(entry.get("privacy_reviewed")),
                ),
                (
                    "disposition",
                    entry.get("resolution"),
                    bool(entry.get("resolution_privacy_reviewed")),
                ),
            )
            for part, text, reviewed in parts:
                if not text:
                    continue
                item_findings = _text_privacy_findings(text)
                if not item_findings:
                    continue
                findings.append(
                    {
                        "skill": name,
                        "feedback_id": entry["id"],
                        "note_file": Path(entry["file"]).name,
                        "part": part,
                        "reviewed": reviewed,
                        "findings": item_findings,
                    }
                )
    block_count = sum(
        1
        for item in findings
        for finding in item["findings"]
        if finding["severity"] == "block"
    )
    review_count = sum(
        1
        for item in findings
        for finding in item["findings"]
        if finding["severity"] == "review"
    )
    unreviewed_count = sum(
        1
        for item in findings
        if not item["reviewed"]
        and any(finding["severity"] == "review" for finding in item["findings"])
    )
    return {
        "ok": not errors and block_count == 0 and unreviewed_count == 0,
        "skills_scanned": len(skills),
        "entries_scanned": entries_scanned,
        "finding_groups": len(findings),
        "block_findings": block_count,
        "review_findings": review_count,
        "unreviewed_groups": unreviewed_count,
        "findings": findings,
        "errors": errors,
    }


def _migrate_note_sessions(
    stored_session_id, authoritative_sessions: dict[str, str] | None = None
) -> int:
    changed_files = 0
    seen = set()
    pattern = re.compile(r"(?P<prefix>\s·\ssession=)(?P<value>[^·\n]+)")
    with _file_lock(_notes_lock_path(), private=True):
        for skill in known_skills():
            try:
                target = feedback_dir(skill)
            except FeedbackError:
                continue
            resolved = target.resolve()
            if resolved in seen or not target.is_dir():
                continue
            seen.add(resolved)
            for path in sorted(target.glob("*.md")):
                original = path.read_text()

                def replace(match: re.Match) -> str:
                    captured = match.group("value")
                    value = captured.strip()
                    trailing = captured[len(captured.rstrip()) :]
                    header_start = original.rfind("### ", 0, match.start())
                    header_end = original.find("\n", match.end())
                    header = original[header_start:header_end]
                    id_match = re.search(r"(?:^|\s·\s)id=([^·\n]+)", header)
                    feedback_id = id_match.group(1).strip() if id_match else None
                    stored = (authoritative_sessions or {}).get(feedback_id)
                    stored = stored or stored_session_id(value)
                    return f"{match.group('prefix')}{stored}{trailing}"

                updated = pattern.sub(replace, original)
                if updated != original:
                    _write_text_atomic(path, updated)
                    changed_files += 1
    return changed_files
