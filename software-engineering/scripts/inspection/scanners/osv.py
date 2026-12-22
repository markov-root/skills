"""OSV-Scanner invocation, normalization, and dependency evidence projection."""

from __future__ import annotations

import json
import os
import tempfile
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from ...execution import run_process
from ..dependencies import DependencyAdvisory, DependencyEvidence, DependencySource
from ..models import (
    ActiveFinding,
    InspectionLayer,
    ToolEvidence,
    dependency_identifier,
    finding_status,
    fingerprint,
    reportable_path,
    safe_path,
    scanner_config_disclosure,
)
from ..tooling import tool_evidence

MAX_FINDINGS = 1_000
MAX_REPORT_BYTES = 10_000_000
TOOL_TIMEOUT_SECONDS = 180


def _read_report(report_path: Path) -> tuple[object | None, bool, str | None]:
    try:
        with report_path.open("rb") as handle:
            raw = handle.read(MAX_REPORT_BYTES + 1)
    except OSError as exc:
        return None, False, f"malformed OSV JSON: {type(exc).__name__}"
    if len(raw) > MAX_REPORT_BYTES:
        return None, True, f"OSV JSON exceeded the {MAX_REPORT_BYTES} byte bound"
    try:
        return json.loads(raw), False, None
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        return None, False, f"malformed OSV JSON: {type(exc).__name__}"


def parse_osv_details(
    root: Path, report_path: Path
) -> tuple[
    tuple[ActiveFinding, ...],
    int,
    bool,
    str | None,
    tuple[DependencyAdvisory, ...],
    tuple[str, ...],
]:
    payload, report_truncated, report_error = _read_report(report_path)
    if report_error:
        return (), 0, report_truncated, report_error, (), ()
    results = payload.get("results") if isinstance(payload, dict) else None
    if not isinstance(results, list):
        return (), 0, False, "malformed OSV JSON: expected results list", (), ()
    findings: list[ActiveFinding] = []
    advisories: list[DependencyAdvisory] = []
    source_artifacts: set[str] = set()
    package_count = 0
    for result in results:
        if not isinstance(result, dict):
            continue
        source = result.get("source")
        source_path = (
            reportable_path(safe_path(root, source.get("path")))
            if isinstance(source, dict)
            else None
        )
        if source_path is not None:
            source_artifacts.add(source_path)
        packages = result.get("packages")
        if not isinstance(packages, list):
            continue
        for item in packages:
            if not isinstance(item, dict):
                continue
            package = item.get("package")
            if not isinstance(package, dict):
                continue
            name = dependency_identifier(package.get("name"))
            version = dependency_identifier(package.get("version") or package.get("commit"))
            ecosystem = dependency_identifier(package.get("ecosystem"))
            package_count += 1
            vulnerabilities = item.get("vulnerabilities")
            if not isinstance(vulnerabilities, list):
                continue
            for vulnerability in vulnerabilities:
                if not isinstance(vulnerability, dict):
                    continue
                advisory = dependency_identifier(vulnerability.get("id"))
                if len(advisories) < MAX_FINDINGS:
                    advisories.append(
                        DependencyAdvisory(
                            advisory,
                            ecosystem,
                            name,
                            version,
                            "affected",
                            None,
                            None,
                            None,
                        )
                    )
                if len(findings) <= MAX_FINDINGS:
                    findings.append(
                        ActiveFinding(
                            "security.dependency-vulnerability",
                            "security",
                            "error",
                            f"known dependency vulnerability {advisory}",
                            fingerprint("osv", source_path, f"{name}:{version}:{advisory}"),
                            "dependency-artifact",
                            source_path,
                            advisory=advisory,
                            package=name,
                            version=version,
                        )
                    )
    return (
        tuple(findings[:MAX_FINDINGS]),
        package_count,
        len(findings) > MAX_FINDINGS,
        None,
        tuple(advisories),
        tuple(sorted(source_artifacts)),
    )


def parse_osv(
    root: Path, report_path: Path
) -> tuple[tuple[ActiveFinding, ...], int, bool, str | None]:
    findings, package_count, truncated, error, _advisories, _artifacts = parse_osv_details(
        root, report_path
    )
    return findings, package_count, truncated, error


def _dependency_evidence(
    tool: ToolEvidence,
    *,
    status: str,
    truncated: bool = False,
    package_count: int = 0,
    advisories: tuple[DependencyAdvisory, ...] = (),
    artifacts: tuple[str, ...] = (),
) -> DependencyEvidence:
    return DependencyEvidence(
        population="local-full",
        status=status,
        required=True,
        truncated=truncated,
        package_count=package_count,
        source=DependencySource(
            "live-local-scanner",
            tool.name,
            tool.version,
            datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            None,
        ),
        source_artifacts=artifacts,
        advisories=advisories,
        limitations=(
            "Only dependencies represented by OSV-Scanner-supported artifacts were checked.",
            "Database absence is not proof that a dependency is safe.",
        ),
    )


