"""Strict, side-effect-free loading of the documentation sections of ``engineering.yaml``.

The documentation skill owns the ``docs``, ``task_inventory`` and v2 ``projects`` keys (and
``agent_scheduling``, which only the task-size gate reads) and validates them against its own
schemas (ADR 0008 D4). Every other top-level key belongs to another skill and is not validated
here. ``checks``, ``profiles`` and ``fitness`` are read leniently because the document graph links
records to them; a malformed entry is skipped rather than reported.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

import jsonschema
import yaml

from ..resources import schema_path as bundled_schema_path
from .documents import HANDOFF_STATES, DocumentContractPolicy
from .manifest_core import (
    ManifestError,
    _has_symlink_component,
    _is_within,
    _same_existing_path,
    _schema_issues,
    _StrictSafeLoader,
    _valid_relative_path,
)
from .path_matching import matches_any
from .profiles import DEFAULT_PROFILE, DocumentationProfile, ProfileError, load_profile

SUPPORTED_MANIFEST_VERSION = 2

_PROJECT_ID_PATTERN = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$")
# The software profile's folder map; also the set of record roles (always project-scoped in v2).
_RECORD_ROLE_FOLDERS = dict(load_profile(DEFAULT_PROFILE).folders)
_RECORD_ID_GLOB = "[0-9][0-9][0-9][0-9]-*.md"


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
class DocumentRolePolicy:
    name: str
    include: tuple[str, ...]
    # Absent/null means the role registers no adopted index; currency skips all
    # index registration findings for such roles.
    index: str | None
    # 0 declares an unnumbered role: slug-named files, no numeric-prefix or
    # prefix-equals-id checks; identity and duplicate detection fall to the
    # record metadata layer.
    id_prefix_digits: int
    states: tuple[str, ...] = ()
    current_state: str | None = None
    contract: DocumentContractPolicy | None = None
    # Frontmatter fields the selected profile requires for this role (empty for software).
    required_fields: tuple[str, ...] = ()
    # Task 0016: `local` roles are kept out of the distributed repository (gitignored). They are
    # validated in full wherever their files exist and skipped where the role is absent.
    distribution: str = "distributed"
    # Task 0017: a role declared `allow_empty: true` is expected to select no records yet, so
    # `currency.role-empty` is not reported for it.
    allow_empty: bool = False


def excluded_by(relative: str, patterns: Sequence[str]) -> bool:
    """Task 0030: whether ordered `!` exclusions in *patterns* remove *relative*.

    Selectors use GitWildMatch order (a later `!pattern` removes what earlier entries
    selected). Patterns without exclusions keep their plain glob semantics untouched.
    """
    return any(item.startswith("!") for item in patterns) and not matches_any(relative, patterns)


def positive_patterns(patterns: Sequence[str]) -> tuple[str, ...]:
    """The selecting (non-`!`) patterns, the only ones a filesystem glob can expand."""
    return tuple(item for item in patterns if not item.startswith("!"))


@dataclass(frozen=True)
class DoneTaskEvidencePolicy:
    include: tuple[str, ...]
    headings: tuple[str, ...]


@dataclass(frozen=True)
class DocsCurrencyPolicy:
    roles: tuple[DocumentRolePolicy, ...] = ()
    required_current_truth: tuple[str, ...] = ()
    done_task_evidence: DoneTaskEvidencePolicy | None = None
    # Task 0016: entry points of local roles, required only in a checkout that carries them.
    local_current_truth: tuple[str, ...] = ()


@dataclass(frozen=True)
class DocsPolicy:
    include: tuple[str, ...] = ()
    required_headings: tuple[str, ...] = ()
    forbid_legacy_links: bool = False
    currency: DocsCurrencyPolicy | None = None
    profile: str = DEFAULT_PROFILE


@dataclass(frozen=True)
class TaskPlanningFieldPolicy:
    values: tuple[str, ...]
    order: tuple[str, ...] = ()


@dataclass(frozen=True)
class TaskPlanningPolicy:
    fields: dict[str, TaskPlanningFieldPolicy]
    default_order: tuple[str, ...] = ()


@dataclass(frozen=True)
class TaskInventoryPolicy:
    include: tuple[str, ...] = ("docs/tasks/*.md",)
    handoffs: tuple[str, ...] = ("docs/handoffs/*.md",)
    decisions: tuple[str, ...] = ("docs/adr/*.md", "docs/decisions/*.md")
    planning: TaskPlanningPolicy | None = None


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
    docs: DocsPolicy
    task_inventory: TaskInventoryPolicy
    reviewers: dict[str, ReviewerDeclaration]
    approval_required: tuple[str, ...]
    raw: dict[str, Any]


@dataclass(frozen=True)
class DocumentProjectScope:
    """One v2 project's resolved roots and normalized record policy."""

    id: str
    root: Path
    docs_root: Path
    currency: DocsCurrencyPolicy
    task_inventory: TaskInventoryPolicy


