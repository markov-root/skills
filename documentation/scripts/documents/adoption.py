"""Preview-first adoption of the ``docs:`` section of ``engineering.yaml`` (ADR 0008 D4).

``documentation init`` writes or extends only the documentation-owned section and never touches
another skill's keys. The file is edited as text so comments and formatting elsewhere survive:

- no ``engineering.yaml``: create ``version: 1`` plus a starter ``docs:`` section;
- a manifest without ``docs:``: append the starter section (v1 only; a v2 manifest needs reviewed
  ``docs.currency.projects`` that a starter cannot invent);
- a block-style ``docs:`` without ``profile``: insert ``profile: NAME`` as its first key;
- ``docs.profile`` already NAME: nothing to do; a different profile is refused.

The candidate text is parsed and validated against the documentation schema before anything is
written, and the write is atomic.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import jsonschema
import yaml

from ..policy.manifest import _schema_path
from ..policy.manifest_core import _schema_issues, _StrictSafeLoader
from ..policy.profiles import load_profile

MANIFEST = "engineering.yaml"
_TOP_LEVEL_DOCS = re.compile(r"^docs:[ \t]*(#.*)?$")
_TOP_LEVEL_KEY = re.compile(r"^[A-Za-z_][\w-]*:")


class AdoptionError(ValueError):
    """The docs section cannot be adopted safely without a human edit."""


@dataclass(frozen=True)
class AdoptionPlan:
    target: Path
    profile: str
    action: str  # create | append | insert-profile | unchanged
    apply: bool
    manifest_text: str
    scaffold: tuple[str, ...] = ()

    @property
    def changed(self) -> bool:
        return self.apply and self.action != "unchanged"

    def to_dict(self) -> dict[str, Any]:
        return {
            "target": str(self.target),
            "profile": self.profile,
            "mode": "apply" if self.apply else "dry-run",
            "action": self.action,
            "changed": self.changed,
            "manifest_preview": self.manifest_text,
            "scaffold": list(self.scaffold),
        }


def starter_section(profile: str, roles: tuple[str, ...] = ()) -> str:
    section = f'docs:\n  profile: {profile}\n  include:\n    - "docs/**/*.md"\n'
    if not roles:
        return section
    return section + "  currency:\n" + _roles_block(profile, roles)


def _roles_block(profile: str, roles: tuple[str, ...]) -> str:
    folders = load_profile(profile).folders
    lines = ["    roles:"]
    for role in roles:
        folder = f"docs/{folders[role]}"
        lines += [
            f"      - name: {role}",
            f'        include: ["{folder}/[0-9][0-9][0-9][0-9]-*.md"]',
            f'        index: "{folder}/README.md"',
            "        id_prefix_digits: 4",
            f"        contract: {{ version: 1, role: {role} }}",
        ]
    return "\n".join(lines) + "\n"


def scaffold_paths(profile: str, roles: tuple[str, ...]) -> tuple[str, ...]:
    """The index README of each role's folder; the folder is created with it (task 0018)."""
    folders = load_profile(profile).folders
    return tuple(f"docs/{folders[role]}/README.md" for role in roles)


def _check_roles(profile: str, roles: tuple[str, ...]) -> None:
    folders = load_profile(profile).folders
    unknown = [role for role in roles if role not in folders]
    if unknown:
        raise AdoptionError(
            f"init --roles scaffolds record roles with a folder in profile {profile!r} "
            f"({', '.join(sorted(folders))}); declare {', '.join(unknown)} by hand"
        )
    if len(set(roles)) != len(roles):
        raise AdoptionError("init --roles lists a role more than once")


def _load(text: str) -> dict[str, Any]:
    try:
        loaded = yaml.load(text, Loader=_StrictSafeLoader)
    except yaml.YAMLError as exc:
        raise AdoptionError(f"{MANIFEST} is not valid YAML: {exc}") from exc
    if loaded is None:
        return {}
    if not isinstance(loaded, dict):
        raise AdoptionError(f"{MANIFEST} must be a mapping")
    return loaded


def _validate(text: str) -> None:
    loaded = _load(text)
    version = loaded.get("version")
    schema = json.loads(
        _schema_path(version if version in (1, 2) else 1).read_text(encoding="utf-8")
    )
    issues = _schema_issues(jsonschema.Draft202012Validator(schema), loaded)
    if issues:
        raise AdoptionError("refusing to write an invalid docs section: " + "; ".join(issues))


def _insert_profile(text: str, profile: str) -> str:
    lines = text.splitlines(keepends=True)
    for index, line in enumerate(lines):
        if not _TOP_LEVEL_DOCS.match(line.rstrip("\n")):
            continue
        indent = "  "
        for following in lines[index + 1 :]:
            if not following.strip() or following.lstrip().startswith("#"):
                continue
            if _TOP_LEVEL_KEY.match(following):
                break
            indent = following[: len(following) - len(following.lstrip())]
            break
        lines.insert(index + 1, f"{indent}profile: {profile}\n")
        return "".join(lines)
    raise AdoptionError(
        "docs: is not a block mapping at the top level; add `profile:` to it by hand"
    )


def plan_adoption(
    root: str | Path, profile: str, *, apply: bool, roles: tuple[str, ...] = ()
) -> AdoptionPlan:
    """Plan (and, with ``apply``, perform) adoption of the docs section and its profile.

    With ``roles`` (task 0018) the starter also declares ``docs.currency.roles`` for those record
    roles and scaffolds each role's folder and index README; existing files are never rewritten.
    """

    load_profile(profile)  # unknown or invalid profiles fail before any planning
    _check_roles(profile, roles)
    target = Path(root) / MANIFEST
    if not target.exists():
        text = "version: 1\n\n" + starter_section(profile, roles)
        action = "create"
    else:
        existing = target.read_text(encoding="utf-8")
        loaded = _load(existing)
        docs = loaded.get("docs")
        if docs is None:
            if loaded.get("version") == 2:
                raise AdoptionError(
                    "a version 2 manifest needs reviewed docs.currency.projects; "
                    "write the docs section by hand (see `documentation roles`)"
                )
            separator = "" if existing.endswith("\n") or not existing else "\n"
            text = existing + separator + "\n" + starter_section(profile, roles)
            action = "append"
        elif not isinstance(docs, dict):
            raise AdoptionError("docs must be a mapping")
        elif roles:
            raise AdoptionError(
                "docs is already declared; add these roles under docs.currency by hand:\n"
                + _roles_block(profile, roles)
            )
        elif "profile" in docs:
            if docs["profile"] != profile:
                raise AdoptionError(
                    f"docs.profile is already {docs['profile']!r}; change it by hand if intended"
                )
            text, action = existing, "unchanged"
        else:
            text = _insert_profile(existing, profile)
            action = "insert-profile"
    _validate(text)
    scaffold = tuple(
        path for path in scaffold_paths(profile, roles) if not (Path(root) / path).exists()
    )
    plan = AdoptionPlan(target, profile, action, apply, text, scaffold)
    if plan.changed:
        for relative in scaffold:
            index = Path(root) / relative
            index.parent.mkdir(parents=True, exist_ok=True)
            label = relative.split("/")[-2].replace("-", " ").capitalize()
            index.write_text(
                f"# {label}\n\n| ID | Title | Status |\n| --- | ----- | ------ |\n",
                encoding="utf-8",
            )
        tmp = target.with_name(f"{target.name}.documentation-init-tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, target)
    return plan
