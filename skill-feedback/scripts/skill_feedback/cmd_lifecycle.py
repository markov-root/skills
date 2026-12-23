"""Lifecycle command handlers: triage, verify, reopen, closeout."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path

from .closable import _TEST_REF, _frontmatter_and_body, task_done_date
from .inventory import (
    changelog_releases,
    newest_release,
    release_window,
    skill_changelog,
)
from .model import (
    ILLEGAL_TRANSITION,
    RESOLUTION_RECEIPT_REQUIRED,
    STATUSES,
    VERIFICATION_RECEIPT_REQUIRED,
    allowed_targets,
    FeedbackError,
    NotFound,
    UsageError,
    evaluate_transition,
    _new_id,
    _upstream_value,
    _utc_stamp,
    _validate_skill_name,
)
from .privacy import (
    _enforce_qualitative_privacy,
)
from .read_model import (
    TaskStatusResolver,
    _parse_entries,
    _parse_entries_unlocked,
    authoritative_entries,
    build_closeout,
)
from .storage import (
    _append_event,
    _append_event_once,
    _event_path,
    _file_lock,
    _notes_lock_path,
    _read_events,
    _read_object_sidecar,
    _write_json_atomic,
)
from .cmd_common import (
    _batch_error,
    _build_event,
    _emit_batch,
    _load_batch,
)
from .cli_options import (
    ParserSpec,
    _identity_options,
    _parser,
)


def _triage_event_id(feedback_id: str, status: str, idempotency_key: str) -> str:
    """Deterministic disposition event_id so an idempotency key dedupes to a
    single ledger event under concurrent resolution (ADR 0018 R6)."""
    digest = hashlib.sha256(
        f"disposition:{feedback_id}:{status}:{idempotency_key}".encode()
    ).hexdigest()
    return f"evt-{digest[:32]}"


def _has_passing_receipt(
    skill: str, feedback_id: str, receipt_id: str, purpose: str | None = None
) -> bool:
    """True iff a verification.recorded event verifies this feedback id (R2/R6).

    When *purpose* is given, the verified receipt must also match it (ADR 0019 D1):
    a `resolved` transition requires a `resolution` receipt and a `preserve`
    transition a `preservation` receipt, so a receipt of the wrong purpose does not
    authorize the transition.
    """
    for event in _read_events():
        payload = event["payload"]
        if (
            event["event_type"] == "verification.recorded"
            and event["skill"]["name"] == skill
            and payload.get("receipt_id") == receipt_id
            and payload.get("feedback_id") == feedback_id
            and payload.get("verification_state") == "verified"
            and (purpose is None or payload.get("purpose") == purpose)
        ):
            return True
    return False


def _preservation_declared_event(
    skill: str, feedback_id: str, test: str, invocation_id: str | None
) -> dict:
    """A content-free record that a preservation test link was declared (ADR 0018
    R4). Recorded even when the preserve transition is rejected, so a declared but
    unverified guard is visible without ever being counted as verified."""
    return _build_event(
        event_type="preservation.declared",
        skill=skill,
        invocation_id=invocation_id,
        actor_type="agent",
        source="agent_judgment",
        payload={"feedback_id": feedback_id, "test": test},
    )


class _TransitionRejected(FeedbackError):
    """A disposition the C2 state machine does not allow from the current status."""


def _triage_links(args: argparse.Namespace) -> tuple[dict, list[dict]]:
    """Validate a disposition's links and screen its text; writes nothing."""
    privacy_findings = _enforce_qualitative_privacy(
        args.note,
        reviewed=args.privacy_reviewed,
        label="qualitative disposition note",
    )
    links = {
        name: value
        for name, value in (
            ("task", args.task),
            ("issue", args.issue),
            ("commit", args.commit),
            ("test", args.test),
            ("duplicate_of", args.duplicate_of),
            # Task 0092 AC-5: the fix lands in an upstream project.
            ("upstream", _upstream_value(getattr(args, "upstream", None))),
        )
        if value
    }
    if args.status == "duplicate" and not args.duplicate_of:
        raise FeedbackError("--status duplicate requires --duplicate-of")
    receipt_id = getattr(args, "receipt_id", None)
    if receipt_id:
        links["receipt"] = receipt_id
    privacy_findings.extend(
        _enforce_qualitative_privacy(
            json.dumps(links, sort_keys=True),
            reviewed=args.privacy_reviewed,
            label="qualitative disposition links",
        )
    )
    return links, privacy_findings


# The required receipt purpose is keyed to the target status (ADR 0019 D1): a
# resolution receipt authorizes `resolved`, a preservation receipt `preserve`.
_REQUIRED_PURPOSE = {"resolved": "resolution", "preserve": "preservation"}


def _same_disposition(
    prior: dict, current_status: str, status: str, links: dict, note: str
) -> bool:
    """True when this disposition is already recorded exactly (tasks 0077, 0079).

    Re-applying an identical disposition is a no-op rather than a self-transition,
    so an identical batch can be re-run safely. Any difference (another task link,
    another rationale) is a real transition and goes through the state machine.
    """
    return (
        current_status == status
        and prior.get("status") == status
        and (prior.get("links") or {}) == links
        and prior.get("note") == note
    )


def _rejection_message(
    error: str,
    *,
    current_status: str,
    target_status: str,
    receipt_field: str,
    receipt_id: str | None,
    verified_receipts: list[str],
) -> str:
    """The state machine's error plus what the operator needs to fix it.

    The leading phrase is the exact ADR 0018 error string; the rest names the
    allowed targets (task 0077 AC-2) or the receipt field and any verified receipt
    for this note (task 0079 AC-4). A receipt is never bound implicitly.
    """
    if error == ILLEGAL_TRANSITION:
        targets = [
            target
            for target in allowed_targets(current_status)
            if not (current_status == "resolved" and target == "open")
        ]
        allowed = ", ".join(targets) if targets else "none (final status)"
        message = (
            f"{error}: {current_status} -> {target_status}; "
            f"allowed from {current_status}: {allowed}"
        )
        if current_status == "resolved":
            message += " (reopen through `skill-feedback reopen`)"
        return message
    if error in (RESOLUTION_RECEIPT_REQUIRED, VERIFICATION_RECEIPT_REQUIRED):
        purpose = _REQUIRED_PURPOSE.get(target_status, "resolution")
        if receipt_id:
            message = (
                f"{error}: {receipt_field} {receipt_id!r} is not a verified "
                f"{purpose} receipt for this note"
            )
        else:
            message = (
                f"{error}: pass {receipt_field} with the id of a verified {purpose} "
                "receipt from `skill-feedback verify`"
            )
        if verified_receipts:
            message += f"; verified {purpose} receipt(s) for this note: " + ", ".join(
                verified_receipts
            )
        else:
            message += f"; no verified {purpose} receipt exists for this note yet"
        return message
    return error