@dataclass(frozen=True)
class DocumentProjectRegistry:
    """The ordered, immutable v2 project registry."""

    projects: tuple[DocumentProjectScope, ...]

    def select(self, project_id: str) -> DocumentProjectScope:
        for project in self.projects:
            if project.id == project_id:
                return project
        raise ManifestError([f"$.docs.currency.projects: unknown project id {project_id!r}"])


@dataclass(frozen=True)
class SizeGateThresholds:
    """Per-project-tunable warning thresholds for the advisory task-size gate (ADR 0025 §4/§10).

    These bound only advisory oversize smells; they never hard-block. Defaults are conservative
    starting points that a project is expected to tune before relying on them.
    """

    max_acceptance_criteria: int = 7
    max_touched_dirs: int = 4


@dataclass(frozen=True)
class ManifestV2(Manifest):
    """Manifest v2 data kept beside, rather than inside, the legacy model."""

    document_projects: DocumentProjectRegistry
    agent_scheduling: bool = False
    # A frozen (immutable) instance is a safe shared default; no default_factory needed.
    size_gate: SizeGateThresholds = SizeGateThresholds()


def _schema_path(version: int = 1) -> Path:
    filename = (
        "v2/documentation-manifest.schema.json"
        if version == 2
        else "v1/documentation-manifest.schema.json"
    )
    return bundled_schema_path(filename)


def _normalized_project_value(repo_root: Path, docs_root: Path, value: str) -> str:
    docs_relative = docs_root.relative_to(repo_root).as_posix()
    return (PurePosixPath(docs_relative) / PurePosixPath(value)).as_posix()


def _planning_issues(planning: dict[str, Any], path: str) -> list[str]:
    issues: list[str] = []
    fields_value = planning.get("fields", {})
    fields = fields_value if isinstance(fields_value, dict) else {}
    for name, spec in fields.items():
        if not isinstance(spec, dict):
            continue
        values = spec.get("values", [])
        order = spec.get("order", [])
        if order and set(order) != set(values):
            issues.append(
                f"{path}.fields.{name}.order: must contain every allowed value exactly once"
            )
    for index, name in enumerate(planning.get("default_order", [])):
        spec = fields.get(name)
        if not isinstance(spec, dict):
            issues.append(f"{path}.default_order[{index}]: unknown planning field {name!r}")
        elif not spec.get("order"):
            issues.append(
                f"{path}.default_order[{index}]: planning field {name!r} has no explicit order"
            )
    return issues


