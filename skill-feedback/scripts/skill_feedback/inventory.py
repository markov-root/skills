"""Skill and path discovery seam for skill-feedback."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from functools import lru_cache
from pathlib import Path

from .model import (
    FeedbackError,
    NotFound,
    SELF_INSTRUMENTED_MARKER,
    SKILL_NAME_PATTERN,
    WRAPPER_MARKER,
    _is_plugin_reference,
    _validate_skill_name,
    _validate_skill_reference,
)
from .storage import FEEDBACK_HOME

HOME = Path(os.environ.get("HOME", str(Path.home())))


def known_skills() -> list[str]:
    """Return inventory, installed, system, and pending-outbox skill names."""
    names = {entry["name"] for entry in _inventory()["entries"]}
    # Deliberately not SKILL.md-gated (task 0019 F2 applies to the inventory):
    # this is the record allow-list, and an unreadable installed copy (e.g. a
    # harness-owned system skill) must still be recordable to the pending outbox.
    for root in (CLAUDE_SKILLS, AGENTS_SKILLS, CODEX_SKILLS):
        if root.is_dir():
            try:
                names.update(
                    path.name
                    for path in root.iterdir()
                    if path.is_dir() and SKILL_NAME_PATTERN.fullmatch(path.name)
                )
            except OSError:
                pass
    codex_system = CODEX_SKILLS / ".system"
    if codex_system.is_dir():
        try:
            names.update(path.name for path in codex_system.iterdir() if path.is_dir())
        except OSError:
            pass
    outbox = FEEDBACK_HOME / "note-outbox"
    try:
        if outbox.is_dir():
            names.update(path.name for path in outbox.iterdir() if path.is_dir())
    except OSError:
        pass
    return sorted(names)


__all__: tuple[str, ...] = ()

REGISTRY_OVERRIDE = (
    Path(os.environ["SKI_REGISTRY"]).expanduser()
    if os.environ.get("SKI_REGISTRY")
    else None
)

MANAGER_COMMAND = os.environ.get("SKILL_MANAGER_COMMAND", "skill")

MANAGER_EXPLICIT = "SKILL_MANAGER_COMMAND" in os.environ

CLAUDE_SKILLS = Path(
    os.environ.get("SKI_CLAUDE_SKILLS", HOME / ".claude" / "skills")
).expanduser()

AGENTS_SKILLS = Path(
    os.environ.get("SKI_AGENTS_SKILLS", HOME / ".agents" / "skills")
).expanduser()

CODEX_SKILLS = Path(
    os.environ.get(
        "SKI_CODEX_SKILLS",
        Path(os.environ.get("CODEX_HOME", HOME / ".codex")) / "skills",
    )
).expanduser()

SKILLS_HOME = Path(os.environ.get("SKILLS_HOME", HOME / "Skills")).expanduser()

_INVENTORY_CACHE: dict | None = None


def _inventory_from_registry_override() -> dict:
    assert REGISTRY_OVERRIDE is not None
    entries = []
    errors = []
    if not REGISTRY_OVERRIDE.is_dir():
        return {
            "ready": False,
            "source": "registry_override",
            "contract_version": 1,
            "entries": [],
            "error": f"registry override is not a directory: {REGISTRY_OVERRIDE}",
        }
    try:
        manifests = sorted(REGISTRY_OVERRIDE.glob("*.toml"))
    except OSError as exc:
        return {
            "ready": False,
            "source": "registry_override",
            "contract_version": 1,
            "entries": [],
            "error": f"cannot enumerate registry override: {exc}",
        }
    import tomllib  # deferred: only legacy registry manifests are TOML (task 0034)

    for path in manifests:
        try:
            manifest = tomllib.loads(path.read_text())
        except (tomllib.TOMLDecodeError, OSError) as exc:
            errors.append(f"{path.name}: {exc}")
            entries.append(
                {
                    "name": path.stem,
                    "capability": None,
                    "invoke": None,
                    "source": None,
                    "executables": {},
                    "invalid": str(exc),
                }
            )
            continue
        raw_source = manifest.get("skill_dir") or manifest.get("claude_skill_dir")
        source = Path(os.path.expanduser(raw_source)) if raw_source else None
        if source is not None and not source.is_absolute():
            source = (path.parent / source).resolve()
        cli = manifest.get("cli")
        declared = cli.get("executables", {}) if isinstance(cli, dict) else {}
        entries.append(
            {
                "name": manifest.get("name", path.stem),
                "capability": manifest.get("type"),
                "invoke": manifest.get("invoke"),
                "source": str(source) if source is not None else None,
                "executables": declared if isinstance(declared, dict) else {},
                "invalid": None,
            }
        )
    return {
        "ready": bool(entries) and not errors,
        "source": "registry_override",
        "contract_version": 1,
        "entries": entries,
        "error": "; ".join(errors)
        if errors
        else (None if entries else "inventory is empty"),
    }


def _inventory_from_manager() -> dict:
    try:
        result = subprocess.run(
            [MANAGER_COMMAND, "list", "--json"],
            text=True,
            capture_output=True,
            check=False,
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {
            "ready": False,
            "source": "skill-manager",
            "contract_version": None,
            "entries": [],
            "error": f"cannot execute Skill Manager inventory: {exc}",
        }
    if result.returncode:
        detail = (result.stderr or result.stdout).strip().replace("\n", " ")
        return {
            "ready": False,
            "source": "skill-manager",
            "contract_version": None,
            "entries": [],
            "error": (
                f"Skill Manager inventory exited {result.returncode}"
                + (f": {detail[:500]}" if detail else "")
            ),
        }
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        return {
            "ready": False,
            "source": "skill-manager",
            "contract_version": None,
            "entries": [],
            "error": f"Skill Manager inventory returned invalid JSON: {exc}",
        }
    version = payload.get("contract_version") if isinstance(payload, dict) else None
    data = payload.get("data") if isinstance(payload, dict) else None
    raw_entries = data.get("entries") if isinstance(data, dict) else None
    if (
        version != 2
        or payload.get("operation") != "list"
        or payload.get("outcome") != "current"
        or not isinstance(raw_entries, list)
    ):
        return {
            "ready": False,
            "source": "skill-manager",
            "contract_version": version,
            "entries": [],
            "error": "unsupported or unsuccessful Skill Manager inventory contract",
        }
    entries = []
    errors = []
    seen_names = set()
    for index, raw in enumerate(raw_entries):
        if not isinstance(raw, dict):
            errors.append(f"entry {index} is not an object")
            continue
        name = raw.get("name")
        if not isinstance(name, str) or not SKILL_NAME_PATTERN.fullmatch(name):
            errors.append(f"entry {index} has invalid capability name")
            continue
        if name in seen_names:
            errors.append(f"{name}: duplicate capability name")
            continue
        seen_names.add(name)
        capability = raw.get("capability")
        source = raw.get("source")
        executables = raw.get("executables")
        if not isinstance(capability, str):
            errors.append(f"{name}: capability is not a string")
            continue
        if source is not None and not isinstance(source, str):
            errors.append(f"{name}: source is not a string or null")
            continue
        if not isinstance(executables, dict) or not all(
            isinstance(key, str) and isinstance(value, str)
            for key, value in executables.items()
        ):
            errors.append(f"{name}: executables is not a string map")
            continue
        entries.append(
            {
                "name": name,
                "capability": capability,
                "invoke": None,
                "source": source,
                "executables": executables,
                "invalid": None,
            }
        )
    return {
        "ready": bool(entries) and not errors,
        "source": "skill-manager",
        "contract_version": version,
        "entries": entries,
        "error": "; ".join(errors)
        if errors
        else (None if entries else "inventory is empty"),
    }


def _read_frontmatter_name(md_path: Path) -> str | None:
    """Return the SKILL.md frontmatter ``name``, or None if it cannot be parsed."""
    if not md_path.is_file():
        return None
    try:
        lines = md_path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    if not lines or lines[0].strip() != "---":
        return None
    for line in lines[1:]:
        if line.strip() == "---":
            break
        m = re.match(r"^name:\s*(.+?)\s*$", line)
        if m:
            return m.group(1).strip().strip("\"'")
    return None


def _artifact_root(repo: Path) -> Path:
    """The shippable artifact dir for a skill root (public/ under B-workspace)."""
    cand = repo / "public"
    return cand if cand.is_dir() else repo


def _scripts_executables(skill_artifact: Path) -> dict:
    """Executable scripts under ``scripts/``, keyed by command name."""
    scripts = skill_artifact / "scripts"
    if not scripts.is_dir():
        return {}
    out: dict[str, str] = {}
    try:
        for path in sorted(scripts.iterdir()):
            if path.is_file() and os.access(path, os.X_OK):
                # Task 0015: ``homelab`` and ``homelab.py`` share a stem; key the
                # later one by its full name so neither hides the other.
                key = path.stem if path.stem not in out else path.name
                out[key] = f"scripts/{path.name}"
    except OSError:
        return {}
    return out


def _cli_json_commands(skill_artifact: Path) -> dict | None:
    """Commands an artifact declares in ``assets/cli.json``, else None (task 0015).

    ``assets/cli.json`` is the command contract Skill Manager publishes PATH
    launchers from, so it is the authoritative declaration of the agent-facing
    CLI. A file without a ``commands`` object declares no command (it may carry
    only ``feedback.envelope``). A malformed declaration raises ValueError so the
    inventory entry is reported invalid instead of silently re-derived."""
    path = skill_artifact / "assets" / "cli.json"
    if not path.is_file():
        return None
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        raise ValueError(f"assets/cli.json is unreadable: {exc}") from exc
    if not isinstance(manifest, dict):
        raise ValueError("assets/cli.json is not a JSON object")
    commands = manifest.get("commands")
    if commands is None:
        return None
    if not isinstance(commands, dict):
        raise ValueError("assets/cli.json commands is not an object")
    out: dict[str, str] = {}
    for name, spec in commands.items():
        target = spec.get("path") if isinstance(spec, dict) else None
        if not isinstance(target, str) or not target:
            raise ValueError(f"assets/cli.json command {name!r} has no path")
        normal = os.path.normpath(target)
        if os.path.isabs(normal) or normal.split(os.sep)[0] == "..":
            raise ValueError(
                f"assets/cli.json command {name!r} path leaves the artifact"
            )
        out[name] = normal
    return out or None


def _carries_feedback_marker(path: Path) -> bool:
    try:
        with path.open(encoding="utf-8") as handle:
            head = handle.read(4096)
    except (OSError, UnicodeDecodeError):
        return False
    return WRAPPER_MARKER in head or SELF_INSTRUMENTED_MARKER in head


def _declared_cli(skill_artifact: Path) -> dict:
    """Declared CLI boundary of a filesystem-discovered artifact (task 0015).

    1. ``assets/cli.json`` commands, when present, are the declaration; other
       executable scripts are reported as undeclared, not counted.
    2. Without one, a Feedback-owned adapter in ``scripts/`` is the skill's
       opt-in; every executable script then counts, conservatively, because
       nothing says which of them agents actually invoke (an adapter beside a
       public raw target must not hide that target).
    3. Otherwise nothing is declared; executables are listed as undeclared."""
    executables = _scripts_executables(skill_artifact)
    declared = _cli_json_commands(skill_artifact)
    if declared is not None:
        paths = set(declared.values())
        return {
            "declaration": "cli-json",
            "executables": declared,
            "undeclared_executables": {
                name: target
                for name, target in executables.items()
                if os.path.normpath(target) not in paths
            },
        }
    if any(
        _carries_feedback_marker(skill_artifact / target)
        for target in executables.values()
    ):
        return {
            "declaration": "feedback-adapter",
            "executables": executables,
            "undeclared_executables": {},
        }
    return {
        "declaration": None,
        "executables": {},
        "undeclared_executables": executables,
    }


def _installed_skill_dirs(root: Path) -> list[tuple[str, Path]]:
    """Installed skill directories under one harness root, sorted by name.

    A directory counts only when it holds a readable ``SKILL.md`` (task 0019 F2):
    a stray pattern-named folder is not a skill. The display name is the directory
    name when it is a valid skill name, else the SKILL.md frontmatter ``name``."""
    if not root.is_dir():
        return []
    found = []
    try:
        subs = sorted(root.iterdir())
    except OSError:
        return []
    for sub in subs:
        try:
            if not sub.is_dir() or not (sub / "SKILL.md").is_file():
                continue
        except OSError:
            continue
        name = (
            sub.name
            if SKILL_NAME_PATTERN.fullmatch(sub.name)
            else _read_frontmatter_name(sub / "SKILL.md")
        )
        if name:
            found.append((name, sub))
    return found


_SOURCE_SKILLS_CACHE: dict[Path, dict[str, Path]] = {}
_SOURCE_REPOS_CACHE: dict[Path, dict[str, Path]] = {}


def _declared_skill(repo: Path) -> tuple[str, Path] | None:
    """The (name, artifact-owning root) a source repo declares through a SKILL.md.

    Order: B-workspace ``public/SKILL.md``, repo-root ``SKILL.md``, legacy
    ``skill/SKILL.md``, then the recorded child-folder deviation (task 0069), whose
    root is that child folder."""
    for md in (
        repo / "public" / "SKILL.md",
        repo / "SKILL.md",
        repo / "skill" / "SKILL.md",
    ):
        name = _read_frontmatter_name(md)
        if name:
            return name, repo
    try:
        children = sorted(p for p in repo.iterdir() if p.is_dir())
    except OSError:
        children = []
    for child in children:
        name = _read_frontmatter_name(child / "SKILL.md")
        if name:
            return name, child
    return None


def _source_repositories() -> list[Path]:
    try:
        return sorted(p for p in SKILLS_HOME.iterdir() if p.is_dir())
    except OSError as exc:
        raise FeedbackError(
            f"cannot enumerate skill source home {SKILLS_HOME}: {exc}"
        ) from exc


def _source_skills() -> dict[str, Path]:
    """Name -> artifact-owning root for every SKILL.md-declared source repo.

    Scanned once per process (task 0019) in sorted order; on a duplicate name the
    first sorted repo wins — the same tie-break as :func:`source_repo_by_name`, so
    inventory and the record path cannot split-brain (task 0019 F1)."""
    cached = _SOURCE_SKILLS_CACHE.get(SKILLS_HOME)
    if cached is not None:
        return cached
    found: dict[str, Path] = {}
    if SKILLS_HOME.is_dir():
        try:
            repositories = _source_repositories()
        except FeedbackError:
            repositories = []
        for repo in repositories:
            declared = _declared_skill(repo)
            if declared and declared[0] not in found:
                found[declared[0]] = declared[1]
    _SOURCE_SKILLS_CACHE[SKILLS_HOME] = found
    return found


def _inventory_from_filesystem() -> dict:
    """Synthesize the skill inventory from installed + source skill artifacts.

    Skills.sh installs skills under the harness skill directories; the monorepo
    keeps writable source artifacts under ``SKILLS_HOME/<name>/public``. When
    neither ``SKI_REGISTRY`` nor an explicit ``SKILL_MANAGER_COMMAND`` is set we
    discover from these, so the retired Skill Manager is never invoked.
    """
    seen: dict[str, Path] = {}

    def add(name: str, root: Path) -> None:
        if name and name not in seen:
            seen[name] = root

    for name, root in _source_skills().items():
        add(name, root)

    for root in (CLAUDE_SKILLS, AGENTS_SKILLS, CODEX_SKILLS, CODEX_SKILLS / ".system"):
        for name, sub in _installed_skill_dirs(root):
            add(name, sub)

    entries: list[dict] = []
    for name in sorted(seen):
        root = seen[name]
        artifact = _artifact_root(root)
        try:
            cli = _declared_cli(artifact)
            invalid = None
        except ValueError as exc:
            cli = {"declaration": "cli-json", "executables": {}}
            invalid = str(exc)
        entries.append(
            {
                "name": name,
                "capability": "cli" if (artifact / "scripts").is_dir() else None,
                "invoke": None,
                "source": str(artifact),
                "invalid": invalid,
                "undeclared_executables": {},
                **cli,
            }
        )
    return {
        "ready": bool(entries),
        "source": "skills-sh-filesystem",
        "contract_version": 1,
        "entries": entries,
        "error": None if entries else "no installed or source skill artifacts found",
    }


def _inventory() -> dict:
    global _INVENTORY_CACHE
    if _INVENTORY_CACHE is not None:
        return _INVENTORY_CACHE
    if REGISTRY_OVERRIDE is not None:
        _INVENTORY_CACHE = _inventory_from_registry_override()
    elif MANAGER_EXPLICIT:
        _INVENTORY_CACHE = _inventory_from_manager()
    else:
        _INVENTORY_CACHE = _inventory_from_filesystem()
    return _INVENTORY_CACHE


def registry_skill_dir(name: str) -> Path | None:
    """Return the source directory reported by the authoritative inventory."""
    _validate_skill_name(name)
    entry = next(
        (item for item in _inventory()["entries"] if item["name"] == name),
        None,
    )
    raw = entry.get("source") if entry else None
    return Path(os.path.expanduser(raw)) if raw else None


def installed_skill_dir(name: str) -> Path | None:
    _validate_skill_name(name)
    candidates = (
        CLAUDE_SKILLS / name,
        AGENTS_SKILLS / name,
        CODEX_SKILLS / name,
        CODEX_SKILLS / ".system" / name,
    )
    # Deliberately not SKILL.md-gated (unlike inventory, task 0019 F2): a record
    # for an unreadable installed copy must still reach the pending outbox.
    return next((path for path in candidates if path.exists()), None)


def _repo_root(start: Path) -> Path:
    """Nearest ancestor that owns the skill: has .git or a skill.toml.

    Falls back to the parent of a ``skill/`` dir, else *start* itself. This keeps
    feedback at the repo root (matching the existing docs/feedback convention)
    even when the registry points at a symlinked or nested skill dir.
    """
    for ancestor in (start, *start.parents):
        if (ancestor / ".git").exists() or (ancestor / "skill.toml").is_file():
            return ancestor
    if start.name == "skill":
        return start.parent
    return start


def source_repo_by_name(name: str) -> Path | None:
    """Repo under SKILLS_HOME that declares this ``name`` (SKILL.md or skill.toml).

    A repo that *declares* it owns the skill is authoritative for its feedback —
    this beats the registry when a skill was installed as a copy (registry points
    at the copy) rather than symlinked to source.
    """
    if not SKILLS_HOME.is_dir():
        return None
    # Memoised per process (task 0019): feedback_dir() calls this for every skill
    # a command touches, and each uncached call re-read every SKILL.md in the home.
    by_name = _SOURCE_REPOS_CACHE.get(SKILLS_HOME)
    if by_name is None:
        by_name = {}
        for repo in _source_repositories():
            declared = _declared_name(repo)
            if declared and declared not in by_name:
                by_name[declared] = repo
        _SOURCE_REPOS_CACHE[SKILLS_HOME] = by_name
    return by_name.get(name)


def _declared_name(repo: Path) -> str | None:
    """The skill name a repo declares, from SKILL.md or legacy skill.toml.

    Prefers the B-workspace ``public/SKILL.md``, then a repo-root or legacy
    ``skill/SKILL.md``, then the recorded layout deviation: a direct child
    folder holding ``SKILL.md`` (task 0069, e.g. ``skill-manager/``), then
    ``skill.toml`` for surviving legacy repos.
    """
    declared = _declared_skill(repo)
    if declared:
        return declared[0]
    manifest = repo / "skill.toml"
    if manifest.is_file():
        import tomllib  # deferred (task 0034)

        try:
            declared = tomllib.loads(manifest.read_text()).get("name")
            if declared:
                return declared
        except (tomllib.TOMLDecodeError, OSError):
            pass
    return None


@lru_cache(maxsize=8)
def _working_tree_root(cwd: Path) -> Path | None:
    try:
        result = subprocess.run(
            ["git", "-C", str(cwd), "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
    except (OSError, UnicodeError, subprocess.TimeoutExpired):
        return None
    if result.returncode:
        return None
    root = Path(result.stdout.rstrip("\n"))
    return root if root.is_absolute() else None


def worktree_feedback_dir(name: str) -> Path | None:
    """The current checkout's existing, in-tree monorepo feedback directory."""
    if not SKILL_NAME_PATTERN.fullmatch(name):
        return None
    try:
        root = _working_tree_root(Path.cwd())
        if root is None:
            return None
        directory = root / name / "dev" / "docs" / "feedback"
        if directory.is_dir() and directory.resolve().is_relative_to(root):
            return directory
    except (OSError, RuntimeError):
        pass
    return None


