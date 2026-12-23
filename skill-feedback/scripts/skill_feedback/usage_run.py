"""Invocation instrumentation: run, start, finish and the wrapper adapter.

The hot path every instrumented call goes through (task 0089 split it out of
``cmd_usage``): exec the target, tee its stdout for the envelope, forward
signals and append the started/finished pair with one fsync. The shim's ``run``
fast path imports this module directly, so it must not import onboarding,
report or read-layer modules.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import select
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from .features import (
    capability_artifact,
    envelope_declared,
    registered_declaration_path,
    subcommand_allowlist,
)
from .inventory import (
    known_skills,
    resolve_skill_version,
)
from .model import (
    FEATURE_NAME_PATTERN,
    EVENT_SCHEMA_VERSION,
    EXIT_CODE_MAX,
    EXIT_CODE_MIN,
    FEATURE_SCOPE_MARKER,
    WRAPPER_MARKER,
    WRAPPER_SCHEMA_VERSION,
    FeedbackError,
    NotFound,
    UsageError,
    _new_id,
    _stable_event_id,
    _validate_skill_name,
    _validate_skill_reference,
)
from .storage import (
    _append_event,
    _append_event_once,
    _append_invocation_finish,
    _write_last_invocation,
    _write_text_atomic,
)
from .cmd_common import (
    _automatic_collection_enabled,
    _build_event,
    _origin,
)


def _backend(args: argparse.Namespace) -> dict:
    return {
        "router": args.router,
        "provider": args.provider,
        "model": args.model,
        "effort": args.effort,
    }


def _exec_failure_code(exc: OSError) -> int:
    """Shell convention: 127 when the target is missing, 126 when it cannot be executed."""
    return 127 if isinstance(exc, FileNotFoundError) else 126


def _report_exec_failure(target: str, exc: OSError) -> int:
    code = _exec_failure_code(exc)
    reason = "not found" if code == 127 else "not executable"
    detail = exc.strerror or type(exc).__name__
    print(f"skill-feedback run: target {reason}: {target} ({detail})", file=sys.stderr)
    return code


def _preflight_target(target: Path) -> OSError | None:
    if not target.exists():
        return FileNotFoundError(2, "No such file or directory")
    if target.is_dir() or not os.access(target, os.X_OK):
        return PermissionError(13, "Permission denied")
    return None


def _exec_uninstrumented(command: list[str]) -> int:
    try:
        os.execv(command[0], command)
    except OSError as exc:
        return _report_exec_failure(command[0], exc)
    return 127  # unreachable: execv replaces the process on success


def _wrapper_content(
    *,
    skill: str,
    feature: str,
    target: Path,
    output: Path,
    success_exit_codes: tuple[int, ...] = (),
    subcommands: tuple[str, ...] | None = None,
    control_exit_codes: tuple[int, ...] = (),
    scope: str = "skill",
) -> str:
    """The adapter source. ``subcommands`` (task 0082) is the allowlist captured at
    generation time; None keeps the fixed-feature template byte-identical. Empty
    ``control_exit_codes`` (task 0081) likewise leaves existing adapters current."""
    relative_target = os.path.relpath(target, output.parent)
    fields = {
        "schema": WRAPPER_SCHEMA_VERSION,
        "skill": skill,
        "feature": feature,
        "success_exit_codes": list(success_exit_codes),
        "target": relative_target,
    }
    if subcommands is not None:
        fields["subcommands"] = list(subcommands)
    if control_exit_codes:
        fields["control_exit_codes"] = list(control_exit_codes)
    metadata = json.dumps(fields, sort_keys=True, separators=(",", ":"))
    if subcommands is None:
        feature_source = f"_FEATURE = {feature!r}\n"
        feature_expr = "_FEATURE"
    else:
        # Only an allowlisted name is ever recorded; any other argument, flag or
        # value selects the fixed feature and never reaches the ledger.
        feature_source = (
            f"_FALLBACK_FEATURE = {feature!r}\n"
            f"_SUBCOMMANDS = frozenset({sorted(subcommands)!r})\n\n\n"
            "def _feature(args: list[str]) -> str:\n"
            '    """The first non-flag argument when it is an allowlisted subcommand."""\n'
            "    for arg in args:\n"
            '        if arg == "--":\n'
            "            break\n"
            '        if arg.startswith("-"):\n'
            "            continue\n"
            "        return arg if arg in _SUBCOMMANDS else _FALLBACK_FEATURE\n"
            "    return _FALLBACK_FEATURE\n\n\n"
        )
        feature_expr = "_feature(sys.argv[1:])"
    if control_exit_codes:
        control_source = f"_CONTROL_EXIT_CODES = {control_exit_codes!r}\n"
        control_options = (
            "] + [\n"
            "    item\n"
            "    for code in _CONTROL_EXIT_CODES\n"
            '    for item in ("--control-exit-code", str(code))\n'
        )
    else:
        control_source = control_options = ""
    scope_marker = f"{FEATURE_SCOPE_MARKER}\n" if scope == "feature" else ""
    return (
        "#!/usr/bin/env python3\n"
        f"{WRAPPER_MARKER}\n"
        f"{scope_marker}"
        f"# metadata: {metadata}\n"
        '"""Generated adapter. Reconcile with `skill-feedback wrapper --apply`."""\n'
        "from __future__ import annotations\n\n"
        "import os\n"
        "import shutil\n"
        "import sys\n"
        "from pathlib import Path\n\n"
        f"_SKILL = {skill!r}\n"
        f"{feature_source}"
        f"_SUCCESS_EXIT_CODES = {success_exit_codes!r}\n"
        f"{control_source}"
        f"_TARGET = (Path(__file__).resolve().parent / {relative_target!r}).resolve()\n"
        "_COMMAND = [str(_TARGET), *sys.argv[1:]]\n"
        "_RUN_OPTIONS = [\n"
        "    item\n"
        "    for code in _SUCCESS_EXIT_CODES\n"
        '    for item in ("--success-exit-code", str(code))\n'
        f"{control_options}"
        "]\n"
        '_FEEDBACK = shutil.which("skill-feedback")\n'
        "if _FEEDBACK is None or Path(_FEEDBACK).resolve() == Path(__file__).resolve():\n"
        "    os.execv(str(_TARGET), _COMMAND)\n"
        "os.execv(\n"
        "    _FEEDBACK,\n"
        "    [\n"
        "        _FEEDBACK,\n"
        '        "run",\n'
        "        _SKILL,\n"
        '        "--feature",\n'
        f"        {feature_expr},\n"
        "        *_RUN_OPTIONS,\n"
        '        "--",\n'
        "        *_COMMAND,\n"
        "    ],\n"
        ")\n"
    )


def cmd_wrapper(args: argparse.Namespace) -> int:
    """Plan or reconcile a repository-owned CLI telemetry adapter."""
    skill = _validate_skill_name(args.skill)
    if skill == "skill-feedback":
        raise FeedbackError("skill-feedback cannot wrap itself recursively")
    feature = args.feature.strip()
    if not feature or "\n" in feature or "\x00" in feature:
        raise FeedbackError("wrapper feature must be a non-empty single-line value")
    success_exit_codes = tuple(sorted(set(args.success_exit_code or [])))
    if any(code < 1 or code > 255 for code in success_exit_codes):
        raise FeedbackError("success exit codes must be between 1 and 255")
    # Task 0081: a declared control state is a non-failure, recorded as such.
    control_exit_codes = tuple(
        sorted(set(getattr(args, "control_exit_code", None) or []))
    )
    if any(code < 1 or code > 255 for code in control_exit_codes):
        raise FeedbackError("control exit codes must be between 1 and 255")
    overlap = sorted(set(success_exit_codes) & set(control_exit_codes))
    if overlap:
        raise UsageError(
            "exit code(s) declared as both --success-exit-code and "
            f"--control-exit-code: {', '.join(map(str, overlap))}"
        )

    explicit = list(dict.fromkeys(args.subcommand or []))
    if explicit and not args.feature_from_subcommand:
        raise UsageError("--subcommand needs --feature-from-subcommand")
    for name in explicit:
        if not FEATURE_NAME_PATTERN.fullmatch(name):
            raise UsageError(
                f"--subcommand {name!r} must match {FEATURE_NAME_PATTERN.pattern}"
            )

    output = Path(args.output).expanduser().resolve()
    # Task 0070: a relative --target is relative to the adapter's directory (the
    # same base the adapter's metadata uses), so reconciliation does not depend on
    # the caller's working directory.
    target = Path(args.target).expanduser()
    if not target.is_absolute():
        target = output.parent / target
    target = target.resolve()
    if target == output:
        raise FeedbackError("wrapper target and output must be different paths")
    if not target.is_file():
        # Task 0080: show the given path too, so a wrong resolution base is obvious.
        raise FeedbackError(
            f"wrapper target is not a file: {args.target!r} resolved to {target} "
            f"(a relative --target is resolved from {output.parent})"
        )
    if not os.access(target, os.X_OK):
        raise FeedbackError(f"wrapper target is not executable: {target}")

    # Task 0082: the subcommand allowlist is captured now, into the adapter, so a
    # call pays no introspection cost; reconciliation re-reads it and reports drift.
    subcommands: tuple[str, ...] | None = None
    subcommand_source = None
    if args.feature_from_subcommand:
        if explicit:
            names, subcommand_source = explicit, "--subcommand"
        else:
            names, subcommand_source = subcommand_allowlist(skill, target)
        if not names:
            raise FeedbackError(
                f"no subcommand allowlist for {skill}: no feature declaration and "
                f"`{target} explain --json` lists no commands; pass --subcommand NAME"
            )
        subcommands = tuple(sorted(names))
    expected = _wrapper_content(
        skill=skill,
        feature=feature,
        target=target,
        output=output,
        success_exit_codes=success_exit_codes,
        subcommands=subcommands,
        control_exit_codes=control_exit_codes,
        scope=args.scope,
    )
    exists = output.exists() or output.is_symlink()
    if exists and (output.is_symlink() or not output.is_file()):
        raise FeedbackError(f"refusing to overwrite non-file wrapper: {output}")
    current = output.read_text() if output.is_file() else None
    if current is not None and current != expected and WRAPPER_MARKER not in current:
        raise FeedbackError(f"refusing to overwrite unmanaged wrapper: {output}")

    executable = output.is_file() and os.access(output, os.X_OK)
    if current == expected and executable:
        status = "current"
    elif current == expected:
        status = "mode-drift"
    elif current is None:
        status = "missing"
    else:
        status = "content-drift"

    applied = False
    if args.apply and status != "current":
        if current != expected:
            _write_text_atomic(output, expected, mode=0o755)
        else:
            output.chmod(0o755)
        applied = True
        status = "current"

    result = {
        "version": WRAPPER_SCHEMA_VERSION,
        "command": "wrapper",
        "ok": True,
        "skill": skill,
        "feature": feature,
        "scope": args.scope,
        "success_exit_codes": list(success_exit_codes),
        "control_exit_codes": list(control_exit_codes),
        "subcommands": list(subcommands) if subcommands is not None else None,
        "subcommand_source": subcommand_source,
        "target": str(target),
        "output": str(output),
        "status": status,
        "change_needed": status != "current",
        "applied": applied,
        "sha256": hashlib.sha256(expected.encode()).hexdigest(),
    }
    if args.json:
        print(json.dumps(result, indent=2))
    elif applied:
        print(f"reconciled wrapper: {output}")
    elif status == "current":
        print(f"wrapper current: {output}")
    else:
        print(f"wrapper needs {status}: {output} (re-run with --apply)")
    return 0


RUN_INVOCATION_ENV = "SKILL_FEEDBACK_INVOCATION_ID"


def build_run_parser(prog: str) -> argparse.ArgumentParser:
    """The ``run`` parser (the single source; ``commands`` registers it)."""
    p = argparse.ArgumentParser(
        prog=prog,
        usage=f"{prog} SKILL [--feature NAME] [--harness NAME] "
        "[--idempotency-key KEY] [--success-exit-code N ...] [--control-exit-code N ...] "
        "-- /abs/path/COMMAND [ARGS ...]",
        description="Run COMMAND as a transparent, content-free instrumented boundary: "
        "stdout, stderr, and the exit code pass through unchanged. The child sees its "
        f"invocation id in ${RUN_INVOCATION_ENV}; after an unexpected non-zero exit one "
        "stderr line names the exact `friction --invocation` command for a note.",
        epilog="Exit codes: the target's own, or 127 when the target is missing and 126 "
        "when it is not executable. Collection is skipped (the target still runs) when "
        "the skill is unknown, collection is off, or SKILL_FEEDBACK_DISABLE is set.",
    )
    p.add_argument("skill")
    p.add_argument(
        "--feature", help="feature name to record (default: target basename)"
    )
    p.add_argument("--harness", help="harness name (default: $SKILL_FEEDBACK_HARNESS)")
    p.add_argument(
        "--idempotency-key",
        help="stable key so retried boundaries record one invocation "
        "(default: $SKILL_FEEDBACK_IDEMPOTENCY_KEY)",
    )
    p.add_argument(
        "--success-exit-code",
        action="append",
        type=int,
        help="nonzero target exit code that means success (repeatable)",
    )
    p.add_argument(
        "--control-exit-code",
        action="append",
        type=int,
        help="nonzero target exit code that is a documented control state, not a "
        "failure: recorded as outcome success with control_state true (repeatable; "
        "wins over --success-exit-code)",
    )
    return p


def parse_run_arguments(prog: str, rest: list[str]) -> argparse.Namespace | None:
    """Split ``run`` options from the target at ``--``; None after printing --help."""
    parser = build_run_parser(prog)
    if "--" not in rest:
        if any(arg in ("-h", "--help") for arg in rest):
            parser.print_help()
            return None
        raise UsageError("run requires -- before the target command (see run --help)")
    boundary = rest.index("--")
    args = parser.parse_args(rest[:boundary])
    args.command = rest[boundary + 1 :]
    return args


def run_main(rest: list[str]) -> int:
    """Task 0034: the ``run`` hot path without the full CLI import graph.

    The executable shim dispatches ``skill-feedback run ...`` here so an
    instrumented call does not import every command handler. Errors are reported
    as ``commands.main`` reports them for ``run`` (which has no --json envelope):
    ``skill-feedback: <message>`` on stderr and the error's exit code.
    """
    try:
        try:
            args = parse_run_arguments("skill-feedback run", rest)
            if args is None:
                return 0
            return cmd_run(args)
        except OSError as exc:
            where = f" ({exc.filename})" if getattr(exc, "filename", None) else ""
            raise FeedbackError(f"{exc.strerror or exc}{where}") from exc
    except FeedbackError as exc:
        print(f"skill-feedback: {exc}", file=sys.stderr)
        return exc.exit_code


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _remember_invocation(record: dict) -> None:
    """Fail-open update of the skill's last-invocation pointer (task 0038)."""
    try:
        _write_last_invocation(record["skill"], record)
    except (FeedbackError, OSError):
        pass