def _v2_project_issues(
    loaded: dict[str, Any], repo_root: Path, profile: DocumentationProfile
) -> list[str]:
    currency = loaded["docs"]["currency"]
    projects = currency["projects"]
    issues: list[str] = []
    ids: set[str] = set()
    resolved_roots: list[tuple[int, Path]] = []
    resolved_docs_roots: list[tuple[int, Path]] = []

    for role_index, role in enumerate(currency.get("roles", ())):
        if role.get("name") in _RECORD_ROLE_FOLDERS:
            issues.append(
                f"$.docs.currency.roles[{role_index}].name: record roles must be project-scoped"
            )

    for role_name, spec in currency.get("role_defaults", {}).items():
        contract = spec.get("contract", {})
        if contract.get("role") != role_name:
            issues.append(
                f"$.docs.currency.role_defaults.{role_name}.contract.role: "
                "must equal the enclosing role name"
            )
        if bool(spec.get("states")) != bool(spec.get("current_state")):
            issues.append(
                f"$.docs.currency.role_defaults.{role_name}: "
                "states and current_state must be declared together"
            )
        elif spec.get("current_state") and spec["current_state"] not in spec["states"]:
            issues.append(
                f"$.docs.currency.role_defaults.{role_name}.current_state: "
                "must be one of the declared states"
            )
        if role_name == "handoff":
            if tuple(spec.get("states", ())) != HANDOFF_STATES:
                issues.append(
                    "$.docs.currency.role_defaults.handoff.states: handoff contract requires "
                    f"{list(HANDOFF_STATES)!r}"
                )
            if spec.get("current_state") != "current":
                issues.append(
                    "$.docs.currency.role_defaults.handoff.current_state: "
                    "handoff contract requires 'current'"
                )

    for index, project in enumerate(projects):
        project_path = f"$.docs.currency.projects[{index}]"
        project_id = project["id"]
        folded_id = project_id.casefold()
        if not _PROJECT_ID_PATTERN.fullmatch(project_id):
            issues.append(f"{project_path}.id: expected a lowercase ASCII slug")
        if folded_id in ids:
            issues.append(f"{project_path}.id: duplicate project id {project_id!r}")
        ids.add(folded_id)

        root_value = project["root"]
        docs_root_value = project.get("docs_root", profile.docs_root)
        for role_index, role_name in enumerate(project.get("roles", ())):
            if role_name not in profile.folders:
                issues.append(
                    f"{project_path}.roles[{role_index}]: record role {role_name!r} is not in "
                    f"profile {profile.name!r}"
                )
        if not _valid_relative_path(root_value):
            issues.append(f"{project_path}.root: invalid repository-relative path")
            continue
        if not _valid_relative_path(docs_root_value):
            issues.append(f"{project_path}.docs_root: invalid project-relative path")
            continue

        lexical_root = repo_root / root_value
        if _has_symlink_component(lexical_root, repo_root):
            issues.append(f"{project_path}.root: project root must not be a symlink")
            continue
        if not lexical_root.is_dir():
            issues.append(f"{project_path}.root: project root must be an existing directory")
            continue
        resolved_root = lexical_root.resolve()
        if resolved_root == repo_root.resolve():
            # Task 0021 AC-2: name the constraint and the supported alternative.
            issues.append(
                f"{project_path}.root: a manifest-v2 project root must be a strict subdirectory "
                "of the repository, not the repository root itself; for a single-project "
                "repository use a version: 1 manifest whose docs section governs the whole "
                "repository (docs_root may be '.')"
            )
            continue
        if not _is_within(resolved_root, repo_root, strict=True):
            issues.append(f"{project_path}.root: project root must resolve inside repository root")
            continue

        lexical_docs_root = lexical_root / docs_root_value
        if _has_symlink_component(lexical_docs_root, lexical_root):
            issues.append(f"{project_path}.docs_root: docs_root must not be a symlink")
            continue
        if not lexical_docs_root.is_dir():
            issues.append(f"{project_path}.docs_root: docs_root must be an existing directory")
            continue
        resolved_docs_root = lexical_docs_root.resolve()
        # docs_root may equal the project root ("."), so records can sit directly in docs/.
        if not _is_within(resolved_docs_root, resolved_root):
            issues.append(f"{project_path}.docs_root: docs_root must resolve inside project root")
            continue

        resolved_roots.append((index, resolved_root))
        resolved_docs_roots.append((index, resolved_docs_root))

        for pointer_index, pointer in enumerate(project.get("required_current_truth", ())):
            if not _valid_relative_path(pointer):
                issues.append(
                    f"{project_path}.required_current_truth[{pointer_index}]: "
                    "invalid project-relative path"
                )
        evidence = project.get("done_task_evidence", {})
        for include_index, pattern in enumerate(evidence.get("include", ())):
            if not _valid_relative_path(pattern, glob=True):
                issues.append(
                    f"{project_path}.done_task_evidence.include[{include_index}]: "
                    "invalid project-relative glob"
                )
        inventory = project.get("task_inventory", {})
        for field in ("include", "handoffs", "decisions"):
            for pattern_index, pattern in enumerate(inventory.get(field, ())):
                if not _valid_relative_path(pattern, glob=True):
                    issues.append(
                        f"{project_path}.task_inventory.{field}[{pattern_index}]: "
                        "invalid project-relative glob"
                    )
        planning = inventory.get("planning")
        if isinstance(planning, dict):
            issues.extend(_planning_issues(planning, f"{project_path}.task_inventory.planning"))

    for offset, (left_index, left) in enumerate(resolved_roots):
        for right_index, right in resolved_roots[offset + 1 :]:
            if (
                _same_existing_path(left, right)
                or _is_within(left, right)
                or _is_within(right, left)
            ):
                issues.append(
                    f"$.docs.currency.projects[{right_index}].root: project roots must not be "
                    f"equal or nested (overlaps project {left_index})"
                )
    for offset, (left_index, left) in enumerate(resolved_docs_roots):
        for right_index, right in resolved_docs_roots[offset + 1 :]:
            if (
                _same_existing_path(left, right)
                or _is_within(left, right)
                or _is_within(right, left)
            ):
                issues.append(
                    f"$.docs.currency.projects[{right_index}].docs_root: docs roots must not be "
                    f"equal or nested (overlaps project {left_index})"
                )
    return issues


