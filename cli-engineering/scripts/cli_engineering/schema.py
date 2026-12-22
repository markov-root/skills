"""A stdlib validator for the JSON Schema 2020-12 subset this skill's schemas use.

Supported: type, const, enum, required, properties, additionalProperties (bool or schema),
propertyNames, minProperties, items, minItems, uniqueItems, minLength, maxLength, pattern,
minimum, maximum, exclusiveMinimum, allOf, and local $ref ("#/$defs/NAME").
An unsupported keyword in a schema is an error, so the subset cannot silently under-validate.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ANNOTATIONS = {
    "$schema",
    "$id",
    "title",
    "description",
    "$defs",
    "$comment",
    "examples",
}
SUPPORTED = ANNOTATIONS | {
    "type",
    "const",
    "enum",
    "required",
    "properties",
    "additionalProperties",
    "propertyNames",
    "minProperties",
    "items",
    "minItems",
    "uniqueItems",
    "minLength",
    "maxLength",
    "pattern",
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "allOf",
    "$ref",
}

_TYPES = {
    "object": lambda v: isinstance(v, dict),
    "array": lambda v: isinstance(v, list),
    "string": lambda v: isinstance(v, str),
    "boolean": lambda v: isinstance(v, bool),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "null": lambda v: v is None,
}


class SchemaError(ValueError):
    """The schema itself uses something this subset does not support."""


def load(name_or_path: str | Path) -> dict:
    from . import SCHEMA_DIR

    path = Path(name_or_path)
    if not path.is_absolute() and not path.exists():
        path = SCHEMA_DIR / str(name_or_path)
    return json.loads(path.read_text(encoding="utf-8"))


def _pointer(parts: list) -> str:
    return (
        "/" + "/".join(str(p).replace("~", "~0").replace("/", "~1") for p in parts)
        if parts
        else "/"
    )


def _same(a, b) -> bool:
    return (
        type(a) is type(b) and a == b
        if isinstance(a, bool) or isinstance(b, bool)
        else a == b
    )


def validate(instance, schema: dict, root: dict | None = None) -> list[dict]:
    """Return a list of {path, message}; empty means valid."""
    root = schema if root is None else root
    errors: list[dict] = []
    _check(instance, schema, root, [], errors)
    return errors


def _resolve(ref: str, root: dict) -> dict:
    if not ref.startswith("#/"):
        raise SchemaError(f"only local $ref is supported: {ref}")
    node = root
    for part in ref[2:].split("/"):
        node = node[part.replace("~1", "/").replace("~0", "~")]
    return node


def _check(value, schema, root, path, errors) -> None:
    if schema is True or schema == {}:
        return
    if schema is False:
        errors.append({"path": _pointer(path), "message": "no value is allowed here"})
        return
    unknown = set(schema) - SUPPORTED
    if unknown:
        raise SchemaError(
            f"unsupported keyword(s) {sorted(unknown)} at {_pointer(path)}"
        )

    def fail(message: str, at: list | None = None) -> None:
        errors.append(
            {"path": _pointer(path if at is None else at), "message": message}
        )

    if "$ref" in schema:
        _check(value, _resolve(schema["$ref"], root), root, path, errors)
    for sub in schema.get("allOf", []):
        _check(value, sub, root, path, errors)
    if "type" in schema:
        kinds = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
        if not any(_TYPES[k](value) for k in kinds):
            fail(f"expected {' or '.join(kinds)}, got {type(value).__name__}")
            return
    if "const" in schema and not _same(value, schema["const"]):
        fail(f"must equal {json.dumps(schema['const'])}")
    if "enum" in schema and not any(_same(value, item) for item in schema["enum"]):
        fail(f"must be one of {json.dumps(schema['enum'])}")
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            fail(f"shorter than {schema['minLength']} characters")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            fail(f"longer than {schema['maxLength']} characters")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            fail(f"does not match pattern {schema['pattern']}")
    if _TYPES["number"](value):
        if "minimum" in schema and value < schema["minimum"]:
            fail(f"less than {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            fail(f"greater than {schema['maximum']}")
        if "exclusiveMinimum" in schema and value <= schema["exclusiveMinimum"]:
            fail(f"must be greater than {schema['exclusiveMinimum']}")
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            fail(f"needs at least {schema['minItems']} item(s)")
        if schema.get("uniqueItems"):
            seen = [json.dumps(v, sort_keys=True) for v in value]
            if len(seen) != len(set(seen)):
                fail("items must be unique")
        if "items" in schema:
            for index, item in enumerate(value):
                _check(item, schema["items"], root, path + [index], errors)
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                fail(f"missing required key {key!r}")
        if "minProperties" in schema and len(value) < schema["minProperties"]:
            fail(f"needs at least {schema['minProperties']} key(s)")
        properties = schema.get("properties", {})
        for key, item in value.items():
            if "propertyNames" in schema:
                sub: list[dict] = []
                _check(key, schema["propertyNames"], root, path + [key], sub)
                for err in sub:
                    errors.append(
                        {
                            "path": err["path"],
                            "message": f"key {key!r}: {err['message']}",
                        }
                    )
            if key in properties:
                _check(item, properties[key], root, path + [key], errors)
            elif "additionalProperties" in schema:
                extra = schema["additionalProperties"]
                if extra is False:
                    fail(f"unknown key {key!r}", path + [key])
                else:
                    _check(item, extra, root, path + [key], errors)
