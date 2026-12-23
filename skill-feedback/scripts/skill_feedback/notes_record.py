"""The note write path: `record`, its shortcuts and `--from FILE` batches
(task 0088 split from cmd_notes).

Validates a note and its evidence, then appends the note and its
observation.recorded event under one notes-lock hold (task 0046)."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

from .cmd_common import (
    _batch_error,
    _build_event,
    _emit_batch,
    _load_batch,
    _recorder,
    _stored_session_id,
)
from .inventory import (
    resolve_skill_version,
)
from .model import (
    ACTOR_TYPES,
    FEATURE_NAME_PATTERN,
    IMPACTS,
    KINDS,
    OUTCOMES,
    SIGNALS,
    SOURCES,
    FeedbackError,
    UsageError,
    _body_sha256,
    _default_signal,
    _default_status,
    _entry_sha256,
    _new_id,
    _now,
    _safe_header_value,
    _upstream_value,
    canonical_source,
)
from .notes_delivery import (
    _note_target_opt_in,
    _resolve_write_target,
    _skill_relative_note_location,
)
from .notes_evidence import (
    LAST_INVOCATION_HANDLE,
    _resolve_evidence_reference,
    _resolve_invocation_link,
    _resolve_last_invocation,
    _test_reference_roots,
)
from .observation import (
    STRUCTURE_VERSION,
    UNKNOWN,
    lint,
    missing_fields,
    missing_fields_message,
    parse_level,
    render_body,
)
from .privacy import (
    _enforce_qualitative_privacy,
)
from .storage import (
    _append_event,
    _file_lock,
    _notes_lock_path,
    _read_events,
    _scan_events,
)


def _read_note(value: str | None) -> str:
    if value and value != "-":
        if value.strip():
            return value
    if value == "-" or not sys.stdin.isatty():
        text = sys.stdin.read()
        if text.strip():
            return text
    raise FeedbackError("no note given: pass it as an argument, as '-', or via stdin")


STRUCTURED_FIELDS = (
    "evidence_text",
    "property",
    "guard",
    "fix",
    "outcome_wanted",
    "beneficiary",
)


class ObservationRejected(UsageError):
    """A structured observation is missing a field or reads as formulaic; nothing written."""

    code = "observation_rejected"


def _same_session_note_texts(path: Path, session: str | None, kind: str) -> list[str]:
    """Bodies of earlier same-kind notes in today's file with the same session pseudonym."""
    if not session or not path.exists():
        return []
    texts = []
    blocks = path.read_text(encoding="utf-8").split("\n### ")[1:]
    for block in blocks:
        header, _, body = block.partition("\n\n")
        parts = header.split(" · ")
        if f"session={session}" in parts and len(parts) > 1 and parts[1] == kind:
            texts.append(body.strip())
    return texts


def _earlier_rating(skill: str, session: str | None) -> dict | None:
    if not session:
        return None
    matches = _scan_events(
        session,
        lambda event: (
            event.get("event_type") == "observation.recorded"
            and (event.get("payload") or {}).get("kind") == "rating"
            and (event.get("skill") or {}).get("name") == skill
            and (event.get("session") or {}).get("id") == session
        ),
    )
    return matches[-1] if matches else None


def _rating_signal(level) -> str:
    if level is None or level.code == 0:
        return "mixed"
    return "positive" if level.code > 0 else "negative"


def cmd_record(args: argparse.Namespace) -> int:
    if getattr(args, "from_file", None):
        return _cmd_record_batch(args)
    if not args.skill:
        raise UsageError("record needs SKILL and a note (or --from FILE)")
    if getattr(args, "dry_run", False):
        raise UsageError("--dry-run applies only to a --from FILE batch")
    plan = _prepare_record(args)
    event_path = _commit_record(plan)
    _announce_attached_invocation(plan)
    if args.json:
        print(json.dumps(_record_result(plan, event_path)))
    else:
        pending = plan["delivery"] == "pending"
        suffix = f" (pending delivery to {plan['intended']})" if pending else ""
        print(f"recorded {args.kind} for {args.skill} -> {plan['path']}{suffix}")
        # Task 0026 AC-3: a visible receipt (stable id, delivery, owner's view).
        print(
            f"id={plan['feedback_id']} delivery={plan['delivery']} "
            f"owner_view=skill-feedback review {args.skill} --open"
        )
    return 0