def _planning_policy(value: dict[str, Any] | None) -> TaskPlanningPolicy | None:
    if not value:
        return None
    return TaskPlanningPolicy(
        fields={
            name: TaskPlanningFieldPolicy(
                values=tuple(spec["values"]), order=tuple(spec.get("order", ()))
            )
            for name, spec in value.get("fields", {}).items()
        },
        default_order=tuple(value.get("default_order", ())),
    )


def _v2_project_registry(
    loaded: dict[str, Any], repo_root: Path, profile: DocumentationProfile
) -> DocumentProjectRegistry:
    currency = loaded["docs"]["currency"]
    role_defaults = currency.get("role_defaults", {})
    scopes: list[DocumentProjectScope] = []
    for project in currency["projects"]:
        root = (repo_root / project["root"]).resolve()
        docs_root = (root / project.get("docs_root", profile.docs_root)).resolve()
        roles: list[DocumentRolePolicy] = []
        for role_name in project["roles"]:
            folder = profile.folders[role_name]
            role_default = role_defaults.get(role_name, {})
            contract_value = role_default.get(
                "contract",
                {
                    "version": 1,
                    "role": role_name,
                    "carrier": "frontmatter",
                    "metadata_key": profile.metadata_key,
                },
            )
            states = tuple(role_default.get("states", ()))
            current_state = role_default.get("current_state")
            if role_name == "handoff" and not role_default:
                states = HANDOFF_STATES
                current_state = "current"
            roles.append(
                DocumentRolePolicy(
                    name=role_name,
                    include=(
                        _normalized_project_value(
                            repo_root, docs_root, f"{folder}/{_RECORD_ID_GLOB}"
                        ),
                    ),
                    index=_normalized_project_value(repo_root, docs_root, f"{folder}/README.md"),
                    id_prefix_digits=role_default.get("id_prefix_digits", 4),
                    states=states,
                    current_state=current_state,
                    contract=DocumentContractPolicy(**contract_value),
                    required_fields=profile.required_fields.get(role_name, ()),
                )
            )

        required_truth = project.get("required_current_truth")
        if required_truth is None:
            required_truth = [f"{profile.folders[name]}/README.md" for name in project["roles"]]
        evidence_value = project.get("done_task_evidence")
        if evidence_value is None and "task" in project["roles"]:
            evidence_value = {
                "include": [f"{profile.folders['task']}/{_RECORD_ID_GLOB}"],
                "headings": ["Completion evidence", "Evidence"],
            }
        evidence = (
            DoneTaskEvidencePolicy(
                include=tuple(
                    _normalized_project_value(repo_root, docs_root, item)
                    for item in evidence_value["include"]
                ),
                headings=tuple(evidence_value["headings"]),
            )
            if evidence_value
            else None
        )
        inventory_value = project.get("task_inventory", {})
        folders = profile.folders
        default_include = [f"{folders['task']}/*.md"] if "task" in project["roles"] else []
        default_handoffs = [f"{folders['handoff']}/*.md"] if "handoff" in project["roles"] else []
        default_decisions = [f"{folders['adr']}/*.md"] if "adr" in project["roles"] else []
        scopes.append(
            DocumentProjectScope(
                id=project["id"],
                root=root,
                docs_root=docs_root,
                currency=DocsCurrencyPolicy(
                    roles=tuple(roles),
                    required_current_truth=tuple(
                        _normalized_project_value(repo_root, docs_root, item)
                        for item in required_truth
                    ),
                    done_task_evidence=evidence,
                ),
                task_inventory=TaskInventoryPolicy(
                    include=tuple(
                        _normalized_project_value(repo_root, docs_root, item)
                        for item in inventory_value.get("include", default_include)
                    ),
                    handoffs=tuple(
                        _normalized_project_value(repo_root, docs_root, item)
                        for item in inventory_value.get("handoffs", default_handoffs)
                    ),
                    decisions=tuple(
                        _normalized_project_value(repo_root, docs_root, item)
                        for item in inventory_value.get("decisions", default_decisions)
                    ),
                    planning=_planning_policy(inventory_value.get("planning")),
                ),
            )
        )
    return DocumentProjectRegistry(tuple(scopes))


