"""Body isolation: opaque body handles redeemed once through an isolation provider.

The sealed-read privacy boundary (SIP 0001 C1, ADR 0017 R7): note bodies leave the
store only as one scoped, read-only file per provider request, and the provider's
output comes back marked untrusted and without mutation authority. This module
reads the stores and writes nothing but that scoped temporary file. Split out of
read_model (task 0090); read_model re-exports every name here.
"""

from __future__ import annotations

import os
import re
import tempfile
import tomllib
from pathlib import Path

from .inventory import (
    _declared_name,
    _repo_root,
    _resolve_feedback_root,
    worktree_feedback_dir,
)
from .model import (
    BodyHandle,
    BodyInspectionRequest,
    BodyInspectionUnavailable,
    FeedbackError,
    ScopedBodyInput,
    _entry_sha256,
    _validate_skill_name,
)
from .storage import resolve_feedback_home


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


def _body_directories(skill: str, environment: dict[str, str]) -> list[Path]:
    """Resolve candidate stores using only path-related environment values."""
    directories: list[Path] = []
    worktree = worktree_feedback_dir(skill)
    if worktree is not None:
        return [worktree, _body_outbox(skill, environment)]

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

    add(_body_outbox(skill, environment))
    return directories


def _body_outbox(skill: str, environment: dict[str, str]) -> Path:
    return (
        resolve_feedback_home(environment)[0]
        / "note-outbox"
        / skill
        / "docs"
        / "feedback"
    )


def _body_records(
    skill: str, environment: dict[str, str]
) -> dict[str, list[tuple[str, str]]]:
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
                raise FeedbackError(f"cannot read feedback notes for {skill}") from exc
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
