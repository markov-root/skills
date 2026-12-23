"""Capability feature registry and integration levels (tasks 0058, 0064; ADR 0023 1 and 4a).

A capability declares its features in one file versioned with it: a skill ships
``public/assets/features.json``; a CLI, MCP server, harness tool or plugin outside the
skill tree registers ``$SKILL_FEEDBACK_HOME/capabilities/<id, ':' as '--'>.json``.
Declared features are unioned with any the capability derives from its own explain
contract (``derive``), so a derived list is never hand-kept. Uses come from the ledger:
``invocation.started`` events naming ``payload.feature``, excluding ``origin=test``.

Integration levels (ADR 0023 decision 4a): 0 none; 1 declared features; 2 every declared
CLI crosses a Feedback-owned wrapper; 3 outcome-aware (wrapped, and ``assets/cli.json``
declares ``"feedback": {"envelope": true}``); 4 self-instrumented per feature (every
declared CLI is wrapped and at least one carries the self-instrumented marker).
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

from . import derived_cache
from .inventory import (
    installed_skill_dir,
    registry_skill_dir,
)
from .model import (
    CAPABILITY_PATTERN,
    FEATURE_NAME_PATTERN,
    SELF_INSTRUMENTED_MARKER,
    SKILL_NAME_PATTERN,
    WRAPPER_MARKER,
    FeedbackError,
    _skill_dirname,
)
from .storage import FEEDBACK_HOME

FEATURES_SCHEMA = "skill-feedback-features/v1"
DEFAULT_DERIVE_TIMEOUT_S = 15.0
_TOP_KEYS = {"schema", "capability", "version", "features", "derive"}
_FEATURE_KEYS = {"name", "summary", "retired"}
_DERIVE_KEYS = {"script", "command", "args", "select", "timeout_s"}

# Task 0082: skill-feedback counts its own commands from its entry point, except these.
# Each `run` or `hook` call already writes events for the capability it serves (a hook
# fires on every harness tool call), so a second, self-count event per call would
# double the ledger for no decision. ``features skill-feedback`` marks them uncounted
# and keeps them out of ``never_used`` so zero is not read as disuse.
SELF_CAPABILITY = "skill-feedback"
SELF_UNCOUNTED_COMMANDS = frozenset({"run", "hook"})

LEVEL_NAMES = {
    0: "none",
    1: "declared-features",
    2: "wrapped-cli",
    3: "outcome-aware",
    4: "self-instrumented",
}


def _diagnostic(code: str, severity: str, message: str, **extra) -> dict:
    return {"code": code, "severity": severity, "message": message, **extra}


def capability_artifact(capability: str) -> Path | None:
    """The artifact root (the folder holding SKILL.md) of a skill, else None."""
    if ":" in capability or not SKILL_NAME_PATTERN.fullmatch(capability):
        return None
    try:
        root = registry_skill_dir(capability) or installed_skill_dir(capability)
    except FeedbackError:
        return None
    if root is None:
        return None
    public = root / "public"
    return public if (public / "SKILL.md").is_file() else root


def registered_declaration_path(capability: str) -> Path:
    return FEEDBACK_HOME / "capabilities" / f"{_skill_dirname(capability)}.json"


def declaration_path(capability: str) -> tuple[Path | None, Path | None]:
    """(declaration file, artifact root); the file is None when nothing is declared."""
    artifact = capability_artifact(capability)
    if artifact is not None:
        shipped = artifact / "assets" / "features.json"
        if shipped.is_file():
            return shipped, artifact
    registered = registered_declaration_path(capability)
    if registered.is_file():
        return registered, artifact
    return None, artifact


def validate_declaration(payload: object, capability: str) -> list[str]:
    """Problems with a declaration against ``features.schema.json`` (stdlib check)."""
    if not isinstance(payload, dict):
        return ["declaration must be a JSON object"]
    problems: list[str] = []
    if payload.get("schema") != FEATURES_SCHEMA:
        problems.append(f"schema must be {FEATURES_SCHEMA!r}")
    declared_id = payload.get("capability")
    if not isinstance(declared_id, str) or not CAPABILITY_PATTERN.fullmatch(
        declared_id
    ):
        problems.append("capability must be a capability id")
    elif declared_id != capability:
        problems.append(f"capability {declared_id!r} does not match {capability!r}")
    extra = set(payload) - _TOP_KEYS
    if extra:
        problems.append("unknown keys: " + ", ".join(sorted(extra)))
    if "version" in payload and not isinstance(payload["version"], str):
        problems.append("version must be a string")
    features = payload.get("features", [])
    if not isinstance(features, list):
        problems.append("features must be a list")
        features = []
    for index, item in enumerate(features):
        if not isinstance(item, dict):
            problems.append(f"features[{index}] must be an object")
            continue
        if set(item) - _FEATURE_KEYS:
            problems.append(f"features[{index}] has unknown keys")
        name = item.get("name")
        if not isinstance(name, str) or not FEATURE_NAME_PATTERN.fullmatch(name):
            problems.append(
                f"features[{index}].name must match {FEATURE_NAME_PATTERN.pattern}"
            )
        if "summary" in item and not isinstance(item["summary"], str):
            problems.append(f"features[{index}].summary must be a string")
        if "retired" in item and not isinstance(item["retired"], bool):
            problems.append(f"features[{index}].retired must be a boolean")
    derive = payload.get("derive")
    if derive is not None:
        if not isinstance(derive, dict):
            problems.append("derive must be an object")
        else:
            if set(derive) - _DERIVE_KEYS:
                problems.append("derive has unknown keys")
            args = derive.get("args")
            if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
                problems.append("derive.args must be a list of strings")
            if not isinstance(derive.get("select"), str):
                problems.append("derive.select must be a string")
            for key in ("script", "command"):
                if key in derive and not isinstance(derive[key], str):
                    problems.append(f"derive.{key} must be a string")
            if "script" not in derive and "command" not in derive:
                problems.append("derive needs a script or a command")
            timeout = derive.get("timeout_s", DEFAULT_DERIVE_TIMEOUT_S)
            if (
                isinstance(timeout, bool)
                or not isinstance(timeout, (int, float))
                or not 1 <= timeout <= 60
            ):
                problems.append("derive.timeout_s must be a number from 1 to 60")
    return problems


def load_declaration(
    capability: str,
) -> tuple[dict | None, Path | None, Path | None, list[dict]]:
    """(declaration, its path, artifact root, diagnostics); invalid files yield None."""
    path, artifact = declaration_path(capability)
    if path is None:
        return None, None, artifact, []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        return (
            None,
            path,
            artifact,
            [
                _diagnostic(
                    "invalid_feature_declaration",
                    "error",
                    f"cannot read feature declaration {path}: {exc}",
                    path=str(path),
                )
            ],
        )
    problems = validate_declaration(payload, capability)
    if problems:
        return (
            None,
            path,
            artifact,
            [
                _diagnostic(
                    "invalid_feature_declaration",
                    "error",
                    f"feature declaration {path} is invalid: " + "; ".join(problems),
                    path=str(path),
                    problems=problems,
                )
            ],
        )
    return payload, path, artifact, []


def _select(document: object, dotted: str) -> object:
    current = document
    for part in [p for p in dotted.split(".") if p]:
        if not isinstance(current, dict) or part not in current:
            raise KeyError(part)
        current = current[part]
    return current


def derive_features(
    declaration: dict, artifact: Path | None
) -> tuple[list[str], dict | None, list[dict]]:
    """Run ``derive`` and return (feature names, what ran, diagnostics).

    The command runs without a shell, with stdin closed, under its timeout, and with
    ``SKILL_FEEDBACK_DISABLE=1`` so a self-instrumented capability does not record the
    lookup itself as a use.
    """
    derive = declaration.get("derive")
    if not derive:
        return [], None, []
    argv0: str | None = None
    script = derive.get("script")
    if script and artifact is not None:
        candidate = (artifact / script).resolve()
        if candidate.is_file() and candidate.is_relative_to(artifact.resolve()):
            argv0 = str(candidate)
    if argv0 is None and derive.get("command"):
        argv0 = shutil.which(derive["command"])
    if argv0 is None:
        return (
            [],
            None,
            [
                _diagnostic(
                    "feature_derivation_failed",
                    "warning",
                    "derive target not found: "
                    + (f"script {script!r} under {artifact}" if script else "")
                    + (
                        f" command {derive.get('command')!r}"
                        if derive.get("command")
                        else ""
                    ),
                )
            ],
        )
    argv = [argv0, *derive.get("args", [])]
    ran = {"argv": argv, "select": derive["select"]}
    cache_key = _derive_cache_key(declaration, artifact, argv)
    if cache_key is not None:
        cached = _cached_derivation(cache_key)
        if cached is not None:
            return cached
    env = dict(os.environ)
    env["SKILL_FEEDBACK_DISABLE"] = "1"
    try:
        completed = subprocess.run(
            argv,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=float(derive.get("timeout_s", DEFAULT_DERIVE_TIMEOUT_S)),
            env=env,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return (
            [],
            ran,
            [_diagnostic("feature_derivation_failed", "warning", f"{argv0} timed out")],
        )
    except OSError as exc:
        return (
            [],
            ran,
            [
                _diagnostic(
                    "feature_derivation_failed", "warning", f"cannot run {argv0}: {exc}"
                )
            ],
        )
    ran["exit_code"] = completed.returncode
    try:
        selected = _select(json.loads(completed.stdout), derive["select"])
    except (ValueError, KeyError) as exc:
        return (
            [],
            ran,
            [
                _diagnostic(
                    "feature_derivation_failed",
                    "warning",
                    f"{argv0} output has no JSON at {derive['select']!r} "
                    f"(exit {completed.returncode}): {exc}",
                )
            ],
        )
    if isinstance(selected, dict):
        candidates = list(selected)
    elif isinstance(selected, list):
        candidates = [
            item.get("name") if isinstance(item, dict) else item for item in selected
        ]
    else:
        candidates = []
    names = [
        name
        for name in candidates
        if isinstance(name, str) and FEATURE_NAME_PATTERN.fullmatch(name)
    ]
    diagnostics = []
    if len(names) != len(candidates):
        diagnostics.append(
            _diagnostic(
                "feature_derivation_partial",
                "warning",
                f"{len(candidates) - len(names)} derived entr(y/ies) are not feature names",
            )
        )
    result = (list(dict.fromkeys(names)), ran, diagnostics)
    if cache_key is not None:
        _store_derivation(cache_key, result)
    return result


# ---- derived-feature cache (task 0073) ----------------------------------------
#
# A derivation runs the capability's own explain command (a subprocess, ~0.4 s for a
# skill with backends), and doctor, features and wrapper used to run it on every call.
# Its result is a function of the artifact, so it is cached under the store, keyed by
# the artifact path, the declaration (including its ``version``), the argv and a
# fingerprint of every file in the artifact (path, size, mtime). Any edit, release or
# reinstall of the artifact changes the key, and the next call derives afresh. Only a
# target inside the artifact is cached (a PATH command's inputs are not fingerprinted),
# and a failed derivation (not found, timeout, no JSON) is never cached.

DERIVED_CACHE_FILE = "derived-features.json"
_DERIVED_CACHE_VERSION = 1


def _derive_cache_key(
    declaration: dict, artifact: Path | None, argv: list[str]
) -> str | None:
    if artifact is None or not derived_cache.enabled():
        return None
    try:
        root = artifact.resolve()
        if not Path(argv[0]).resolve().is_relative_to(root):
            return None
    except OSError:
        return None
    tree = derived_cache.tree_fingerprint(root)
    if tree is None:
        return None
    material = {
        "cache_version": _DERIVED_CACHE_VERSION,
        "artifact": str(root),
        "version": declaration.get("version"),
        "declaration": declaration,
        "argv": argv,
        "tree": tree,
    }
    return hashlib.sha256(
        json.dumps(material, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _cached_derivation(key: str) -> tuple[list[str], dict, list[dict]] | None:
    entry = derived_cache.read_json(FEEDBACK_HOME, DERIVED_CACHE_FILE).get(key)
    if not isinstance(entry, dict):
        return None
    names, ran, diagnostics = (
        entry.get("names"),
        entry.get("ran"),
        entry.get("diagnostics"),
    )
    if not (
        isinstance(names, list)
        and isinstance(ran, dict)
        and isinstance(diagnostics, list)
    ):
        return None
    return names, ran, diagnostics


def _store_derivation(key: str, result: tuple[list[str], dict, list[dict]]) -> None:
    names, ran, diagnostics = result
    if any(d.get("code") == "feature_derivation_failed" for d in diagnostics):
        return
    target = ran["argv"][0]
    # One entry per derive target: a new key for the same target replaces the old one.
    entries = {
        key_: entry
        for key_, entry in derived_cache.read_json(
            FEEDBACK_HOME, DERIVED_CACHE_FILE
        ).items()
        if isinstance(entry, dict) and entry.get("target") != target
    }
    entries[key] = {
        "target": target,
        "names": names,
        "ran": ran,
        "diagnostics": diagnostics,
    }
    derived_cache.write_json(FEEDBACK_HOME, DERIVED_CACHE_FILE, entries)


def _command_names(selected: object) -> list[str]:
    """Names from an explain ``commands`` value: a dict's keys, or a list of strings
    or objects carrying ``name`` (or ``id``)."""
    if isinstance(selected, dict):
        candidates = list(selected)
    elif isinstance(selected, list):
        candidates = [
            (item.get("name") or item.get("id")) if isinstance(item, dict) else item
            for item in selected
        ]
    else:
        candidates = []
    return [
        name
        for name in candidates
        if isinstance(name, str) and FEATURE_NAME_PATTERN.fullmatch(name)
    ]


def subcommand_allowlist(
    capability: str, target: Path, *, timeout_s: float = DEFAULT_DERIVE_TIMEOUT_S
) -> tuple[list[str], str]:
    """(subcommand names, where they came from) for ``wrapper --feature-from-subcommand``.

    Task 0082: the capability's feature declaration (declared plus derived names) when
    it has one, else the ``commands`` list of ``TARGET explain --json``. Read once, at
    generation time, so the adapter pays no introspection cost per call. An empty list
    means no source answered.
    """
    declaration, path, artifact, _ = load_declaration(capability)
    if declaration is not None:
        names = [
            item["name"]
            for item in declaration.get("features", [])
            if not item.get("retired", False)
        ]
        derived, _, _ = derive_features(declaration, artifact)
        names = list(dict.fromkeys([*names, *derived]))
        if names:
            return names, f"declaration {path}"
    env = dict(os.environ)
    env["SKILL_FEEDBACK_DISABLE"] = "1"
    try:
        completed = subprocess.run(
            [str(target), "explain", "--json"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            env=env,
            check=False,
        )
        names = _command_names(json.loads(completed.stdout).get("commands"))
    except (OSError, subprocess.TimeoutExpired, ValueError, AttributeError):
        names = []
    return list(dict.fromkeys(names)), f"{target} explain --json"


def feature_uses(events: list[dict], capability: str) -> dict[str, int]:
    """Uses per feature: ``invocation.started`` with ``payload.feature``, no test origin."""
    uses: dict[str, int] = {}
    for event in events:
        if event.get("event_type") != "invocation.started":
            continue
        if event.get("origin") == "test":
            continue
        if (event.get("skill") or {}).get("name") != capability:
            continue
        feature = (event.get("payload") or {}).get("feature")
        if isinstance(feature, str) and feature:
            uses[feature] = uses.get(feature, 0) + 1
    return uses


def feature_report(capability: str, events: list[dict]) -> dict:
    """The ``features`` command's payload for one capability."""
    declaration, path, artifact, diagnostics = load_declaration(capability)
    uses = feature_uses(events, capability)
    entries: dict[str, dict] = {}
    ran = None
    derivation_ok = True
    if declaration is not None:
        for item in declaration.get("features", []):
            entries.setdefault(
                item["name"],
                {
                    "name": item["name"],
                    "source": "declared",
                    "summary": item.get("summary"),
                    "retired": bool(item.get("retired", False)),
                },
            )
        derived, ran, derive_diagnostics = derive_features(declaration, artifact)
        diagnostics.extend(derive_diagnostics)
        derivation_ok = not any(
            d["code"] == "feature_derivation_failed" for d in derive_diagnostics
        )
        for name in derived:
            entries.setdefault(
                name,
                {"name": name, "source": "derived", "summary": None, "retired": False},
            )
    undeclared = (
        sorted(name for name in uses if name not in entries)
        if declaration is not None
        else []
    )
    for name in sorted(uses):
        entries.setdefault(
            name,
            {"name": name, "source": "observed", "summary": None, "retired": False},
        )
    features = [{**entry, "uses": uses.get(name, 0)} for name, entry in entries.items()]
    if capability == SELF_CAPABILITY:
        for feature in features:
            feature["counted"] = feature["name"] not in SELF_UNCOUNTED_COMMANDS
    if undeclared:
        diagnostics.append(
            _diagnostic(
                "undeclared_feature",
                "warning",
                f"{capability}: events name feature(s) not declared or derived: "
                + ", ".join(undeclared),
                capability=capability,
                features=undeclared,
            )
        )
    return {
        "version": 1,
        "command": "features",
        "ok": not any(d["severity"] == "error" for d in diagnostics),
        "capability": capability,
        "declared": declaration is not None,
        "declaration": str(path) if path is not None else None,
        "derive": ran,
        "derivation_complete": derivation_ok,
        "features": features,
        "never_used": [
            f["name"]
            for f in features
            if f["uses"] == 0
            and not f["retired"]
            and f["source"] != "observed"
            and f.get("counted", True)
        ],
        "undeclared_in_events": undeclared,
        "diagnostics": diagnostics,
    }