def _profile_name(loaded: dict[str, Any]) -> str:
    docs = loaded.get("docs")
    value = docs.get("profile", DEFAULT_PROFILE) if isinstance(docs, dict) else DEFAULT_PROFILE
    return value if isinstance(value, str) else DEFAULT_PROFILE


def _lenient(build: Any, entries: Any) -> Any:
    """Build objects from another skill's section, skipping entries this skill cannot read."""
    built = []
    for entry in entries:
        try:
            built.append(build(entry))
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return built


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _sequence(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _other_sections(loaded: dict[str, Any]) -> dict[str, Any]:
    """Leniently read the sections another skill owns that the document graph links to."""
    checks = dict(
        _lenient(
            lambda item: (
                item[0],
                Check(
                    name=item[0],
                    command=tuple(item[1]["command"]),
                    version_command=(
                        tuple(item[1]["version_command"]) if "version_command" in item[1] else None
                    ),
                    applies_to=tuple(item[1].get("applies_to", ())),
                    cwd=item[1].get("cwd", "."),
                    timeout_seconds=float(item[1].get("timeout_seconds", 300)),
                    max_output_bytes=item[1].get("max_output_bytes", 1_000_000),
                    redact=tuple(item[1].get("redact", ())),
                ),
            ),
            _mapping(loaded.get("checks")).items(),
        )
    )
    profiles = dict(
        _lenient(
            lambda item: (item[0], Profile(item[0], tuple(item[1]["checks"]))),
            _mapping(loaded.get("profiles")).items(),
        )
    )
    fitness = tuple(
        _lenient(
            lambda item: FitnessDeclaration(
                name=item["name"],
                check=item["check"],
                rationale=item["rationale"],
                references=tuple(item.get("references", ())),
                applies_to=tuple(item.get("applies_to", ())),
                exceptions=tuple(FitnessException(**value) for value in item.get("exceptions", ())),
            ),
            _sequence(loaded.get("fitness")),
        )
    )
    project = _mapping(loaded.get("project"))
    return {
        "project": ProjectPolicy(
            risk=project.get("risk", ""),
            core_outcome=project.get("core_outcome", ""),
            documents=tuple(
                item for item in _sequence(project.get("documents")) if isinstance(item, str)
            ),
        ),
        "paths": PathPolicy(),
        "checks": checks,
        "profiles": profiles,
        "classifiers": {},
        "fitness": fitness,
        "generated": (),
        "reviewers": {},
        "approval_required": (),
    }


def _profile_role_issues(currency: dict[str, Any], profile: DocumentationProfile) -> list[str]:
    issues: list[str] = []
    roles = currency.get("roles", [])
    for index, role in enumerate(roles if isinstance(roles, list) else []):
        if not isinstance(role, dict):
            continue
        contract = role.get("contract")
        if isinstance(contract, dict):
            name = contract.get("role")
        elif profile.roles_closed:
            name = role.get("name")
        else:
            # Task 0005: an open profile accepts any contract-less role name, as
            # software-engineering 0.13.5 did.
            continue
        if isinstance(name, str) and name not in profile.roles:
            issues.append(
                f"$.docs.currency.roles[{index}]: role {name!r} is not in profile {profile.name!r}"
            )
    return issues


def _role_policy(item: dict[str, Any], profile: DocumentationProfile) -> DocumentRolePolicy:
    contract = DocumentContractPolicy(**item["contract"]) if "contract" in item else None
    role = contract.role if contract is not None else item["name"]
    return DocumentRolePolicy(
        name=item["name"],
        include=tuple(item["include"]),
        index=item.get("index"),
        id_prefix_digits=item["id_prefix_digits"],
        contract=contract,
        states=tuple(item.get("states", ())),
        current_state=item.get("current_state"),
        required_fields=profile.required_fields.get(role, ()),
        distribution=item.get("distribution", "distributed"),
        allow_empty=item.get("allow_empty", False),
    )


def load_manifest(path: str | Path, *, schema_path: str | Path | None = None) -> Manifest:
    """Load and validate the documentation sections without executing or changing anything."""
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
        raise RuntimeError(f"cannot load bundled documentation schema: {exc}") from exc

    validator = jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker())
    issues = _schema_issues(validator, loaded)
    profile: DocumentationProfile | None = None
    if not issues:
        try:
            profile = load_profile(_profile_name(loaded))
        except ProfileError as exc:
            issues.append(f"$.docs.profile: {exc}")
    if selected_version == 2 and "task_inventory" in loaded:
        # v2 scopes task inventory per project; the top-level v1 key stays rejected.
        issues.append("$.task_inventory: unknown key")
    if selected_version == 2 and not issues and profile is not None:
        issues.extend(_v2_project_issues(loaded, manifest_path.parent, profile))
    for index, pattern in enumerate(loaded.get("docs", {}).get("include", [])):
        if not _valid_relative_path(pattern, glob=True):
            issues.append(f"$.docs.include[{index}]: invalid repository-relative glob")
    currency_value = loaded.get("docs", {}).get("currency", {})
    currency = currency_value if isinstance(currency_value, dict) else {}
    if profile is not None:
        issues.extend(_profile_role_issues(currency, profile))
    role_names: set[str] = set()
    roles = currency.get("roles", [])
    for index, role in enumerate(roles if isinstance(roles, list) else []):
        if not isinstance(role, dict):
            continue
        name = role.get("name")
        if isinstance(name, str):
            if name in role_names:
                issues.append(f"$.docs.currency.roles[{index}].name: duplicate name {name!r}")
            role_names.add(name)
        include = role.get("include", [])
        for subindex, pattern in enumerate(include if isinstance(include, list) else []):
            if not _valid_relative_path(pattern, glob=True):
                issues.append(
                    f"$.docs.currency.roles[{index}].include[{subindex}]: "
                    "invalid repository-relative glob"
                )
        index_value = role.get("index")
        if index_value is not None and not _valid_relative_path(index_value):
            issues.append(f"$.docs.currency.roles[{index}].index: invalid repository-relative path")
        if bool(role.get("states")) != bool(role.get("current_state")):
            issues.append(
                f"$.docs.currency.roles[{index}]: states and current_state must be declared together"
            )
        elif role.get("current_state") and role["current_state"] not in role["states"]:
            issues.append(
                f"$.docs.currency.roles[{index}].current_state: must be one of the declared states"
            )
        contract = role.get("contract")
        if isinstance(contract, dict):
            contract_role = contract.get("role")
            # Task 0017: a free label (a name outside the profile's role vocabulary, such as
            # debate-round) may bind to a contract role; a vocabulary name binds only to itself.
            if contract_role != name and (profile is None or name in profile.roles):
                issues.append(
                    f"$.docs.currency.roles[{index}].contract.role: "
                    "must equal the enclosing role name (only a role name outside the "
                    "profile's vocabulary may bind to a different contract role)"
                )
            if contract_role == "handoff":
                expected_states = HANDOFF_STATES
                if tuple(role.get("states", ())) != expected_states:
                    issues.append(
                        f"$.docs.currency.roles[{index}].states: handoff contract requires "
                        f"{list(expected_states)!r}"
                    )
                if role.get("current_state") != "current":
                    issues.append(
                        f"$.docs.currency.roles[{index}].current_state: "
                        "handoff contract requires 'current'"
                    )
    for key in ("required_current_truth", "local_current_truth"):
        pointers = currency.get(key, [])
        for index, pointer in enumerate(pointers if isinstance(pointers, list) else []):
            if not _valid_relative_path(pointer):
                issues.append(f"$.docs.currency.{key}[{index}]: invalid repository-relative path")
    done_evidence_value = currency.get("done_task_evidence", {})
    done_evidence = done_evidence_value if isinstance(done_evidence_value, dict) else {}
    done_includes = done_evidence.get("include", [])
    for index, pattern in enumerate(done_includes if isinstance(done_includes, list) else []):
        if not _valid_relative_path(pattern, glob=True):
            issues.append(
                f"$.docs.currency.done_task_evidence.include[{index}]: "
                "invalid repository-relative glob"
            )
    for field in ("include", "handoffs", "decisions"):
        for index, pattern in enumerate(loaded.get("task_inventory", {}).get(field, [])):
            if not _valid_relative_path(pattern, glob=True):
                issues.append(
                    f"$.task_inventory.{field}[{index}]: invalid repository-relative glob"
                )
    planning_value = loaded.get("task_inventory", {}).get("planning", {})
    planning = planning_value if isinstance(planning_value, dict) else {}
    planning_fields_value = planning.get("fields", {})
    planning_fields = planning_fields_value if isinstance(planning_fields_value, dict) else {}
    for name, spec in planning_fields.items():
        if not isinstance(spec, dict):
            continue
        values = spec.get("values", [])
        order = spec.get("order", [])
        if order and set(order) != set(values):
            issues.append(
                f"$.task_inventory.planning.fields.{name}.order: "
                "must contain every allowed value exactly once"
            )
    for index, name in enumerate(planning.get("default_order", [])):
        spec = planning_fields.get(name)
        if not isinstance(spec, dict):
            issues.append(
                f"$.task_inventory.planning.default_order[{index}]: unknown planning field {name!r}"
            )
        elif not spec.get("order"):
            issues.append(
                f"$.task_inventory.planning.default_order[{index}]: "
                f"planning field {name!r} has no explicit order"
            )
    if issues or profile is None:
        raise ManifestError(sorted(set(issues)))

    other = _other_sections(loaded)
    if loaded["version"] == 2:
        global_roles = tuple(_role_policy(item, profile) for item in currency.get("roles", ()))
        return ManifestV2(
            path=manifest_path,
            version=loaded["version"],
            **other,
            docs=DocsPolicy(
                include=tuple(loaded.get("docs", {}).get("include", ())),
                required_headings=tuple(loaded.get("docs", {}).get("required_headings", ())),
                forbid_legacy_links=loaded.get("docs", {}).get("forbid_legacy_links", False),
                currency=DocsCurrencyPolicy(roles=global_roles),
                profile=profile.name,
            ),
            # V2 has no repository-wide task inventory. The empty value is deliberately
            # non-scanning; v2 consumers must select a DocumentProjectScope instead.
            task_inventory=TaskInventoryPolicy(include=(), handoffs=(), decisions=()),
            raw=loaded,
            document_projects=_v2_project_registry(loaded, manifest_path.parent, profile),
            agent_scheduling=loaded.get("agent_scheduling", {}).get("enabled", False),
            size_gate=SizeGateThresholds(
                max_acceptance_criteria=loaded.get("agent_scheduling", {}).get(
                    "max_acceptance_criteria",
                    SizeGateThresholds().max_acceptance_criteria,
                ),
                max_touched_dirs=loaded.get("agent_scheduling", {}).get(
                    "max_touched_dirs", SizeGateThresholds().max_touched_dirs
                ),
            ),
        )
    return Manifest(
        path=manifest_path,
        version=loaded["version"],
        **other,
        docs=DocsPolicy(
            include=tuple(loaded.get("docs", {}).get("include", ())),
            required_headings=tuple(loaded.get("docs", {}).get("required_headings", ())),
            forbid_legacy_links=loaded.get("docs", {}).get("forbid_legacy_links", False),
            currency=(
                DocsCurrencyPolicy(
                    roles=tuple(_role_policy(item, profile) for item in currency.get("roles", ())),
                    required_current_truth=tuple(currency.get("required_current_truth", ())),
                    local_current_truth=tuple(currency.get("local_current_truth", ())),
                    done_task_evidence=(
                        DoneTaskEvidencePolicy(
                            include=tuple(done_evidence["include"]),
                            headings=tuple(done_evidence["headings"]),
                        )
                        if done_evidence
                        else None
                    ),
                )
                if currency
                else None
            ),
            profile=profile.name,
        ),
        task_inventory=TaskInventoryPolicy(
            include=tuple(loaded.get("task_inventory", {}).get("include", ("docs/tasks/*.md",))),
            handoffs=tuple(
                loaded.get("task_inventory", {}).get("handoffs", ("docs/handoffs/*.md",))
            ),
            decisions=tuple(
                loaded.get("task_inventory", {}).get(
                    "decisions",
                    ("docs/adr/*.md", "docs/decisions/*.md"),
                )
            ),
            planning=(
                TaskPlanningPolicy(
                    fields={
                        name: TaskPlanningFieldPolicy(
                            values=tuple(spec["values"]),
                            order=tuple(spec.get("order", ())),
                        )
                        for name, spec in planning_fields.items()
                    },
                    default_order=tuple(planning.get("default_order", ())),
                )
                if planning
                else None
            ),
        ),
        raw=loaded,
    )