def feedback_dir(name: str, override: str | None = None) -> Path:
    """Resolve where feedback for *name* should be read or written.

    Preference order:
      1. explicit --dir override
      2. the current git worktree's existing ``<name>/dev/docs/feedback``
      3. a source repo under SKILLS_HOME that declares ``name`` (public/
         SKILL.md, a repo-root or legacy ``skill/SKILL.md``, or the recorded
         child-folder deviation) — the source workspace wins over any
         installed copy
      4. the source repo behind the registry ``skill_dir`` (follow symlinks, walk
         up to the nearest .git / skill.toml)
      5. the installed skill dir itself (vendored skills with no source repo)
      6. an installed Claude, Agent Skills, or Codex system skill directory

    Plugin references (``plugin:name``) have no local source workspace; this
    raises NotFound and the caller routes their notes to the private outbox.
    """
    _validate_skill_reference(name)
    if override:
        return Path(override).expanduser().resolve() / "docs" / "feedback"
    if _is_plugin_reference(name):
        raise NotFound(
            f"plugin skill {name!r} has no local source workspace; "
            "qualitative notes are held in the private outbox instead"
        )

    directory = worktree_feedback_dir(name)
    if directory is not None:
        return directory

    repo = source_repo_by_name(name)
    if repo is not None:
        return _resolve_feedback_root(repo).absolute()

    skill_dir = registry_skill_dir(name)
    if skill_dir is not None:
        real = skill_dir.resolve() if skill_dir.exists() else skill_dir
        return _resolve_feedback_root(real).absolute()

    installed = installed_skill_dir(name)
    if installed is not None:
        return _resolve_feedback_root(installed.resolve())

    raise NotFound(
        f"unknown skill {name!r}: no registry entry or installed skill directory.\n"
        f"known skills: {', '.join(known_skills()) or '(registry empty)'}\n"
        f"pass --dir PATH to write feedback somewhere explicit."
    )