def undeclared_feature_diagnostics(events: list[dict]) -> list[dict]:
    """Doctor hook: ``undeclared_feature`` for each declared capability whose events
    name a feature it neither declares nor derives. Capabilities without a declaration,
    or whose derivation failed (an incomplete list), are not flagged."""
    capabilities = sorted(
        {
            (event.get("skill") or {}).get("name")
            for event in events
            if event.get("event_type") == "invocation.started"
            and event.get("origin") != "test"
            and (event.get("payload") or {}).get("feature")
            and isinstance((event.get("skill") or {}).get("name"), str)
        }
    )
    diagnostics: list[dict] = []
    for capability in capabilities:
        if declaration_path(capability)[0] is None:
            continue
        report = feature_report(capability, events)
        diagnostics.extend(
            {**d, "severity": "warning", "capability": capability}
            for d in report["diagnostics"]
            if d["code"] == "invalid_feature_declaration"
            or (d["code"] == "undeclared_feature" and report["derivation_complete"])
        )
    return diagnostics


def envelope_declared(artifact: Path) -> bool:
    try:
        manifest = json.loads(
            (artifact / "assets" / "cli.json").read_text(encoding="utf-8")
        )
    except (OSError, UnicodeDecodeError, ValueError):
        return False
    feedback = manifest.get("feedback") if isinstance(manifest, dict) else None
    return isinstance(feedback, dict) and feedback.get("envelope") is True


