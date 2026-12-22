"""Project-type documentation profiles, declared as data (ADR 0008 D4; task 0081 AC-2).

A profile is a JSON file under ``assets/profiles/`` named ``<name>.json``. It selects which of
the shipped role contracts a project may adopt, maps record roles to folders, adds required
frontmatter fields per role, and sets defaults for v2 projects. ``engineering.yaml`` selects one
with ``docs.profile: <name>``; absent means ``software``, which reproduces the behaviour of
software-engineering 0.13.3 exactly. Adding a profile means adding a file, not code: role
contracts (states, transitions, required sections) stay in ``documents/contracts.py``.

``roles`` is the set of role contracts a profile adopts. A ``docs.currency.roles`` entry may still
carry a free-form name with no contract (software-engineering 0.13.5 accepted any); a profile
restricts those names to ``roles`` only when it sets ``roles_closed: true`` (task 0005).
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import jsonschema

from ..resources import ResourceError, resource_path, schema_path

DEFAULT_PROFILE = "software"
PROFILE_SCHEMA = "v1/documentation-profile.schema.json"


class ProfileError(ValueError):
    """A requested profile is unknown or its data file is invalid."""


@dataclass(frozen=True)
class DocumentationProfile:
    name: str
    description: str
    roles: tuple[str, ...]
    folders: Mapping[str, str]
    required_fields: Mapping[str, tuple[str, ...]]
    docs_root: str
    metadata_key: str
    roles_closed: bool = False


def profile_directory() -> Path:
    return resource_path("assets", "profiles")


def available_profiles(directory: Path | None = None) -> tuple[str, ...]:
    root = directory if directory is not None else profile_directory()
    return tuple(sorted(path.stem for path in root.glob("*.json") if path.is_file()))


@lru_cache(maxsize=1)
def _validator() -> jsonschema.Draft202012Validator:
    schema = json.loads(schema_path(PROFILE_SCHEMA).read_text(encoding="utf-8"))
    return jsonschema.Draft202012Validator(schema)


def load_profile(name: str, directory: Path | None = None) -> DocumentationProfile:
    """Resolve *name* through the profile registry (the bundled ``assets/profiles``)."""

    root = directory if directory is not None else profile_directory()
    available = available_profiles(root)
    if name not in available:
        raise ProfileError(f"unknown profile {name!r}; available profiles: {list(available)}")
    return _load(str(root / f"{name}.json"))


@lru_cache(maxsize=16)
def _load(path_text: str) -> DocumentationProfile:
    path = Path(path_text)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError, ResourceError) as exc:
        raise ProfileError(f"cannot read profile {path.name}: {exc}") from exc
    errors = sorted(_validator().iter_errors(data), key=lambda item: list(item.absolute_path))
    if errors:
        first = errors[0]
        location = ".".join(str(part) for part in first.absolute_path) or "$"
        raise ProfileError(f"invalid profile {path.name}: {location}: {first.message}")
    if data["name"] != path.stem:
        raise ProfileError(f"invalid profile {path.name}: name {data['name']!r} != file stem")
    roles = tuple(data["roles"])
    outside = sorted(
        {role for role in (*data["folders"], *data["required_fields"]) if role not in roles}
    )
    if outside:
        raise ProfileError(f"invalid profile {path.name}: roles not declared in roles: {outside}")
    return DocumentationProfile(
        name=data["name"],
        description=data["description"],
        roles=roles,
        folders=dict(data["folders"]),
        required_fields={role: tuple(fields) for role, fields in data["required_fields"].items()},
        docs_root=data["defaults"]["docs_root"],
        metadata_key=data["defaults"]["metadata_key"],
        roles_closed=data.get("roles_closed", False),
    )