def _read_batch_note(value: str | None) -> str:
    """A batch item's note: inline text only (stdin may carry the batch file)."""
    if value and value != "-" and value.strip():
        return value
    raise UsageError('no note given: a batch item needs a non-empty "note" string')


def _prepare_record(
    args: argparse.Namespace,
    *,
    batch_earlier_texts: tuple[str, ...] = (),
    batch: bool = False,
) -> dict:
    """Validate one note and build everything its write needs, writing nothing.

    The single and the batch (``--from``) record paths share this, so a batch item
    passes exactly the schema, privacy screen, and structured-note rules a single
    record does (task 0065).
    """
    read_note = _read_batch_note if batch else _read_note
    fields = {name: getattr(args, name, None) for name in STRUCTURED_FIELDS}
    level_arg = getattr(args, "level", None)
    features = [
        item.strip()
        for item in (getattr(args, "features", None) or "").split(",")
        if item.strip()
    ]
    structured = (
        args.kind in ("preserve", "rating")
        or level_arg is not None
        or bool(features)
        or any((value or "").strip() for value in fields.values())
    )
    level = (
        parse_level(level_arg)
        if (args.kind == "rating" or level_arg is not None)
        else None
    )
    diagnostics: list[dict] = []
    if structured:
        missing = missing_fields(args.kind, fields)
        if missing:
            raise ObservationRejected(missing_fields_message(args.kind, missing))
        # A structured note may carry all of its content in the labelled fields.
        note_text = read_note(args.note) if args.note == "-" else (args.note or "")
        note = render_body(note_text, fields)
    else:
        note = read_note(args.note)
        if args.kind == "praise":
            diagnostics.append(
                {
                    "code": "praise_unstructured",
                    "severity": "warning",
                    "message": "praise is the legacy kind; record what must survive with "
                    "`preserve --property --guard --what-happened`, or rate the "
                    "capability with `rate --level` (see `skill-feedback scale`)",
                }
            )
    privacy_findings = _enforce_qualitative_privacy(
        note,
        reviewed=args.privacy_reviewed,
        label="qualitative feedback note",
    )
    # Task 0092 AC-5: an upstream reference is screened like every link field.
    upstream = _upstream_value(getattr(args, "upstream", None))
    record_links = {"upstream": upstream} if upstream else {}
    if record_links:
        privacy_findings = privacy_findings + _enforce_qualitative_privacy(
            json.dumps(record_links, sort_keys=True),
            reviewed=args.privacy_reviewed,
            label="qualitative note links",
        )
    now = _now()
    target, delivery, intended, target_reason = _resolve_write_target(
        args.skill, args.dir, _note_target_opt_in(args)
    )

    author = _safe_header_value(
        "author", args.by or os.environ.get("SKILL_FEEDBACK_BY", "agent")
    )
    session = _safe_header_value("session", _stored_session_id(args.session))
    signal = args.signal or (
        _rating_signal(level) if args.kind == "rating" else _default_signal(args.kind)
    )
    status = _default_status(args.kind)
    if args.kind == "rating" and not args.feature and features:
        args.feature = features[0]
    feature = _safe_header_value("feature", args.feature)
    for item in features:
        if not FEATURE_NAME_PATTERN.fullmatch(item):
            raise UsageError(
                f"feature name {item!r} must match the manifest feature-name rule "
                "(lowercase a-z, 0-9, '.', '_', '-'; starts with a letter or digit; "
                "at most 64 characters)"
            )
    supersedes = None
    if args.kind == "rating":
        earlier = _earlier_rating(args.skill, session)
        if earlier is not None:
            earlier_id = earlier["payload"]["feedback_id"]
            if not getattr(args, "supersede", False):
                raise ObservationRejected(
                    f"{args.skill} already has a rating this session ({earlier_id}); "
                    "pass --supersede to replace it"
                )
            supersedes = earlier_id
    lint_findings = lint(
        note,
        capability=args.skill,
        feature=args.feature,
        earlier_texts=()
        if supersedes
        else (
            *_same_session_note_texts(
                target / f"{now:%Y-%m-%d}.md", session, args.kind
            ),
            *batch_earlier_texts,
        ),
    )
    if lint_findings and structured:
        raise ObservationRejected(
            "observation reads as formulaic or unspecific: "
            + "; ".join(f"{item['code']}: {item['message']}" for item in lint_findings)
        )
    for item in lint_findings:
        diagnostics.append({**item, "severity": "warning"})
    for item in diagnostics:
        print(f"skill-feedback: warning: {item['message']}", file=sys.stderr)
    raw_invocation = _safe_header_value("invocation", args.invocation)
    if raw_invocation == LAST_INVOCATION_HANDLE:
        raw_invocation, last_diagnostic = _resolve_last_invocation(args.skill, session)
        diagnostics.append(last_diagnostic)
        if last_diagnostic["severity"] == "warning":
            print(
                f"skill-feedback: warning: {last_diagnostic['message']}",
                file=sys.stderr,
            )
    # C3 (ADR 0020 D2): link only through an explicitly propagated handle that
    # resolves to exactly one invocation.started; absent/invalid/ambiguous stays
    # unlinked with a visible diagnostic. Linkage is never inferred.
    invocation, invocation_link_diagnostic = _resolve_invocation_link(raw_invocation)
    if invocation_link_diagnostic:
        print(f"skill-feedback: {invocation_link_diagnostic}", file=sys.stderr)
        diagnostics = [
            item for item in diagnostics if item["code"] != "invocation_attached"
        ]
    tags = []
    for tag in args.tag or []:
        safe_tag = _safe_header_value("tag", tag)
        if "," in safe_tag:
            raise FeedbackError("tag cannot contain a comma")
        tags.append(safe_tag)
    # Task 0067: an absent --skill-version is read from the SKILL.md the CLI
    # resolves for the skill, with the copy it came from; the recorder fields come
    # only from explicit variables. Nothing here is guessed.
    skill_version = args.skill_version
    version_capture = {
        "origin": "explicit" if skill_version else "auto",
        "copy": None,
        "installed_version": None,
        "installed_stale": None,
    }
    if not skill_version:
        resolved = resolve_skill_version(args.skill)
        skill_version = resolved["version"]
        version_capture.update(
            copy=resolved["copy"],
            installed_version=resolved["installed_version"],
            installed_stale=resolved["installed_stale"],
        )
        if skill_version is None:
            version_capture["origin"] = None
    recorder = _recorder(args.harness)
    privacy_findings.extend(
        _enforce_qualitative_privacy(
            json.dumps(
                {
                    "author": author,
                    "feature": feature,
                    "invocation": invocation,
                    "tags": tags,
                    "evidence": args.evidence or [],
                    "skill_version": skill_version,
                    "task_class": args.task_class,
                    "recorder": recorder,
                },
                sort_keys=True,
            ),
            reviewed=args.privacy_reviewed,
            label="qualitative feedback metadata",
        )
    )

    path = target / f"{now:%Y-%m-%d}.md"
    meta = [f"{now:%H:%M}", args.kind, author]
    feedback_id = _new_id("fb")
    meta.append(f"id={feedback_id}")
    if session:
        meta.append(f"session={session}")
    if tags:
        meta.append("tags=" + ",".join(tags))
    for key, value in (
        ("feature", feature),
        ("invocation", invocation),
        ("signal", signal),
        ("source", args.source),
        ("impact", args.impact),
        ("outcome", args.outcome),
        ("version", skill_version),
        ("copy", version_capture["copy"]),
        ("installed-version", version_capture["installed_version"]),
        ("harness", recorder["harness"]),
        ("model", recorder["model"]),
        ("sandbox", recorder["sandbox"]),
    ):
        if value:
            meta.append(f"{key}={_safe_header_value(key, value)}")
    if structured:
        meta.append(f"structure={STRUCTURE_VERSION}")
        if args.kind == "rating" or level_arg is not None:
            meta.append(f"level={level.slug if level else UNKNOWN}")
        if features:
            meta.append("features=" + ",".join(features))
        if supersedes:
            meta.append(f"supersedes={supersedes}")

    header = " · ".join(meta)
    body_sha256 = _body_sha256(note)
    entry_sha256 = _entry_sha256(header, note)

    # C4 (ADR 0021 D2): verify each typed evidence reference at record time and
    # store a content-free receipt alongside the preserved raw references. The
    # ledger read and CWD are resolved once for the whole reference list.
    evidence_references = args.evidence or []
    if evidence_references:
        ledger_events = _read_events()
        resolver_cwd = Path.cwd()
        # Task 0070: test: nodes resolve from the skill's project root, not cwd.
        test_roots = _test_reference_roots(intended)
        evidence_verification = [
            _resolve_evidence_reference(
                reference,
                events=ledger_events,
                cwd=resolver_cwd,
                test_roots=test_roots,
            )
            for reference in evidence_references
        ]
    else:
        evidence_verification = []

    event = _build_event(
        event_type="observation.recorded",
        skill=args.skill,
        skill_version=skill_version,
        invocation_id=invocation,
        session=session,
        harness=args.harness,
        actor_type=args.actor,
        actor_id=author,
        source=args.source,
        task_class=args.task_class,
        tags=tags,
        payload={
            "feedback_id": feedback_id,
            "kind": args.kind,
            "signal": signal,
            "feature": feature,
            "impact": args.impact,
            "outcome": args.outcome,
            "evidence": args.evidence or [],
            "evidence_verification": evidence_verification,
            "note_sha256": hashlib.sha256(note.encode()).hexdigest(),
            "note_digest": {
                "algorithm": "sha256",
                "canonicalization": "body-v1",
                "sha256": body_sha256,
            },
            "canonicalization": "body-v1",
            "entry_sha256": entry_sha256,
            "record_sha256": entry_sha256,
            "note_file": _skill_relative_note_location(
                args.skill, target, path, delivery
            ),
            "delivery": delivery,
            **({"links": record_links} if record_links else {}),
            **(
                {
                    "structure_version": STRUCTURE_VERSION,
                    "utility": (
                        {
                            "level": level.slug if level else UNKNOWN,
                            "code": level.code if level else None,
                        }
                        if (args.kind == "rating" or level_arg is not None)
                        else None
                    ),
                    "features": features,
                    "fields_present": sorted(
                        name
                        for name in STRUCTURED_FIELDS
                        if (fields.get(name) or "").strip()
                    ),
                    "supersedes": supersedes,
                }
                if structured
                else {}
            ),
            "lint": sorted({item["code"] for item in lint_findings}),
            "skill_version_capture": version_capture,
            "recorder": recorder,
        },
    )
    return {
        "args": args,
        "event": event,
        "header": header,
        "note": note,
        "now": now,
        "path": path,
        "target": target,
        "delivery": delivery,
        "target_reason": target_reason,
        "intended": intended,
        "feedback_id": feedback_id,
        "signal": signal,
        "status": status,
        "privacy_findings": privacy_findings,
        "structured": structured,
        "level": level,
        "level_arg": level_arg,
        "supersedes": supersedes,
        "invocation": invocation,
        "diagnostics": diagnostics,
        "skill_version": skill_version,
        "version_capture": version_capture,
        "recorder": recorder,
    }


