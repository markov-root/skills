"""Delivery and privacy boundary for notes: where a note is written, `where`,
`deliver` and `privacy-check` (task 0088 split from cmd_notes).

This module moves note bodies across the privacy boundary; recording imports
only its write-target resolution."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from .inventory import (
    HOME_NONE,
    _path_is_writable,
    canonical_home_state,
    feedback_dir,
    inside_installed_copy,
)
from .model import (
    DeliveryBlocked,
    FeedbackError,
    IntegrityConflict,
    NotFound,
    UsageError,
    _is_plugin_reference,
    _skill_dirname,
    _validate_skill_reference,
)
from .privacy import (
    _enforce_qualitative_privacy,
    _privacy_finding_summary,
    _text_privacy_findings,
    acknowledge_review,
    build_review_request,
)
from .read_model import (
    _delivery_plan_for_skill,
    _inspect_qualitative_privacy,
    _parse_entries_unlocked,
    authorize_delivery,
)
from .storage import (
    FEEDBACK_HOME,
    _file_lock,
    _managed_note_records,
    _note_outbox_dir,
    _notes_lock_path,
    _read_delivery_sidecar,
    _read_events,
    apply_delivery,
)
from .store_import import (
    apply_store_import,
    plan_store_import,
    public_plan,
)


def _worker_mode() -> bool:
    """Task 0076: ``SKILL_FEEDBACK_WORKER=1`` holds every note in the store's outbox.

    An isolated worker points ``SKILL_FEEDBACK_HOME`` at a scratch store and must
    not write the real skill sources; its notes reach them later through
    ``deliver --from-store``. Without its own store the mode would write the real
    outbox, so it refuses rather than guess.
    """
    if os.environ.get("SKILL_FEEDBACK_WORKER", "") in ("", "0"):
        return False
    if not os.environ.get("SKILL_FEEDBACK_HOME"):
        raise UsageError(
            "SKILL_FEEDBACK_WORKER=1 needs SKILL_FEEDBACK_HOME set to the worker's "
            "scratch store"
        )
    return True


#: Task 0027: opt-in selector for a note's destination. ``outbox`` never writes
#: into a repository; ``default`` (or unset) keeps the beside-the-skill default.
NOTE_TARGET_ENV = "SKILL_FEEDBACK_NOTE_TARGET"
NOTE_TARGET_VALUES = ("default", "outbox")
#: Why a note goes where it goes (``where --json`` and record ``target_reason``).
TARGET_REASONS = {
    "default": "the skill's source feedback directory is writable",
    "explicit_dir": "--dir named the source directory",
    "unwritable_fallback": "the source directory is unwritable, so the note waits "
    "in the outbox for `deliver`",
    "opt_in_flag": "--outbox: held in the outbox; nothing is written into a repository",
    "opt_in_env": f"{NOTE_TARGET_ENV}=outbox: held in the outbox; nothing is written "
    "into a repository",
    "worker_mode": "SKILL_FEEDBACK_WORKER=1: held in the worker's scratch outbox",
    "plugin_no_source": "plugin skills have no source, so notes wait in the outbox",
    "outbox_only": "no source resolves; only outboxed notes exist",
}
NOTE_TARGET_CONTRACT = {
    "flag": "--outbox",
    "env": NOTE_TARGET_ENV,
    "env_values": list(NOTE_TARGET_VALUES),
    "applies_to": ["record and its kind shortcuts", "rate", "where"],
    "summary": "Opt in to never writing a note into a repository: the note goes to "
    "$SKILL_FEEDBACK_HOME/note-outbox/<skill> as delivery=pending, exactly like the "
    "unwritable-source fallback, and reaches the source later with `deliver --apply`. "
    "The flag and the environment variable behave identically; combining either with "
    "--dir, or an unknown env value, is a usage error (exit 2). The default (note "
    "beside the skill, outbox only when unwritable) and worker mode "
    "(SKILL_FEEDBACK_WORKER=1) are unchanged.",
    "reasons": TARGET_REASONS,
}


def _note_target_opt_in(args: argparse.Namespace) -> str | None:
    """Task 0027: ``opt_in_flag`` or ``opt_in_env`` when outbox mode is chosen."""
    raw = os.environ.get(NOTE_TARGET_ENV, "").strip()
    if raw and raw not in NOTE_TARGET_VALUES:
        raise UsageError(
            f"{NOTE_TARGET_ENV} must be one of: {', '.join(NOTE_TARGET_VALUES)} "
            f"(got {raw!r})"
        )
    if getattr(args, "outbox", False):
        chosen, spelling = "opt_in_flag", "--outbox"
    elif raw == "outbox":
        chosen, spelling = "opt_in_env", f"{NOTE_TARGET_ENV}=outbox"
    else:
        return None
    if getattr(args, "dir", None) is not None:
        raise UsageError(
            f"--dir names a source directory to write; {spelling} never writes one. "
            "Use one or the other"
        )
    return chosen


def _resolve_write_target(
    name: str, override: str | None = None, opt_in: str | None = None
) -> tuple[Path, str, Path, str]:
    """``(target, delivery, intended, reason)`` for a note about *name*."""
    _validate_skill_reference(name)
    if override is None and _worker_mode():
        outbox = _note_outbox_dir(name)
        return outbox, "pending", outbox, "worker_mode"
    if override is None and _is_plugin_reference(name):
        # Plugin skills have no local source workspace (task 0069): their
        # notes are held in the private outbox as pending instead of failing.
        outbox = _note_outbox_dir(name)
        return outbox, "pending", outbox, opt_in or "plugin_no_source"
    intended = feedback_dir(name, override)
    if opt_in:
        # Task 0027: the same pending path as the unwritable fallback.
        return _note_outbox_dir(name), "pending", intended, opt_in
    if _path_is_writable(intended):
        reason = "default" if override is None else "explicit_dir"
        return intended, "source", intended, reason
    return _note_outbox_dir(name), "pending", intended, "unwritable_fallback"


def _skill_relative_note_location(
    skill: str, target: Path, path: Path, delivery: str
) -> str:
    if delivery == "pending":
        # The outbox directory name maps ':' to '--' (task 0069).
        return f"note-outbox/{_skill_dirname(skill)}/docs/feedback/{path.name}"
    repo_root = target.parent.parent
    try:
        return path.relative_to(repo_root).as_posix()
    except ValueError as exc:
        raise FeedbackError(
            f"note path {path} is outside its resolved skill repository {repo_root}"
        ) from exc


def _deliver_skill(name: str, apply: bool, environment: dict) -> dict:
    """Plan, authenticate and (with *apply*) deliver one skill's outboxed notes."""
    try:
        public, _transaction = _delivery_plan_for_skill(name)
    except (FeedbackError, OSError) as exc:
        return {
            "skill": name,
            "pending": None,
            "ready": False,
            "applied": False,
            "blocked_reason": str(exc),
            "conflicts": [],
            "diagnostics": [],
            "entries": [],
        }
    diagnostics: list[dict] = []
    for entry in public.get("entries", []):
        try:
            auth = authorize_delivery(
                skill=name, feedback_id=entry["id"], environment=environment
            )
            entry["origin_verified"] = True
            entry["origin_event_id"] = auth.origin_event_id
            entry["privacy"] = {"scanner_version": auth.privacy_scanner_version}
            entry["_authorization"] = auth
        except DeliveryBlocked as exc:
            entry["origin_verified"] = False
            diagnostics.append(
                {
                    "id": exc.feedback_id,
                    "type": exc.conflict_type,
                    "field": exc.field,
                }
            )
            public.setdefault("conflicts", []).append(str(exc))
        except (FeedbackError, OSError) as exc:
            entry["origin_verified"] = False
            diagnostics.append(
                {
                    "id": entry["id"],
                    "type": "delivery_origin_conflict",
                    "field": "",
                }
            )
            public.setdefault("conflicts", []).append(str(exc))
    public["diagnostics"] = diagnostics
    origin_failed = any(
        not entry.get("origin_verified", True) for entry in public.get("entries", [])
    )
    public["ready"] = bool(public.get("ready")) and not origin_failed
    if not public.get("ready") and not public.get("blocked_reason") and diagnostics:
        public["blocked_reason"] = "origin authentication failed"

    applied: list[str] = []
    if apply and public.get("ready"):
        for entry in public.get("entries", []):
            if not entry.get("origin_verified"):
                continue
            try:
                apply_delivery(entry["_authorization"], environment)
                applied.append(entry["id"])
            except (IntegrityConflict, FeedbackError, OSError) as exc:
                public["ready"] = False
                public.setdefault("conflicts", []).append(str(exc))
                public["blocked_reason"] = str(exc)
                applied = []
                break
    for entry in public.get("entries", []):
        entry.pop("_authorization", None)
    public["applied"] = bool(applied)
    public["delivered"] = len(applied)
    return public