def _failure_hint(skill: str, invocation_id: str, returncode: int) -> None:
    """Task 0040: one stderr line naming the exact command to record a note.

    Called only for an unexpected non-success exit of an instrumented call, so
    never when collection is off or SKILL_FEEDBACK_DISABLE is set (the target
    then runs uninstrumented); also suppressed for origin=test traffic.
    """
    try:
        if _origin() == "test":
            return
    except FeedbackError:
        return
    print(
        f"skill-feedback: {skill} exited {returncode}; if unexpected, record it: "
        f"skill-feedback friction {skill} --invocation {invocation_id} "
        '--what-happened "..." --fix "..."',
        file=sys.stderr,
    )


def _append_run_finish(
    args: argparse.Namespace,
    invocation_id: str,
    supplied_idempotency_key: str | None,
    outcome: str,
    started_ns: int,
    *,
    skill_version: str | None = None,
    envelope: dict | None = None,
    exit_code: int | None = None,
    control_state: bool = False,
) -> None:
    """Fail-open append of the run boundary's invocation.finished event.

    This is the call's one fsync (task 0034); it also makes the earlier, unsynced
    started line durable, since both live in the same file.
    """
    duration_ms = max(0, (time.monotonic_ns() - started_ns) // 1_000_000)
    try:
        payload = {
            "outcome": outcome,
            # Task 0081: the integer status only; never output or diagnostics.
            "exit_code": exit_code,
            "control_state": control_state,
            "backend": {
                "router": None,
                "provider": None,
                "model": None,
                "effort": None,
            },
            "metrics": {
                "duration_ms": duration_ms,
                "cost_usd": None,
                "input_tokens": None,
                "output_tokens": None,
                "retries": None,
            },
            "evidence": [],
        }
        if envelope is not None:
            # Task 0064 AC-2: codes only, never diagnostic text or stdout content.
            payload["envelope"] = envelope
        finished = _build_event(
            event_type="invocation.finished",
            event_id=_stable_event_id(invocation_id, "finish"),
            skill=args.skill,
            skill_version=skill_version,
            invocation_id=invocation_id,
            harness=args.harness,
            actor_type="automation",
            actor_id="skill-feedback-wrapper",
            source="automation",
            tags=["automatic", "cli"],
            payload=payload,
        )
        if supplied_idempotency_key:
            _append_event_once(finished)
        else:
            _append_event(finished, fresh=True)
    except (FeedbackError, OSError):
        pass


# Task 0061: kinds a standalone tool may be recorded under without a skill or a
# registered declaration, once automatic collection is on.
OPEN_CAPABILITY_KINDS = ("cli", "mcp")


def _recordable(capability: str) -> bool:
    """Whether usage events may name *capability* (a skill or a capability id).

    Known skills and capabilities with a registered feature declaration always are;
    any ``cli:``/``mcp:`` id is when automatic collection is on (task 0061).
    """
    kind, sep, _ = capability.partition(":")
    if (
        sep
        and kind in OPEN_CAPABILITY_KINDS
        and _automatic_collection_enabled(capability)
    ):
        return True
    if sep and registered_declaration_path(capability).is_file():
        return True
    return capability in known_skills()


#: Bytes of child stdout kept to find the last JSON document (the tail is kept).
ENVELOPE_CAPTURE_BYTES = 1 << 20


#: Distinct diagnostic codes recorded per call.
ENVELOPE_MAX_CODES = 32


#: Backward line-start candidates tried when locating the last JSON document.
_ENVELOPE_MAX_PARSE_ATTEMPTS = 64


#: After the child exits, stop waiting on a pipe a grandchild keeps open but idle.
_TEE_IDLE_AFTER_EXIT_S = 0.5

_DIAGNOSTIC_CODE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:/-]{0,63}$")