def _verified_receipts_for(
    skill: str, feedback_id: str, purpose: str | None
) -> list[str]:
    """Ids of verified receipts for one note and purpose, oldest first."""
    found: list[str] = []
    for event in _read_events():
        payload = event["payload"]
        if (
            event["event_type"] == "verification.recorded"
            and event["skill"]["name"] == skill
            and payload.get("feedback_id") == feedback_id
            and payload.get("verification_state") == "verified"
            and (purpose is None or payload.get("purpose") == purpose)
            and payload.get("receipt_id") not in found
        ):
            found.append(payload.get("receipt_id"))
    return found


def _triage_decide(
    args: argparse.Namespace,
    *,
    entry: dict,
    prior: dict,
    current_status: str,
    links: dict,
    privacy_findings: list[dict],
    has_passing_receipt: bool,
    receipt_field: str = "--receipt-id",
    verified_receipts=None,
) -> dict:
    """Decide one disposition against the current status; pure apart from ids.

    Returns ``{"action": "replay", "event_id"}`` for an idempotent replay,
    ``{"action": "unchanged"}`` when the identical disposition is already recorded,
    or ``{"action": "apply", "event", "record"}``; raises _TransitionRejected.
    *verified_receipts* is a callable returning the note's verified receipt ids
    for the target's purpose; it is only called to word a receipt rejection.
    """
    idempotency_key = getattr(args, "idempotency_key", None)
    if (
        idempotency_key
        and prior.get("idempotency_key") == idempotency_key
        and prior.get("status") == args.status
    ):
        # Idempotent replay: this exact keyed transition already applied.
        return {
            "action": "replay",
            "event_id": _triage_event_id(args.id, args.status, idempotency_key),
        }
    if _same_disposition(prior, current_status, args.status, links, args.note):
        return {"action": "unchanged"}
    # ADR 0019 D3: resolved->open is the reopen lifecycle edge and must go
    # through `reopen` (which requires a discriminating recurrence and a
    # superseding receipt, and stamps the superseded_receipt link the
    # closeout classification depends on). Refuse the ungoverned triage path.
    if current_status == "resolved" and args.status == "open":
        raise _TransitionRejected(
            "cannot reopen a resolved item via triage; use `reopen` "
            "(a discriminating recurrence and superseding receipt are required)"
        )
    transition = evaluate_transition(
        current_status,
        args.status,
        has_passing_receipt=has_passing_receipt,
        has_rationale=bool(args.note),
        has_duplicate_target=bool(args.duplicate_of),
    )
    if not transition.allowed:
        error = transition.error or ILLEGAL_TRANSITION
        receipt_error = error in (
            RESOLUTION_RECEIPT_REQUIRED,
            VERIFICATION_RECEIPT_REQUIRED,
        )
        raise _TransitionRejected(
            _rejection_message(
                error,
                current_status=current_status,
                target_status=args.status,
                receipt_field=receipt_field,
                receipt_id=getattr(args, "receipt_id", None),
                verified_receipts=(
                    verified_receipts()
                    if receipt_error and verified_receipts is not None
                    else []
                ),
            )
        )
    event = _build_event(
        event_type="disposition.changed",
        skill=args.skill,
        skill_version=args.skill_version,
        invocation_id=entry.get("invocation_id"),
        session=args.session,
        harness=args.harness,
        actor_type=args.actor,
        actor_id=args.by or os.environ.get("SKILL_FEEDBACK_BY", "agent"),
        source=args.source,
        tags=[],
        event_id=(
            _triage_event_id(args.id, args.status, idempotency_key)
            if idempotency_key
            else None
        ),
        payload={
            "feedback_id": args.id,
            "status": args.status,
            "rationale_sha256": hashlib.sha256(args.note.encode()).hexdigest(),
            "links": links,
        },
    )
    record = {
        "status": args.status,
        "note": args.note,
        "privacy_reviewed": bool(privacy_findings),
        "links": links,
        "updated": _utc_stamp(),
    }
    if idempotency_key:
        record["idempotency_key"] = idempotency_key
    return {"action": "apply", "event": event, "record": record}


def _append_triage_event(event: dict, keyed: bool) -> Path:
    if keyed:
        event_path, _appended = _append_event_once(event)
        return event_path
    return _append_event(event)


