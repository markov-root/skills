"""Strict, side-effect-free loading of versioned ``engineering.yaml`` policies."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import jsonschema
import yaml

from ..resources import schema_path as bundled_schema_path
from .artifact_roots import artifact_root_issue, enclosing_git_root, valid_scoped_glob
from .manifest_core import (
    ManifestError,
    _schema_issues,
    _StrictSafeLoader,
    _valid_relative_path,
)

SUPPORTED_MANIFEST_VERSION = 2


@dataclass(frozen=True)
class ProjectPolicy:
    risk: str
    core_outcome: str
    documents: tuple[str, ...] = ()


@dataclass(frozen=True)
class PathPolicy:
    generated: tuple[str, ...] = ()
    vendored: tuple[str, ...] = ()
    sensitive: tuple[str, ...] = ()
    forbidden: tuple[str, ...] = ()


@dataclass(frozen=True)
class Check:
    name: str
    command: tuple[str, ...]
    version_command: tuple[str, ...] | None = None
    applies_to: tuple[str, ...] = ()
    cwd: str = "."
    timeout_seconds: float = 300.0
    max_output_bytes: int = 1_000_000
    redact: tuple[str, ...] = ()


@dataclass(frozen=True)
class Profile:
    name: str
    checks: tuple[str, ...]


@dataclass(frozen=True)
class FitnessException:
    path: str
    reason: str
    expires: str


@dataclass(frozen=True)
class FitnessDeclaration:
    name: str
    check: str
    rationale: str
    references: tuple[str, ...] = ()
    applies_to: tuple[str, ...] = ()
    exceptions: tuple[FitnessException, ...] = ()


@dataclass(frozen=True)
class GeneratedPolicy:
    name: str
    sources: tuple[str, ...]
    outputs: tuple[str, ...]
    command: tuple[str, ...]
    cwd: str = "."


@dataclass(frozen=True)
class ReviewerDeclaration:
    name: str
    adapter: str
    command: tuple[str, ...]
    network: str
    blocking: bool = False
    profiles: tuple[str, ...] = ()
    owner: str | None = None
    expected_provider: str | None = None
    expected_model: str | None = None
    exception_reason: str | None = None
    exception_expires: str | None = None
    version_command: tuple[str, ...] | None = None
    cwd: str = "."
    timeout_seconds: float = 60.0
    max_output_bytes: int = 1_000_000
    redact: tuple[str, ...] = ()
    applies_to: tuple[str, ...] = ()


@dataclass(frozen=True)
class Manifest:
    path: Path
    version: int
    project: ProjectPolicy
    paths: PathPolicy
    checks: dict[str, Check]
    profiles: dict[str, Profile]
    classifiers: dict[str, tuple[str, ...]]
    fitness: tuple[FitnessDeclaration, ...]
    generated: tuple[GeneratedPolicy, ...]
    reviewers: dict[str, ReviewerDeclaration]
    approval_required: tuple[str, ...]
    raw: dict[str, Any]
    artifact_roots: tuple[str, ...] = ()


def _schema_path(version: int = 1) -> Path:
    filename = "v2/engineering.schema.json" if version == 2 else "engineering.schema.json"
    return bundled_schema_path(filename)


def load_manifest(path: str | Path, *, schema_path: str | Path | None = None) -> Manifest:
    """Load and validate a manifest without executing commands or changing files."""
    manifest_path = Path(path).resolve()
    try:
        loaded = yaml.load(manifest_path.read_text(encoding="utf-8"), Loader=_StrictSafeLoader)
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise ManifestError([f"$: cannot read YAML: {exc}"]) from exc
    if not isinstance(loaded, dict):
        raise ManifestError(["$: expected a mapping"])

    version = loaded.get("version")
    if (
        isinstance(version, int)
        and not isinstance(version, bool)
        and version > SUPPORTED_MANIFEST_VERSION
    ):
        raise ManifestError(
            [
                (
                    f"$.version: unsupported manifest version {version}; "
                    f"maximum supported version is {SUPPORTED_MANIFEST_VERSION}"
                )
            ]
        )
    selected_version = version if version in (1, 2) else 1

    try:
        schema = json.loads(
            Path(schema_path or _schema_path(selected_version)).read_text(encoding="utf-8")
        )
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"cannot load bundled engineering schema: {exc}") from exc

    validator = jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker())
    issues = _schema_issues(validator, loaded)
    declared_roots = loaded.get("artifact_roots", [])
    artifact_roots: list[str] = []
    if isinstance(declared_roots, list) and declared_roots:
        git_root = enclosing_git_root(manifest_path.parent)
        for index, root in enumerate(declared_roots):
            issue = artifact_root_issue(root, manifest_path.parent, git_root)
            if issue is not None:
                issues.append(f"$.artifact_roots[{index}]: {issue}")
            else:
                artifact_roots.append(root)

    def scoped_glob(pattern: object) -> bool:
        return valid_scoped_glob(pattern, artifact_roots)

    for index, document in enumerate(loaded.get("project", {}).get("documents", [])):
        if not _valid_relative_path(document):
            issues.append(f"$.project.documents[{index}]: invalid repository-relative path")
    for section in ("generated", "vendored", "sensitive", "forbidden"):
        for index, pattern in enumerate(loaded.get("paths", {}).get(section, [])):
            if not scoped_glob(pattern):
                issues.append(f"$.paths.{section}[{index}]: invalid repository-relative glob")
    for name, spec in loaded.get("checks", {}).items():
        if not _valid_relative_path(spec.get("cwd", ".")):
            issues.append(f"$.checks.{name}.cwd: invalid repository-relative path")
        for index, pattern in enumerate(spec.get("applies_to", [])):
            if not scoped_glob(pattern):
                issues.append(
                    f"$.checks.{name}.applies_to[{index}]: invalid repository-relative glob"
                )
    known_checks = set(loaded.get("checks", {}))
    for name, spec in loaded.get("profiles", {}).items():
        for index, reference in enumerate(spec.get("checks", [])):
            if reference not in known_checks:
                issues.append(f"$.profiles.{name}.checks[{index}]: unknown check {reference!r}")
    for name, patterns in loaded.get("classifiers", {}).items():
        for index, pattern in enumerate(patterns):
            if not scoped_glob(pattern):
                issues.append(f"$.classifiers.{name}[{index}]: invalid repository-relative glob")
    fitness_names: set[str] = set()
    for index, item in enumerate(loaded.get("fitness", [])):
        name = item.get("name")
        if name in fitness_names:
            issues.append(f"$.fitness[{index}].name: duplicate name {name!r}")
        fitness_names.add(name)
        if "check" in item and item["check"] not in known_checks:
            issues.append(f"$.fitness[{index}].check: unknown check {item['check']!r}")
        for subindex, reference in enumerate(item.get("references", [])):
            if not _valid_relative_path(reference):
                issues.append(
                    f"$.fitness[{index}].references[{subindex}]: invalid repository-relative path"
                )
        for subindex, pattern in enumerate(item.get("applies_to", [])):
            if not scoped_glob(pattern):
                issues.append(
                    f"$.fitness[{index}].applies_to[{subindex}]: invalid repository-relative glob"
                )
        for subindex, exception in enumerate(item.get("exceptions", [])):
            if not scoped_glob(exception.get("path", "")):
                issues.append(
                    f"$.fitness[{index}].exceptions[{subindex}].path: "
                    "invalid repository-relative glob"
                )
    generated_names: set[str] = set()
    for index, item in enumerate(loaded.get("generated", [])):
        name = item.get("name")
        if name in generated_names:
            issues.append(f"$.generated[{index}].name: duplicate name {name!r}")
        generated_names.add(name)
        if not _valid_relative_path(item.get("cwd", ".")):
            issues.append(f"$.generated[{index}].cwd: invalid repository-relative path")
        for field in ("sources", "outputs"):
            for subindex, pattern in enumerate(item.get(field, [])):
                if not _valid_relative_path(pattern, glob=True):
                    issues.append(
                        f"$.generated[{index}].{field}[{subindex}]: "
                        "invalid repository-relative glob"
                    )
    for name, spec in loaded.get("reviewers", {}).items():
        if not _valid_relative_path(spec.get("cwd", ".")):
            issues.append(f"$.reviewers.{name}.cwd: invalid repository-relative path")
        for index, pattern in enumerate(spec.get("applies_to", [])):
            if not scoped_glob(pattern):
                issues.append(
                    f"$.reviewers.{name}.applies_to[{index}]: invalid repository-relative glob"
                )
        if not spec.get("profiles"):
            issues.append(f"$.reviewers.{name}.profiles: reviewers require at least one profile")
        if spec.get("blocking") and not spec.get("owner"):
            issues.append(f"$.reviewers.{name}.owner: blocking reviewers require an owner")
        if spec.get("blocking") and (
            not spec.get("expected_provider") or not spec.get("expected_model")
        ):
            issues.append(
                f"$.reviewers.{name}: blocking reviewers require expected_provider and expected_model"
            )
        if bool(spec.get("exception_reason")) != bool(spec.get("exception_expires")):
            issues.append(
                f"$.reviewers.{name}: exception_reason and exception_expires must be declared together"
            )
    if issues:
        raise ManifestError(sorted(set(issues)))

    checks = {
        name: Check(
            name=name,
            command=tuple(spec["command"]),
            version_command=(tuple(spec["version_command"]) if "version_command" in spec else None),
            applies_to=tuple(spec.get("applies_to", ())),
            cwd=spec.get("cwd", "."),
            timeout_seconds=float(spec.get("timeout_seconds", 300)),
            max_output_bytes=spec.get("max_output_bytes", 1_000_000),
            redact=tuple(spec.get("redact", ())),
        )
        for name, spec in loaded["checks"].items()
    }
    profiles = {
        name: Profile(name, tuple(spec["checks"]))
        for name, spec in loaded.get("profiles", {}).items()
    }
    return Manifest(
        path=manifest_path,
        version=loaded["version"],
        project=ProjectPolicy(
            risk=loaded["project"]["risk"],
            core_outcome=loaded["project"]["core_outcome"],
            documents=tuple(loaded["project"].get("documents", ())),
        ),
        paths=PathPolicy(**{key: tuple(value) for key, value in loaded.get("paths", {}).items()}),
        checks=checks,
        profiles=profiles,
        classifiers={key: tuple(value) for key, value in loaded.get("classifiers", {}).items()},
        fitness=tuple(
            FitnessDeclaration(
                name=item["name"],
                check=item["check"],
                rationale=item["rationale"],
                references=tuple(item.get("references", ())),
                applies_to=tuple(item.get("applies_to", ())),
                exceptions=tuple(FitnessException(**value) for value in item.get("exceptions", ())),
            )
            for item in loaded.get("fitness", ())
        ),
        generated=tuple(
            GeneratedPolicy(
                name=item["name"],
                sources=tuple(item["sources"]),
                outputs=tuple(item["outputs"]),
                command=tuple(item["command"]),
                cwd=item.get("cwd", "."),
            )
            for item in loaded.get("generated", ())
        ),
        reviewers={
            name: ReviewerDeclaration(
                name=name,
                adapter=spec["adapter"],
                command=tuple(spec["command"]),
                network=spec["network"],
                blocking=spec.get("blocking", False),
                profiles=tuple(spec.get("profiles", ())),
                owner=spec.get("owner"),
                expected_provider=spec.get("expected_provider"),
                expected_model=spec.get("expected_model"),
                exception_reason=spec.get("exception_reason"),
                exception_expires=spec.get("exception_expires"),
                version_command=(
                    tuple(spec["version_command"]) if "version_command" in spec else None
                ),
                cwd=spec.get("cwd", "."),
                timeout_seconds=float(spec.get("timeout_seconds", 60)),
                max_output_bytes=spec.get("max_output_bytes", 1_000_000),
                redact=tuple(spec.get("redact", ())),
                applies_to=tuple(spec.get("applies_to", ())),
            )
            for name, spec in loaded.get("reviewers", {}).items()
        },
        approval_required=tuple(loaded.get("approval_required", ())),
        raw=loaded,
        artifact_roots=tuple(artifact_roots),
    )