def _envelope_capture_wanted(skill: str) -> bool:
    """Capture stdout only for a declared envelope CLI whose caller is not a terminal.

    A terminal caller keeps exec-style passthrough: teeing would hand the child a pipe
    instead of its TTY and change its colour, paging, and buffering behaviour.
    POSIX only: the tee polls a pipe with ``select``, which Windows supports only
    for sockets, so other platforms keep passthrough.
    """
    if os.name != "posix":
        return False
    try:
        if os.isatty(sys.stdout.fileno()):
            return False
    except (OSError, ValueError, AttributeError):
        return False
    artifact = capability_artifact(skill)
    return artifact is not None and envelope_declared(artifact)


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        view = view[written:]


def _tee_stdout(child: subprocess.Popen, out_fd: int) -> tuple[bytes, bool]:
    """Copy the child's stdout pipe to *out_fd* byte for byte as it arrives.

    Returns the captured tail (at most ``ENVELOPE_CAPTURE_BYTES``) and whether
    earlier bytes were dropped from it. A broken caller pipe closes the child's
    pipe, so the child sees EPIPE/SIGPIPE exactly as it would writing directly.
    """
    assert child.stdout is not None
    in_fd = child.stdout.fileno()
    tail = bytearray()
    truncated = False
    caller_open = True
    exited_at: float | None = None
    try:
        while True:
            ready, _, _ = select.select([in_fd], [], [], 0.1)
            if not ready:
                if child.poll() is None:
                    continue
                if exited_at is None:
                    exited_at = time.monotonic()
                elif time.monotonic() - exited_at > _TEE_IDLE_AFTER_EXIT_S:
                    break  # only a background grandchild still holds the pipe
                continue
            chunk = os.read(in_fd, 65536)
            if not chunk:
                break
            exited_at = None
            if caller_open:
                try:
                    _write_all(out_fd, chunk)
                except OSError:  # EPIPE or a dead caller stream
                    caller_open = False
                    break
            tail += chunk
            if len(tail) > ENVELOPE_CAPTURE_BYTES:
                del tail[: len(tail) - ENVELOPE_CAPTURE_BYTES]
                truncated = True
    finally:
        child.stdout.close()
    return bytes(tail), truncated


