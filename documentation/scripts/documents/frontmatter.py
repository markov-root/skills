"""The one frontmatter splitter and loader that query, lint, validate and backfill share (task 0014).

A block opens on a first line that is `---` once surrounding whitespace (including a CRLF ending
or trailing spaces) is stripped, and closes on the next such line. Its YAML is loaded with the
safe loader and duplicate keys are an error, so a record means the same thing to every verb.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import yaml
from yaml.constructor import ConstructorError
from yaml.nodes import MappingNode


class _UniqueKeySafeLoader(yaml.SafeLoader):
    pass


def _construct_unique_mapping(
    loader: _UniqueKeySafeLoader,
    node: MappingNode,
    deep: bool = False,
) -> dict[Any, Any]:
    loader.flatten_mapping(node)
    result: dict[Any, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in result:
            raise ConstructorError(
                "while constructing a mapping",
                node.start_mark,
                f"found duplicate key {key!r}",
                key_node.start_mark,
            )
        result[key] = loader.construct_object(value_node, deep=deep)
    return result


_UniqueKeySafeLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    _construct_unique_mapping,
)


def is_delimiter(line: str | bytes) -> bool:
    """A frontmatter delimiter line: `---` with any surrounding whitespace or line ending."""
    return line.strip() == (b"---" if isinstance(line, bytes) else "---")


def closing_index(lines: Sequence[str] | Sequence[bytes], limit: int | None = None) -> int | None:
    """Index of the closing delimiter when lines[0] opens a block, else None."""
    if not lines or not is_delimiter(lines[0]):
        return None
    stop = len(lines) if limit is None else min(len(lines), limit + 2)
    return next((index for index in range(1, stop) if is_delimiter(lines[index])), None)


def load_mapping(raw: str) -> dict[str, Any]:
    """Load one frontmatter block; duplicate keys, invalid YAML or a non-mapping raise ValueError."""
    try:
        loaded = yaml.load(raw, Loader=_UniqueKeySafeLoader)
    except (ConstructorError, RecursionError, TypeError, yaml.YAMLError) as exc:
        raise ValueError(f"document frontmatter is invalid: {exc}") from exc
    if loaded is None:
        return {}
    if not isinstance(loaded, dict):
        # ValueError, not TypeError: callers report every unreadable frontmatter the same way.
        raise ValueError("document frontmatter must be a mapping")  # noqa: TRY004
    return loaded