def _separator_before_block(path: Path, size: int) -> str:
    """The newlines that leave exactly one blank line before an appended block."""
    if size == 0:
        return ""
    with path.open("rb") as handle:
        handle.seek(max(0, size - 2))
        tail = handle.read(2)
    if tail.endswith(b"\n\n") or (size == 1 and tail == b"\n"):
        return ""
    return "\n" if tail.endswith(b"\n") else "\n\n"


def _commit_record(plan: dict) -> Path:
    """Write one prepared note and its ledger event atomically (task 0046)."""
    args, path, now = plan["args"], plan["path"], plan["now"]
    plan["target"].mkdir(parents=True, exist_ok=True)
    # Task 0070: a block ends with exactly one newline and is preceded by one
    # blank line, so the file always ends in a single newline (Prettier-clean).
    # The note's own trailing newlines are folded into that one newline; the
    # ledger still hashes the note exactly as given.
    body = plan["note"].rstrip("\n")
    block = f"### {plan['header']}\n\n{body}\n"
    # Task 0046: the note bytes and the observation.recorded event land inside
    # one notes-lock hold (notes lock -> event lock is the only nesting order
    # in the codebase). If the ledger append fails, the just-written block is
    # rolled back so the failure leaves neither half of the pair — no
    # note_event_orphan can be created by record.
    with _file_lock(_notes_lock_path(), private=True):
        new_file = not path.exists()
        prior_size = None if new_file else path.stat().st_size
        separator = "" if new_file else _separator_before_block(path, prior_size)
        with path.open("a", encoding="utf-8") as handle:
            if new_file:
                handle.write(f"# Feedback — {args.skill} — {now:%Y-%m-%d}\n\n")
                handle.write(
                    "<!-- Agent observations. Triage actionable problems and preserve "
                    "proven useful behavior. -->\n\n"
                )
            handle.write(separator + block)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            event_path = _append_event(plan["event"])
        except BaseException:
            # Restore the file to its prior bytes (or remove it entirely when
            # this record created it) under the held notes lock, then re-raise.
            with path.open("r+b") as rollback:
                rollback.truncate(prior_size if prior_size is not None else 0)
                rollback.flush()
                os.fsync(rollback.fileno())
            if new_file:
                path.unlink()
            raise
    return event_path


