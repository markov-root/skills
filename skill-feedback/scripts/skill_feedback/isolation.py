"""The production isolation provider for body inspection (ADR 0017 R7, task 0041).

R7 allows a note body to leave the store only through an injected provider that
renders it in a *separately launched*, read-only inspector: no mutation dispatcher,
no inherited credentials or descriptors, exactly one read-only body as input, no
writable paths, no network, and no token or receipt in the result. A same-process
read with an ``<untrusted>`` label is explicitly not isolation.

``BwrapIsolationProvider`` meets that contract with bubblewrap: each body is rendered
by ``head -c`` inside a fresh sandbox that unshares every namespace (network
included), clears the environment, mounts ``/usr`` read-only plus the one scoped
body file, and closes every inherited descriptor. When bubblewrap is missing or
cannot create a sandbox, ``available()`` is false and callers must report body text
as unavailable -- never fall back to an in-process read.
"""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass

from .model import BodyInspectionUnavailable

MAX_BODY_BYTES = 65536
_SANDBOX_BODY = "/note/body.txt"
_TIMEOUT_SECONDS = 10


@dataclass(frozen=True)
class BodyInspection:
    """Untrusted rendered text; carries no authority of any kind."""

    feedback_id: str
    body: str
    untrusted: bool = True
    authorization: None = None
    capability: None = None
    receipt: None = None
    token: None = None


class BwrapIsolationProvider:
    """Render one scoped body per request inside a bubblewrap sandbox."""

    name = "bwrap"

    def __init__(self, executable: str | None = None) -> None:
        self.executable = executable or shutil.which("bwrap")
        self._available: bool | None = None

    def _command(self, scoped_path: str, *argv: str) -> list[str]:
        return [
            str(self.executable),
            "--unshare-all",
            "--die-with-parent",
            "--new-session",
            "--clearenv",
            "--ro-bind",
            "/usr",
            "/usr",
            "--ro-bind-try",
            "/lib",
            "/lib",
            "--ro-bind-try",
            "/lib64",
            "/lib64",
            "--ro-bind-try",
            "/bin",
            "/bin",
            "--ro-bind",
            scoped_path,
            _SANDBOX_BODY,
            "--chdir",
            "/note",
            *argv,
        ]

    def _run(self, command: list[str]) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            env={},
            close_fds=True,
            timeout=_TIMEOUT_SECONDS,
            check=False,
        )

    def available(self) -> bool:
        """Whether a sandbox can actually be created here (probed once)."""
        if self._available is None:
            if not self.executable:
                self._available = False
            else:
                try:
                    probe = self._run(self._command("/dev/null", "/usr/bin/true"))
                    self._available = probe.returncode == 0
                except (OSError, subprocess.SubprocessError):
                    self._available = False
        return self._available

    def inspect(self, request) -> BodyInspection:
        inputs = tuple(request.scoped_inputs)
        if (
            len(inputs) != 1
            or inputs[0].body_count != 1
            or not inputs[0].read_only
            or not request.read_only
            or request.mutation_dispatcher is not None
            or tuple(request.inherited_credentials)
            or tuple(request.inherited_fds)
            or tuple(request.writable_paths)
            or request.network_allowed
        ):
            raise BodyInspectionUnavailable(
                "inspection request exceeds the read-only single-body contract"
            )
        if not self.available():
            raise BodyInspectionUnavailable(
                "no isolation sandbox: bubblewrap is missing or cannot create a sandbox"
            )
        try:
            result = self._run(
                self._command(
                    inputs[0].path,
                    "/usr/bin/head",
                    "-c",
                    str(MAX_BODY_BYTES),
                    _SANDBOX_BODY,
                )
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise BodyInspectionUnavailable(
                f"isolated inspector failed: {exc}"
            ) from exc
        if result.returncode != 0:
            raise BodyInspectionUnavailable(
                f"isolated inspector exited {result.returncode}"
            )
        return BodyInspection(
            feedback_id=inputs[0].feedback_id,
            body=result.stdout.decode("utf-8", errors="replace"),
        )