def _unavailable(
    started: float,
    tool: ToolEvidence,
    reason: str,
    *,
    limitations: tuple[str, ...] = (),
) -> InspectionLayer:
    return InspectionLayer(
        "dependency-vulnerabilities",
        "security",
        "unavailable",
        True,
        ("supported source manifests and lockfiles",),
        (),
        tool,
        round((time.monotonic() - started) * 1000),
        reason=reason,
        limitations=limitations,
        dependency_evidence=(_dependency_evidence(tool, status="unavailable"),),
    )


# Lockfiles and manifests OSV-Scanner reads as package sources.
OSV_SUPPORTED_SOURCES = frozenset(
    {
        "requirements.txt",
        "Pipfile.lock",
        "poetry.lock",
        "pdm.lock",
        "uv.lock",
        "pylock.toml",
        "package-lock.json",
        "npm-shrinkwrap.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "bun.lock",
        "Cargo.lock",
        "go.mod",
        "Gemfile.lock",
        "gems.locked",
        "composer.lock",
        "pom.xml",
        "gradle.lockfile",
        "buildscript-gradle.lockfile",
        "verification-metadata.xml",
        "mix.lock",
        "pubspec.lock",
        "renv.lock",
        "packages.lock.json",
        "conan.lock",
    }
)
# Files that declare dependencies OSV-Scanner may not read without a supported lockfile.
DEPENDENCY_DECLARATIONS = frozenset(
    {
        "pyproject.toml",
        "setup.py",
        "setup.cfg",
        "Pipfile",
        "environment.yml",
        "package.json",
        "Cargo.toml",
        "Gemfile",
        "build.gradle",
        "build.gradle.kts",
        "composer.json",
        "mix.exs",
        "pubspec.yaml",
        "DESCRIPTION",
    }
)
_SKIPPED_DIRECTORIES = frozenset(
    {".git", ".hg", ".svn", "node_modules", ".venv", "venv", "__pycache__", ".tox", ".engineering"}
)
MAX_DISCOVERY_FILES = 20_000
MAX_INLINE_SCAN_BYTES = 65_536


@dataclass(frozen=True)
class DependencyInputs:
    """What a bounded walk found that could carry dependencies (task 0104)."""

    supported: tuple[str, ...]
    declarations: tuple[str, ...]
    inline_scripts: tuple[str, ...]
    files_inspected: int
    complete: bool

    @property
    def none_found(self) -> bool:
        return self.complete and not (self.supported or self.declarations or self.inline_scripts)

    def blockers(self) -> tuple[str, ...]:
        """Why a zero-package result cannot be read as 'no dependencies'."""
        reasons: list[str] = []
        if not self.complete:
            reasons.append("dependency-input discovery was incomplete")
        if self.inline_scripts:
            reasons.append(
                "PEP 723 inline script dependencies are not read by OSV-Scanner: "
                + ", ".join(self.inline_scripts[:5])
            )
        if self.declarations and not self.supported:
            reasons.append(
                "dependency declarations without a supported lockfile: "
                + ", ".join(self.declarations[:5])
            )
        return tuple(reasons)


def _has_inline_metadata(path: Path) -> bool | None:
    try:
        with path.open("rb") as handle:
            head = handle.read(MAX_INLINE_SCAN_BYTES)
    except OSError:
        return None
    return b"# /// script" in head and b"dependencies" in head


def discover_dependency_inputs(root: Path) -> DependencyInputs:
    supported: list[str] = []
    declarations: list[str] = []
    inline: list[str] = []
    inspected = 0
    complete = True

    def on_error(_error: OSError) -> None:
        nonlocal complete
        complete = False

    for directory, names, filenames in os.walk(root, onerror=on_error, followlinks=False):
        names[:] = sorted(name for name in names if name not in _SKIPPED_DIRECTORIES)
        current = Path(directory)
        for filename in sorted(filenames):
            inspected += 1
            if inspected > MAX_DISCOVERY_FILES:
                return DependencyInputs(
                    tuple(supported), tuple(declarations), tuple(inline), inspected - 1, False
                )
            relative = (current / filename).relative_to(root).as_posix()
            if filename in OSV_SUPPORTED_SOURCES or (
                filename.startswith("requirements") and filename.endswith(".txt")
            ):
                supported.append(relative)
            elif filename in DEPENDENCY_DECLARATIONS:
                declarations.append(relative)
            elif filename.endswith(".py"):
                found = _has_inline_metadata(current / filename)
                if found is None:
                    complete = False
                elif found:
                    inline.append(relative)
    return DependencyInputs(
        tuple(supported), tuple(declarations), tuple(inline), inspected, complete
    )


