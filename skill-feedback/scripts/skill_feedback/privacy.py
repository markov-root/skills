"""Privacy-scanning seam for skill-feedback."""

from __future__ import annotations

import contextlib
import functools
import hashlib
import json
import re
from datetime import datetime, timezone

from .model import (
    FeedbackError,
    PrivacyReviewRequired,
    QUALITATIVE_PRIVACY_SCANNER_VERSION,
    _new_id,
    _validate_event,
    _validate_skill_name,
)

__all__: tuple[str, ...] = ()

SECRET_PATTERNS = (
    ("private-key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("bearer-token", re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]{12,}")),
    (
        "jwt",
        re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"),
    ),
    ("openai-style-key", re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b")),
    (
        "github-token",
        re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"),
    ),
    ("aws-access-key", re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b")),
    ("google-api-key", re.compile(r"\bAIza[A-Za-z0-9_-]{30,}\b")),
    (
        "assigned-secret",
        re.compile(
            r"(?i)\b(?:api[_-]?key|access[_-]?token|auth[_-]?token|password|passwd|pwd|secret)"
            r"\s*[:=]\s*[\"']?[^\s,\"']{8,}"
        ),
    ),
)

SENSITIVE_CONTENT_PATTERNS = (
    (
        "email-address",
        re.compile(r"(?i)(?<![\w.+-])[\w.+-]+@(?:[a-z0-9-]+\.)+[a-z]{2,}(?![\w.-])"),
    ),
    (
        "unix-user-home",
        re.compile(r"(?<![\w/])/(?:home|Users)/[^/\s`\"']+"),
    ),
    # No tilde pattern (task 0048): a bare ``~/`` names no account, and on the real
    # note corpus every ``~name/`` was an OpenRouter model alias (``~openai/gpt``),
    # not a home directory. Expanded homes are caught by unix-user-home.
    (
        "windows-user-home",
        re.compile(r"(?i)\b[A-Z]:\\Users\\[^\\\s`\"']+"),
    ),
    (
        # Octets 0-255 only; a version-labelled quad is screened out in _scan_text.
        "ip-address",
        re.compile(
            r"(?<![\w.])(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}"
            r"(?:25[0-5]|2[0-4]\d|1?\d?\d)(?![\w.])"
        ),
    ),
    (
        # A terminal private name only: ``settings.local.json`` is a file name.
        "private-hostname",
        re.compile(
            r"(?i)\b(?:[a-z0-9-]+\.)+(?:home\.lab|internal|local)(?::\d{1,5})?\b"
            r"(?!\.\w)"
        ),
    ),
    (
        # ``git@host:owner/repo`` is a forge service account, as public as a repo
        # URL; any other user@host:path still names an account (task 0048).
        "ssh-user-host",
        re.compile(r"(?i)(?<![\w.-])(?!git@)[\w.-]+@[\w.-]+:[^\s`\"']+"),
    ),
    (
        # A ``--customer:`` CLI flag is not a labelled value (task 0048).
        "labeled-contact-or-person",
        re.compile(
            r"(?i)(?<![\w-])(?:full\s+name|person|patient|client|customer|employee|"
            r"phone|mobile|telephone|street\s+address|postal\s+address|passport|"
            r"national\s+id|social\s+security)\s*[:=]\s*\S+"
        ),
    ),
    (
        "url-query",
        re.compile(r"(?i)\bhttps?://[^\s`\"'?]+\?[^\s`\"']+"),
    ),
)


def _iter_string_fields(value: object, path: str = "$"):
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield from _iter_string_fields(item, f"{path}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            yield from _iter_string_fields(item, f"{path}[{index}]")


def _scoped(pattern: re.Pattern) -> str:
    """Rewrite a leading global ``(?i)`` as a scoped group so patterns can be joined."""
    source = pattern.pattern
    if source.startswith("(?i)"):
        return f"(?i:{source[4:]})"
    return f"(?:{source})"


# One alternation answers "does any secret pattern match?" in a single pass; the
# per-kind patterns above remain the authority for which kind matched.
_ANY_SECRET = re.compile("|".join(_scoped(pattern) for _, pattern in SECRET_PATTERNS))


# Every SECRET_PATTERNS alternative contains one of these literals (compared
# lower-case). Keep this list in step with SECRET_PATTERNS; a privacy test
# asserts each pattern's own fixture passes the keyword gate.
_SECRET_KEYWORDS = (
    "private key-----",
    "bearer",
    "eyj",
    "sk-",
    "ghp_",
    "gho_",
    "ghu_",
    "ghs_",
    "ghr_",
    "github_pat_",
    "akia",
    "asia",
    "aiza",
    "api",
    "access",
    "auth",
    "password",
    "passwd",
    "pwd",
    "secret",
)


def _has_secret_string(value: object) -> bool:
    """Path-free pre-check: most events hold no secret, so skip building paths.

    A keyword gate, not a regex: Python's ``re`` cannot skip ahead on a pattern
    that starts with ``\\b``, so eight searches per string field dominated doctor.
    Any secret match needs one of _SECRET_KEYWORDS in ASCII text; non-ASCII text
    (where ``(?i)`` also folds letters such as U+017F to ASCII) always takes the
    exact per-field walk. False positives only cost that walk.
    """
    leaves: list[str] = []
    stack = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            leaves.append(item)
        elif isinstance(item, dict):
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
    text = "\x00".join(leaves)
    if not text.isascii():
        return True
    lowered = text.lower()
    return any(keyword in lowered for keyword in _SECRET_KEYWORDS)


def _likely_secret_fields(value: object) -> list[str]:
    if not _has_secret_string(value):
        return []
    findings = []
    for path, text in _iter_string_fields(value):
        if _ANY_SECRET.search(text):
            findings.append(path)
    return sorted(set(findings))


#: Task 0073: while set (see :func:`known_clean_texts`), a key set of texts that
#: already scanned clean; a hit skips the scan. Duck-typed (``key``/``in``/``keep``)
#: so this module stays free of package imports beyond ``model``.
_KNOWN_CLEAN_TEXTS = None


@contextlib.contextmanager
def known_clean_texts(keys):
    """Let :func:`_text_privacy_findings` consult and extend *keys* (None: no-op).

    The scan is a pure function of the text and this module's patterns, so a text
    that scanned clean once scans clean again; only clean results are remembered.
    """
    global _KNOWN_CLEAN_TEXTS
    previous = _KNOWN_CLEAN_TEXTS
    _KNOWN_CLEAN_TEXTS = keys
    try:
        yield
    finally:
        _KNOWN_CLEAN_TEXTS = previous


def _text_privacy_findings(text: str) -> list[dict]:
    """Return content-free privacy findings for a qualitative text value.

    Each finding names the pattern (``kind``), its ``severity``, and where it
    starts: 1-based ``line`` and ``column``. The matched text is never included.
    """
    keys = _KNOWN_CLEAN_TEXTS
    if keys is None:
        return [dict(finding) for finding in _scan_text(text)]
    key = keys.key(text)
    if key in keys:
        keys.keep(key)
        return []
    findings = [dict(finding) for finding in _scan_text(text)]
    if not findings:
        keys.keep(key)
    return findings


_VERSION_LABEL = re.compile(r"(?i)\b(?:version|ver|release|rev|v)\.?\s*$")


def _skip_match(kind: str, text: str, match: re.Match) -> bool:
    """Context screens a single regex cannot express (task 0048)."""
    if kind == "ip-address":
        # "version 1.2.3.4" / "v. 10.0.0.1" label a version, not an address.
        return bool(
            _VERSION_LABEL.search(text, max(0, match.start() - 12), match.start())
        )
    if kind == "email-address":
        # ``git@github.com:owner/repo`` is an scp-style forge remote.
        return match.group().lower().startswith("git@") and text.startswith(
            ":", match.end()
        )
    return False


@functools.lru_cache(maxsize=8192)
def _scan_text(text: str) -> tuple[tuple[tuple[str, object], ...], ...]:
    """Scan once per distinct text per process (task 0044).

    A read-only command rescans the same note body several times (parse, reconcile,
    audit); the scan is pure, so cache it and hand callers fresh dicts.
    """
    findings = []
    seen = set()
    for severity, patterns in (
        ("block", SECRET_PATTERNS),
        ("review", SENSITIVE_CONTENT_PATTERNS),
    ):
        for kind, pattern in patterns:
            for match in pattern.finditer(text):
                key = (severity, kind, match.start())
                if key in seen or _skip_match(kind, text, match):
                    continue
                seen.add(key)
                line_start = text.rfind("\n", 0, match.start()) + 1
                findings.append(
                    {
                        "severity": severity,
                        "kind": kind,
                        "line": text.count("\n", 0, match.start()) + 1,
                        "column": match.start() - line_start + 1,
                    }
                )
    return tuple(
        tuple(item.items())
        for item in sorted(
            findings,
            key=lambda item: (
                item["line"],
                item["severity"],
                item["kind"],
                item["column"],
            ),
        )
    )


def _privacy_finding_summary(findings: list[dict]) -> str:
    grouped: dict[str, set[tuple[int, int]]] = {}
    for finding in findings:
        grouped.setdefault(finding["kind"], set()).add(
            (finding["line"], finding.get("column", 1))
        )
    return ", ".join(
        f"{kind} at line:column "
        + ", ".join(f"{line}:{column}" for line, column in sorted(places))
        for kind, places in sorted(grouped.items())
    )


def _privacy_findings_sha256(findings: list[dict]) -> str:
    # Hash the v1 finding shape (severity, kind, line in v1 order). The column
    # added by task 0048 is presentational, so existing review bindings stay valid.
    legacy = sorted(
        (
            {"severity": item["severity"], "kind": item["kind"], "line": item["line"]}
            for item in findings
        ),
        key=lambda item: (item["line"], item["severity"], item["kind"]),
    )
    canonical = {
        "scanner_version": QUALITATIVE_PRIVACY_SCANNER_VERSION,
        "findings": legacy,
    }
    return hashlib.sha256(
        json.dumps(canonical, separators=(",", ":"), sort_keys=True).encode()
    ).hexdigest()


def build_review_request(
    *, skill: str, feedback_id: str, entry_sha256: str, text: str
) -> PrivacyReviewRequest:
    """Build the indivisible content-free tuple requiring operator authority."""
    from .records import PrivacyReviewRequest

    _validate_skill_name(skill)
    if not isinstance(feedback_id, str) or not feedback_id:
        raise FeedbackError("privacy review feedback_id is required")
    if not re.fullmatch(r"[0-9a-f]{64}", entry_sha256):
        raise FeedbackError("privacy review entry_sha256 is invalid")
    findings = _text_privacy_findings(text)
    if any(item["severity"] == "block" for item in findings):
        raise FeedbackError(
            "cannot acknowledge likely secrets; remove or redact the note"
        )
    if not any(item["severity"] == "review" for item in findings):
        raise FeedbackError("feedback entry has no review-required privacy findings")
    return PrivacyReviewRequest(
        skill=skill,
        feedback_id=feedback_id,
        entry_sha256=entry_sha256,
        findings_sha256=_privacy_findings_sha256(findings),
        scanner_version=QUALITATIVE_PRIVACY_SCANNER_VERSION,
    )


def _capability_token(value: object, label: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9._:@/-]{0,127}", value
    ):
        raise PermissionError(f"operator capability {label} is invalid")
    return value


def _capability_expiry(value: object) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None:
        raise PermissionError("operator capability expiry is invalid")
    return value.astimezone(timezone.utc)


def acknowledge_review(
    request: PrivacyReviewRequest,
    *,
    capability_provider=None,
    now: datetime | None = None,
) -> dict:
    """Exchange a trusted one-use operator grant for a sealed review event."""
    authorize = getattr(capability_provider, "authorize", None)
    if not callable(authorize):
        raise PermissionError("operator capability unavailable")
    grant = authorize(request)
    if getattr(grant, "actor_type", None) != "user":
        raise PermissionError("operator capability actor must be user")
    if getattr(grant, "audience", None) != "privacy-review":
        raise PermissionError("operator capability audience is invalid")
    for field in (
        "feedback_id",
        "entry_sha256",
        "findings_sha256",
        "scanner_version",
    ):
        if getattr(grant, field, None) != getattr(request, field):
            raise PermissionError(f"operator capability {field} is not bound")

    issued_at = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    expires_at = _capability_expiry(getattr(grant, "expires_at", None))
    if expires_at <= issued_at:
        raise PermissionError("operator capability has expired")
    subject = _capability_token(getattr(grant, "subject", None), "subject")
    issuer = _capability_token(getattr(grant, "issuer", None), "issuer")
    nonce = _capability_token(getattr(grant, "nonce", None), "nonce")
    occurred_at = issued_at.isoformat().replace("+00:00", "Z")
    expires = expires_at.isoformat().replace("+00:00", "Z")
    event = {
        "schema_version": 2,
        "event_id": _new_id("evt"),
        "event_type": "privacy.review.acknowledged",
        "occurred_at": occurred_at,
        "skill": {"name": request.skill, "version": None},
        "invocation_id": None,
        "session": {"id": None, "harness": None},
        "actor": {"type": "user", "id": subject},
        "source": "explicit_user",
        "task": {"class": None},
        "tags": [],
        "privacy": {"content_included": False, "redacted": False},
        "payload": {
            "feedback_id": request.feedback_id,
            "entry_sha256": request.entry_sha256,
            "findings_sha256": request.findings_sha256,
            "scanner_version": request.scanner_version,
            "capability_nonce": nonce,
            "capability_issuer": issuer,
            "capability_audience": "privacy-review",
            "capability_expires_at": expires,
        },
    }
    _validate_event(event)
    return event


def _stored_privacy_review_matches(
    disposition: dict,
    *,
    entry_sha256: str,
    findings: list[dict],
) -> bool:
    review = disposition.get("privacy_review")
    return (
        isinstance(review, dict)
        and review.get("scanner_version") == QUALITATIVE_PRIVACY_SCANNER_VERSION
        and review.get("entry_sha256") == entry_sha256
        and review.get("findings_sha256") == _privacy_findings_sha256(findings)
    )


def _enforce_qualitative_privacy(
    text: str,
    *,
    reviewed: bool,
    label: str,
) -> list[dict]:
    """Screen qualitative content before persistence without echoing matches."""
    findings = _text_privacy_findings(text)
    blocked = [item for item in findings if item["severity"] == "block"]
    if blocked:
        raise PrivacyReviewRequired(
            f"likely secret detected in {label}: {_privacy_finding_summary(blocked)}; "
            "remove or redact it before recording"
        )
    review = [item for item in findings if item["severity"] == "review"]
    if review and not reviewed:
        raise PrivacyReviewRequired(
            f"privacy review required for {label}: "
            f"{_privacy_finding_summary(review)}; remove/generalize it or rerun with "
            "--privacy-reviewed after confirming the content is appropriate to store"
        )
    return findings