def _announce_attached_invocation(plan: dict) -> None:
    """Task 0038: say so when `--invocation last` attached a call (after the write)."""
    for item in plan["diagnostics"]:
        if item["code"] == "invocation_attached":
            print(f"skill-feedback: {item['message']}", file=sys.stderr)


def _record_result(plan: dict, event_path: Path | None) -> dict:
    args, level = plan["args"], plan["level"]
    rated = args.kind == "rating" or plan["level_arg"] is not None
    return {
        "version": 1,
        "ok": True,
        "id": plan["feedback_id"],
        "skill": args.skill,
        "file": str(plan["path"]),
        "kind": args.kind,
        "signal": plan["signal"],
        "status": plan["status"],
        "delivery": plan["delivery"],
        "target_reason": plan["target_reason"],
        "intended_directory": str(plan["intended"]),
        "event_id": plan["event"]["event_id"],
        "event_file": str(event_path) if event_path is not None else None,
        "privacy": {
            "reviewed": False,
            "finding_kinds": sorted(
                {item["kind"] for item in plan["privacy_findings"]}
            ),
        },
        "structured": plan["structured"],
        "level": (level.slug if level else UNKNOWN) if rated else None,
        "supersedes": plan["supersedes"],
        "invocation": plan["invocation"],
        "skill_version": plan["skill_version"],
        "skill_version_capture": plan["version_capture"],
        "recorder": plan["recorder"],
        "diagnostics": plan["diagnostics"],
    }


