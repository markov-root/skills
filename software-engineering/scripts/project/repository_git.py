"""Read-only Git queries about an inspected repository: toplevel, default branch, remote host."""

from __future__ import annotations

import re
from pathlib import Path

from ..execution import HARDENED_GIT, run_process

GIT_TIMEOUT_SECONDS = 30
_SCP_REMOTE = re.compile(r"^(?:[^@/]+@)?(?P<host>[^:/]+):(?!//)")
_URL_REMOTE = re.compile(r"^[a-z][a-z0-9+.-]*://(?:[^@/]+@)?(?P<host>[^:/]+)", re.IGNORECASE)


def git_output(
    top: Path, *args: str, max_output: int = 1_000_000, stderr: bool = False
) -> str | None:
    """Stdout (and optionally stderr) of a hardened Git call, or None on failure or truncation."""
    result = run_process(
        (*HARDENED_GIT, "-C", str(top), *args),
        root=top,
        timeout_seconds=GIT_TIMEOUT_SECONDS,
        max_output_bytes=max_output,
    )
    if result.status != "passed" or result.stdout_truncated:
        return None
    output = result.stdout + (result.stderr if stderr else b"")
    return output.decode("utf-8", "surrogateescape")


def git_toplevel(root: Path) -> Path | None:
    output = git_output(root, "rev-parse", "--show-toplevel")
    return Path(output.strip()).resolve() if output and output.strip() else None


def default_branch(top: Path) -> str | None:
    """origin/HEAD, then init.defaultBranch, then main or master — the first that exists locally."""
    remote_head = git_output(top, "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD")
    candidates = []
    if remote_head and remote_head.strip().startswith("origin/"):
        candidates.append(remote_head.strip().removeprefix("origin/"))
    configured = git_output(top, "config", "--get", "init.defaultBranch")
    if configured and configured.strip():
        candidates.append(configured.strip())
    candidates.extend(("main", "master"))
    for name in dict.fromkeys(candidates):
        if git_output(top, "show-ref", "--verify", "--quiet", f"refs/heads/{name}") is not None:
            return name
    return None


def remote_url(top: Path, name: str = "origin") -> str | None:
    output = git_output(top, "remote", "get-url", name)
    return output.strip() if output and output.strip() else None


def remote_host(url: str) -> str | None:
    """The host name of an scp-style or URL-style Git remote, lower-cased."""
    match = _URL_REMOTE.match(url) or _SCP_REMOTE.match(url)
    return match.group("host").lower() if match else None
