"""Current-tree and Git-history privacy inspection policy."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from pathlib import Path, PurePosixPath

from ..execution import HARDENED_GIT, run_process
from .models import (
    HIGH_RISK_NAMES,
    HIGH_RISK_SUFFIXES,
    HOME_PATH_RE,
    INTERNAL_HOST_RE,
    MEDIA_SUFFIXES,
    ActiveFinding,
    InspectionLayer,
    email_candidates,
    finding_status,
    fingerprint,
    privacy_finding,
    private_address_matches,
    reportable_path,
    safe_path,
)
from .scanners.media import run_media_metadata
from .tooling import is_git_work_tree, tool_evidence

MAX_FILES = 20_000
MAX_FILE_BYTES = 5_000_000
MAX_HISTORY_BYTES = 100_000_000
MAX_FINDINGS = 1_000
MAX_IDENTITY_BYTES = 5_000_000
TOOL_TIMEOUT_SECONDS = 180


def _stdout(
    command: tuple[str, ...], *, root: Path, byte_limit: int, timeout: int
) -> tuple[bytes, bool, int | None, str]:
    result = run_process(
        command,
        root=root,
        timeout_seconds=timeout,
        max_output_bytes=byte_limit,
    )
    if result.status == "timed_out":
        return result.stdout, result.stdout_truncated, result.exit_code, "timed out"
    if result.status == "unavailable":
        return result.stdout, result.stdout_truncated, result.exit_code, "could not start"
    return result.stdout, result.stdout_truncated, result.exit_code, ""


def _list_candidate_files(root: Path, git_available: bool) -> tuple[list[str], bool]:
    if git_available:
        result = run_process(
            (
                *HARDENED_GIT,
                "-C",
                str(root),
                "ls-files",
                "-z",
                "--cached",
                "--others",
                "--exclude-standard",
            ),
            root=root,
            timeout_seconds=30,
            max_output_bytes=MAX_IDENTITY_BYTES,
        )
        if result.exit_code == 0:
            values = [
                item.decode("utf-8", "surrogateescape")
                for item in result.stdout.split(b"\0")
                if item
            ]
            truncated = result.stdout_truncated or len(values) > MAX_FILES
            return sorted(set(values))[:MAX_FILES], truncated
    values = []
    for path in root.rglob("*"):
        if ".git" in path.parts or ".engineering" in path.parts:
            continue
        if path.is_file() or path.is_symlink():
            try:
                values.append(path.relative_to(root).as_posix())
            except ValueError:
                continue
        if len(values) > MAX_FILES:
            return sorted(values[:MAX_FILES]), True
    return sorted(values), False


def _email_allowed(value: str, target: str) -> bool:
    lowered = value.casefold()
    if lowered.endswith(("@example.com", "@example.org", "@example.net", "@example.invalid")):
        return True
    if target == "github":
        return lowered.endswith("@users.noreply.github.com")
    if target == "forgejo":
        return lowered.endswith("@noreply.localhost")
    return lowered.endswith(("@users.noreply.github.com", "@noreply.localhost"))


def _privacy_matches(text: str, *, target: str) -> Iterable[tuple[str, str, str]]:
    for value in email_candidates(text):
        if not _email_allowed(value, target):
            yield "privacy.email", "email-address candidate", value
    for value in private_address_matches(text):
        yield "privacy.private-network", "private-network address candidate", value
    for match in INTERNAL_HOST_RE.finditer(text):
        yield "privacy.internal-host", "internal-hostname candidate", match.group(0)
    for match in HOME_PATH_RE.finditer(text):
        yield "privacy.home-path", "user-home path candidate", match.group(0)


def decode_text(content: bytes) -> str | None:
    """Text of a file, honouring a UTF-16 or UTF-32 byte-order mark; None for binary content."""
    if content.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        return content.decode("utf-32", "replace")
    if content.startswith((b"\xff\xfe", b"\xfe\xff")):
        return content.decode("utf-16", "replace")
    if b"\0" in content:
        return None
    return content.decode("utf-8", "replace")


def current_privacy_findings(
    root: Path, paths: Sequence[str], *, target: str
) -> tuple[list[ActiveFinding], list[str]]:
    findings: list[ActiveFinding] = []
    media: list[str] = []
    for relative in paths:
        if len(findings) >= MAX_FINDINGS:
            break
        pure = PurePosixPath(relative)
        if pure.is_absolute() or ".." in pure.parts:
            continue
        path = root / pure
        reported_path = reportable_path(relative)
        for finding_id, message, value in _privacy_matches(relative, target=target):
            findings.append(
                privacy_finding(
                    finding_id,
                    f"{message} in a repository path",
                    value,
                    source="current-directory",
                    path=None,
                )
            )
        if path.is_symlink():
            try:
                path.resolve().relative_to(root)
            except (OSError, ValueError):
                findings.append(
                    privacy_finding(
                        "privacy.symlink-escape",
                        "symlink target escapes the repository",
                        relative,
                        source="current-directory",
                        path=reported_path,
                    )
                )
            continue
        name = path.name.casefold()
        suffix = path.suffix.casefold()
        if (
            name in HIGH_RISK_NAMES
            or (
                name.startswith(".env.") and not name.endswith((".example", ".sample", ".template"))
            )
            or suffix in HIGH_RISK_SUFFIXES
        ):
            findings.append(
                privacy_finding(
                    "privacy.sensitive-path",
                    "sensitive-file path candidate",
                    relative,
                    source="current-directory",
                    path=reported_path,
                )
            )
        if suffix in MEDIA_SUFFIXES:
            media.append(relative)
        try:
            size = path.stat().st_size
        except OSError:
            continue
        if size > MAX_FILE_BYTES:
            findings.append(
                privacy_finding(
                    "privacy.file-unscanned",
                    "file exceeds the bounded content-inspection size",
                    relative,
                    source="current-directory",
                    path=reported_path,
                )
            )
            continue
        try:
            content = path.read_bytes()
        except OSError:
            continue
        text = decode_text(content)
        if text is None:
            continue
        for line_number, line in enumerate(text.splitlines(), 1):
            for finding_id, message, value in _privacy_matches(line, target=target):
                findings.append(
                    privacy_finding(
                        finding_id,
                        message,
                        value,
                        source="current-directory",
                        path=reported_path,
                        line=line_number,
                    )
                )
                if len(findings) >= MAX_FINDINGS:
                    break
            if len(findings) >= MAX_FINDINGS:
                break
    return findings, media


def git_identity_findings(root: Path, *, target: str) -> tuple[list[ActiveFinding], bool, str]:
    findings: list[ActiveFinding] = []
    configured = run_process(
        (*HARDENED_GIT, "-C", str(root), "config", "--local", "--get", "user.email"),
        root=root,
        timeout_seconds=10,
        max_output_bytes=500,
    )
    if configured.status == "unavailable":
        return findings, False, "Git identity inspection could not start"
    if configured.exit_code == 0:
        email = configured.stdout.decode("utf-8", "replace").strip()
        if email and not _email_allowed(email, target):
            findings.append(
                privacy_finding(
                    "privacy.git-config-email",
                    f"repository-local Git email is not privacy-safe for target {target}",
                    email,
                    source="git-config",
                )
            )
    data, truncated, returncode, reason = _stdout(
        (*HARDENED_GIT, "-C", str(root), "log", "--all", "--format=%ae%x00%ce%x00%an%x00%cn%x00"),
        root=root,
        byte_limit=MAX_IDENTITY_BYTES,
        timeout=30,
    )
    if reason:
        return findings, truncated, f"Git identity inspection {reason}"
    if returncode != 0:
        return findings, truncated, f"Git identity inspection exited {returncode}"
    seen: set[tuple[str, str]] = set()
    seen_names: set[tuple[str, str, str]] = set()
    fields = data.split(b"\0")
    for index in range(0, len(fields) - 3, 4):
        for identity_kind, raw_email in (
            ("author", fields[index]),
            ("committer", fields[index + 1]),
        ):
            email = raw_email.decode("utf-8", "replace").strip()
            identity = (identity_kind, email)
            if not email or identity in seen or _email_allowed(email, target):
                continue
            seen.add(identity)
            findings.append(
                privacy_finding(
                    "privacy.git-history-email",
                    f"Git history contains a {identity_kind} email not privacy-safe for target {target}",
                    email,
                    source="git-history",
                )
            )
        for identity_kind, raw_name in (
            ("author", fields[index + 2]),
            ("committer", fields[index + 3]),
        ):
            name = raw_name.decode("utf-8", "replace").strip()
            if not name:
                continue
            for finding_id, message, value in _privacy_matches(name, target=target):
                identity = (identity_kind, finding_id, value)
                if identity in seen_names:
                    continue
                seen_names.add(identity)
                findings.append(
                    privacy_finding(
                        finding_id,
                        f"{message} in a Git history {identity_kind} name",
                        value,
                        source="git-history",
                    )
                )
    return findings, truncated, ""


def _redacted_excerpt(line: str, *, target: str, limit: int = 160) -> str:
    """Bound a commit-message line with every matched detector value masked."""
    excerpt = " ".join(line.split())
    for _finding_id, _message, value in _privacy_matches(line, target=target):
        excerpt = excerpt.replace(value, "<redacted>")
    return excerpt[:limit]


def history_privacy_findings(root: Path, *, target: str) -> tuple[list[ActiveFinding], bool, str]:
    data, truncated, returncode, reason = _stdout(
        (
            *HARDENED_GIT,
            "-C",
            str(root),
            "log",
            "-p",
            "--all",
            "--no-ext-diff",
            "--no-textconv",
            "--format=@@ENGINEERING_COMMIT@@%H",
        ),
        root=root,
        byte_limit=MAX_HISTORY_BYTES,
        timeout=TOOL_TIMEOUT_SECONDS,
    )
    if reason:
        return [], truncated, f"Git history privacy scan {reason}"
    if returncode != 0:
        return [], truncated, f"Git history privacy scan exited {returncode}"
    findings: list[ActiveFinding] = []
    path: str | None = None
    removed_path: str | None = None
    seen: set[str] = set()
    for raw_line in data.splitlines():
        if raw_line.startswith(b"--- "):
            source_name = raw_line[4:].decode("utf-8", "replace")
            removed_path = (
                safe_path(root, source_name[2:]) if source_name.startswith("a/") else None
            )
            continue
        if raw_line.startswith(b"+++ "):
            target_name = raw_line[4:].decode("utf-8", "replace")
            if target_name.startswith("b/"):
                path = reportable_path(safe_path(root, target_name[2:]))
            else:
                # `+++ /dev/null`: the hunk belongs to the removed file, so keep
                # attributing its `-` lines to the removed path.
                path = reportable_path(removed_path)
            continue
        if not raw_line.startswith((b"+", b"-")):
            continue
        line = raw_line[1:].decode("utf-8", "replace")
        for finding_id, message, _value in _privacy_matches(line, target=target):
            identity = fingerprint(f"history:{finding_id}", path, f"git-history:{message}")
            if identity in seen:
                continue
            seen.add(identity)
            findings.append(
                ActiveFinding(
                    finding_id,
                    "privacy",
                    "warning",
                    f"{message} exists in Git history; matched value redacted",
                    identity,
                    "git-history",
                    path,
                )
            )
            if len(findings) >= MAX_FINDINGS:
                return findings, True, ""
    messages, messages_truncated, messages_reason = _commit_message_findings(root, target=target)
    findings.extend(messages)
    return findings[:MAX_FINDINGS], truncated or messages_truncated, messages_reason


def _commit_message_findings(root: Path, *, target: str) -> tuple[list[ActiveFinding], bool, str]:
    """Scan commit message bodies with the content detectors; values stay redacted."""
    data, truncated, returncode, reason = _stdout(
        (*HARDENED_GIT, "-C", str(root), "log", "--all", "--format=%H%x00%B%x00"),
        root=root,
        byte_limit=MAX_HISTORY_BYTES,
        timeout=TOOL_TIMEOUT_SECONDS,
    )
    if reason:
        return [], truncated, f"Git commit-message privacy scan {reason}"
    if returncode != 0:
        return [], truncated, f"Git commit-message privacy scan exited {returncode}"
    findings: list[ActiveFinding] = []
    seen: set[str] = set()
    fields = data.split(b"\0")
    for index in range(0, len(fields) - 1, 2):
        commit_id = fields[index].decode("ascii", "replace").strip()
        body = fields[index + 1].decode("utf-8", "replace")
        if not commit_id:
            continue
        for line in body.splitlines():
            for finding_id, message, value in _privacy_matches(line, target=target):
                identity = fingerprint(
                    f"history-message:{finding_id}", commit_id, f"git-history:{message}:{line}"
                )
                if identity in seen:
                    continue
                seen.add(identity)
                excerpt = _redacted_excerpt(line, target=target)
                findings.append(
                    privacy_finding(
                        finding_id,
                        f"{message} in commit {commit_id[:12]} message: {excerpt}",
                        value,
                        source="git-history",
                    )
                )
                if len(findings) >= MAX_FINDINGS:
                    return findings, True, ""
    return findings, truncated, ""


def run_privacy(root: Path, *, target: str) -> tuple[InspectionLayer, InspectionLayer]:
    import time

    started = time.monotonic()
    git_available = _root_owns_git_history(root)
    paths, file_list_truncated = _list_candidate_files(root, git_available)
    findings, media = current_privacy_findings(root, paths, target=target)
    current_truncated = len(findings) >= MAX_FINDINGS
    history_truncated = False
    history_reason = ""
    if git_available:
        identity_findings, identity_truncated, identity_reason = git_identity_findings(
            root, target=target
        )
        findings.extend(identity_findings)
        history_findings, history_truncated, history_reason = history_privacy_findings(
            root, target=target
        )
        findings.extend(history_findings)
        history_truncated = history_truncated or identity_truncated
        history_reason = history_reason or identity_reason
    deduplicated = {item.fingerprint: item for item in findings}
    truncated = (
        file_list_truncated
        or current_truncated
        or history_truncated
        or len(deduplicated) > MAX_FINDINGS
    )
    status = (
        "unavailable"
        if history_reason or file_list_truncated or current_truncated or history_truncated
        else finding_status(tuple(deduplicated.values())[:MAX_FINDINGS])
    )
    content = InspectionLayer(
        "privacy-exposure",
        "privacy",
        status,
        True,
        (
            "tracked and unignored current files",
            "Git author/config identity" if git_available else "Git identity not applicable",
            "Git patch history" if git_available else "Git history not applicable",
        ),
        tuple(deduplicated.values())[:MAX_FINDINGS],
        tool_evidence("git", ("git", "--version"), network="none", root=root)
        if git_available
        else None,
        round((time.monotonic() - started) * 1000),
        truncated=truncated,
        reason=history_reason,
        limitations=(
            "Matches are privacy candidates, not confirmed personal data.",
            "Binary content other than selected media metadata is not semantically inspected.",
            "No legal or jurisdictional privacy determination was made.",
        ),
    )
    return content, run_media_metadata(root, media)


def _root_owns_git_history(root: Path) -> bool:
    """Do not let an exact nested traversal root inherit enclosing Git history."""

    if not is_git_work_tree(root):
        return False
    result = run_process(
        (*HARDENED_GIT, "-C", str(root), "rev-parse", "--show-toplevel"),
        root=root,
        timeout_seconds=10,
        max_output_bytes=16_384,
    )
    if result.status != "passed":
        return False
    reported = result.stdout.decode(errors="replace").strip()
    return bool(reported) and Path(reported).resolve() == root.resolve()
