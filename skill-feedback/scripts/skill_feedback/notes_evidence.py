"""Evidence resolution for note recording: an adapter over git, test files and
the ledger (task 0088 split from cmd_notes).

Content-free: every resolver returns a verification result, never artifact
bytes (ADR 0021 D2); invocation linkage is explicit-handle-only (ADR 0020 D2)."""

from __future__ import annotations

import ast
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from .model import (
    EVIDENCE_NAMESPACES,
    EVIDENCE_REGISTRY_VERSION,
    FeedbackError,
    UsageError,
    _parse_timestamp,
)
from .storage import (
    _read_events,
    _read_last_invocation,
)


def _resolve_invocation_link(handle: str | None) -> tuple[str | None, str | None]:
    """Explicit-handle-only observation linkage (ADR 0020 D2).

    Link only when the propagated handle resolves to exactly one
    ``invocation.started`` event. An absent handle is simply unlinked (no
    diagnostic); an invalid (zero matches) or ambiguous (>= 2 matches) handle is
    left unlinked with a visible diagnostic. Linkage is never inferred from time
    proximity, skill/session name, or the number of active invocations.
    """
    if not handle:
        return None, None
    starts = [
        event
        for event in _read_events()
        if event["event_type"] == "invocation.started"
        and event.get("invocation_id") == handle
    ]
    if len(starts) == 1:
        return handle, None
    if not starts:
        return (
            None,
            f"invocation handle {handle!r} does not resolve to a known "
            "invocation.started; observation left unlinked",
        )
    return (
        None,
        f"invocation handle {handle!r} is ambiguous ({len(starts)} matching "
        "starts); observation left unlinked",
    )


LAST_INVOCATION_HANDLE = "last"


LINK_WINDOW_ENV = "SKILL_FEEDBACK_LINK_WINDOW_MINUTES"


DEFAULT_LINK_WINDOW_MINUTES = 30


def _link_window_minutes() -> int:
    raw = os.environ.get(LINK_WINDOW_ENV)
    if raw is None:
        return DEFAULT_LINK_WINDOW_MINUTES
    try:
        minutes = int(raw)
    except ValueError as exc:
        raise UsageError(
            f"{LINK_WINDOW_ENV} must be a whole number of minutes"
        ) from exc
    if minutes < 1:
        raise UsageError(f"{LINK_WINDOW_ENV} must be at least 1")
    return minutes


def _resolve_last_invocation(
    skill: str, session: str | None
) -> tuple[str | None, dict]:
    """Task 0038: expand the explicit ``--invocation last`` handle.

    ``last`` names the newest ``skill-feedback run`` call of *skill*, recorded by
    the run boundary. It is an explicit opt-in handle (ADR 0020 D2 forbids
    linking by time proximity alone): it resolves only when that call started or
    finished within the link window and, when both sides know their session,
    in the same session. The result still passes the D2 existence/uniqueness
    check. Returns the id (or None) and the diagnostic explaining the outcome.
    """
    window = _link_window_minutes()
    now = datetime.now(timezone.utc)
    record = _read_last_invocation(skill)
    if not record or not isinstance(record.get("invocation_id"), str):
        return None, {
            "code": "invocation_last_unavailable",
            "severity": "warning",
            "message": f"--invocation last: no recorded run of {skill}; "
            "observation left unlinked",
        }
    stamp = record.get("finished_at") or record.get("started_at")
    try:
        when = _parse_timestamp(stamp, "last invocation time")
    except (FeedbackError, TypeError):
        when = None
    age_minutes = (now - when).total_seconds() / 60 if when else None
    if age_minutes is None or age_minutes > window or age_minutes < -1:
        return None, {
            "code": "invocation_last_unavailable",
            "severity": "warning",
            "message": f"--invocation last: the last run of {skill} is outside the "
            f"{window}-minute link window ({LINK_WINDOW_ENV}); observation left unlinked",
        }
    run_session = record.get("session")
    if session and run_session and session != run_session:
        return None, {
            "code": "invocation_last_unavailable",
            "severity": "warning",
            "message": f"--invocation last: the last run of {skill} belongs to another "
            "session; pass its id explicitly; observation left unlinked",
        }
    invocation_id = record["invocation_id"]
    outcome = record.get("outcome") or "unfinished"
    return invocation_id, {
        "code": "invocation_attached",
        "severity": "info",
        "invocation_id": invocation_id,
        "message": f"attached invocation {invocation_id} (last {skill} run, "
        f"{outcome}, {max(0, round(age_minutes))} min ago)",
    }