def cmd_triage(args: argparse.Namespace) -> int:
    if getattr(args, "from_file", None):
        return _cmd_triage_batch(args)
    if getattr(args, "dry_run", False):
        raise UsageError("--dry-run applies only to a --from FILE batch")
    missing = [
        flag
        for flag, value in (
            ("ID", args.id),
            ("--status", args.status),
            ("--note", args.note),
        )
        if value is None
    ]
    if missing:
        raise UsageError(
            f"triage needs {', '.join(missing)} (or --from FILE for a batch)"
        )
    links, privacy_findings = _triage_links(args)
    idempotency_key = getattr(args, "idempotency_key", None)
    receipt_id = getattr(args, "receipt_id", None)
    # The verification.recorded event is append-only and immutable, so the
    # receipt check is read before the notes lock (no nested event lock).
    has_passing_receipt = bool(receipt_id) and _has_passing_receipt(
        args.skill, args.id, receipt_id, purpose=_REQUIRED_PURPOSE.get(args.status)
    )

    declared_test: str | None = None
    declared_error: str | None = None
    decision: dict | None = None
    path: Path | None = None
    with _file_lock(_notes_lock_path(), private=True):
        entries = {entry["id"]: entry for entry in _parse_entries_unlocked(args.skill)}
        if args.id not in entries:
            raise NotFound(
                f"unknown feedback id {args.id!r} for {args.skill}; "
                f"run `skill-feedback list {args.skill}`"
            )
        entry_file = Path(entries[args.id]["file"])
        path = entry_file.parent / ".status.json"
        statuses = _read_object_sidecar(path, "feedback status")
        try:
            decision = _triage_decide(
                args,
                entry=entries[args.id],
                prior=statuses.get(args.id, {}),
                current_status=entries[args.id].get("status", "open"),
                links=links,
                privacy_findings=privacy_findings,
                has_passing_receipt=has_passing_receipt,
                verified_receipts=lambda: _verified_receipts_for(
                    args.skill, args.id, _REQUIRED_PURPOSE.get(args.status)
                ),
            )
        except _TransitionRejected as exc:
            if args.status == "preserve" and args.test:
                # Record the declared (unverified) guard, then fail the
                # transition outside the lock (ADR 0018 R4). The status
                # transition itself is rejected; the declaration is not.
                declared_test = args.test
                declared_error = str(exc)
            else:
                # Atomic rejection: nothing written (ADR 0018 R6).
                raise FeedbackError(str(exc)) from None
        else:
            if decision["action"] == "apply":
                statuses[args.id] = decision["record"]
                _write_json_atomic(path, statuses)

    if declared_test is not None:
        _append_event(
            _preservation_declared_event(
                args.skill,
                args.id,
                declared_test,
                entries[args.id].get("invocation_id"),
            )
        )
        raise FeedbackError(declared_error or "verification receipt required")

    if decision["action"] == "replay":
        transition_event_id = decision["event_id"]
        event_file = str(_event_path())
    elif decision["action"] == "unchanged":
        transition_event_id = None
        event_file = None
    else:
        event_path = _append_triage_event(decision["event"], bool(idempotency_key))
        transition_event_id = decision["event"]["event_id"]
        event_file = str(event_path)

    result = {
        "version": 1,
        "ok": True,
        "skill": args.skill,
        "id": args.id,
        "status": args.status,
        "note": args.note,
        "privacy": {
            "reviewed": bool(privacy_findings),
            "finding_kinds": sorted({item["kind"] for item in privacy_findings}),
        },
        "links": links,
        "status_file": str(path),
        "event_id": transition_event_id,
        "transition_event_id": transition_event_id,
        "event_file": event_file,
        "unchanged": decision["action"] == "unchanged",
    }
    if args.json:
        print(json.dumps(result, indent=2))
    elif decision["action"] != "apply":
        print(f"{args.id}: already {args.status} with these links; nothing written")
    else:
        print(f"{args.id}: {args.status} -> {path}")
    return 0


# ---- task 0065: batch triage from a proposal file ----------------------------

_TRIAGE_STRINGS = (
    "id",
    "status",
    "note",
    "task",
    "issue",
    "commit",
    "test",
    "duplicate_of",
    "upstream",
    "receipt_id",
    "idempotency_key",
)


def _triage_item_namespace(args: argparse.Namespace, item: dict) -> argparse.Namespace:
    """One batch item as triage arguments; identity flags come from the CLI."""
    values = dict(vars(args))
    for key in _TRIAGE_STRINGS:
        values[key] = None
    values["json"] = False
    values["from_file"] = None
    values["dry_run"] = False
    for key, value in item.items():
        if key in _TRIAGE_STRINGS:
            if value is not None and not isinstance(value, str):
                raise UsageError(f"{key!r} must be a string")
        elif key == "privacy_reviewed":
            if not isinstance(value, bool):
                raise UsageError("'privacy_reviewed' must be true or false")
        else:
            raise UsageError(f"unknown batch triage field {key!r}")
        values[key] = value
    for key in ("id", "status", "note"):
        if not values.get(key):
            raise UsageError(f'a batch triage item needs a non-empty "{key}"')
    if values["status"] not in STATUSES:
        raise UsageError(f"'status' must be one of: {', '.join(STATUSES)}")
    return argparse.Namespace(**values)


def _verified_receipt_purposes(skill: str) -> dict[tuple[str, str], set[str]]:
    """(feedback_id, receipt_id) -> verified purposes, read once for a batch."""
    found: dict[tuple[str, str], set[str]] = {}
    for event in _read_events():
        payload = event["payload"]
        if (
            event["event_type"] == "verification.recorded"
            and event["skill"]["name"] == skill
            and payload.get("verification_state") == "verified"
        ):
            key = (payload.get("feedback_id"), payload.get("receipt_id"))
            found.setdefault(key, set()).add(payload.get("purpose"))
    return found