# Task 0093 AC-4: whether a skill id has a canonical source home its notes are
# delivered to. Plugin and capability references (``plugin:name``, ``mcp:x``)
# never do: their notes live in the private outbox for good, and `where`,
# `onboard` and `doctor` say so instead of implying a writable source.
HOME_CANONICAL = "canonical"
HOME_NONE = "no_canonical_home"


def canonical_home_state(name: str, override: str | None = None) -> str:
    """``no_canonical_home`` for a plugin reference without --dir, else ``canonical``."""
    if override is None and _is_plugin_reference(name):
        return HOME_NONE
    return HOME_CANONICAL


def no_canonical_home_skills() -> list[dict]:
    """Plugin references that hold notes in the outbox, with their note-file count.

    The outbox directory name maps ':' to '--' (task 0069); the reverse mapping
    takes the first '--', which is unambiguous for Agent Skills names (the spec
    forbids consecutive hyphens). Content-free: ids and counts only.
    """
    root = FEEDBACK_HOME / "note-outbox"
    found = []
    try:
        directories = sorted(path for path in root.iterdir() if path.is_dir())
    except OSError:
        return []
    for directory in directories:
        if "--" not in directory.name:
            continue
        reference = directory.name.replace("--", ":", 1)
        try:
            _validate_skill_reference(reference)
        except FeedbackError:
            continue
        feedback = directory / "docs" / "feedback"
        try:
            files = sum(1 for path in feedback.glob("*.md") if path.is_file())
        except OSError:
            files = 0
        found.append(
            {"skill": reference, "home_state": HOME_NONE, "note_files": files}
        )
    return found


