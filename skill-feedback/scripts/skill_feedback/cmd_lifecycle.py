"""Lifecycle command handlers: triage, verify, reopen, closeout."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from pathlib import Path

from .inventory import (
    release_window,
    skill_changelog,
)
from .model import (
    STATUSES,
    FeedbackError,
    NotFound,
    UsageError,
    evaluate_transition,
    _new_id,
    _utc_stamp,
    _validate_skill_name,
)
from .privacy import (
    _enforce_qualitative_privacy,
)
from .read_model import (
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


def _triage_decide(
    args: argparse.Namespace,
    *,
    entry: dict,
    prior: dict,
    current_status: str,
    links: dict,
    privacy_findings: list[dict],
    has_passing_receipt: bool,
) -> dict:
    """Decide one disposition against the current status; pure apart from ids.

    Returns ``{"action": "replay", "event_id"}`` for an idempotent replay or
    ``{"action": "apply", "event", "record"}``; raises _TransitionRejected.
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
        raise _TransitionRejected(transition.error or "illegal transition")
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
        for flag, value in (("ID", args.id), ("--status", args.status), ("--note", args.note))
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
    }
    if args.json:
        print(json.dumps(result, indent=2))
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
        raise UsageError("--from FILE takes every id from the file; drop the ID argument")
    items = _load_batch(args.from_file, label="triage batch")
    receipts = _verified_receipt_purposes(args.skill)
    prepared: list[tuple[argparse.Namespace, dict, list[dict]] | None] = []
    results: list[dict] = []
    for index, item in enumerate(items):
        result = {"index": index, "ok": False, "written": False,
                  "id": item.get("id"), "status": item.get("status")}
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
                    raise NotFound(f"unknown feedback id {namespace.id!r} for {args.skill}")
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
                )
            except FeedbackError as exc:
                result["error"] = _batch_error(exc)
                continue
            simulated[namespace.id] = namespace.status
            if decision["action"] == "apply":
                statuses[namespace.id] = decision["record"]
            decisions[index] = decision
            result.update(ok=True, from_status=current, action=decision["action"])
        invalid = any(not result["ok"] for result in results)
        if not invalid and not args.dry_run:
            for path, statuses in sidecars.items():
                _write_json_atomic(path, statuses)

    written = 0
    if not invalid and not args.dry_run:
        for index, decision in enumerate(decisions):
            namespace = prepared[index][0]
            if decision["action"] == "replay":
                results[index].update(written=True, event_id=decision["event_id"])
            else:
                _append_triage_event(decision["event"], bool(namespace.idempotency_key))
                results[index].update(written=True, event_id=decision["event"]["event_id"])
            written += 1
    payload = {
        "version": 1,
        "ok": not invalid,
        "batch": "triage",
        "skill": args.skill,
        "dry_run": bool(args.dry_run),
        "count": len(items),
        "written": written,
        "items": results,
    }
    return _emit_batch(payload, as_json=args.json, label="triage batch")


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
    if getattr(args, "release", None) or getattr(args, "test", None):
        if args.receipt:
            raise UsageError("--receipt and --release/--test are alternatives; pass one")
        if not (args.release and args.test):
            raise UsageError("a release receipt needs both --release X and --test ID")
        receipt, extra = _release_receipt(args)
        return _record_receipt(args, receipt, None, extra)
    if not args.receipt:
        raise UsageError("verify needs --receipt PATH, or --release X --test ID")
    if getattr(args, "purpose", None):
        raise UsageError("--purpose applies to a --release receipt; a receipt file declares it")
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
        "event_id": event["event_id"],
        "event_file": str(event_path),
    }
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        print(f"{args.id}: reopened (superseded {args.receipt_id})")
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
    if bool(args.since) == bool(args.release):
        raise UsageError("gate needs exactly one of --since DATE or --release X")
    for flag, value in (("--since", args.since), ("--until", args.until)):
        if value and not _DATE.fullmatch(value):
            raise UsageError(f"{flag} must be a date YYYY-MM-DD")
    release = None
    if args.release:
        if args.until:
            raise UsageError("--until applies to --since; --release sets its own window")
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
        if passed:
            print(f"gate passed: {len(in_window)} note(s) in {span}, none open")
        else:
            print(f"gate failed: {len(open_ids)} open note(s) in {span}:")
            for feedback_id in open_ids:
                print(f"  {feedback_id}")
            print(f"disposition them with `skill-feedback triage {args.skill} ID ...`")
    return 0 if passed else GATE_EXIT_OPEN