def _last_json_document(text: str) -> object | None:
    """The last complete JSON document in *text* (a whole body, JSON lines, or
    several pretty-printed documents); None when the text does not end in one."""
    stripped = text.rstrip()
    if not stripped:
        return None
    decoder = json.JSONDecoder()
    starts = [0] + [m.end() for m in re.finditer(r"\n", stripped)]
    attempts = 0
    for start in reversed(starts):
        if stripped[start : start + 1] not in ("{", "["):
            continue
        attempts += 1
        if attempts > _ENVELOPE_MAX_PARSE_ATTEMPTS:
            return None
        try:
            document, end = decoder.raw_decode(stripped, start)
        except ValueError:
            continue
        if end == len(stripped):
            return document
    return None


def _envelope_summary(tail: bytes, truncated: bool) -> dict:
    """Codes-only summary of the last JSON envelope on stdout (no text, no content)."""
    document = _last_json_document(tail.decode("utf-8", errors="replace"))
    if not isinstance(document, dict) or not (
        isinstance(document.get("ok"), bool)
        or isinstance(document.get("diagnostics"), list)
    ):
        return {"found": False, "capture_truncated": truncated}
    codes: list[str] = []
    overflow: set[str] = set()
    invalid = 0
    for item in document.get("diagnostics") or []:
        code = item.get("code") if isinstance(item, dict) else None
        if not isinstance(code, str) or not _DIAGNOSTIC_CODE.fullmatch(code):
            invalid += 1
        elif code not in codes:
            if len(codes) < ENVELOPE_MAX_CODES:
                codes.append(code)
            else:
                overflow.add(code)
    dropped = invalid + len(overflow)
    data = document.get("data")
    holders = [
        document.get("meta"),
        data.get("meta") if isinstance(data, dict) else None,
    ]
    complete = next(
        (
            holder["complete"]
            for holder in holders
            if isinstance(holder, dict) and isinstance(holder.get("complete"), bool)
        ),
        None,
    )
    ok = document.get("ok")
    return {
        "found": True,
        "ok": ok if isinstance(ok, bool) else None,
        "diagnostic_codes": codes,
        "codes_dropped": dropped,
        "complete": complete,
        "capture_truncated": truncated,
    }