# ---- task 0065: batch record from a proposal file ---------------------------

_BATCH_ALIASES = {"what_happened": "evidence_text", "tags": "tag"}


_BATCH_CHOICES = {
    "kind": KINDS,
    "signal": SIGNALS,
    "impact": IMPACTS,
    "outcome": OUTCOMES,
    "actor": ACTOR_TYPES,
    "source": SOURCES,
}


_BATCH_STRINGS = frozenset(
    {
        "skill",
        "note",
        "kind",
        "feature",
        "invocation",
        "signal",
        "impact",
        "outcome",
        "evidence_text",
        "level",
        "property",
        "guard",
        "fix",
        "outcome_wanted",
        "beneficiary",
        "by",
        "session",
        "harness",
        "actor",
        "source",
        "skill_version",
        "task_class",
        "dir",
        "upstream",
    }
)


_BATCH_LISTS = frozenset({"evidence", "tag"})


_BATCH_BOOLS = frozenset({"privacy_reviewed", "supersede"})


def _record_item_namespace(args: argparse.Namespace, item: dict) -> argparse.Namespace:
    """One batch item as record arguments; CLI flags are the defaults."""
    values = {
        key: value
        for key, value in vars(args).items()
        if key not in ("from_file", "dry_run", "json", "note")
    }
    values["note"] = None
    for raw_key, value in item.items():
        key = _BATCH_ALIASES.get(raw_key, raw_key)
        if key in _BATCH_STRINGS:
            if value is not None and not isinstance(value, str):
                raise UsageError(f"{raw_key!r} must be a string")
        elif key in _BATCH_LISTS:
            if isinstance(value, str):
                value = [value]
            if not isinstance(value, list) or not all(
                isinstance(v, str) for v in value
            ):
                raise UsageError(f"{raw_key!r} must be a string or a list of strings")
        elif key in _BATCH_BOOLS:
            if not isinstance(value, bool):
                raise UsageError(f"{raw_key!r} must be true or false")
        elif key == "features":
            if isinstance(value, list) and all(isinstance(v, str) for v in value):
                value = ",".join(value)
            elif value is not None and not isinstance(value, str):
                raise UsageError("'features' must be a string or a list of strings")
        else:
            raise UsageError(f"unknown batch record field {raw_key!r}")
        if key == "source" and isinstance(value, str):
            value = canonical_source(value)
        choices = _BATCH_CHOICES.get(key)
        if choices and value is not None and value not in choices:
            raise UsageError(f"{raw_key!r} must be one of: {', '.join(choices)}")
        values[key] = value
    if not values.get("skill"):
        raise UsageError(
            'a batch item needs "skill" (or pass SKILL on the command line)'
        )
    values["json"] = False
    values["from_file"] = None
    return argparse.Namespace(**values)