def _cmd_triage_batch(args: argparse.Namespace) -> int:
    """Validate every disposition, then apply all of them or none (task 0065).

    Items apply in file order, so a later item for the same id is checked against
    the status an earlier item gives it. A rejected ``preserve`` with a test does
    not record a ``preservation.declared`` event here: a rejected batch writes
    nothing at all.
    """
    if args.id:
        raise UsageError(
            "--from FILE takes every id from the file; drop the ID argument"
        )
    items = _load_batch(args.from_file, label="triage batch")
    receipts = _verified_receipt_purposes(args.skill)
    prepared: list[tuple[argparse.Namespace, dict, list[dict]] | None] = []
    results: list[dict] = []
    for index, item in enumerate(items):
        result = {
            "index": index,
            "ok": False,
            "written": False,
            "id": item.get("id"),
            "status": item.get("status"),
        }
        try:
            namespace = _triage_item_namespace(args, item)
            links, findings = _triage_links(namespace)
        except FeedbackError as exc:
            result["error"] = _batch_error(exc)
            prepared.append(None)
        else:
            prepared.append((namespace, links, findings))
        results.append(result)

    decisions: list[dict | None] = [None] * len(items)
    sidecars: dict[Path, dict] = {}
    with _file_lock(_notes_lock_path(), private=True):
        entries = {entry["id"]: entry for entry in _parse_entries_unlocked(args.skill)}
        simulated: dict[str, str] = {}
        for index, staged in enumerate(prepared):
            if staged is None:
                continue
            namespace, links, findings = staged
            result = results[index]
            try:
                entry = entries.get(namespace.id)
                if entry is None:
                    raise NotFound(
                        f"unknown feedback id {namespace.id!r} for {args.skill}"
                    )
                path = Path(entry["file"]).parent / ".status.json"
                if path not in sidecars:
                    sidecars[path] = _read_object_sidecar(path, "feedback status")
                statuses = sidecars[path]
                current = simulated.get(namespace.id, entry.get("status", "open"))
                purpose = _REQUIRED_PURPOSE.get(namespace.status)
                purposes = receipts.get((namespace.id, namespace.receipt_id), set())
                passing = bool(namespace.receipt_id) and (
                    purpose in purposes if purpose else bool(purposes)
                )
                decision = _triage_decide(
                    namespace,
                    entry=entry,
                    prior=statuses.get(namespace.id, {}),
                    current_status=current,
                    links=links,
                    privacy_findings=findings,
                    has_passing_receipt=passing,
                    receipt_field='"receipt_id"',
                    verified_receipts=lambda ns=namespace, p=purpose: sorted(
                        receipt
                        for (feedback_id, receipt), found in receipts.items()
                        if feedback_id == ns.id and (p in found if p else found)
                    ),
                )
            except FeedbackError as exc:
                result["error"] = _batch_error(exc)
                continue
            simulated[namespace.id] = namespace.status
            if decision["action"] == "apply":
                statuses[namespace.id] = decision["record"]
                decision["sidecar"] = path
            decisions[index] = decision
            result.update(ok=True, from_status=current, action=decision["action"])
        invalid = any(not result["ok"] for result in results)
        mismatches: dict[int, str] = {}
        if not invalid and not args.dry_run:
            dirty_paths = dict.fromkeys(
                decision["sidecar"]
                for decision in decisions
                if decision is not None and decision["action"] == "apply"
            )
            for path in dirty_paths:
                _write_json_atomic(path, sidecars[path])
            mismatches = _read_back(decisions, prepared)

    written = 0
    if not invalid and not args.dry_run:
        for index, decision in enumerate(decisions):
            namespace = prepared[index][0]
            if index in mismatches:
                # Task 0079 AC-3: the sidecar does not hold what this item
                # reported, so no ledger event claims it was applied.
                results[index].update(
                    ok=False,
                    error={"code": "read_back_mismatch", "message": mismatches[index]},
                )
                continue
            if decision["action"] == "unchanged":
                continue
            if decision["action"] == "replay":
                results[index].update(written=True, event_id=decision["event_id"])
            else:
                _append_triage_event(decision["event"], bool(namespace.idempotency_key))
                results[index].update(
                    written=True,
                    event_id=decision["event"]["event_id"],
                    status_file=str(decision["sidecar"]),
                )
            written += 1
    payload = {
        "version": 1,
        "ok": not invalid and not mismatches,
        "batch": "triage",
        "skill": args.skill,
        "dry_run": bool(args.dry_run),
        "count": len(items),
        "written": written,
        "unchanged": sum(
            1 for d in decisions if d is not None and d["action"] == "unchanged"
        ),
        "items": results,
    }
    if not invalid and not args.dry_run:
        payload["read_back"] = {"checked": True, "mismatches": len(mismatches)}
    return _emit_batch(payload, as_json=args.json, label="triage batch")


def _read_back(
    decisions: list[dict | None],
    prepared: list[tuple[argparse.Namespace, dict, list[dict]] | None],
) -> dict[int, str]:
    """Re-read every written sidecar and compare it with the batch's report.

    Task 0079 AC-3: a batch must never report an item written that the sidecar
    does not hold. Returns ``{item index: reason}`` for each mismatch; called
    under the notes lock right after the writes.
    """
    fresh: dict[Path, dict] = {}
    mismatches: dict[int, str] = {}
    # A later item for the same id supersedes an earlier one in the sidecar, so
    # only the last applied record per id is expected on disk.
    last: dict[str, int] = {}
    for index, decision in enumerate(decisions):
        if decision is not None and decision["action"] == "apply":
            last[prepared[index][0].id] = index
    for index, decision in enumerate(decisions):
        if decision is None or decision["action"] != "apply":
            continue
        namespace = prepared[index][0]
        if last[namespace.id] != index:
            continue
        path = decision["sidecar"]
        if path not in fresh:
            try:
                fresh[path] = _read_object_sidecar(path, "feedback status")
            except FeedbackError as exc:
                fresh[path] = {}
                mismatches[index] = f"cannot read back {path}: {exc}"
                continue
        stored = fresh[path].get(namespace.id)
        if stored != decision["record"]:
            shown = stored.get("status") if isinstance(stored, dict) else "missing"
            mismatches[index] = (
                f"read-back mismatch: {path} holds status {shown!r} for "
                f"{namespace.id}, not the reported {namespace.status!r}"
            )
    return mismatches


def cmd_verify(args: argparse.Namespace) -> int:
    """Record a typed verification receipt (C2 / ADR 0018 R2).

    Reads the receipt JSON, validates its required fields (a missing field is a
    malformed receipt -> exit 1), classifies the outcome as verified/unverified
    WITHOUT executing the declared check (the verifier resolves check_identity as
    a filesystem path and honors the recorded observed_result; it never runs
    arbitrary code -- that keeps the verification boundary free of a code-exec
    surface), appends an append-only verification.recorded event, and returns
    {receipt_id, verification_state}. A well-formed but unverifiable receipt is a
    successful command (exit 0) reporting verification_state=unverified.
    """
    _validate_skill_name(args.skill)
    if args.release or args.test or args.doc:
        if args.receipt:
            raise UsageError(
                "--receipt and --release evidence are alternatives; pass one"
            )
        if not args.release or bool(args.test) == bool(args.doc):
            raise UsageError(
                "a release receipt needs --release X and exactly one of --test ID or --doc PATH"
            )
        receipt, extra = (
            _release_doc_receipt(args) if args.doc else _release_receipt(args)
        )
        return _record_receipt(args, receipt, None, extra)
    if not args.receipt:
        raise UsageError(
            "verify needs --receipt PATH, or --release X with --test ID or --doc PATH"
        )
    if getattr(args, "purpose", None):
        raise UsageError(
            "--purpose applies to a --release receipt; a receipt file declares it"
        )
    receipt_path = Path(args.receipt)
    try:
        raw = receipt_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        # ADR 0019 D6: a non-decodable / unreadable receipt is a malformed receipt
        # (R2), returned as a typed exit-1 error, never a raw traceback.
        raise FeedbackError(
            f"invalid verification receipt: cannot read {args.receipt}: {exc}"
        )
    try:
        receipt = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise FeedbackError(f"invalid verification receipt: not valid JSON: {exc}")
    if not isinstance(receipt, dict):
        raise FeedbackError("invalid verification receipt: must be a JSON object")
    return _record_receipt(args, receipt, receipt_path, {})