def _outbox_skills() -> list[str]:
    root = FEEDBACK_HOME / "note-outbox"
    try:
        return (
            sorted(path.name for path in root.iterdir() if path.is_dir())
            if root.is_dir()
            else []
        )
    except OSError as exc:
        raise FeedbackError(f"cannot enumerate note outbox {root}: {exc}") from exc


def _print_store_import(report: dict) -> None:
    verb = "imported" if report["apply_requested"] else "would import"
    print(f"store import from {report['store']}:")
    for item in report["skills"]:
        counts: dict[str, int] = {}
        for note in item["notes"]:
            counts[note["state"]] = counts.get(note["state"], 0) + 1
        states = ", ".join(f"{k}={v}" for k, v in sorted(counts.items())) or "no notes"
        line = f"  {item['skill']}: {states}; destination {item['destination']}"
        if not item["ready"]:
            line += f"; blocked: {item['blocked_reason']}"
        print(line)
    events = (
        report["events_appended"] if report["apply_requested"] else report["events"]
    )
    print(
        f"  events: {verb} {events} (of {report['events']} in scope; "
        f"{report['events_held']} held with blocked skills)"
    )
    if not report["apply_requested"]:
        print("  dry run: nothing written; add --apply to import and deliver")


def _import_store(args: argparse.Namespace) -> dict:
    """Task 0076: plan, and with --apply perform, a scratch-store import."""
    plan = plan_store_import(args.from_store, args.skill)
    result = public_plan(plan)
    result["apply_requested"] = args.apply
    if args.apply:
        result.update(apply_store_import(plan))
        # Refresh the per-note states the apply settled (imported/already_present).
        result["skills"] = public_plan(plan)["skills"]
    else:
        result.update({"events_appended": 0, "imported": []})
    result["ok"] = all(item["ready"] for item in result["skills"])
    return result