def _cmd_record_batch(args: argparse.Namespace) -> int:
    """Validate every item, then write all of them, or write none (task 0065)."""
    if args.note:
        raise UsageError(
            "--from FILE takes every note from the file; drop the NOTE argument"
        )
    items = _load_batch(args.from_file, label="record batch")
    plans: list[dict | None] = []
    results: list[dict] = []
    earlier: dict[tuple, list[str]] = {}
    rated: set[tuple] = set()
    for index, item in enumerate(items):
        result = {
            "index": index,
            "ok": False,
            "written": False,
            "skill": item.get("skill") or args.skill,
            "kind": item.get("kind"),
        }
        try:
            namespace = _record_item_namespace(args, item)
            result.update(skill=namespace.skill, kind=namespace.kind)
            session = _stored_session_id(namespace.session)
            if (
                namespace.kind == "rating"
                and session
                and (namespace.skill, session) in rated
            ):
                raise ObservationRejected(
                    f"this batch already rates {namespace.skill} for this session"
                )
            key = (namespace.skill, session, namespace.kind)
            plan = _prepare_record(
                namespace, batch_earlier_texts=tuple(earlier.get(key, ())), batch=True
            )
        except FeedbackError as exc:
            result["error"] = _batch_error(exc)
            plans.append(None)
            results.append(result)
            continue
        earlier.setdefault(key, []).append(plan["note"])
        if namespace.kind == "rating" and session:
            rated.add((namespace.skill, session))
        result.update(
            ok=True,
            id=plan["feedback_id"],
            status=plan["status"],
            delivery=plan["delivery"],
            invocation=plan["invocation"],
        )
        plans.append(plan)
        results.append(result)
    invalid = any(not result["ok"] for result in results)
    written = 0
    if not invalid and not args.dry_run:
        for plan, result in zip(plans, results):
            try:
                event_path = _commit_record(plan)
            except (FeedbackError, OSError) as exc:
                error = (
                    exc if isinstance(exc, FeedbackError) else FeedbackError(str(exc))
                )
                result.update(ok=False, error=_batch_error(error))
                break
            written += 1
            _announce_attached_invocation(plan)
            result.update(
                written=True,
                file=str(plan["path"]),
                event_id=plan["event"]["event_id"],
                event_file=str(event_path),
            )
    payload = {
        "version": 1,
        "ok": not invalid and (args.dry_run or written == len(items)),
        "batch": "record",
        "dry_run": bool(args.dry_run),
        "count": len(items),
        "written": written,
        "items": results,
    }
    return _emit_batch(payload, as_json=args.json, label="record batch")
