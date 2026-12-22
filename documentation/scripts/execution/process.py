"""Bounded, project-contained subprocess execution primitives."""

from __future__ import annotations

import hashlib
import os
import shutil
import signal
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

# Git run on a repository under inspection must not execute repository-controlled programs:
# core.fsmonitor names a program Git runs on status-like commands and hooks run on some verbs.
HARDENED_GIT = ("git", "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null")


@dataclass(frozen=True)
class ExecutableIdentity:
    executable: str
    resolved_executable: str | None
    executable_sha256: str | None
    version_command: tuple[str, ...] | None
    version_status: str
    version_output: str


@dataclass(frozen=True)
class ProcessResult:
    status: str
    exit_code: int | None
    duration_ms: int
    stdout: bytes
    stderr: bytes
    stdout_truncated: bool = False
    stderr_truncated: bool = False


def inspect_executable(
    executable: str,
    *,
    root: Path,
    cwd: str = ".",
    version_command: tuple[str, ...] | None = None,
    timeout_seconds: float = 10,
    max_output_bytes: int = 4096,
    redact: tuple[str, ...] = (),
) -> ExecutableIdentity:
    """Resolve and fingerprint an executable without inferring availability."""
    resolved = resolve_executable(executable, root=root, cwd=cwd)
    if version_command is None:
        version_status, version_output = "not_declared", ""
    else:
        result = run_process(
            version_command,
            root=root,
            cwd=cwd,
            timeout_seconds=timeout_seconds,
            max_output_bytes=max_output_bytes,
            redact=redact,
        )
        version_status = result.status
        version_output = (result.stdout + result.stderr).decode("utf-8", errors="replace").strip()
    return ExecutableIdentity(
        executable=executable,
        resolved_executable=str(resolved) if resolved else None,
        executable_sha256=hash_file(resolved) if resolved else None,
        version_command=version_command,
        version_status=version_status,
        version_output=version_output,
    )