def _resolve_feedback_root(target: Path) -> Path:
    """Docs-feedback home for a skill root, honouring the <name>/{public,dev} layout.

    Under the B-workspace shape the writable factory owns ``dev/docs/feedback``;
    legacy and installed (non-B-workspace) skills keep ``docs/feedback``. The
    recorded child-folder deviation (task 0069) maps to the enclosing
    workspace's ``dev/docs/feedback`` when that exists.
    """
    if target.name == "public" and (target.parent / "dev").is_dir():
        return target.parent / "dev" / "docs" / "feedback"
    if (target / "dev").is_dir():
        return target / "dev" / "docs" / "feedback"
    if (
        _read_frontmatter_name(target / "SKILL.md")
        and (target.parent / "dev").is_dir()
        and not (target.parent / "public").is_dir()
    ):
        return target.parent / "dev" / "docs" / "feedback"
    return target / "docs" / "feedback"


def inside_installed_copy(path: Path) -> bool:
    """Whether *path* resolves inside a harness's installed skill directory.

    Notes written there live in a deployed copy that a reinstall or upgrade
    replaces, so they are not upgrade-durable (task 0019 F3)."""
    try:
        resolved = path.resolve()
    except OSError:
        return False
    for root in (CLAUDE_SKILLS, AGENTS_SKILLS, CODEX_SKILLS):
        try:
            resolved.relative_to(root.resolve())
        except (OSError, ValueError):
            continue
        return True
    return False


