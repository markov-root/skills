"""Privacy-safe value objects shared by repository-inspection layers."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from .dependencies import DependencyEvidence

HIGH_RISK_NAMES = {
    ".env",
    ".netrc",
    ".npmrc",
    ".pypirc",
    "credentials",
    "credentials.json",
    "secrets.json",
    "service-account.json",
}
HIGH_RISK_SUFFIXES = {
    ".bak",
    ".backup",
    ".db",
    ".dump",
    ".kdbx",
    ".key",
    ".p12",
    ".pem",
    ".pfx",
    ".sqlite",
    ".sqlite3",
}
MEDIA_SUFFIXES = {".gif", ".heic", ".jpeg", ".jpg", ".png", ".tif", ".tiff", ".webp"}
METADATA_FIELDS = {
    "Author",
    "Creator",
    "GPSLatitude",
    "GPSLongitude",
    "OwnerName",
    "SerialNumber",
}
EMAIL_RE = re.compile(
    r"(?<![A-Za-z0-9._%+-])([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})(?![A-Za-z0-9.-])"
)
# Not preceded by a word character or dot and not followed by a further dotted number, so a
# version string such as 1.10.0.0.1 or v10.2.3.4 is not an address. RFC 1918 plus CGNAT
# 100.64.0.0/10 (RFC 6598); octets are range-checked by `private_ipv4_matches`.
PRIVATE_IPV4_RE = re.compile(
    r"(?<![\w.])(?:10(?:\.\d{1,3}){3}|192\.168(?:\.\d{1,3}){2}|"
    r"172\.(?:1[6-9]|2\d|3[01])(?:\.\d{1,3}){2}|"
    r"100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])(?:\.\d{1,3}){2})(?!\.?\d)"
)
# IPv6 unique local addresses, fc00::/7 (RFC 4193).
PRIVATE_IPV6_RE = re.compile(
    r"(?<![0-9A-Fa-f:])f[cd][0-9a-f]{2}:[0-9a-f]{0,4}:[0-9a-f:]*(?![0-9A-Fa-f:])",
    re.IGNORECASE,
)
# File extensions that follow an `@` in asset names such as icon@2x.png, not mail domains.
NON_MAIL_SUFFIXES = frozenset(
    {"png", "jpg", "jpeg", "gif", "svg", "webp", "avif", "ico", "bmp", "tif", "tiff", "pdf"}
)
INTERNAL_HOST_RE = re.compile(
    r"(?<![A-Za-z0-9._-])(?:[A-Za-z0-9-]+\.)+(?:home\.arpa|home\.lab|internal|lan|local)"
    r"(?![A-Za-z0-9._-])",
    re.IGNORECASE,
)
HOME_PATH_RE = re.compile(
    r"(?:/home/[A-Za-z0-9._-]+|/Users/[A-Za-z0-9._-]+|[A-Za-z]:\\Users\\[A-Za-z0-9._-]+)"
)


def email_candidates(text: str) -> list[str]:
    """Email-address candidates, without asset names (icon@2x.png) or scp-style Git remotes."""
    values: list[str] = []
    for match in EMAIL_RE.finditer(text):
        value = match.group(1)
        if value.rsplit(".", 1)[-1].casefold() in NON_MAIL_SUFFIXES:
            continue
        if text[match.end(1) : match.end(1) + 1] == ":":
            continue
        values.append(value)
    return values


def private_ipv4_matches(text: str) -> list[str]:
    """Private and shared (CGNAT) IPv4 addresses whose octets are all in range."""
    return [
        match.group(0)
        for match in PRIVATE_IPV4_RE.finditer(text)
        if all(int(octet) <= 255 for octet in match.group(0).split("."))
    ]


def private_address_matches(text: str) -> list[str]:
    return [*private_ipv4_matches(text), *(m.group(0) for m in PRIVATE_IPV6_RE.finditer(text))]


@dataclass(frozen=True)
class ActiveFinding:
    id: str
    domain: str
    severity: str
    message: str
    fingerprint: str
    source: str
    path: str | None = None
    line: int | None = None
    advisory: str | None = None
    package: str | None = None
    version: str | None = None


@dataclass(frozen=True)
class ToolEvidence:
    name: str
    state: str
    executable: str | None
    executable_sha256: str | None
    version: str | None
    network: str


@dataclass(frozen=True)
class InspectionLayer:
    name: str
    domain: str
    status: str
    required: bool
    scope: tuple[str, ...]
    findings: tuple[ActiveFinding, ...]
    tool: ToolEvidence | None
    duration_ms: int
    truncated: bool = False
    reason: str = ""
    limitations: tuple[str, ...] = ()
    dependency_evidence: tuple[DependencyEvidence, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        value = asdict(self)
        value["scope"] = list(self.scope)
        value["findings"] = [asdict(item) for item in self.findings]
        value["limitations"] = list(self.limitations)
        value.pop("dependency_evidence")
        return value


def scanner_config_disclosure(root: Path, names: tuple[str, ...], tool: str) -> tuple[str, ...]:
    """A limitation naming repository-local scanner configuration that can suppress findings."""
    present = tuple(name for name in names if (root / name).is_file())
    if not present:
        return ()
    message = (
        f"Repository-local {tool} configuration was applied and can allowlist or suppress "
        f"findings: {', '.join(present)}."
    )
    return (message,)


def fingerprint(category: str, path: str | None, value: str) -> str:
    material = "\0".join((category, path or "", value)).encode("utf-8", "surrogatepass")
    return hashlib.sha256(material).hexdigest()


def bounded_text(value: bytes | str, limit: int = 500) -> str:
    text = value.decode("utf-8", "replace") if isinstance(value, bytes) else value
    return text.strip().replace("\x00", "")[:limit]


def safe_path(root: Path, value: Any) -> str | None:
    if not isinstance(value, str) or not value or "\x00" in value or "\\" in value:
        return None
    candidate = Path(value)
    if candidate.is_absolute():
        try:
            return candidate.resolve().relative_to(root).as_posix()
        except (OSError, ValueError):
            return None
    pure = PurePosixPath(value.removeprefix("./"))
    if pure.is_absolute() or ".." in pure.parts:
        return None
    return pure.as_posix()


def reportable_path(value: str | None) -> str | None:
    if value is None:
        return None
    if (
        EMAIL_RE.search(value)
        or PRIVATE_IPV4_RE.search(value)
        or PRIVATE_IPV6_RE.search(value)
        or INTERNAL_HOST_RE.search(value)
        or HOME_PATH_RE.search(value)
    ):
        return None
    return value


def finding_status(findings: Sequence[ActiveFinding]) -> str:
    return "failed" if findings else "passed"


def dependency_identifier(value: Any) -> str:
    bounded = bounded_text(str(value or "unknown"), limit=200)
    if any(ord(character) < 32 or ord(character) == 127 for character in bounded):
        return "redacted"
    return bounded if reportable_path(bounded) is not None else "redacted"


def privacy_finding(
    finding_id: str,
    message: str,
    _value: str,
    *,
    source: str,
    path: str | None = None,
    line: int | None = None,
) -> ActiveFinding:
    location_identity = f"{source}:{line or 0}:{message}"
    return ActiveFinding(
        finding_id,
        "privacy",
        "warning",
        f"{message}; matched value redacted and requires publication review",
        fingerprint(finding_id, path, location_identity),
        source,
        path,
        line,
    )