def cmd_run(args: argparse.Namespace) -> int:
    """Run a CLI target with content-free, fail-open lifecycle instrumentation."""
    _validate_skill_reference(args.skill)
    command = list(args.command)
    if command and command[0] == "--":
        command.pop(0)
    if not command:
        raise FeedbackError("run requires an executable after --")
    target = Path(command[0])
    if not target.is_absolute():
        raise UsageError("run target must be an absolute path")
    declared = (*(args.success_exit_code or []), *(args.control_exit_code or []))
    if any(code < 1 or code > 255 for code in declared):
        raise UsageError("success and control exit codes must be between 1 and 255")
    preflight = _preflight_target(target)
    if preflight is not None:
        return _report_exec_failure(command[0], preflight)
    if not _recordable(args.skill) or not _automatic_collection_enabled(args.skill):
        return _exec_uninstrumented(command)

    feature = args.feature or target.name
    supplied_idempotency_key = args.idempotency_key or os.environ.get(
        "SKILL_FEEDBACK_IDEMPOTENCY_KEY"
    )
    idempotency_key = supplied_idempotency_key or _new_id("run")
    invocation_digest = hashlib.sha256(
        f"{args.skill}\0{feature}\0{idempotency_key}".encode()
    ).hexdigest()
    invocation_id = f"use-{invocation_digest}"
    # Integration follow-up to task 0067: the version is read from the SKILL.md the
    # CLI resolves for the skill, as `record` does; None when it cannot be read.
    try:
        skill_version = resolve_skill_version(args.skill)["version"]
    except OSError:
        skill_version = None
    try:
        started = _build_event(
            event_type="invocation.started",
            event_id=_stable_event_id(invocation_id, "start"),
            skill=args.skill,
            skill_version=skill_version,
            invocation_id=invocation_id,
            harness=args.harness,
            actor_type="automation",
            actor_id="skill-feedback-wrapper",
            source="automation",
            tags=["automatic", "cli"],
            payload={
                "feature": feature,
                "backend": {
                    "router": None,
                    "provider": None,
                    "model": None,
                    "effort": None,
                },
            },
        )
        # Task 0034: the started line is written and flushed but not fsynced; the
        # finished event's fsync makes both durable. A crash of this process still
        # leaves the started line (it is in the page cache), so a started without a
        # finished keeps meaning an interrupted call. A freshly minted key cannot
        # collide with an existing event, so its full-ledger duplicate scan is skipped.
        if supplied_idempotency_key:
            _append_event_once(started, durable=False)
        else:
            _append_event(started, fresh=True, durable=False)
    except (FeedbackError, OSError):
        return _exec_uninstrumented(command)

    last = {
        "invocation_id": invocation_id,
        "skill": args.skill,
        "feature": feature,
        "session": (started.get("session") or {}).get("id"),
        "started_at": started.get("occurred_at"),
        "finished_at": None,
        "outcome": None,
    }
    _remember_invocation(last)
    # Task 0038 / note fb-bf641cf1: the child can name this call explicitly.
    child_env = {**os.environ, RUN_INVOCATION_ENV: invocation_id}
    capture = _envelope_capture_wanted(args.skill)
    started_ns = time.monotonic_ns()
    try:
        child = subprocess.Popen(
            command,
            env=child_env,
            stdout=subprocess.PIPE if capture else None,
            bufsize=0,
        )
    except OSError as exc:
        # The target vanished or could not be exec'd after the preflight: record a failed
        # call so the started event is not left looking like an interruption.
        returncode = _report_exec_failure(command[0], exc)
        _append_run_finish(
            args,
            invocation_id,
            supplied_idempotency_key,
            "failure",
            started_ns,
            skill_version=skill_version,
            exit_code=returncode,
        )
        _remember_invocation({**last, "finished_at": _now_iso(), "outcome": "failure"})
        _failure_hint(args.skill, invocation_id, returncode)
        return returncode
    forwarded_signal: int | None = None
    previous_handlers: dict[int, object] = {}

    def forward(signum: int, _frame: object) -> None:
        nonlocal forwarded_signal
        forwarded_signal = signum
        if child.poll() is None:
            try:
                os.kill(child.pid, signum)
            except ProcessLookupError:
                pass

    handled = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT)
    for signum in handled:
        previous_handlers[signum] = signal.getsignal(signum)
        signal.signal(signum, forward)
    envelope = None
    try:
        if capture:
            try:
                sys.stdout.flush()
            except (OSError, ValueError):
                pass
            tail, truncated = _tee_stdout(child, sys.stdout.fileno())
            try:
                envelope = _envelope_summary(tail, truncated)
            except (ValueError, RecursionError):  # fail-open: never break the call
                envelope = {"found": False, "capture_truncated": truncated}
        returncode = child.wait()
    finally:
        for signum, previous in previous_handlers.items():
            signal.signal(signum, previous)

    control_state = returncode != 0 and returncode in (args.control_exit_code or [])
    outcome = (
        "success"
        if returncode == 0
        or control_state
        or returncode in (args.success_exit_code or [])
        else ("abandoned" if returncode < 0 else "failure")
    )
    _append_run_finish(
        args,
        invocation_id,
        supplied_idempotency_key,
        outcome,
        started_ns,
        skill_version=skill_version,
        envelope=envelope,
        exit_code=max(EXIT_CODE_MIN, min(EXIT_CODE_MAX, returncode)),
        control_state=control_state,
    )
    _remember_invocation({**last, "finished_at": _now_iso(), "outcome": outcome})
    if outcome == "failure":
        _failure_hint(args.skill, invocation_id, returncode)

    terminating_signal = -returncode if returncode < 0 else forwarded_signal
    if returncode < 0 and terminating_signal is not None:
        signal.signal(terminating_signal, signal.SIG_DFL)
        os.kill(os.getpid(), terminating_signal)
        return 128 + terminating_signal
    return returncode