def _path_is_writable(path: Path) -> bool:
    """Check whether *path* can be created/written without mutating it."""
    candidate = path
    while not candidate.exists() and candidate != candidate.parent:
        candidate = candidate.parent
    return candidate.is_dir() and os.access(candidate, os.W_OK | os.X_OK)


# ---- task 0067: which artifact copy and version a note was recorded against ----

_VERSION_TEXT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.+_-]{0,63}$")


def read_skill_version(md_path: Path) -> str | None:
    """``metadata.version`` (or a top-level ``version``) from a SKILL.md frontmatter.

    Returns None when the file is missing, unparseable, or the value is not a
    plain version token; a version is never guessed.
    """
    try:
        lines = md_path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return None
    if not lines or lines[0].strip() != "---":
        return None
    in_metadata = False
    top_level: str | None = None
    for line in lines[1:]:
        if line.strip() == "---":
            break
        if not line.strip():
            continue
        if line[:1] not in (" ", "\t"):
            in_metadata = line.strip() == "metadata:"
            match = re.match(r"^version:\s*(.+?)\s*$", line)
            if match:
                top_level = match.group(1).strip().strip("\"'")
            continue
        if in_metadata:
            match = re.match(r"^\s+version:\s*(.+?)\s*$", line)
            if match:
                value = match.group(1).strip().strip("\"'")
                return value if _VERSION_TEXT.fullmatch(value) else None
    if top_level and _VERSION_TEXT.fullmatch(top_level):
        return top_level
    return None


