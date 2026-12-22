"""Section-neutral core of the ``engineering.yaml`` loader.

Strict YAML loading, the stable diagnostic type, path validation and JSON Schema issue
rendering. It knows no manifest section, so every skill that reads ``engineering.yaml``
can carry a byte-identical copy (ADR 0008 D5; vendored under hygiene rule C4) and parse
only its own sections on top of it.
"""

from __future__ import annotations

from pathlib import Path, PurePosixPath
from typing import Any

import jsonschema
import pathspec
import yaml
from pathspec.patterns.gitwildmatch import GitWildMatchPatternError


class ManifestError(ValueError):
    """An invalid policy, with stable path-oriented diagnostics."""

    def __init__(self, issues: list[str]) -> None:
        self.issues = tuple(issues)
        super().__init__("invalid engineering policy:\n" + "\n".join(f"- {x}" for x in issues))


class _StrictSafeLoader(yaml.SafeLoader):
    """Safe YAML loader that rejects duplicate mapping keys."""


def _construct_mapping(
    loader: _StrictSafeLoader, node: yaml.MappingNode, deep: bool = False
) -> dict[Any, Any]:
    mapping: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        try:
            duplicate = key in mapping
        except TypeError as exc:
            raise yaml.constructor.ConstructorError(
                "while constructing a mapping",
                node.start_mark,
                "found an unhashable key",
                key_node.start_mark,
            ) from exc
        if duplicate:
            raise yaml.constructor.ConstructorError(
                "while constructing a mapping",
                node.start_mark,
                f"found duplicate key {key!r}",
                key_node.start_mark,
            )
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_StrictSafeLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping
)


def _display_path(parts: list[Any]) -> str:
    result = "$"
    for part in parts:
        result += f"[{part}]" if isinstance(part, int) else f".{part}"
    return result


def _valid_relative_path(value: object, *, glob: bool = False) -> bool:
    if not isinstance(value, str) or not value or "\\" in value or "\x00" in value:
        return False
    path_value = value
    if glob:
        path_value = path_value.removeprefix("!").removeprefix("/")
    if not path_value:
        return False
    path = PurePosixPath(path_value)
    if path.is_absolute() or ".." in path.parts:
        return False
    if not glob and any(char in value for char in "*?["):
        return False
    if glob:
        try:
            pathspec.PathSpec.from_lines("gitwildmatch", [value])
        except (GitWildMatchPatternError, ValueError, TypeError):
            return False
        # pathspec accepts malformed-looking character classes; reject them explicitly.
        if value.count("[") != value.count("]"):
            return False
    return True


def _schema_issues(
    validator: jsonschema.Draft202012Validator, instance: dict[str, Any]
) -> list[str]:
    issues: list[str] = []
    for error in sorted(validator.iter_errors(instance), key=lambda item: list(item.absolute_path)):
        path = list(error.absolute_path)
        if (
            error.validator == "additionalProperties"
            and isinstance(error.instance, dict)
            and isinstance(error.schema.get("properties"), dict)
        ):
            allowed = set(error.schema["properties"])
            issues.extend(
                f"{_display_path([*path, key])}: unknown key"
                for key in sorted(set(error.instance) - allowed)
            )
        else:
            issues.append(f"{_display_path(path)}: {error.message}")
    return issues


def _is_within(path: Path, parent: Path, *, strict: bool = False) -> bool:
    if strict and path == parent:
        return False
    try:
        path.relative_to(parent)
    except ValueError:
        return False
    return True


def _same_existing_path(left: Path, right: Path) -> bool:
    try:
        return left.samefile(right)
    except OSError:
        return False


def _has_symlink_component(path: Path, boundary: Path) -> bool:
    try:
        relative = path.relative_to(boundary)
    except ValueError:
        return True
    candidate = boundary
    for part in relative.parts:
        candidate /= part
        if candidate.is_symlink():
            return True
    return False