def _marker(target: str) -> str | None:
    try:
        with open(target, encoding="utf-8") as handle:
            head = handle.read(4096)
    except (OSError, UnicodeDecodeError):
        return None
    if SELF_INSTRUMENTED_MARKER in head:
        return "self"
    if WRAPPER_MARKER in head:
        return "wrapper"
    return None


def integration_level(entry: dict) -> dict:
    """Level 0-4 for one coverage entry (ADR 0023 decision 4a), with its evidence."""
    source = entry.get("source")
    artifact = Path(source) if source else None
    reasons: list[str] = []
    level = 0
    declared, _ = (
        declaration_path(entry.get("skill") or "")
        if entry.get("skill")
        else (None, None)
    )
    if declared is not None:
        level = 1
        reasons.append(f"features declared in {declared}")
    commands = entry.get("commands") or []
    markers = [
        _marker(item["target"])
        if isinstance(item, dict) and item.get("target")
        else None
        for item in commands
    ]
    if commands and all(markers):
        level = 2
        reasons.append("every declared CLI crosses a Feedback-owned boundary")
        if artifact is not None and envelope_declared(artifact):
            level = 3
            reasons.append("cli.json declares feedback.envelope")
        if "self" in markers:
            level = 4
            reasons.append("self-instrumented per feature")
    return {"level": level, "name": LEVEL_NAMES[level], "evidence": reasons}