def _source_skill_md(name: str) -> Path | None:
    """The source-workspace SKILL.md for *name*, or None when only installs exist."""
    repo = source_repo_by_name(name)
    if repo is None:
        skill_dir = registry_skill_dir(name)
        if skill_dir is None or not skill_dir.exists():
            return None
        real = skill_dir.resolve()
        try:
            real.relative_to(SKILLS_HOME.resolve())
        except ValueError:
            return None  # the registry points at an installed copy, not a source
        repo = real
    for md in (
        repo / "public" / "SKILL.md",
        repo / "SKILL.md",
        repo / "skill" / "SKILL.md",
    ):
        if md.is_file():
            return md
    try:
        children = sorted(p for p in repo.iterdir() if p.is_dir())
    except OSError:
        children = []
    for child in children:
        if _read_frontmatter_name(child / "SKILL.md"):
            return child / "SKILL.md"
    return None


def _version_order(value: str | None) -> tuple[int, ...] | None:
    if not value:
        return None
    parts = value.split("-", 1)[0].split("+", 1)[0].split(".")
    if not all(part.isdigit() for part in parts):
        return None
    return tuple(int(part) for part in parts)


def resolve_skill_version(name: str) -> dict:
    """Version capture for a note recorded without ``--skill-version`` (task 0067).

    ``version``/``copy`` come from the SKILL.md the CLI resolves for *name*: the
    source workspace when one exists (the same preference as :func:`feedback_dir`),
    else the installed copy. ``installed_version`` is the installed copy's version
    when that copy is a separate file from the source, so a stale install stays
    visible; ``installed_stale`` is True only when both versions parse and the
    installed one is older, None when undecidable. Nothing is inferred: a field is
    None when its file or value is absent.
    """
    capture = {
        "version": None,
        "copy": None,
        "installed_version": None,
        "installed_stale": None,
    }
    try:
        _validate_skill_name(name)
        source_md = _source_skill_md(name)
        installed = installed_skill_dir(name)
    except FeedbackError:
        return capture
    installed_md = installed / "SKILL.md" if installed is not None else None
    if installed_md is not None and not installed_md.is_file():
        installed_md = None
    source_version = read_skill_version(source_md) if source_md else None
    installed_version = read_skill_version(installed_md) if installed_md else None
    if source_version is not None:
        capture["version"], capture["copy"] = source_version, "source"
    elif installed_version is not None:
        capture["version"], capture["copy"] = installed_version, "installed"
    separate_copy = installed_md is not None and not (
        source_md is not None and installed_md.resolve() == source_md.resolve()
    )
    if separate_copy and capture["copy"] == "source" and installed_version:
        capture["installed_version"] = installed_version
        newer = _version_order(source_version)
        older = _version_order(installed_version)
        if newer is not None and older is not None:
            capture["installed_stale"] = older < newer
    return capture