def _release_receipt(args: argparse.Namespace) -> tuple[dict, dict]:
    """Build a C2 receipt bound to a changelog release and a test (task 0066).

    The release must carry a dated ``## X — YYYY-MM-DD`` heading in the skill's
    CHANGELOG; the test id's file part (before ``::``) must resolve to a regular
    file, whose current digest is pinned so the receipt is artifact-bound (ADR
    0021 D7). The caller asserts the test passed in that release; like every
    receipt, the verifier never executes the check.
    """
    window = release_window(args.skill, args.release)
    test_id = args.test
    file_part = test_id.split("::", 1)[0]
    candidates = [Path(file_part)]
    changelog = skill_changelog(args.skill)
    if changelog is not None and not Path(file_part).is_absolute():
        artifact = changelog.parent
        workspace = artifact.parent if artifact.name == "public" else artifact
        candidates += [workspace / file_part, workspace / "dev" / file_part]
    test_path = next((path for path in candidates if path.is_file()), None)
    if test_path is None:
        raise NotFound(
            f"test {test_id!r} does not resolve to a file (tried "
            + ", ".join(str(path) for path in candidates)
            + ")"
        )
    test_path = test_path.resolve()
    receipt = {
        "schema_version": 1,
        "feedback_id": args.id,
        "purpose": args.purpose or "resolution",
        "artifact_id": f"{args.skill}@{window['version']}",
        "change_id": f"release:{window['version']}",
        "acceptance_criterion": f"{test_id} passes in release {window['version']}",
        "verifier_source": "release-test",
        "check_identity": str(test_path),
        "oracle": "release-changelog",
        "observed_result": "pass",
        "observed_at": _utc_stamp(),
        "artifact_digest": hashlib.sha256(test_path.read_bytes()).hexdigest(),
    }
    extra = {
        "receipt_type": "release",
        "release": {
            "version": window["version"],
            "date": window["date"],
            "changelog_section_sha256": window["section_sha256"],
        },
        "test_id": test_id,
    }
    return receipt, extra


