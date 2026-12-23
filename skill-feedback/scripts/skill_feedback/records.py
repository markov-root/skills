"""Immutable record types of the model (task 0073: split out of ``model``).

``dataclasses`` costs ~15 ms to import and build these classes, and the ``run``
and ``hook`` hot paths never construct one, so ``model`` re-exports them lazily
(PEP 562 ``__getattr__``) instead of defining them at import time.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class MetadataView:
    """Body-free public projection for default list and review reads."""

    id: str
    skill: str
    date: str
    time: str
    kind: str
    status: str
    feature: str | None
    source_summary: str
    integrity: str
    author: str
    session: str | None
    invocation_id: str | None
    signal: str
    source: str | None
    impact: str | None
    outcome: str | None
    privacy_reviewed: bool
    updated: str | None
    delivery: str
    delivery_conflict: bool
    entry_sha256: str
    note_sha256: str
    # Task 0036/0041 follow-through metadata: the linked task reference (normalised),
    # that task's own frontmatter status, and whether the note was acted upon.
    task: str | None = None
    task_status: str | None = None
    task_status_reason: str | None = None
    acted_upon: bool = False
    # Task 0067: the release the note was recorded against, which copy it was
    # read from, an older separate installed copy, and the recording body.
    skill_version: str | None = None
    artifact_copy: str | None = None
    installed_version: str | None = None
    installed_stale: bool | None = None
    recorder: dict | None = None
    # Task 0092 AC-5: links.upstream, privacy-screened before it was stored.
    upstream: str | None = None
    status_conflict: dict | None = None

    def to_dict(self) -> dict:
        """Return the only supported public serialization shape."""
        return {
            "id": self.id,
            "skill": self.skill,
            "date": self.date,
            "time": self.time,
            "kind": self.kind,
            "status": self.status,
            "feature": self.feature,
            "source-summary": self.source_summary,
            "integrity": self.integrity,
            **({"status_conflict": self.status_conflict} if self.status_conflict else {}),
            "author": self.author,
            "session": self.session,
            "invocation_id": self.invocation_id,
            "signal": self.signal,
            "source": self.source,
            "impact": self.impact,
            "outcome": self.outcome,
            "privacy_reviewed": self.privacy_reviewed,
            "updated": self.updated,
            "delivery": self.delivery,
            "delivery_conflict": self.delivery_conflict,
            "entry_sha256": self.entry_sha256,
            "note_sha256": self.note_sha256,
            "task": self.task,
            "task_status": self.task_status,
            **(
                {"task_status_reason": self.task_status_reason}
                if self.task_status_reason is not None
                else {}
            ),
            "acted_upon": self.acted_upon,
            "upstream": self.upstream,
            "skill_version": self.skill_version,
            "artifact_copy": self.artifact_copy,
            "installed_version": self.installed_version,
            "installed_stale": self.installed_stale,
            "recorder": dict(self.recorder)
            if self.recorder
            else {"harness": None, "model": None, "sandbox": None},
        }


@dataclass(frozen=True)
class BodyHandle:
    """Opaque, non-authorizing reference to one immutable body revision."""

    feedback_id: str
    entry_sha256: str


@dataclass(frozen=True)
class ScopedBodyInput:
    """One read-only body made available to an isolation provider."""

    feedback_id: str
    path: str
    body_count: int = 1
    read_only: bool = True


@dataclass(frozen=True)
class BodyInspectionRequest:
    """Fail-closed request contract for an external isolation provider."""

    body_handle: BodyHandle
    scoped_inputs: tuple[ScopedBodyInput, ...]
    read_only: bool = True
    mutation_dispatcher: None = None
    inherited_credentials: tuple[str, ...] = ()
    inherited_fds: tuple[int, ...] = ()
    writable_paths: tuple[str, ...] = ()
    network_allowed: bool = False


@dataclass(frozen=True)
class PromotionAuthorization:
    """Origin-authenticated, TOCTOU-bound promotion grant (AC-7 / R6).

    ``source_sha256`` and ``ledger_head`` pin the exact bytes and ledger the
    authorization was issued against; ``apply_delivery`` re-reads both under the
    notes lock and refuses to promote changed bytes or a moved ledger head. The
    ``block`` is the exact verified record bytes to append — never re-derived
    from whatever happens to be on disk at apply time.
    """

    feedback_id: str
    skill: str
    filename: str
    source_path: str
    destination_dir: str
    outbox_status_path: str
    destination_status_path: str
    delivery_path: str
    source_original: str
    source_sha256: str
    ledger_head: str
    ledger_path: str
    notes_lock_path: str
    block: str
    entry_sha256: str
    note_sha256: str
    origin_event_id: str
    privacy_scanner_version: int
    privacy_review_required: bool
    note_action: str
    status_action: str
    start: int
    end: int
    pending_status: dict | None


@dataclass(frozen=True)
class ObservationAuthority:
    """Immutable provenance derived from one observation ledger event."""

    feedback_id: str
    skill: str
    kind: str
    author: str | None
    actor_type: str
    signal: str
    source: str
    feature: str | None
    impact: str
    outcome: str
    invocation_id: str | None
    session: str | None
    tags: tuple[str, ...]
    note_sha256: str
    body_sha256: str | None
    entry_sha256: str | None
    canonicalization: str | None
    note_file: str
    delivery: str
    event_id: str
    # Task 0092 AC-5: record-time links (only ``upstream``), canonical JSON.
    links_json: str = "{}"


@dataclass(frozen=True)
class DispositionAuthority:
    """Immutable latest disposition derived from the event ledger."""

    feedback_id: str
    status: str
    rationale_sha256: str
    links_json: str
    event_id: str

    @property
    def links(self) -> dict:
        import json

        return json.loads(self.links_json)


@dataclass(frozen=True)
class ReviewAuthority:
    """Immutable privacy-review authority introduced at the AC-6 seam."""

    feedback_id: str
    entry_sha256: str
    findings_sha256: str
    scanner_version: int
    event_id: str


@dataclass(frozen=True)
class PrivacyReviewRequest:
    """Content-free tuple that an operator capability must authorize."""

    skill: str
    feedback_id: str
    entry_sha256: str
    findings_sha256: str
    scanner_version: int


@dataclass(frozen=True)
class TransitionResult:
    allowed: bool
    error: str | None = None
