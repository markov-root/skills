"""Private, sealed model decisions admitted against the current source map."""

from __future__ import annotations

import hashlib
import json
import os
import tomllib
from pathlib import Path

from .signal_gate import UNVERIFIED_MODEL_GROUP, served_model_group

# Bump this identity when anchoring, code policies, or result interpretation changes.
CACHE_VERSION = "editorial-evidence-v1"
_MODEL_CHECKS = {"quality", "logic", "citation"}


def model_bindings():
    root = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    try:
        table = tomllib.loads(
            (root / "team" / "models.toml").read_text(encoding="utf-8")
        )
    except (OSError, ValueError):
        return {}
    result = {}
    for alias, item in table.get("models", {}).items():
        ref = item.get("ref") if isinstance(item, dict) else None
        if not isinstance(ref, str):
            continue
        route, _, model = ref.partition(":")
        family = served_model_group({"route": route, "served_model": model})
        if family != UNVERIFIED_MODEL_GROUP:
            result[alias] = (ref, family)
    return result


def policy_versions(checks):
    versions = {}
    if "quality" in checks:
        from .engines.quality_policy import POLICIES

        versions["quality"] = sorted(
            (policy.policy_id, policy.version) for policy in POLICIES.values()
        )
    if "logic" in checks:
        from .engines.logic import POLICY

        versions["logic"] = [(POLICY.policy_id, POLICY.version)]
    if "citations" in checks:
        from .engines.citations import _POLICIES

        versions["citation"] = sorted(
            (policy.policy_id, policy.version) for policy in _POLICIES.values()
        )
    return versions


def cache_identity(purpose, binding, document, view, start, end, hashes):
    if binding is None or purpose.split("-", 1)[0] not in _MODEL_CHECKS:
        return None
    # A model can rely on neighbouring units in its window. Reuse requires
    # those dependencies, as well as the prompt and the unit IDs, to match.
    unit_ids = [
        item["id"]
        for item in document.units("paragraph")
        if any(
            lo < end and start < hi
            for lo, hi in (s["chars"] for s in item["spans"][view])
        )
    ]
    if not unit_ids:
        return None
    key = hashlib.sha256(
        json.dumps(
            [
                CACHE_VERSION,
                purpose,
                binding,
                document.document_id,
                view,
                unit_ids,
                hashes,
            ],
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode()
    ).hexdigest()
    return key, unit_ids, binding[1]