def _doc_receipt_git(directory: Path, *args: str) -> bytes:
    """Read local release history only; never fetch or run tests."""
    try:
        proc = subprocess.run(
            ["git", "-C", str(directory), *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            timeout=10,
            check=False,
            env={**os.environ, "GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0"},
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise FeedbackError("cannot read local Git release history") from exc
    if proc.returncode:
        raise NotFound("local Git release evidence is missing or unreadable")
    return proc.stdout


def _doc_release_commit(root: Path, changelog: str, release: dict) -> str:
    heading = release["section"].splitlines()[0]
    commits = (
        _doc_receipt_git(
            root,
            "log",
            "--first-parent",
            "--format=%H",
            "-S",
            heading,
            "--",
            changelog,
        )
        .decode("ascii")
        .splitlines()
    )
    if len(commits) != 1 or not re.fullmatch(r"[0-9a-f]{40,64}", commits[0]):
        raise FeedbackError(
            "release heading does not identify a unique local Git commit"
        )
    committed = _doc_receipt_git(root, "show", f"{commits[0]}:{changelog}")
    if release not in changelog_releases(committed.decode("utf-8")):
        raise FeedbackError(
            "working CHANGELOG release section differs from Git release history"
        )
    return commits[0]


def _release_doc_receipt(args: argparse.Namespace) -> tuple[dict, dict]:
    if args.purpose not in (None, "resolution"):
        raise UsageError("documentation release receipts are for resolution only")
    entries = authoritative_entries(_parse_entries(args.skill))
    entry = next((entry for entry in entries if entry["id"] == args.id), None)
    resolver = TaskStatusResolver()
    if not entry or entry.get("_integrity") != "verified":
        raise FeedbackError(
            "a documentation receipt requires a ledger-verified feedback note"
        )
    fields = resolver.fields(entry)
    project, number = resolver.location(args.skill, fields["task"] or "")
    if project != args.skill or number is None or fields["task_status"] != "done":
        raise FeedbackError(
            "a documentation receipt requires a linked done task in this skill"
        )
    task_path = resolver.task_file(project, number)
    if task_path is None:
        raise FeedbackError("linked task file is no longer available")
    head, body = _frontmatter_and_body(task_path.read_text(encoding="utf-8"))
    if _TEST_REF.search(body) or (entry.get("links") or {}).get("test"):
        raise FeedbackError("linked task or note names a test; use --test, not --doc")

    changelog = skill_changelog(args.skill)
    if changelog is None:
        raise NotFound("no released artifact CHANGELOG for documentation receipt")
    changelog = changelog.resolve()
    artifact = changelog.parent
    supplied = Path(args.doc)
    doc = (artifact / supplied).resolve()
    if (
        not doc.is_relative_to(artifact)
        or doc.suffix.lower() not in {".md", ".rst", ".adoc"}
        or not doc.is_file()
    ):
        raise FeedbackError(
            "--doc must name a documentation file inside the released artifact"
        )
    if doc == changelog:
        raise FeedbackError(
            "the CHANGELOG is release evidence, not the documentation fix"
        )
    doc_name = doc.relative_to(artifact).as_posix()
    if not re.search(
        rf"(?<![\w/.-])(?:public/)?{re.escape(doc_name)}(?![\w/.-])", body
    ):
        raise FeedbackError("the linked done task must name this documentation file")
    root = Path(
        os.fsdecode(
            _doc_receipt_git(artifact, "rev-parse", "--show-toplevel").rstrip(b"\n")
        )
    )
    rel_changelog, rel_doc = (p.relative_to(root).as_posix() for p in (changelog, doc))
    releases = changelog_releases(changelog.read_text(encoding="utf-8"))
    position = next(
        (i for i, release in enumerate(releases) if release["version"] == args.release),
        None,
    )
    if position is None:
        raise NotFound("release version is not in the dated CHANGELOG")
    release = releases[position]
    done = task_done_date(head)
    if not done or release["date"] < done:
        raise FeedbackError(
            "release must be dated on or after the linked task's completion"
        )
    commit = _doc_release_commit(root, rel_changelog, release)
    released = _doc_receipt_git(root, "show", f"{commit}:{rel_doc}")
    if position + 1 < len(releases):
        previous = _doc_release_commit(root, rel_changelog, releases[position + 1])
        changed = _doc_receipt_git(
            root, "diff", "--name-only", "--no-renames", previous, commit, "--", rel_doc
        )
        if not changed:
            raise FeedbackError(
                "documentation did not change since the preceding release"
            )
    if doc.read_bytes() != released:
        raise FeedbackError("working documentation differs from the released file")
    version = release["version"]
    receipt = {
        "schema_version": 1,
        "feedback_id": args.id,
        "purpose": "resolution",
        "artifact_id": f"{args.skill}@{version}",
        "change_id": f"release:{version}@{commit}",
        "acceptance_criterion": f"Task {number} documentation {doc_name} changed in release {version}",
        "verifier_source": "release-doc",
        "check_identity": str(doc),
        "oracle": "local-git-release",
        "observed_result": "pass",
        "observed_at": _utc_stamp(),
        "artifact_digest": hashlib.sha256(released).hexdigest(),
    }
    return receipt, {
        "receipt_type": "release-doc",
        "release_commit": commit,
        "task": f"task-{number}",
    }


def _record_receipt(
    args: argparse.Namespace, receipt: dict, receipt_path: Path | None, extra: dict
) -> int:
    """Validate a receipt and append its verification.recorded event."""
    required = (
        "schema_version",
        "feedback_id",
        "purpose",
        "artifact_id",
        "change_id",
        "acceptance_criterion",
        "verifier_source",
        "check_identity",
        "oracle",
        "observed_result",
        "observed_at",
    )
    for field in required:
        if field not in receipt:
            raise FeedbackError(f"invalid verification receipt: missing field {field}")
    purpose = receipt["purpose"]
    if purpose not in ("resolution", "preservation", "recurrence"):
        raise FeedbackError(
            "invalid verification receipt: purpose must be resolution, "
            "preservation, or recurrence"
        )
    observed_result = receipt["observed_result"]
    if observed_result not in ("pass", "fail", "unavailable", "stale"):
        raise FeedbackError(
            "invalid verification receipt: observed_result must be pass, fail, "
            "unavailable, or stale"
        )
    if receipt["feedback_id"] != args.id:
        raise FeedbackError(
            "invalid verification receipt: feedback_id does not match the target"
        )
    check_identity = str(receipt["check_identity"])
    # ADR 0019 D4 / N1: the check must resolve to an existing *regular file* that is
    # not the receipt itself. `samefile` compares device+inode, excluding a
    # directory, self-reference, symlink, or hardlink to the receipt.
    check_path = Path(check_identity) if check_identity else None
    check_resolves = False
    check_digest: str | None = None
    if check_path and check_path.is_file():
        try:
            check_resolves = receipt_path is None or not check_path.samefile(
                receipt_path
            )
        except OSError:
            check_resolves = False
        if check_resolves:
            try:
                check_digest = hashlib.sha256(check_path.read_bytes()).hexdigest()
            except OSError:
                check_resolves = False
                check_digest = None
    # ADR 0021 D7: artifact binding closes the inherited R3-1 residual as far as is
    # possible without executing the check. A receipt that pins `artifact_digest` is
    # `bound` iff it equals the check's *current* content digest, and `conflicting`
    # on mismatch -- deterministic staleness/substitution detection (AC-1.4) that
    # downgrades the state to unverified. A receipt with no pinned digest is
    # `unbound`: legacy-compatible, the verification_state is unchanged, but the read
    # side does not treat it as artifact-attested. NOTE (named residual): binding by
    # digest cannot prove the check actually exercises the artifact -- that needs
    # executing the check, which the verifier deliberately never does.
    declared_digest = receipt.get("artifact_digest")
    if declared_digest is None:
        artifact_binding = "unbound"
    elif check_digest is not None and str(declared_digest) == check_digest:
        artifact_binding = "bound"
    else:
        artifact_binding = "conflicting"
    verified = (
        observed_result == "pass"
        and check_resolves
        and artifact_binding != "conflicting"
    )
    verification_state = "verified" if verified else "unverified"
    receipt_id = _new_id("rcpt")
    event = _build_event(
        event_type="verification.recorded",
        skill=args.skill,
        invocation_id=None,
        actor_type="automation",
        source="deterministic",
        payload={
            "feedback_id": args.id,
            "receipt_id": receipt_id,
            "purpose": purpose,
            "artifact_id": str(receipt["artifact_id"]),
            "change_id": str(receipt["change_id"]),
            "acceptance_criterion": str(receipt["acceptance_criterion"]),
            "verifier_source": str(receipt["verifier_source"]),
            "check_identity": check_identity,
            "check_digest": check_digest,
            "artifact_digest": (
                str(declared_digest) if declared_digest is not None else None
            ),
            "artifact_binding": artifact_binding,
            "oracle": str(receipt["oracle"]),
            "observed_result": observed_result,
            "observed_at": str(receipt["observed_at"]),
            "verification_state": verification_state,
            **extra,
        },
    )
    event_path = _append_event(event)
    result = {
        "version": 1,
        "ok": True,
        "skill": args.skill,
        "feedback_id": args.id,
        "receipt_id": receipt_id,
        "verification_state": verification_state,
        "purpose": purpose,
        "observed_result": observed_result,
        "check_resolved": check_resolves,
        "artifact_binding": artifact_binding,
        "event_id": event["event_id"],
        "event_file": str(event_path),
        **extra,
    }
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"{args.id}: verification {verification_state} ({receipt_id})")
    return 0


def cmd_reopen(args: argparse.Namespace) -> int:
    """Reopen a verified item on a discriminating recurrence (ADR 0018 R1/R6).

    Returns it to `open` with lifecycle_state=reopened, preserving the superseded
    resolution receipt and recording the triggering recurrence. Requires the item
    to be currently resolved/preserve, the receipt to be its passing verification,
    and the recurrence to be a real linked observation (never inferred from text).
    """
    _validate_skill_name(args.skill)
    if not _has_passing_receipt(
        args.skill, args.id, args.receipt_id, purpose="resolution"
    ):
        raise FeedbackError(
            f"cannot reopen {args.id!r}: {args.receipt_id!r} is not a passing "
            f"resolution verification receipt for it"
        )
    with _file_lock(_notes_lock_path(), private=True):
        entries = {entry["id"]: entry for entry in _parse_entries_unlocked(args.skill)}
        if args.id not in entries:
            raise NotFound(
                f"unknown feedback id {args.id!r} for {args.skill}; "
                f"run `skill-feedback list {args.skill}`"
            )
        if args.recurrence not in entries:
            raise NotFound(
                f"unknown recurrence feedback id {args.recurrence!r} for {args.skill}"
            )
        current_status = entries[args.id].get("status", "open")
        transition = evaluate_transition(current_status, "open")
        if not transition.allowed:
            raise FeedbackError(
                f"cannot reopen from {current_status!r}: {transition.error}"
            )
        rationale = (
            f"reopened via recurrence {args.recurrence} superseding receipt "
            f"{args.receipt_id}"
        )
        links = {"recurrence": args.recurrence, "superseded_receipt": args.receipt_id}
        event = _build_event(
            event_type="disposition.changed",
            skill=args.skill,
            skill_version=args.skill_version,
            invocation_id=entries[args.id].get("invocation_id"),
            session=args.session,
            harness=args.harness,
            actor_type=args.actor,
            actor_id=args.by or os.environ.get("SKILL_FEEDBACK_BY", "agent"),
            source=args.source,
            tags=[],
            payload={
                "feedback_id": args.id,
                "status": "open",
                "rationale_sha256": hashlib.sha256(rationale.encode()).hexdigest(),
                "links": links,
            },
        )
        entry_file = Path(entries[args.id]["file"])
        path = entry_file.parent / ".status.json"
        statuses = _read_object_sidecar(path, "feedback status")
        statuses[args.id] = {
            "status": "open",
            "note": rationale,
            "lifecycle_state": "reopened",
            "superseded_receipt_id": args.receipt_id,
            "recurrence": args.recurrence,
            "links": links,
            "updated": _utc_stamp(),
        }
        _write_json_atomic(path, statuses)
    event_path = _append_event(event)
    result = {
        "version": 1,
        "ok": True,
        "skill": args.skill,
        "id": args.id,
        "status": "open",
        "lifecycle_state": "reopened",
        "superseded_receipt_id": args.receipt_id,
        "recurrence": args.recurrence,
        "status_file": str(path),
        "event_id": event["event_id"],
        "event_file": str(event_path),
    }
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"{args.id}: reopened (superseded {args.receipt_id}) -> {path}")
    return 0


