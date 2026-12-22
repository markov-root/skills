"""Agent-skill publication repository hygiene checks."""

from __future__ import annotations

from pathlib import Path

from ..execution import HARDENED_GIT, run_process
from ..policy.path_matching import matches_any
from .models import ActiveFinding, InspectionLayer, fingerprint

MAX_GITIGNORE_BYTES = 1_000_000
MAX_TRACKED_BYTES = 5_000_000
PRIVATE_PATH_PREFIXES = (
    ".private",
    "tests",
    "scratch",
    "tasks",
    "adr",
    "audits",
    "research",
    "lessons",
    "feedback",
    "handoffs",
    "docs/tasks",
    "docs/adr",
    "docs/audits",
    "docs/research",
    "docs/lessons",
    "docs/feedback",
    "docs/handoffs",
)


def _skill_roots(root: Path) -> tuple[str, ...]:
    """Root-relative directories holding a discovered nested Agent Skill artifact."""
    roots: set[str] = set()
    for pattern in ("*/SKILL.md", "skills/*/SKILL.md"):
        for match in root.glob(pattern):
            roots.add(match.parent.relative_to(root).as_posix())
    return tuple(sorted(roots))


def _skill_repository(root: Path) -> bool:
    return bool(_skill_roots(root))


def _finding(finding_id: str, message: str, path: str) -> ActiveFinding:
    return ActiveFinding(
        finding_id,
        "publication",
        "error",
        message,
        fingerprint(finding_id, path, path),
        ".gitignore",
        path,
    )


def run_gitignore_hygiene(root: Path) -> InspectionLayer:
    """Require portable ignore coverage and an unpolluted index for skill publication roots."""
    root = root.resolve()
    scope = tuple(f"{prefix}/" for prefix in PRIVATE_PATH_PREFIXES)
    if not _skill_repository(root):
        return InspectionLayer(
            "publication-gitignore-hygiene",
            "publication",
            "not_applicable",
            False,
            scope,
            (),
            None,
            0,
            reason="no nested Agent Skill artifact was detected",
            limitations=("This layer applies only to Agent Skill publication repositories.",),
        )

    ignore = root / ".gitignore"
    try:
        raw = ignore.read_bytes()
    except OSError:
        raw = b""
    if len(raw) > MAX_GITIGNORE_BYTES:
        return InspectionLayer(
            "publication-gitignore-hygiene",
            "publication",
            "unavailable",
            True,
            scope,
            (),
            None,
            0,
            truncated=True,
            reason=f".gitignore exceeds {MAX_GITIGNORE_BYTES} bytes",
        )
    try:
        patterns = tuple(raw.decode("utf-8").splitlines())
    except UnicodeDecodeError:
        return InspectionLayer(
            "publication-gitignore-hygiene",
            "publication",
            "unavailable",
            True,
            scope,
            (),
            None,
            0,
            reason=".gitignore is not valid UTF-8",
        )

    findings = [
        _finding(
            "publication.private-path-not-ignored",
            f"{prefix}/ is not excluded by the repository .gitignore",
            f"{prefix}/",
        )
        for prefix in PRIVATE_PATH_PREFIXES
        if not matches_any(f"{prefix}/.publication-probe", patterns)
    ]

    git_root_result = run_process(
        (*HARDENED_GIT, "-C", str(root), "rev-parse", "--show-toplevel"),
        root=root,
        timeout_seconds=10,
        max_output_bytes=16_384,
    )
    git_root = (
        Path(git_root_result.stdout.decode(errors="replace").strip()).resolve()
        if git_root_result.status == "passed"
        and git_root_result.stdout.decode(errors="replace").strip()
        else root
    )
    try:
        prefix = root.relative_to(git_root).as_posix()
    except ValueError:
        prefix = "."
    tracked = run_process(
        (*HARDENED_GIT, "-C", str(git_root), "ls-files", "-z", "--", prefix),
        root=root,
        timeout_seconds=30,
        max_output_bytes=MAX_TRACKED_BYTES,
    )
    if tracked.status == "unavailable" or tracked.exit_code != 0 or tracked.stdout_truncated:
        return InspectionLayer(
            "publication-gitignore-hygiene",
            "publication",
            "unavailable",
            True,
            scope,
            tuple(findings),
            None,
            tracked.duration_ms,
            truncated=tracked.stdout_truncated,
            reason="Git index inspection was unavailable or incomplete",
        )
    tracked_paths = set()
    prefix_with_slash = f"{prefix}/" if prefix not in {"", "."} else ""
    for item in tracked.stdout.split(b"\0"):
        if not item:
            continue
        path = item.decode("utf-8", "surrogateescape")
        if prefix_with_slash and path.startswith(prefix_with_slash):
            path = path[len(prefix_with_slash) :]
        tracked_paths.add(path)
    # Hygiene prefixes apply at the repository root AND relative to every
    # discovered nested skill root (e.g. `<skill>/tests/`, `<skill>/docs/handoffs/`).
    tracked_prefixes = list(PRIVATE_PATH_PREFIXES)
    for skill_root in _skill_roots(root):
        tracked_prefixes.extend(f"{skill_root}/{prefix}" for prefix in PRIVATE_PATH_PREFIXES)
    for prefix in tracked_prefixes:
        if any(path == prefix or path.startswith(f"{prefix}/") for path in tracked_paths):
            findings.append(
                _finding(
                    "publication.private-path-tracked",
                    f"the Git index contains private publication path {prefix}/",
                    f"{prefix}/",
                )
            )

    return InspectionLayer(
        "publication-gitignore-hygiene",
        "publication",
        "failed" if findings else "passed",
        True,
        scope,
        tuple(findings),
        None,
        tracked.duration_ms,
        limitations=(
            "Only the repository .gitignore and current Git index are authoritative here; global excludes are not portable publication evidence.",
            "A pass does not inspect artifact contents or grant publication permission.",
        ),
    )