def cmd_start(args: argparse.Namespace) -> int:
    _validate_skill_reference(args.skill)
    if not _recordable(args.skill):
        raise NotFound(f"unknown skill {args.skill!r}")
    invocation_id = args.invocation_id or _new_id("use")
    # Integration follow-up to task 0067: an absent --skill-version is read from
    # the SKILL.md the CLI resolves for the skill, as `record` does.
    skill_version = args.skill_version or resolve_skill_version(args.skill)["version"]
    event = _build_event(
        event_type="invocation.started",
        skill=args.skill,
        skill_version=skill_version,
        invocation_id=invocation_id,
        session=args.session,
        harness=args.harness,
        actor_type=args.actor,
        actor_id=args.by or os.environ.get("SKILL_FEEDBACK_BY", "agent"),
        source=args.source,
        task_class=args.task_class,
        tags=args.tag,
        payload={"feature": args.feature, "backend": _backend(args)},
    )
    path = _append_event(event)
    result = {
        "version": EVENT_SCHEMA_VERSION,
        "ok": True,
        "invocation_id": invocation_id,
        "event_id": event["event_id"],
        "event_file": str(path),
    }
    print(json.dumps(result, indent=2) if args.json else invocation_id)
    return 0


def cmd_finish(args: argparse.Namespace) -> int:
    _validate_skill_reference(args.skill)
    if not _recordable(args.skill):
        raise NotFound(f"unknown skill {args.skill!r}")
    metrics = {
        "duration_ms": args.duration_ms,
        "cost_usd": args.cost_usd,
        "input_tokens": args.input_tokens,
        "output_tokens": args.output_tokens,
        "retries": args.retries,
    }
    event = _build_event(
        event_type="invocation.finished",
        skill=args.skill,
        skill_version=args.skill_version,
        invocation_id=args.invocation_id,
        session=args.session,
        harness=args.harness,
        actor_type=args.actor,
        actor_id=args.by or os.environ.get("SKILL_FEEDBACK_BY", "agent"),
        source=args.source,
        task_class=args.task_class,
        tags=args.tag,
        payload={
            "outcome": args.outcome,
            "backend": _backend(args),
            "metrics": metrics,
            "evidence": args.evidence or [],
        },
    )
    path, earlier = _append_invocation_finish(
        event, require_started=not args.allow_unknown
    )
    if earlier is not None:
        # Finishing twice is idempotent: report the first finish, append nothing.
        outcome = (earlier.get("payload") or {}).get("outcome", "unknown")
        result = {
            "version": EVENT_SCHEMA_VERSION,
            "ok": True,
            "invocation_id": args.invocation_id,
            "event_id": earlier.get("event_id"),
            "event_file": str(path),
            "already_finished": True,
            "outcome": outcome,
        }
        print(
            json.dumps(result, indent=2)
            if args.json
            else f"{args.invocation_id}: already finished ({outcome}); nothing recorded"
        )
        return 0
    result = {
        "version": EVENT_SCHEMA_VERSION,
        "ok": True,
        "invocation_id": args.invocation_id,
        "event_id": event["event_id"],
        "event_file": str(path),
        "already_finished": False,
        "outcome": args.outcome,
    }
    print(
        json.dumps(result, indent=2)
        if args.json
        else f"{args.invocation_id}: {args.outcome}"
    )
    return 0