def cmd_deliver(args: argparse.Namespace) -> int:
    store_import = None
    if args.from_store:
        store_import = _import_store(args)
        skills = [item["skill"] for item in store_import["skills"] if item["ready"]]
        if not args.apply:
            skills = []
    elif args.skill:
        skills = [args.skill]
    else:
        skills = _outbox_skills()
    environment = dict(os.environ)
    results = [_deliver_skill(name, args.apply, environment) for name in skills]
    ok = all(result.get("ready") for result in results) and (
        store_import is None or store_import["ok"]
    )
    summary = {
        "version": 1,
        "ok": ok,
        "apply_requested": args.apply,
        "applied": any(result.get("applied") for result in results),
        "fully_applied": args.apply and ok,
        "skills": len(results),
        "pending": sum(
            result.get("pending")
            for result in results
            if result.get("pending") is not None
        ),
        "delivered": sum(
            result.get("delivered", 0) for result in results if result.get("applied")
        ),
        "results": results,
        **({"store_import": store_import} if store_import is not None else {}),
    }
    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        mode = "applied" if args.apply else "preview"
        if store_import is not None:
            _print_store_import(store_import)
        print(
            f"delivery {mode}: {summary['pending']} pending note(s) across "
            f"{summary['skills']} skill(s)"
        )
        for result in results:
            state = (
                f"{len(result.get('entries', []))} ready"
                if result.get("ready")
                else f"blocked: {result.get('blocked_reason') or '; '.join(result.get('conflicts', []))}"
            )
            print(f"{result['skill']}: {state}")
    return 0 if ok else 1


def cmd_where(args: argparse.Namespace) -> int:
    outbox_only = False
    try:
        target, delivery, intended, reason = _resolve_write_target(
            args.skill, args.dir, _note_target_opt_in(args)
        )
    except NotFound:
        # Task 0092 AC-1: a skill known only by its outboxed notes (for example
        # an MCP or tool capability) has no source, but its notes do live here.
        outbox = _note_outbox_dir(args.skill)
        if args.dir is not None or not outbox.parent.parent.is_dir():
            raise
        target, delivery, intended, outbox_only = outbox, "pending", outbox, True
        reason = "outbox_only"
    home_state = (
        HOME_NONE if outbox_only else canonical_home_state(args.skill, args.dir)
    )
    if args.json:
        outbox_records, _, _ = _managed_note_records(_note_outbox_dir(args.skill))
        delivered = len(_read_delivery_sidecar(intended / ".delivery.json"))
        print(
            json.dumps(
                {
                    "version": 1,
                    "skill": args.skill,
                    "directory": str(target),
                    "delivery": delivery,
                    "intended_directory": str(intended),
                    # Task 0027: why notes go there (TARGET_REASONS).
                    "target_reason": reason,
                    # Task 0093 AC-4: no canonical home means nothing canonical
                    # is writable; the outbox is where notes stay.
                    "home_state": home_state,
                    "canonical_writable": (
                        home_state != HOME_NONE and _path_is_writable(intended)
                    ),
                    "upgrade_durable": not (
                        delivery == "source" and inside_installed_copy(target)
                    ),
                    "outbox_directory": str(_note_outbox_dir(args.skill)),
                    "pending_count": len(outbox_records),
                    "delivered_count": delivered,
                    "outbox_only": outbox_only,
                },
                indent=2,
            )
        )
    else:
        print(target)
    return 0