# ---- task 0066: release dates from a skill's CHANGELOG ----

_RELEASE_HEADING = re.compile(
    r"^## \[?(?P<version>[0-9][A-Za-z0-9.+_-]*)\]? — (?P<date>\d{4}-\d{2}-\d{2})[ \t]*$",
    re.MULTILINE,
)


def skill_changelog(name: str) -> Path | None:
    """The CHANGELOG.md beside the SKILL.md resolved for *name* (source first)."""
    _validate_skill_name(name)
    md = _source_skill_md(name)
    if md is None:
        installed = installed_skill_dir(name)
        md = installed / "SKILL.md" if installed is not None else None
    if md is None:
        return None
    changelog = md.parent / "CHANGELOG.md"
    return changelog if changelog.is_file() else None


def changelog_releases(text: str) -> list[dict]:
    """Dated ``## X — YYYY-MM-DD`` releases in file order, with their section text."""
    matches = list(_RELEASE_HEADING.finditer(text))
    releases = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        releases.append(
            {
                "version": match.group("version"),
                "date": match.group("date"),
                "section": text[match.start() : end].rstrip() + "\n",
            }
        )
    return releases


def newest_release(name: str) -> str | None:
    """The newest dated release in *name*'s CHANGELOG (task 0092 AC-3).

    Newest by date; on a tie the heading nearer the top wins (newest on top).
    None when the skill has no CHANGELOG or no dated release heading.
    """
    changelog = skill_changelog(name)
    if changelog is None:
        return None
    try:
        text = changelog.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise FeedbackError(f"cannot read {changelog}: {exc}") from exc
    releases = changelog_releases(text)
    if not releases:
        return None
    return max(releases, key=lambda item: item["date"])["version"]