def _resolve_test_reference(body: str, cwd: Path) -> str:
    """Resolve a ``test:<dotted-node>`` reference by filesystem + AST only -- no
    import and no execution (ADR 0021 D2). The longest dotted prefix that is a
    real ``.py`` module (or package ``__init__``) under ``cwd`` is located, then
    the remaining ``Class[.method]`` chain is confirmed by parsing the module's
    AST. A missing module or absent chain is a determined ``unverified`` (not a
    real test); only a read/parse failure is ``unavailable``."""
    if not body:
        return "unverified"
    segments = body.split(".")
    module_file: Path | None = None
    rest: list[str] = []
    for split in range(len(segments), 0, -1):
        base = cwd.joinpath(*segments[:split])
        candidate = base.with_suffix(".py")
        package = base / "__init__.py"
        if candidate.is_file():
            module_file, rest = candidate, segments[split:]
            break
        if package.is_file():
            module_file, rest = package, segments[split:]
            break
    if module_file is None:
        return "unverified"
    if not rest:
        return "verified"
    try:
        node: ast.AST = ast.parse(module_file.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, UnicodeDecodeError, ValueError):
        return "unavailable"
    for name in rest:
        match = next(
            (
                child
                for child in ast.iter_child_nodes(node)
                if isinstance(
                    child, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
                )
                and child.name == name
            ),
            None,
        )
        if match is None:
            return "unverified"
        node = match
    return "verified"


def _resolve_commit_reference(body: str, cwd: Path) -> str:
    """``commit:<rev>`` -> the rev resolves to a commit object in the repo at
    ``cwd`` (ADR 0021 D2). Not a git repository or a missing git binary is
    ``unavailable``; a well-formed repo without the object is ``unverified``."""
    if not body:
        return "unverified"
    try:
        result = subprocess.run(
            ["git", "-C", str(cwd), "cat-file", "-e", f"{body}^{{commit}}"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return "unavailable"
    if result.returncode == 0:
        return "verified"
    if "not a git repository" in (result.stderr or "").lower():
        return "unavailable"
    return "unverified"


def _resolve_invocation_reference(body: str, events: list[dict]) -> str:
    """``invocation:<id>`` -> exactly one ``invocation.started`` in the ledger
    (ADR 0021 D2). Zero is ``unverified``; two or more is ``conflicting``."""
    if not body:
        return "unverified"
    starts = [
        event
        for event in events
        if event["event_type"] == "invocation.started"
        and event.get("invocation_id") == body
    ]
    if len(starts) == 1:
        return "verified"
    if not starts:
        return "unverified"
    return "conflicting"


def _test_reference_roots(intended: Path) -> list[Path]:
    """Task 0070: where ``test:`` nodes resolve for a skill, independent of cwd.

    The project root is the workspace that owns the skill's feedback directory
    (``<root>/docs/feedback``): the ``dev/`` factory of a B-workspace skill, else the
    repository root. A B-workspace's enclosing folder is also searched."""
    root = intended.parent.parent
    roots = [root]
    if root.name == "dev" and (root.parent / "public").is_dir():
        roots.append(root.parent)
    return roots


def _resolve_test_in_roots(body: str, roots: list[Path]) -> str:
    """The strongest ``test:`` result across *roots* (verified > unavailable > unverified)."""
    results = [_resolve_test_reference(body, root) for root in roots]
    for result in ("verified", "unavailable"):
        if result in results:
            return result
    return "unverified"


def _resolve_evidence_reference(
    reference: str,
    *,
    events: list[dict],
    cwd: Path,
    test_roots: list[Path] | None = None,
) -> dict:
    """Content-free record-time verification of one typed evidence reference
    (ADR 0021 D2). Returns ``{reference, type, result, resolver_version}`` and
    never a ``content`` field or any artifact bytes. An untyped or undeclared
    namespace is retained for audit but reported ``unverified`` (ineligible);
    it is never coerced to a stronger tier."""
    namespace, separator, body = reference.partition(":")
    receipt = {"reference": reference, "resolver_version": EVIDENCE_REGISTRY_VERSION}
    if not separator:
        receipt.update(type="untyped", result="unverified")
        return receipt
    if namespace not in EVIDENCE_NAMESPACES:
        receipt.update(type="unknown", result="unverified")
        return receipt
    receipt["type"] = namespace
    if namespace == "test":
        receipt["result"] = _resolve_test_in_roots(body, test_roots or [cwd])
    elif namespace == "invocation":
        receipt["result"] = _resolve_invocation_reference(body, events)
    elif namespace == "commit":
        receipt["result"] = _resolve_commit_reference(body, cwd)
    elif namespace == "task":
        # Declared namespace, but no authoritative local resolver from the CLI's
        # vantage yet -> unavailable (ineligible), never coerced to verified.
        receipt["result"] = "unavailable"
    else:  # user
        # A bare handle never proves what a user said (ADR 0021 D2).
        receipt["result"] = "unverified"
    return receipt