def cmd_closeout(args: argparse.Namespace) -> int:
    """Project a per-skill verified-closure and reopen closeout report (ADR 0018
    R5) from the append-only event ledger."""
    _validate_skill_name(args.skill)
    report = build_closeout(_read_events(), args.skill)
    if args.json:
        print(json.dumps(report, indent=2))
        return 0
    print(f"skill: {report['skill']}")
    print(
        "population: "
        f"inflow={report['population']['inflow']} "
        f"verified_outflow={report['population']['verified_outflow']}"
    )
    print(
        "rates: "
        f"verified_close_rate={report['rates']['verified_close_rate']:.3f} "
        f"reopen_rate={report['rates']['reopen_rate']:.3f}"
    )
    print(f"oldest_open_age_seconds: {report['oldest_open_age_seconds']:.0f}")
    print(
        "time_to_verification_seconds: "
        f"count={report['time_to_verification_seconds']['count']} "
        f"median={report['time_to_verification_seconds']['median']:.3f}"
    )
    print(
        "dispositions: "
        f"observed={report['population']['observed']} "
        f"declined={report['population']['declined']}"
    )
    print(f"open_feedback_ids: {', '.join(report['open_feedback_ids']) or '(none)'}")
    print(
        "reopened_feedback_ids: "
        f"{', '.join(report['reopened_feedback_ids']) or '(none)'}"
    )
    return 0


# ---- task 0066: release gate -------------------------------------------------