def release_window(name: str, version: str) -> dict:
    """Locate release *version* in *name*'s CHANGELOG.

    Returns ``{version, date, previous_version, previous_date, changelog,
    section_sha256}``. ``previous_*`` is the nearest older release with a strictly
    earlier date (same-day releases share one window), None for the first release.
    Raises NotFound when the CHANGELOG or the release heading is absent.
    """
    changelog = skill_changelog(name)
    if changelog is None:
        raise NotFound(f"no CHANGELOG.md found for skill {name!r}")
    try:
        text = changelog.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise FeedbackError(f"cannot read {changelog}: {exc}") from exc
    releases = changelog_releases(text)
    position = next(
        (i for i, item in enumerate(releases) if item["version"] == version), None
    )
    if position is None:
        raise NotFound(
            f"release {version!r} has no `## {version} — YYYY-MM-DD` heading in "
            f"{changelog}"
        )
    release = releases[position]
    previous = next(
        (item for item in releases[position + 1 :] if item["date"] < release["date"]),
        None,
    )
    return {
        "version": release["version"],
        "date": release["date"],
        "previous_version": previous["version"] if previous else None,
        "previous_date": previous["date"] if previous else None,
        "changelog": str(changelog),
        "section_sha256": hashlib.sha256(release["section"].encode()).hexdigest(),
    }