def cmd_privacy_check(args: argparse.Namespace) -> int:
    if args.acknowledge:
        if not args.skill:
            raise FeedbackError("privacy-check --acknowledge requires a skill")
        if not args.note:
            raise FeedbackError("privacy-check --acknowledge requires --note")
        _enforce_qualitative_privacy(
            args.note,
            reviewed=False,
            label="privacy acknowledgement note",
        )

        def plan() -> tuple[dict, object]:
            entries = [
                entry
                for entry in _parse_entries_unlocked(args.skill)
                if entry["id"] == args.acknowledge
            ]
            if len(entries) != 1:
                raise FeedbackError(
                    f"privacy acknowledgement requires exactly one feedback entry "
                    f"{args.acknowledge!r} for {args.skill}"
                )
            entry = entries[0]
            findings = _text_privacy_findings(entry["text"])
            review_findings = [
                item for item in findings if item["severity"] == "review"
            ]
            request = build_review_request(
                skill=args.skill,
                feedback_id=entry["id"],
                entry_sha256=entry["entry_sha256"],
                text=entry["text"],
            )
            already_acknowledged = any(
                event.get("event_type") == "privacy.review.acknowledged"
                and (event.get("payload") or {}).get("feedback_id")
                == request.feedback_id
                and (event.get("payload") or {}).get("entry_sha256")
                == request.entry_sha256
                and (event.get("payload") or {}).get("findings_sha256")
                == request.findings_sha256
                and (event.get("payload") or {}).get("scanner_version")
                == request.scanner_version
                for event in _read_events()
            )
            result = {
                "version": 1,
                "ok": True,
                "skill": args.skill,
                "feedback_id": entry["id"],
                "finding_kinds": sorted({item["kind"] for item in review_findings}),
                "entry_sha256": request.entry_sha256,
                "findings_sha256": request.findings_sha256,
                "scanner_version": request.scanner_version,
                "already_acknowledged": already_acknowledged,
                "apply_requested": args.apply,
                "applied": False,
                "operator_capability_required": True,
            }
            return result, request

        lock = _notes_lock_path()
        if lock.exists():
            with _file_lock(lock, shared=True, private=True):
                result, request = plan()
        else:
            result, request = plan()
        if args.apply:
            try:
                acknowledge_review(request, capability_provider=None)
            except PermissionError as exc:
                raise FeedbackError(str(exc)) from exc
        if args.json:
            print(json.dumps(result, indent=2))
        else:
            action = (
                "already acknowledged"
                if result["already_acknowledged"]
                else ("acknowledged" if result["applied"] else "would acknowledge")
            )
            print(
                f"{result['skill']}:{result['feedback_id']}: {action} "
                f"({', '.join(result['finding_kinds'])})"
            )
        return 0

    if args.apply or args.note or args.by:
        raise FeedbackError(
            "--apply, --note, and --by require privacy-check --acknowledge"
        )
    result = {"version": 1, **_inspect_qualitative_privacy(args.skill)}
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        state = "ok" if result["ok"] else "review required"
        print(f"skill-feedback privacy-check: {state}")
        print(
            f"skills: {result['skills_scanned']} · entries: {result['entries_scanned']} "
            f"· blocked: {result['block_findings']} · "
            f"review: {result['review_findings']}"
        )
        for item in result["findings"]:
            labels = _privacy_finding_summary(item["findings"])
            acknowledgement = "reviewed" if item["reviewed"] else "unreviewed"
            print(
                f"{item['skill']}:{item['feedback_id']}:{item['part']}: "
                f"{acknowledgement}: {labels}"
            )
        for name, error in result["errors"].items():
            print(f"error: {name}: {error}")
    return 0 if result["ok"] else 1