GATE_EXIT_OPEN = 5
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def cmd_gate(args: argparse.Namespace) -> int:
    """Fail while any note dated inside a release window is still open (task 0066).

    ``--since DATE`` checks notes dated on/after DATE (``--until DATE`` bounds it,
    exclusive). ``--release X`` reads X's date from the skill's CHANGELOG and
    checks notes dated from the previous release with an earlier date
    (inclusive) up to X's date (exclusive): the notes release X had to disposition.
    Exit 0 when none is open, else exit 5 with the open ids.
    """
    _validate_skill_name(args.skill)
    if args.since and args.release:
        raise UsageError("gate needs exactly one of --since DATE or --release X")
    release_defaulted = False
    if not args.since and not args.release:
        # Task 0092 AC-3: no window flag gates on the newest CHANGELOG release.
        if args.until:
            raise UsageError("--until applies to --since DATE")
        args.release = newest_release(args.skill)
        if args.release is None:
            raise UsageError(
                f"gate {args.skill}: no dated `## X — YYYY-MM-DD` release in a "
                "CHANGELOG; give --release X or --since DATE [--until DATE]"
            )
        release_defaulted = True
    for flag, value in (("--since", args.since), ("--until", args.until)):
        if value and not _DATE.fullmatch(value):
            raise UsageError(f"{flag} must be a date YYYY-MM-DD")
    release = None
    if args.release:
        if args.until:
            raise UsageError(
                "--until applies to --since; --release sets its own window"
            )
        release = release_window(args.skill, args.release)
        since, until = release["previous_date"], release["date"]
    else:
        since, until = args.since, args.until
    entries = authoritative_entries(_parse_entries(args.skill))
    in_window = [
        entry
        for entry in entries
        if (since is None or entry["date"] >= since)
        and (until is None or entry["date"] < until)
    ]
    open_ids = sorted(entry["id"] for entry in in_window if entry["status"] == "open")
    passed = not open_ids
    report = {
        "version": 1,
        "ok": passed,
        "skill": args.skill,
        "window": {
            "since_inclusive": since,
            "until_exclusive": until,
            "release": release["version"] if release else None,
            "previous_release": release["previous_version"] if release else None,
            "release_defaulted": release_defaulted,
        },
        "checked": len(in_window),
        "open_count": len(open_ids),
        "open_feedback_ids": open_ids,
        "passed": passed,
    }
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        span = f"{since or '(start)'}..{until or '(now)'}"
        if release_defaulted:
            span += f" (newest release {release['version']})"
        if passed:
            print(f"gate passed: {len(in_window)} note(s) in {span}, none open")
        else:
            print(f"gate failed: {len(open_ids)} open note(s) in {span}:")
            for feedback_id in open_ids:
                print(f"  {feedback_id}")
            print(f"disposition them with `skill-feedback triage {args.skill} ID ...`")
    return 0 if passed else GATE_EXIT_OPEN


# ---------------------------------------------------------------------------
# Parser specs (task 0087): this family's parsers live beside its handlers;
# `commands` collects PARSER_SPECS into the one command registry.
# ---------------------------------------------------------------------------


def _build_triage(prog: str) -> argparse.ArgumentParser:
    p = _parser(
        prog,
        "Record a disposition for one note, or a batch with --from (C2 verified closure).",
    )
    p.add_argument("skill")
    p.add_argument("id", nargs="?", help="feedback id (omit with --from)")
    p.add_argument("--status", choices=STATUSES, help="required without --from")
    p.add_argument("--note", help="disposition rationale; required without --from")
    p.add_argument(
        "--from",
        dest="from_file",
        metavar="FILE",
        help="batch: a JSON array of {id, status, note, task, duplicate_of, receipt_id, "
        "...} ('-' = stdin); every item is validated before any is written",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="with --from: validate and report the plan, write nothing",
    )
    p.add_argument(
        "--task",
        help="local task reference, SKILL:task-NNNN, or portfolio:task-NNNN",
    )
    p.add_argument("--issue")
    p.add_argument("--commit")
    p.add_argument("--test")
    p.add_argument("--duplicate-of")
    p.add_argument(
        "--upstream",
        metavar="URL-OR-REF",
        help="where the fix lands upstream (issue URL, fork task); links.upstream",
    )
    p.add_argument(
        "--receipt-id",
        help="passing verification receipt id required to reach resolved/preserve",
    )
    p.add_argument(
        "--idempotency-key",
        help="dedupe a keyed transition to a single ledger event",
    )
    p.add_argument(
        "--privacy-reviewed",
        action="store_true",
        help="acknowledge likely-sensitive disposition content after review",
    )
    _identity_options(p)
    p.add_argument("--json", action="store_true")
    return p


def _build_verify(prog: str) -> argparse.ArgumentParser:
    p = _parser(prog, "Attach a verification receipt to a note (C2).")
    p.add_argument("skill")
    p.add_argument("id")
    p.add_argument(
        "--receipt", help="receipt JSON file (or use --release with --test or --doc)"
    )
    p.add_argument(
        "--release",
        metavar="X",
        help="release receipt: version X with a dated `## X — YYYY-MM-DD` CHANGELOG heading",
    )
    p.add_argument(
        "--test",
        metavar="ID",
        help="release receipt: the passing test (path[::name]); its file digest is bound",
    )
    p.add_argument(
        "--doc",
        metavar="PATH",
        help="resolution receipt for a released documentation file when the linked done task names no test",
    )
    p.add_argument(
        "--purpose",
        choices=("resolution", "preservation"),
        help="release receipt purpose (default resolution)",
    )
    p.add_argument("--json", action="store_true")
    return p


def _build_gate(prog: str) -> argparse.ArgumentParser:
    p = _parser(
        prog, "Fail (exit 5) while a note dated in a release window is still open."
    )
    p.add_argument("skill")
    p.add_argument(
        "--since", metavar="DATE", help="notes dated on/after DATE (YYYY-MM-DD)"
    )
    p.add_argument("--until", metavar="DATE", help="with --since: exclusive upper date")
    p.add_argument(
        "--release",
        metavar="X",
        help="notes from the previous release's date up to release X's date (CHANGELOG)",
    )
    p.add_argument("--json", action="store_true")
    return p


def _build_reopen(prog: str) -> argparse.ArgumentParser:
    p = _parser(prog, "Reopen a closed note on recorded recurrence (C2).")
    p.add_argument("skill")
    p.add_argument("id")
    p.add_argument("--recurrence", required=True)
    p.add_argument("--receipt-id", required=True)
    _identity_options(p)
    p.add_argument("--json", action="store_true")
    return p


def _build_closeout(prog: str) -> argparse.ArgumentParser:
    p = _parser(prog, "Declared versus verified closure report for one skill (C2).")
    p.add_argument("--skill", required=True)
    p.add_argument("--json", action="store_true")
    return p


PARSER_SPECS: dict[str, ParserSpec] = {
    "triage": ParserSpec(_build_triage),
    "verify": ParserSpec(_build_verify),
    "gate": ParserSpec(_build_gate),
    "reopen": ParserSpec(_build_reopen),
    "closeout": ParserSpec(_build_closeout),
}