def run_process(
    command: tuple[str, ...],
    *,
    root: Path,
    cwd: str = ".",
    timeout_seconds: float,
    max_output_bytes: int,
    redact: tuple[str, ...] = (),
    stdin: bytes | None = None,
) -> ProcessResult:
    """Run one fixed argument vector inside a contained project working directory."""
    if not command:
        return ProcessResult("unavailable", None, 0, b"", b"empty command")
    root = root.resolve()
    working_directory = (root / cwd).resolve()
    try:
        working_directory.relative_to(root)
    except ValueError:
        return ProcessResult("unavailable", None, 0, b"", b"cwd escapes project root")
    if not working_directory.is_dir():
        return ProcessResult("unavailable", None, 0, b"", b"cwd is missing")

    started = time.monotonic()
    margin = max((len(literal.encode()) for literal in redact if literal), default=0)
    try:
        process = subprocess.Popen(
            list(command),
            cwd=working_directory,
            stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
    except (FileNotFoundError, PermissionError, OSError) as exc:
        return ProcessResult(
            "unavailable",
            None,
            round((time.monotonic() - started) * 1000),
            b"",
            redact_bytes(str(exc).encode(), redact),
        )
    stdout_capture = _BoundedCapture(max_output_bytes, margin)
    stderr_capture = _BoundedCapture(max_output_bytes, margin)
    threads = [
        threading.Thread(target=stdout_capture.drain, args=(process.stdout,), daemon=True),
        threading.Thread(target=stderr_capture.drain, args=(process.stderr,), daemon=True),
    ]
    if stdin is not None:
        threads.append(threading.Thread(target=_feed, args=(process.stdin, stdin), daemon=True))
    for thread in threads:
        thread.start()
    try:
        process.wait(timeout=timeout_seconds)
        status = "passed" if process.returncode == 0 else "failed"
    except subprocess.TimeoutExpired:
        _signal_group(process.pid, signal.SIGTERM)
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            _signal_group(process.pid, signal.SIGKILL)
            process.wait()
        status = "timed_out"
    for thread in threads:
        thread.join(timeout=5)
    stdout, stdout_truncated = stdout_capture.result(redact)
    stderr, stderr_truncated = stderr_capture.result(redact)
    return ProcessResult(
        status,
        process.returncode,
        round((time.monotonic() - started) * 1000),
        stdout,
        stderr,
        stdout_truncated,
        stderr_truncated,
    )


TRUNCATION_MARKER = b"\n[... output truncated ...]\n"
_CHUNK = 65_536


class _BoundedCapture:
    """Keep the head and the tail of a stream in bounded memory, never spooling it to disk.

    Output within `limit` bytes is kept whole. Beyond it, the first quarter and the last three
    quarters of the budget survive around a marker, so a failure summary printed at the end is
    kept. `margin` extra bytes on each side let redaction see a secret that straddles a cut.
    """

    def __init__(self, limit: int, margin: int) -> None:
        self.limit = limit
        self.margin = margin
        self.total = 0
        self.head = bytearray()
        self.tail = bytearray()
        body = max(limit - len(TRUNCATION_MARKER), 0)
        self.head_budget = body // 4 if body else limit
        self.tail_budget = body - body // 4 if body else 0

    def drain(self, stream: Callable[..., bytes] | object) -> None:
        read = stream.read  # type: ignore[attr-defined]
        try:
            while chunk := read(_CHUNK):
                self._add(chunk)
        except (OSError, ValueError):
            pass
        finally:
            try:
                stream.close()  # type: ignore[attr-defined]
            except OSError:
                pass

    def _add(self, chunk: bytes) -> None:
        self.total += len(chunk)
        keep_head = max(self.limit, self.head_budget) + self.margin
        if len(self.head) < keep_head:
            room = keep_head - len(self.head)
            self.head.extend(chunk[:room])
            chunk = chunk[room:]
        if chunk:
            self.tail.extend(chunk)
            keep_tail = self.tail_budget + self.margin
            if len(self.tail) > keep_tail:
                del self.tail[: len(self.tail) - keep_tail]

    def result(self, redact: tuple[str, ...]) -> tuple[bytes, bool]:
        if self.total <= self.limit:
            return redact_bytes(bytes(self.head), redact)[: self.limit], False
        head = redact_bytes(bytes(self.head[: self.head_budget + self.margin]), redact)
        head = head[: self.head_budget]
        if not self.tail_budget:
            return head[: self.limit], True
        # Bytes past the head budget still held by the head buffer precede the tail buffer; when
        # the middle was dropped, the tail buffer alone already holds the tail budget.
        rest = bytes(self.head[self.head_budget :]) + bytes(self.tail)
        tail = redact_bytes(rest[-(self.tail_budget + self.margin) :], redact)[-self.tail_budget :]
        return head + TRUNCATION_MARKER + tail, True


def _feed(pipe: object, data: bytes) -> None:
    try:
        pipe.write(data)  # type: ignore[attr-defined]
    except (BrokenPipeError, OSError, ValueError):
        pass
    finally:
        try:
            pipe.close()  # type: ignore[attr-defined]
        except (BrokenPipeError, OSError):
            pass


def _signal_group(pid: int, signum: int) -> None:
    """Signal a process group that may already have exited (timeout racing exit)."""
    try:
        os.killpg(pid, signum)
    except (ProcessLookupError, PermissionError):
        pass


def resolve_executable(executable: str, *, root: Path, cwd: str = ".") -> Path | None:
    if "/" in executable:
        candidate = (root / cwd / executable).resolve()
        try:
            candidate.relative_to(root.resolve())
        except ValueError:
            return None
        return candidate if candidate.is_file() and os.access(candidate, os.X_OK) else None
    located = shutil.which(executable)
    return Path(located).resolve() if located else None


def hash_file(path: Path) -> str | None:
    try:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            while chunk := handle.read(1024 * 1024):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return None


def redact_bytes(value: bytes, literals: tuple[str, ...]) -> bytes:
    for literal in literals:
        if literal:
            value = value.replace(literal.encode(), b"[REDACTED]")
    return value
