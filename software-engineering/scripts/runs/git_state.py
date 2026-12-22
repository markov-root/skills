"""Git repository state for engineering runs: project-scoped changes, commit identity,
concurrent HEAD advance and the recovery commands it implies.

Split out of ``runs/workflow.py`` (task 0171); the definitions moved unchanged.
"""

from __future__ import annotations

import hashlib
import shlex
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ..policy.artifact_roots import artifact_prefixes, scope_repository_path
from ..project.classifier import Change, git_changes, git_commit
from .baseline import fingerprint_paths
from .lifecycle import StartRecord
from .scope import _within_declared_scope


def _repository_state(root: Path, artifact_roots: Sequence[str] = ()) -> tuple[str | None, str]:
    """Commit + project-scoped dirty change fingerprint.

    Task 0105: non-Git projects honestly have no Git change context (empty change
    fingerprint). Inside a real repository, changes are scoped to the project via
    the existing project-relative filtering (repo-relative change names must not
    be resolved against a nested project root, sibling projects must not leak,
    and the project's own generated `.engineering` is excluded), and discovery
    failures PROPAGATE with their original diagnostics — identity call sites
    translate them into an explicit unavailable result before sealing anything.

    Task 0174: changes under a declared artifact root (``../public/...``) are part of the
    project's change set; they are fingerprinted against that root so the project-root
    fingerprint of a manifest without artifact roots is unchanged.
    """
    changes = _project_changes(root, artifact_roots)
    paths = [
        change.path
        for change in changes
        if change.path != ".engineering" and not change.path.startswith(".engineering/")
    ]
    return git_commit(root), _fingerprint(root, paths, artifact_roots)


def _fingerprint(root: Path, paths: Sequence[str], artifact_roots: Sequence[str]) -> str:
    grouped: dict[str, list[str]] = {}
    inner: list[str] = []
    for path in paths:
        owner = next(
            (item for item in artifact_roots if path == item or path.startswith(f"{item}/")),
            None,
        )
        if owner is None:
            inner.append(path)
        else:
            grouped.setdefault(owner, []).append(path[len(owner) + 1 :] or ".")
    fingerprint = fingerprint_paths(root, inner)
    if not grouped:
        return fingerprint
    combined = hashlib.sha256(fingerprint.encode())
    for owner in sorted(grouped):
        combined.update(b"\0" + owner.encode("utf-8", "surrogateescape") + b"\0")
        combined.update(fingerprint_paths(root / owner, grouped[owner]).encode())
    return combined.hexdigest()


def scope_changes(
    changes: Sequence[Change],
    root: Path,
    git_root: Path,
    artifact_roots: Sequence[str] = (),
) -> tuple[Change, ...]:
    """Repository-relative *changes* in project coordinates; changes elsewhere are dropped.

    Paths under a declared artifact root keep a ``<artifact_root>/`` prefix (task 0174).
    """
    prefix = root.resolve().relative_to(git_root.resolve()).as_posix()
    prefixes = artifact_prefixes(root, git_root, artifact_roots)
    scoped: list[Change] = []
    for item in changes:
        path = scope_repository_path(item.path, prefix, prefixes)
        old_path = scope_repository_path(item.old_path, prefix, prefixes) if item.old_path else None
        if path is None and old_path is None:
            continue
        scoped.append(Change(path or old_path or item.path, item.status, old_path))
    return tuple(dict.fromkeys(scoped))


def _project_changes(root: Path, artifact_roots: Sequence[str] = ()) -> tuple[Change, ...]:
    git_root = _git_root(root)
    if git_root is None:
        return ()
    scoped = scope_changes(git_changes(git_root), root, git_root, artifact_roots)
    return tuple(
        item
        for item in dict.fromkeys(scoped)
        if item.path != ".engineering" and not item.path.startswith(".engineering/")
    )


