"""Usage and invocation command handlers: run, start, finish, wrapper, coverage, onboard, features, events, stats, collection."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import select
import shlex
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from .features import (
    CAPABILITY_ID_PATTERN,
    declaration_path,


    capability_artifact,
    envelope_declared,
    feature_report,
    integration_level,
    registered_declaration_path,
)
from .inventory import (
    _inventory,
    known_skills,
    resolve_skill_version,
)
from .model import (
    EVENT_SCHEMA_VERSION,
    PRIVACY_CONFIG_VERSION,
    SELF_INSTRUMENTED_MARKER,
    WRAPPER_MARKER,
    WRAPPER_SCHEMA_VERSION,
    FeedbackError,
    NotFound,
    UsageError,
    _new_id,
    _parse_timestamp,
    _stable_event_id,
    _validate_skill_name,
    _validate_skill_reference,
)
from .storage import (
    _append_event,
    _append_event_once,
    _append_invocation_finish,
    _event_path,
    _read_events,
    _read_privacy_config,
    _write_last_invocation,
    _write_privacy_config,
    _write_text_atomic,
)
from .cmd_common import (
    _automatic_collection_enabled,
    _build_event,
    _origin,
    _event_feature_resolver,
    _event_filters,
    _project_fields,
    _select_events,
)


def _automatic_coverage() -> dict:
    inventory = _inventory()
    entries: list[dict] = []
    for inventory_entry in inventory["entries"]:
        skill = inventory_entry["name"]
        if inventory_entry["invalid"]:
            entries.append(
                {
                    "skill": skill,
                    "status": "invalid_manifest",
                    "automatic": False,
                    "detail": inventory_entry["invalid"],
                    "commands": [],
                }
            )
            continue
        raw_source = inventory_entry["source"]
        source = Path(os.path.expanduser(raw_source)) if raw_source else None
        common = {
            "skill": skill,
            "capability": inventory_entry["capability"],
            "invoke": inventory_entry["invoke"],
            "source": str(source) if source is not None else None,
        }
        declared = inventory_entry["executables"]
        if skill == "skill-feedback":
            entries.append(
                {
                    **common,
                    "status": "self_exempt",
                    "automatic": False,
                    "detail": "self-wrapping would recurse",
                    "commands": sorted(declared),
                }
            )
            continue
        if not declared:
            status = (
                "emitter_required"
                if inventory_entry["capability"] == "mcp"
                else "no_declared_cli_boundary"
            )
            entries.append(
                {
                    **common,
                    "status": status,
                    "automatic": False,
                    "detail": (
                        "instrument the MCP/server boundary"
                        if status == "emitter_required"
                        else "declare a reliable CLI boundary or use explicit start/finish"
                    ),
                    "commands": [],
                }
            )
            continue

        commands: list[dict] = []
        for command, raw_target in sorted(declared.items()):
            target = Path(os.path.expanduser(raw_target))
            if not target.is_absolute() and source is not None:
                target = (source / target).resolve()
            elif target.is_absolute():
                target = target.resolve()
            instrumented = False
            if target.is_file():
                try:
                    with target.open(encoding="utf-8") as handle:
                        head = handle.read(4096)
                        instrumented = (
                            WRAPPER_MARKER in head or SELF_INSTRUMENTED_MARKER in head
                        )
                except (OSError, UnicodeDecodeError):
                    pass
            commands.append(
                {
                    "command": command,
                    "target": str(target),
                    "instrumented": instrumented,
                }
            )
        automatic = bool(commands) and all(item["instrumented"] for item in commands)
        entries.append(
            {
                **common,
                "status": "instrumented" if automatic else "adapter_missing",
                "automatic": automatic,
                "detail": (
                    "every declared CLI crosses a Feedback-owned adapter"
                    if automatic
                    else "one or more declared CLIs bypass Feedback"
                ),
                "commands": commands,
            }
        )
    for entry in entries:
        # Task 0064: ADR 0023 decision 4a integration level, additive per entry.
        entry["integration_level"] = integration_level(entry)
    declared = [
        entry
        for entry in entries
        if entry["status"]
        not in {"self_exempt", "no_declared_cli_boundary", "emitter_required"}
    ]
    reliable_cli_complete = bool(declared) and all(
        entry["automatic"] for entry in declared
    )
    portfolio_complete = bool(entries) and all(
        entry["status"] in {"instrumented", "self_exempt"} for entry in entries
    )
    return {
        "version": 1,
        "command": "coverage",
        "inventory": {
            "ready": inventory["ready"],
            "source": inventory["source"],
            "contract_version": inventory["contract_version"],
            "count": len(inventory["entries"]),
            "error": inventory["error"],
        },
        "portfolio_complete": portfolio_complete,
        "reliable_cli_complete": reliable_cli_complete,
        "counts": {
            status: sum(entry["status"] == status for entry in entries)
            for status in sorted({entry["status"] for entry in entries})
        },
        "integration_levels": {
            str(level): sum(
                entry["integration_level"]["level"] == level for entry in entries
            )
            for level in range(5)
        },
        "entries": entries,
    }


def _onboarding_for_entry(entry: dict, operator_ready: bool) -> dict:
    status = entry["status"]
    steps: list[dict[str, str]] = []
    if status in {"no_declared_cli_boundary", "adapter_missing"}:
        select_action = (
            "Determine where real skill use enters: a public CLI, an MCP/server "
            "dispatcher, or a harness activation. Do not substitute an optional "
            "helper or deprecated alias for primary skill activation."
            if status == "no_declared_cli_boundary"
            else (
                "Confirm every declared command is a boundary agents actually "
                "invoke and document its exit, signal, retry, credential, billing, "
                "and resume semantics."
            )
        )
        generate_action = (
            "For a stable CLI, run `skill-feedback wrapper SKILL --feature "
            "FEATURE --target REAL_EXECUTABLE --output REPOSITORY_ADAPTER --apply` "
            "and declare expected nonzero successes. For MCP or harness activation, "
            "emit the shared start/finish contract there; if no reliable callback "
            "exists, keep explicit start/finish and report the limitation."
            if status == "no_declared_cli_boundary"
            else (
                "Run `skill-feedback wrapper SKILL --feature FEATURE --target "
                "REAL_EXECUTABLE --output REPOSITORY_ADAPTER --apply`; declare every "
                "expected nonzero success with `--success-exit-code`."
            )
        )
        publish_action = (
            "Publish the selected boundary from canonical source. For a CLI, commit "
            "the generated adapter beside the skill in its `scripts/` so skills.sh "
            "installs it as an ordinary executable; feature-only telemetry must stay "
            "labeled partial rather than implying whole-skill coverage."
            if status == "no_declared_cli_boundary"
            else (
                "Commit the generated adapter beside the skill in its `scripts/` "
                "so skills.sh installs it as an ordinary executable."
            )
        )
        steps.extend(
            [
                {
                    "id": "select-boundary",
                    "action": select_action,
                    "why": "Wrapping an unused alias produces false coverage.",
                },
                {
                    "id": "generate-adapter",
                    "action": generate_action,
                    "why": "Emission must occur at the boundary that observes real use.",
                },
                {
                    "id": "publish-adapter",
                    "action": publish_action,
                    "why": "Every harness and a fresh checkout must use the same boundary.",
                },
                {
                    "id": "verify-boundary",
                    "action": (
                        "Test no-cost success, expected nonzero success, ordinary failure, "
                        "signal behavior, privacy-off fallback, and missing-Feedback "
                        "fallback; add paid/resume pilots where applicable."
                    ),
                    "why": "Process transparency and semantic outcomes are capability-specific.",
                },
            ]
        )
    elif status == "emitter_required":
        steps.append(
            {
                "id": "instrument-emitter",
                "action": (
                    "Emit the shared start/finish contract at the MCP server or tool "
                    "dispatcher boundary and test retries, cancellation, and errors."
                ),
                "why": "A CLI wrapper cannot observe an MCP call that bypasses it.",
            }
        )
    elif status == "invalid_manifest":
        steps.append(
            {
                "id": "repair-manifest",
                "action": "Repair and validate the inventory override manifest.",
                "why": "Feedback cannot derive a trustworthy boundary from invalid inventory.",
            }
        )

    adapter_ready = status == "instrumented"
    if adapter_ready and not operator_ready:
        steps.append(
            {
                "id": "enable-local-collection",
                "action": (
                    "Choose retention with `skill-feedback retention --forever` or "
                    "`--days N`, then run "
                    "`skill-feedback collection --manifest-opt-in`."
                ),
                "why": "Automatic collection is locally disabled until privacy policy is explicit.",
            }
        )
    if status not in {"self_exempt", "invalid_manifest"}:
        steps.append(
            {
                "id": "check-coverage",
                "action": (
                    "Run `skill-feedback coverage --check --declared-only`; use strict "
                    "`coverage --check` for the complete portfolio gate."
                ),
                "why": "Inventory-derived coverage detects future drift and new installations.",
            }
        )

    feedback_ready = adapter_ready and operator_ready
    if status == "self_exempt":
        feedback_ready = True
    return {
        **entry,
        "adapter_ready": adapter_ready,
        "operator_ready": operator_ready,
        "feedback_ready": feedback_ready,
        "action_required": not feedback_ready,
        "steps": steps,
    }


def cmd_onboard(args: argparse.Namespace) -> int:
    coverage = _automatic_coverage()
    inventory = coverage["inventory"]
    selected = coverage["entries"]
    if args.skill:
        selected = [entry for entry in selected if entry["skill"] == args.skill]
        if not selected:
            if not inventory["ready"]:
                raise FeedbackError(
                    f"cannot onboard {args.skill!r}: {inventory['error']}"
                )
            raise NotFound(f"unknown installed skill {args.skill!r}")
    try:
        config, configured = _read_privacy_config()
        operator_ready = (
            configured
            and config["automatic_collection"] == "manifest_opt_in"
            and config["retention"]["mode"] != "unset"
        )
    except FeedbackError:
        operator_ready = False
    skills = [_onboarding_for_entry(entry, operator_ready) for entry in selected]
    inventory_action_required = not inventory["ready"]
    result = {
        "version": 1,
        "command": "onboard",
        "inventory": inventory,
        "operator_ready": operator_ready,
        "action_required_count": (
            sum(item["action_required"] for item in skills)
            + int(inventory_action_required)
        ),
        "skills": skills,
    }
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        if inventory_action_required:
            print(f"inventory: action required ({inventory['error']})")
        for item in skills:
            readiness = "ready" if item["feedback_ready"] else "action required"
            level = item["integration_level"]
            print(
                f"{item['skill']}: {readiness} ({item['status']}; "
                f"level {level['level']} {level['name']})"
            )
            for index, step in enumerate(item["steps"], start=1):
                print(f"  {index}. {step['action']}")
    return 1 if args.check and result["action_required_count"] else 0


def cmd_coverage(args: argparse.Namespace) -> int:
    result = _automatic_coverage()
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        inventory = result["inventory"]
        print(
            f"inventory: {'ready' if inventory['ready'] else 'unavailable'} "
            f"({inventory['source']}, {inventory['count']} capabilities)"
        )
        if inventory["error"]:
            print(f"inventory detail: {inventory['error']}")
        for entry in result["entries"]:
            print(
                f"{entry['skill']}: {entry['status']} — {entry['detail']} "
                f"(level {entry['integration_level']['level']})"
            )
        print(
            "declared CLI coverage: "
            + ("complete" if result["reliable_cli_complete"] else "incomplete")
        )
        print(
            "portfolio automatic coverage: "
            + ("complete" if result["portfolio_complete"] else "incomplete")
        )
    checked = (
        result["reliable_cli_complete"]
        if args.declared_only
        else result["portfolio_complete"]
    )
    checked = checked and result["inventory"]["ready"]
    return 0 if not args.check or checked else 1


def cmd_features(args: argparse.Namespace) -> int:
    """Declared, derived, and observed features of one capability with use counts."""
    if not CAPABILITY_ID_PATTERN.fullmatch(args.capability):
        raise UsageError(
            "capability must be a skill name or a mcp:/cli:/tool:/plugin: id "
            "(lowercase letters, digits, '.', '-')"
        )
    events, _excluded = _origin_filter(_read_events(), False)
    report = feature_report(args.capability, events)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        declared = report["declaration"] or "no declaration"
        print(f"{report['capability']}: {declared}")
        for feature in report["features"]:
            retired = " (retired)" if feature["retired"] else ""
            print(
                f"  {feature['name']:<24} {feature['uses']:>6} use(s)  "
                f"{feature['source']}{retired}"
            )
        if report["never_used"]:
            print("never used: " + ", ".join(report["never_used"]))
        if report["undeclared_in_events"]:
            print("undeclared in events: " + ", ".join(report["undeclared_in_events"]))
        for item in report["diagnostics"]:
            print(f"{item['severity']}: {item['message']}", file=sys.stderr)
    return 0 if report["ok"] else 1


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
) -> str:
    relative_target = os.path.relpath(target, output.parent)
    metadata = json.dumps(
        {
            "schema": WRAPPER_SCHEMA_VERSION,
            "skill": skill,
            "feature": feature,
            "success_exit_codes": list(success_exit_codes),
            "target": relative_target,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return (
        "#!/usr/bin/env python3\n"
        f"{WRAPPER_MARKER}\n"
        f"# metadata: {metadata}\n"
        '"""Generated adapter. Reconcile with `skill-feedback wrapper --apply`."""\n'
        "from __future__ import annotations\n\n"
        "import os\n"
        "import shutil\n"
        "import sys\n"
        "from pathlib import Path\n\n"
        f"_SKILL = {skill!r}\n"
        f"_FEATURE = {feature!r}\n"
        f"_SUCCESS_EXIT_CODES = {success_exit_codes!r}\n"
        f"_TARGET = (Path(__file__).resolve().parent / {relative_target!r}).resolve()\n"
        "_COMMAND = [str(_TARGET), *sys.argv[1:]]\n"
        "_RUN_OPTIONS = [\n"
        "    item\n"
        "    for code in _SUCCESS_EXIT_CODES\n"
        '    for item in ("--success-exit-code", str(code))\n'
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
        "        _FEATURE,\n"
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
        raise FeedbackError(f"wrapper target is not a file: {target}")
    if not os.access(target, os.X_OK):
        raise FeedbackError(f"wrapper target is not executable: {target}")

    expected = _wrapper_content(
        skill=skill,
        feature=feature,
        target=target,
        output=output,
        success_exit_codes=success_exit_codes,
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
        "success_exit_codes": list(success_exit_codes),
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
        "[--idempotency-key KEY] [--success-exit-code N ...] -- /abs/path/COMMAND [ARGS ...]",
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
) -> None:
    """Fail-open append of the run boundary's invocation.finished event.

    This is the call's one fsync (task 0034); it also makes the earlier, unsynced
    started line durable, since both live in the same file.
    """
    duration_ms = max(0, (time.monotonic_ns() - started_ns) // 1_000_000)
    try:
        payload = {
            "outcome": outcome,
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
    if sep and kind in OPEN_CAPABILITY_KINDS and _automatic_collection_enabled(capability):
        return True
    if sep and registered_declaration_path(capability).is_file():
        return True
    return capability in known_skills()


# ---- task 0064 AC-2: outcome-aware run for envelope-declaring capabilities ----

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
    holders = [document.get("meta"), data.get("meta") if isinstance(data, dict) else None]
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

    outcome = (
        "success"
        if returncode == 0 or returncode in (args.success_exit_code or [])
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
    skill_version = (
        args.skill_version or resolve_skill_version(args.skill)["version"]
    )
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


def cmd_collection(args: argparse.Namespace) -> int:
    config, configured = _read_privacy_config()
    if args.manifest_opt_in:
        if config["retention"]["mode"] == "unset":
            raise FeedbackError(
                "choose a retention policy before enabling automatic collection"
            )
        config["automatic_collection"] = "manifest_opt_in"
        _write_privacy_config(config)
        configured = True
    elif args.off:
        config["automatic_collection"] = "off"
        _write_privacy_config(config)
        configured = True
    result = {
        "version": PRIVACY_CONFIG_VERSION,
        "configured": configured,
        "automatic_collection": config["automatic_collection"],
        "retention": config["retention"],
    }
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"automatic collection: {config['automatic_collection']}")
    return 0


def _origin_filter(events: list[dict], include_test: bool) -> tuple[list[dict], int]:
    """Task 0037: drop origin=test events unless explicitly included.

    Returns the kept events and how many were excluded so callers can report
    the exclusion explicitly instead of silently shrinking the population.
    """
    if include_test:
        return events, 0
    kept = [event for event in events if event.get("origin") != "test"]
    return kept, len(events) - len(kept)


EVENTS_DEFAULT_LIMIT = 200


def _events_continuation(args: argparse.Namespace, offset: int) -> str:
    """The exact command that fetches the next (older) page."""
    parts = ["skill-feedback", "events"]
    for flag, name in (
        ("--event-id", "event_id"),
        ("--skill", "skill"),
        ("--invocation", "invocation"),
        ("--session", "session"),
        ("--event-type", "event_type"),
        ("--feature", "feature"),
    ):
        for value in getattr(args, name, None) or []:
            parts += [flag, shlex.quote(value)]
    for flag, name in (("--before", "before"), ("--after", "after")):
        if getattr(args, name, None):
            parts += [flag, shlex.quote(getattr(args, name))]
    if args.include_test:
        parts.append("--include-test")
    if args.limit is not None:
        parts += ["--limit", str(args.limit)]
    parts += ["--offset", str(offset)]
    if args.json:
        parts.append("--json")
    return " ".join(parts)


def cmd_events(args: argparse.Namespace) -> int:
    """Newest-last page of matching events (task 0049: bounded by default).

    The page holds the newest ``limit`` matches after skipping the newest
    ``offset``; ``--limit 0`` returns every match. ``complete`` is true only when
    the page holds every match; otherwise ``continuation`` names the next page.
    """
    events = _read_events()
    events, _excluded = _origin_filter(events, args.include_test)
    feature_of = _event_feature_resolver(events)
    events = _select_events(events, _event_filters(args))
    total = len(events)
    limit = EVENTS_DEFAULT_LIMIT if args.limit is None else args.limit
    offset = getattr(args, "offset", 0) or 0
    end = max(total - offset, 0)
    start = 0 if limit == 0 else max(end - limit, 0)
    page = events[start:end]
    complete = start == 0 and end == total
    next_offset = offset + len(page) if start > 0 else None
    if args.json:
        items = [
            {
                **event,
                "feature": feature_of(event),
                "origin": event.get("origin") or "unknown",
            }
            for event in page
        ]
        print(
            json.dumps(
                {
                    "version": EVENT_SCHEMA_VERSION,
                    "count": len(items),
                    "total_matched": total,
                    "limit": limit,
                    "offset": offset,
                    "complete": complete,
                    "continuation": (
                        {"offset": next_offset} if next_offset is not None else None
                    ),
                    "next": (
                        [_events_continuation(args, next_offset)]
                        if next_offset is not None
                        else []
                    ),
                    "event_file": str(_event_path()),
                    "events": items,
                },
                indent=2,
            )
        )
        return 0
    if not page:
        print("no matching skill feedback events")
        return 0
    for event in page:
        print(
            f"{event['occurred_at']}  {event['event_type']:<22} "
            f"{event['skill']['name']:<22} {event.get('invocation_id') or '-'}"
        )
    if not complete:
        print(
            f"showing {len(page)} of {total} matching event(s); older: "
            + (
                _events_continuation(args, next_offset)
                if next_offset is not None
                else "none"
            )
        )
    return 0


def cmd_stats(args: argparse.Namespace) -> int:
    after = _parse_timestamp(args.after, "--after") if args.after else None
    before = _parse_timestamp(args.before, "--before") if args.before else None
    if after and before and after >= before:
        raise FeedbackError("--after must be earlier than --before")
    by = getattr(args, "by", None)
    if by and args.group_by:
        raise UsageError("--by and --group-by are alternatives; give one")
    # Deferred (task 0034): the read layer is not needed by the run hot path.
    from .read_metrics import BY_GROUP_BY
    from .read_model import build_stats

    group_by = BY_GROUP_BY[by] if by else tuple(args.group_by or ("skill",))
    if len(group_by) != len(set(group_by)):
        raise FeedbackError("--group-by dimensions cannot be repeated")

    events, excluded_test = _origin_filter(_read_events(), args.include_test)
    features = getattr(args, "feature", None)
    if features:
        events = _select_events(
            events,
            {
                "features": features,
                "before": None,
                "after": None,
                "event_ids": [],
                "skills": [],
                "invocations": [],
                "sessions": [],
                "event_types": [],
            },
        )
    result = build_stats(
        events,
        after=after,
        before=before,
        skills=set(args.skill or []),
        group_by=group_by,
        allow_partial=getattr(args, "allow_partial_descriptive", False),
    )
    result["excluded"] = {"origin": {"test": excluded_test}}
    coverage = _automatic_coverage()
    coverage_by_skill = {
        entry["skill"]: {
            "status": entry["status"],
            "automatic": entry["automatic"],
        }
        for entry in coverage["entries"]
    }
    result["coverage"] = {
        "inventory": coverage["inventory"],
        "portfolio_complete": coverage["portfolio_complete"],
        "reliable_cli_complete": coverage["reliable_cli_complete"],
        "counts": coverage["counts"],
        "by_skill": coverage_by_skill,
    }
    for group in result["groups"]:
        skill = group["dimensions"].get("skill")
        group["coverage"] = (
            coverage_by_skill.get(
                skill,
                {"status": "not_in_inventory", "automatic": False},
            )
            if skill is not None
            else {
                "status": "portfolio",
                "automatic": coverage["portfolio_complete"],
            }
        )
    if not coverage["inventory"]["ready"] or not coverage["portfolio_complete"]:
        result["limitations"].append(
            "usage denominators are incomplete where automatic coverage is absent"
        )
    result["population"]["features"] = sorted(features) if features else None
    if by:
        _utility_view(
            result, events, by=by, skills=set(args.skill or []), after=after, before=before
        )
    if args.json:
        fields = getattr(args, "fields", None)
        if fields:
            # Top-level keys (task 0049): e.g. --fields groups,population drops the
            # large negative_after_praise list.
            [projected], fields_report = _project_fields([result], fields)
            result = {**projected, "fields": fields_report}
        print(json.dumps(result, indent=2))
        return 0
    if by:
        _print_utility_view(result)
        return 0
    inventory = coverage["inventory"]
    print(
        "coverage: "
        f"inventory={'ready' if inventory['ready'] else 'unavailable'} "
        f"portfolio={'complete' if coverage['portfolio_complete'] else 'incomplete'} "
        f"declared-cli={'complete' if coverage['reliable_cli_complete'] else 'incomplete'}"
    )
    print(
        "population: invocation starts in window; matching finishes joined "
        "across the full ledger"
    )
    for group in result["groups"]:
        label = ", ".join(
            f"{name}={value if value is not None else 'unknown'}"
            for name, value in group["dimensions"].items()
        )
        population = group["population"]
        observations = group["observations"]
        preservation = group["preservation"]
        print(
            f"{label}: uses={population['uses']} finished={population['finished']} "
            f"incomplete={population['incomplete']} success={group['outcomes']['success']} "
            f"failure={group['outcomes']['failure']} praise={observations['praise']} "
            f"friction={observations['friction']} bugs={observations['bug']} "
            f"preserved={preservation['preserved']} "
            f"declared_with_test={preservation['declared_with_test']} "
            f"verified_with_test={preservation['verified_with_test']} "
            f"coverage={group['coverage']['status']}"
        )
        if "feature" in group_by:
            health = group["health"]
            print(
                f"  health: uses={health['uses']} non_success={health['non_success']} "
                f"linked_open_notes={health['linked_open_notes']}"
            )
        # C4 (ADR 0021 D8): a source-stratified block so the raw-vs-eligible
        # distinction is visible without parsing JSON.
        distribution = group.get("source_distribution", {})
        if distribution.get("raw_total"):
            print(
                f"  source-stratified ({distribution['raw_total']} obs, "
                f"{distribution['eligible_total']} downstream-eligible):"
            )
            for source, source_stats in distribution["by_source"].items():
                print(
                    f"    {source}: count={source_stats['count']} "
                    f"({source_stats['rate_pct']}%) "
                    f"eligible={source_stats['eligible']}"
                )
    if result["negative_after_praise"]:
        print(
            "warning: "
            f"{len(result['negative_after_praise'])} praised behavior(s) have later "
            "negative evidence"
        )
    print("interpretation: descriptive evidence, not a scalar or causal ranking")
    return 0


def _utility_view(
    result: dict,
    events: list[dict],
    *,
    by: str,
    skills: set[str],
    after: datetime | None,
    before: datetime | None,
) -> None:
    """Task 0060: add ``by``, ``metrics``, ``version_comparison`` and
    ``never_used_features`` to a stats result. Numbers only (ADR 0023 D5)."""
    from .read_metrics import (
        BY_GROUP_BY,
        distribution,
        latest_ratings,
        utility_groups,
        version_comparison,
    )
    from .read_model import OUTCOMES

    names = BY_GROUP_BY[by]
    ratings = latest_ratings(events)
    rated = utility_groups(ratings, by=by, skills=skills, after=after, before=before)
    stats_groups = {
        tuple(group["dimensions"][name] for name in names): group
        for group in result["groups"]
    }
    metrics = []
    for key in sorted(
        set(stats_groups) | set(rated),
        key=lambda item: tuple("" if v is None else str(v) for v in item),
    ):
        group = stats_groups.get(key)
        outcomes = dict(group["outcomes"]) if group else {name: 0 for name in OUTCOMES}
        uses = group["population"]["uses"] if group else 0
        finished = group["population"]["finished"] if group else 0
        metrics.append(
            {
                "dimensions": dict(zip(names, key, strict=True)),
                "uses": uses,
                "finished": finished,
                "outcomes": outcomes,
                "outcome_share_of_finished": {
                    name: round(count / finished, 3) for name, count in outcomes.items()
                }
                if finished
                else None,
                "ratings": distribution(rated.get(key, [])),
            }
        )
    never_used: dict[str, list[str]] = {}
    for capability in sorted({entry["dimensions"]["skill"] for entry in metrics} - {None}):
        if declaration_path(capability)[0] is None:
            continue
        never_used[capability] = feature_report(capability, events)["never_used"]
    result["by"] = by
    result["metrics"] = metrics
    result["version_comparison"] = version_comparison(
        ratings, skills=skills, after=after, before=before
    )
    result["never_used_features"] = never_used
    result["rating_rules"] = {
        "superseded": "only the latest rating of a session counts (payload.supersedes)",
        "median": "lower median of the level codes; unknown is counted apart, never 0",
        "feature": "a rating counts once for every feature it lists",
        "origin": "test-origin events are excluded unless --include-test",
    }


def _levels_line(dist: dict) -> str:
    from .read_metrics import LEVELS

    return " ".join(
        f"{level.signed}:{dist['levels'][level.slug]}" for level in LEVELS
    )


def _print_utility_view(result: dict) -> None:
    from .read_metrics import LEVEL_BY_CODE, LEVELS

    print(f"utility by {result['by']} (test origin excluded unless --include-test)")
    for entry in result["metrics"]:
        label = ", ".join(
            f"{name}={value if value is not None else 'unknown'}"
            for name, value in entry["dimensions"].items()
        )
        dist = entry["ratings"]
        median = (
            f"{dist['median']} ({LEVEL_BY_CODE[dist['median_code']].signed})"
            if dist["median"]
            else "-"
        )
        print(
            f"{label}: uses={entry['uses']} finished={entry['finished']} "
            f"success={entry['outcomes']['success']} "
            f"failure={entry['outcomes']['failure']} ratings={dist['ratings']} "
            f"unknown={dist['unknown']} median={median}"
        )
        if dist["rated"]:
            print(f"  levels {_levels_line(dist)}")
    for comparison in result["version_comparison"]:
        before, after = comparison["before"], comparison["after"]
        width = max(len(before["version"]), len(after["version"]), 13)
        print(
            f"version comparison {comparison['capability']}: "
            f"{before['version']} -> {after['version']}"
        )
        print(f"  {'level':<18} {before['version']:>{width}} {after['version']:>{width}}")
        for level in LEVELS:
            print(
                f"  {level.signed:>3} {level.slug:<14} "
                f"{before['levels'][level.slug]:>{width}} "
                f"{after['levels'][level.slug]:>{width}}"
            )
        print(f"  {'unknown':<18} {before['unknown']:>{width}} {after['unknown']:>{width}}")
        print(
            f"  {'median':<18} {before['median'] or '-':>{width}} "
            f"{after['median'] or '-':>{width}}"
        )
    for capability, names in result["never_used_features"].items():
        print(
            f"never-used declared features of {capability}: "
            + (", ".join(names) if names else "none")
        )