def _not_applicable(
    started: float, tool: ToolEvidence, inputs: DependencyInputs
) -> InspectionLayer:
    return InspectionLayer(
        "dependency-vulnerabilities",
        "security",
        "not_applicable",
        True,
        (f"bounded walk of {inputs.files_inspected} project file(s) for dependency inputs",),
        (),
        tool,
        round((time.monotonic() - started) * 1000),
        reason=(
            "no dependency manifest, lockfile or inline script metadata was found in "
            f"{inputs.files_inspected} inspected file(s)"
        ),
        limitations=("Vendored or copied third-party code without a manifest is not detected.",),
        dependency_evidence=(_dependency_evidence(tool, status="not_applicable"),),
    )


def run_osv(root: Path, *, offline: bool) -> InspectionLayer:
    started = time.monotonic()
    tool = tool_evidence(
        "osv-scanner",
        ("osv-scanner", "--version"),
        network="none" if offline else "required",
        root=root,
    )
    inputs = discover_dependency_inputs(root)
    if tool.executable is None:
        if inputs.none_found:
            # Task 0104 AC-1: positively established absence needs no scanner.
            return _not_applicable(started, tool, inputs)
        return _unavailable(
            started,
            tool,
            "OSV-Scanner is unavailable",
            limitations=("No dependency vulnerability matching was executed.",),
        )
    with tempfile.TemporaryDirectory(prefix="engineering-osv-") as temporary:
        report = Path(temporary) / "osv.json"
        command = [
            tool.executable,
            "scan",
            "source",
            "--format",
            "json",
            "--verbosity",
            "error",
            "--recursive",
            "--all-packages",
            "--output-file",
            str(report),
        ]
        if offline:
            command.extend(("--offline", "--offline-vulnerabilities"))
        command.append(str(root))
        result = run_process(
            tuple(command),
            root=root,
            timeout_seconds=TOOL_TIMEOUT_SECONDS,
            max_output_bytes=4_096,
        )
        if result.status == "timed_out":
            return _unavailable(started, tool, "OSV-Scanner timed out")
        if result.status == "unavailable":
            return _unavailable(started, tool, "OSV-Scanner could not start")
        if result.exit_code not in {0, 1}:
            stderr = result.stderr.decode("utf-8", errors="replace").lower()
            if "no package sources found" in stderr:
                # OSV-Scanner exits non-zero when the tree contains no scannable
                # dependency manifests. That is "nothing to scan", not a tool or
                # network failure, so classify it as a zero-package result rather
                # than reporting the dependency layer unavailable.
                findings, package_count, truncated, error, advisories, artifacts = (
                    (),
                    0,
                    False,
                    None,
                    (),
                    (),
                )
            else:
                network_failure = any(
                    marker in stderr
                    for marker in (
                        "temporary failure in name resolution",
                        "network is unreachable",
                        "operation not permitted",
                        "no such host",
                        "lookup api.osv.dev",
                    )
                )
                reason = (
                    "OSV-Scanner offline vulnerability data is unavailable or unusable; "
                    "refresh the offline database before retrying"
                    if offline
                    else (
                        "OSV-Scanner could not reach its vulnerability service; retry with network "
                        "access or use --offline after downloading the offline vulnerability database"
                        if network_failure
                        else f"OSV-Scanner exited {result.exit_code}"
                    )
                )
                return _unavailable(started, tool, reason)
        else:
            findings, package_count, truncated, error, advisories, artifacts = parse_osv_details(
                root, report
            )
    if error:
        return _unavailable(started, tool, error)
    if package_count == 0 and not truncated and inputs.blockers():
        # Task 0104 AC-2: zero packages read is not zero dependencies when inputs exist that the
        # scanner does not read, or discovery could not see the whole tree.
        return _unavailable(
            started,
            tool,
            "OSV-Scanner read no packages, but " + "; ".join(inputs.blockers()),
            limitations=("Dependency coverage is unknown, not empty.",),
        )
    status = (
        "unavailable"
        if truncated
        else ("not_applicable" if package_count == 0 else finding_status(findings))
    )
    evidence = _dependency_evidence(
        tool,
        status=status,
        truncated=truncated,
        package_count=package_count,
        advisories=advisories,
        artifacts=artifacts,
    )
    return InspectionLayer(
        "dependency-vulnerabilities",
        "security",
        status,
        True,
        ("supported source manifests and lockfiles",),
        findings,
        tool,
        round((time.monotonic() - started) * 1000),
        truncated=truncated,
        reason=(
            f"OSV findings exceeded the {MAX_FINDINGS} finding bound"
            if truncated
            else ("no supported dependency packages were found" if package_count == 0 else "")
        ),
        limitations=(
            "Only dependencies represented by OSV-Scanner-supported artifacts were checked.",
            "Database absence is not proof that a dependency is safe.",
            *scanner_config_disclosure(root, ("osv-scanner.toml",), "OSV-Scanner"),
        ),
        dependency_evidence=(evidence,),
    )