def _git_root(root: Path) -> Path | None:
    try:
        result = subprocess.run(
            ("git", "-C", str(root), "rev-parse", "--show-toplevel"),
            check=False,
            capture_output=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0 or len(result.stdout) > 16_384:
        return None
    value = result.stdout.decode(errors="replace").strip()
    return Path(value).resolve() if value else None


def _committed_paths_between(
    root: Path, before: str, after: str, artifact_roots: Sequence[str] = ()
) -> tuple[str, ...]:
    git_root = _git_root(root)
    if git_root is None:
        return ()
    prefix = root.resolve().relative_to(git_root).as_posix()
    prefixes = artifact_prefixes(root, git_root, artifact_roots)
    pathspecs = (prefix if prefix not in {"", "."} else ".", *prefixes.values())
    try:
        result = subprocess.run(
            (
                "git",
                "-C",
                str(git_root),
                "diff",
                "--name-status",
                "-z",
                "-M",
                before,
                after,
                "--",
                *pathspecs,
            ),
            check=False,
            capture_output=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError("could not compare concurrent Git commits") from exc
    if result.returncode != 0 or len(result.stdout) > 10_000_000:
        raise RuntimeError(
            result.stderr.decode(errors="replace").strip()
            or "could not compare concurrent Git commits"
        )
    paths: list[str] = []
    fields = result.stdout.decode(errors="surrogateescape").split("\0")
    index = 0
    while index < len(fields) and fields[index]:
        status = fields[index]
        index += 1
        count = 2 if status.startswith(("R", "C")) else 1
        for raw in fields[index : index + count]:
            relative = scope_repository_path(raw, prefix, prefixes)
            if relative is not None:
                paths.append(relative)
        index += count
    return tuple(sorted(set(paths)))


def _baseline_is_ancestor(root: Path, before: str, after: str) -> bool:
    git_root = _git_root(root)
    if git_root is None:
        raise RuntimeError("could not resolve the Git root for concurrent history validation")
    try:
        result = subprocess.run(
            ("git", "-C", str(git_root), "merge-base", "--is-ancestor", before, after),
            check=False,
            capture_output=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError("could not validate concurrent Git history") from exc
    if result.returncode == 0:
        return True
    if result.returncode == 1:
        return False
    raise RuntimeError(
        result.stderr.decode(errors="replace").strip()
        or "could not validate concurrent Git history"
    )


def _head_advance(
    root: Path,
    baseline_commit: str | None,
    current_commit: str | None,
    requested: Sequence[str],
    artifact_roots: Sequence[str] = (),
) -> dict[str, Any]:
    if baseline_commit == current_commit:
        return {
            "status": "unchanged",
            "baseline_commit": baseline_commit,
            "current_commit": current_commit,
            "committed_paths": [],
            "declared_path_changes": [],
        }
    if baseline_commit is None or current_commit is None:
        return {
            "status": "conflict",
            "baseline_commit": baseline_commit,
            "current_commit": current_commit,
            "committed_paths": [],
            "declared_path_changes": list(requested),
            "reason": "repository commit identity became unavailable",
        }
    baseline_is_ancestor = _baseline_is_ancestor(root, baseline_commit, current_commit)
    committed = _committed_paths_between(root, baseline_commit, current_commit, artifact_roots)
    overlapping = (
        tuple(path for path in committed if _within_declared_scope(path, requested))
        if requested
        else committed
    )
    if not baseline_is_ancestor:
        return {
            "status": "conflict",
            "baseline_commit": baseline_commit,
            "current_commit": current_commit,
            "committed_paths": list(committed),
            "declared_path_changes": list(overlapping),
            "reason": "baseline commit is not an ancestor of current HEAD",
        }
    return {
        "status": "conflict" if overlapping else "benign",
        "baseline_commit": baseline_commit,
        "current_commit": current_commit,
        "committed_paths": list(committed),
        "declared_path_changes": list(overlapping),
        "reason": (
            "concurrent commits changed declared run paths"
            if overlapping
            else "HEAD advanced only outside the declared run paths"
        ),
    }


def _replacement_start_command(root: Path, start_record: StartRecord) -> str:
    """One portable replacement-run command recovered from an immutable start record."""
    restart = (
        "engineering start --intent "
        f"{shlex.quote(start_record.intent)} --project-root {shlex.quote(str(root))}"
    )
    if start_record.requested_paths:
        restart += " --paths " + " ".join(
            shlex.quote(path) for path in start_record.requested_paths
        )
    return restart


def _head_recovery_commands(
    root: Path,
    start_record: StartRecord,
    head_advance: dict[str, Any],
) -> list[str]:
    paths = tuple(head_advance.get("declared_path_changes", ()))
    before = head_advance.get("baseline_commit")
    after = head_advance.get("current_commit")
    commands = []
    if before and after and paths:
        commands.append(
            "git diff "
            f"{shlex.quote(str(before))}..{shlex.quote(str(after))} -- "
            + " ".join(shlex.quote(path) for path in paths)
        )
    commands.append(_replacement_start_command(root, start_record))
    return commands
