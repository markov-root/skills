"""Onboarding and coverage: which skills are instrumented and what is left to do.

Split out of ``cmd_usage`` by task 0089. Reads the inventory and feature
declarations; never runs a target or writes the ledger.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from .features import (
    integration_level,
)
from .inventory import (
    HOME_CANONICAL,
    HOME_NONE,
    _inventory,
    canonical_home_state,
    no_canonical_home_skills,
)
from .model import (
    SELF_INSTRUMENTED_MARKER,
    FEATURE_SCOPE_MARKER,
    WRAPPER_MARKER,
    FeedbackError,
    NotFound,
)
from .storage import (
    _read_privacy_config,
)


def _automatic_coverage() -> dict:
    inventory = _inventory()
    entries: list[dict] = []
    for inventory_entry in inventory["entries"]:
        skill = inventory_entry["name"]
        if inventory_entry["invalid"]:
            entries.append(
                {
                    "skill": skill,
                    "status": "invalid_manifest",
                    "automatic": False,
                    "detail": inventory_entry["invalid"],
                    "commands": [],
                }
            )
            continue
        raw_source = inventory_entry["source"]
        source = Path(os.path.expanduser(raw_source)) if raw_source else None
        common = {
            "skill": skill,
            "capability": inventory_entry["capability"],
            "invoke": inventory_entry["invoke"],
            "source": str(source) if source is not None else None,
            # Task 0015: which artifact declared the CLI boundary, and executable
            # scripts that no declaration covers (reported, never counted).
            "declaration": inventory_entry.get("declaration", "manifest"),
            "undeclared_executables": sorted(
                inventory_entry.get("undeclared_executables") or {}
            ),
        }
        declared = inventory_entry["executables"]
        if skill == "skill-feedback":
            entries.append(
                {
                    **common,
                    "status": "self_exempt",
                    "automatic": False,
                    "detail": "self-wrapping would recurse",
                    "commands": sorted(declared),
                }
            )
            continue
        if not declared:
            status = (
                "emitter_required"
                if inventory_entry["capability"] == "mcp"
                else "no_declared_cli_boundary"
            )
            entries.append(
                {
                    **common,
                    "status": status,
                    "automatic": False,
                    "detail": (
                        "instrument the MCP/server boundary"
                        if status == "emitter_required"
                        else (
                            f"{len(common['undeclared_executables'])} executable "
                            "script(s) but neither assets/cli.json nor a Feedback "
                            "adapter declares the agent-facing CLI"
                            if common["undeclared_executables"]
                            else "declare a reliable CLI boundary or use explicit "
                            "start/finish"
                        )
                    ),
                    "commands": [],
                }
            )
            continue

        commands: list[dict] = []
        for command, raw_target in sorted(declared.items()):
            target = Path(os.path.expanduser(raw_target))
            if not target.is_absolute() and source is not None:
                target = (source / target).resolve()
            elif target.is_absolute():
                target = target.resolve()
            instrumented = False
            scope = None
            if target.is_file():
                try:
                    with target.open(encoding="utf-8") as handle:
                        head = handle.read(4096)
                        instrumented = (
                            WRAPPER_MARKER in head or SELF_INSTRUMENTED_MARKER in head
                        )
                        if instrumented:
                            scope = (
                                "feature" if FEATURE_SCOPE_MARKER in head.splitlines() else "skill"
                            )
                except (OSError, UnicodeDecodeError):
                    pass
            commands.append(
                {
                    "command": command,
                    "target": str(target),
                    "instrumented": instrumented,
                    "scope": scope,
                }
            )
        if not all(item["instrumented"] for item in commands):
            status, detail = "adapter_missing", "one or more declared CLIs bypass Feedback"
        elif any(item["scope"] == "feature" for item in commands):
            status = "feature_scope"
            detail = "declared CLI adapters emit feature telemetry; skill activation is not verified"
        else:
            status, detail = "instrumented", "every declared CLI crosses a Feedback-owned adapter"
        entries.append(
            {
                **common,
                "status": status,
                "automatic": status == "instrumented",
                "detail": detail,
                "commands": commands,
            }
        )
    for entry in entries:
        # Task 0064: ADR 0023 decision 4a integration level, additive per entry.
        entry["integration_level"] = integration_level(entry)
    declared = [
        entry
        for entry in entries
        if entry["status"]
        not in {"self_exempt", "no_declared_cli_boundary", "emitter_required"}
    ]
    reliable_cli_complete = bool(declared) and all(
        entry["status"] in {"instrumented", "feature_scope"} for entry in declared
    )
    portfolio_complete = bool(entries) and all(
        entry["status"] in {"instrumented", "self_exempt"} for entry in entries
    )
    return {
        "version": 1,
        "command": "coverage",
        "inventory": {
            "ready": inventory["ready"],
            "source": inventory["source"],
            "contract_version": inventory["contract_version"],
            "count": len(inventory["entries"]),
            "error": inventory["error"],
        },
        "portfolio_complete": portfolio_complete,
        "reliable_cli_complete": reliable_cli_complete,
        "counts": {
            status: sum(entry["status"] == status for entry in entries)
            for status in sorted({entry["status"] for entry in entries})
        },
        "integration_levels": {
            str(level): sum(
                entry["integration_level"]["level"] == level for entry in entries
            )
            for level in range(5)
        },
        "entries": entries,
    }


def _onboarding_for_entry(entry: dict, operator_ready: bool) -> dict:
    status = entry["status"]
    steps: list[dict[str, str]] = []
    if status in {"no_declared_cli_boundary", "adapter_missing"}:
        select_action = (
            "Determine where real skill use enters: a public CLI, an MCP/server "
            "dispatcher, or a harness activation. Do not substitute an optional "
            "helper or deprecated alias for primary skill activation."
            if status == "no_declared_cli_boundary"
            else (
                "Confirm every declared command is a boundary agents actually "
                "invoke and document its exit, signal, retry, credential, billing, "
                "and resume semantics."
            )
        )
        generate_action = (
            "For a stable CLI, run `skill-feedback wrapper SKILL --feature "
            "FEATURE --target REAL_EXECUTABLE --output REPOSITORY_ADAPTER --apply` "
            "and declare expected nonzero successes. For MCP or harness activation, "
            "emit the shared start/finish contract there; if no reliable callback "
            "exists, keep explicit start/finish and report the limitation."
            if status == "no_declared_cli_boundary"
            else (
                "Run `skill-feedback wrapper SKILL --feature FEATURE --target "
                "REAL_EXECUTABLE --output REPOSITORY_ADAPTER --apply`; declare every "
                "expected nonzero success with `--success-exit-code`."
            )
        )
        publish_action = (
            "Publish the selected boundary from canonical source. For a CLI, commit "
            "the generated adapter beside the skill in its `scripts/` so skills.sh "
            "installs it as an ordinary executable; feature-only telemetry must stay "
            "labeled partial rather than implying whole-skill coverage."
            if status == "no_declared_cli_boundary"
            else (
                "Commit the generated adapter beside the skill in its `scripts/` "
                "so skills.sh installs it as an ordinary executable."
            )
        )
        steps.extend(
            [
                {
                    "id": "select-boundary",
                    "action": select_action,
                    "why": "Wrapping an unused alias produces false coverage.",
                },
                {
                    "id": "generate-adapter",
                    "action": generate_action,
                    "why": "Emission must occur at the boundary that observes real use.",
                },
                {
                    "id": "publish-adapter",
                    "action": publish_action,
                    "why": "Every harness and a fresh checkout must use the same boundary.",
                },
                {
                    "id": "verify-boundary",
                    "action": (
                        "Test no-cost success, expected nonzero success, ordinary failure, "
                        "signal behavior, privacy-off fallback, and missing-Feedback "
                        "fallback; add paid/resume pilots where applicable."
                    ),
                    "why": "Process transparency and semantic outcomes are capability-specific.",
                },
            ]
        )
    elif status == "emitter_required":
        steps.append(
            {
                "id": "instrument-emitter",
                "action": (
                    "Emit the shared start/finish contract at the MCP server or tool "
                    "dispatcher boundary and test retries, cancellation, and errors."
                ),
                "why": "A CLI wrapper cannot observe an MCP call that bypasses it.",
            }
        )
    elif status == "invalid_manifest":
        steps.append(
            {
                "id": "repair-manifest",
                "action": "Repair and validate the inventory override manifest.",
                "why": "Feedback cannot derive a trustworthy boundary from invalid inventory.",
            }
        )

    if status == "feature_scope":
        steps.append(
            {
                "id": "verify-activation-boundary",
                "action": "The CLI covers only a feature. Use explicit start/finish "
                "until a verified harness activation callback is available.",
                "why": "An optional CLI does not observe every activation of the skill.",
            }
        )
    adapter_ready = status in {"instrumented", "feature_scope"}
    if adapter_ready and not operator_ready:
        steps.append(
            {
                "id": "enable-local-collection",
                "action": (
                    "Choose retention with `skill-feedback retention --forever` or "
                    "`--days N`, then run "
                    "`skill-feedback collection --manifest-opt-in`."
                ),
                "why": "Automatic collection is locally disabled until privacy policy is explicit.",
            }
        )
    if status not in {"self_exempt", "invalid_manifest"}:
        steps.append(
            {
                "id": "check-coverage",
                "action": (
                    "Run `skill-feedback coverage --check --declared-only`; use strict "
                    "`coverage --check` for the complete portfolio gate."
                ),
                "why": "Inventory-derived coverage detects future drift and new installations.",
            }
        )

    feedback_ready = status == "instrumented" and operator_ready
    if status == "self_exempt":
        feedback_ready = True
    return {
        **entry,
        "adapter_ready": adapter_ready,
        "operator_ready": operator_ready,
        "feedback_ready": feedback_ready,
        "action_required": not feedback_ready,
        "steps": steps,
    }


def _onboarding_without_home(skill: str) -> dict:
    """Onboarding view of a plugin reference: no canonical home (task 0093 AC-4).

    Nothing local can be onboarded -- no source workspace to publish an adapter
    from -- so no action is required here; its notes stay in the private outbox.
    """
    return {
        "skill": skill,
        "capability": None,
        "invoke": None,
        "source": None,
        "home_state": HOME_NONE,
        "status": HOME_NONE,
        "automatic": False,
        "detail": "plugin skill with no local source workspace; notes are held "
        "in the private outbox",
        "commands": [],
        "integration_level": {"level": 0, "name": "none", "evidence": []},
        "adapter_ready": False,
        "operator_ready": False,
        "feedback_ready": False,
        "action_required": False,
        "steps": [
            {
                "id": "no-canonical-home",
                "action": (
                    f"Record notes as usual (`skill-feedback {skill} ...`); they stay "
                    f"in the outbox (`skill-feedback where {skill} --json`). "
                    "Instrumenting the plugin belongs to its publisher."
                ),
                "why": "A plugin skill has no source workspace to deliver notes to "
                "or to publish an adapter from.",
            }
        ],
    }


def cmd_onboard(args: argparse.Namespace) -> int:
    if args.skill and canonical_home_state(args.skill) == HOME_NONE:
        skills = [_onboarding_without_home(args.skill)]
        result = {
            "version": 1,
            "command": "onboard",
            "inventory": None,
            "operator_ready": None,
            "action_required_count": 0,
            "skills": skills,
        }
        if args.json:
            print(json.dumps(result, indent=2))
        else:
            item = skills[0]
            print(f"{item['skill']}: {HOME_NONE} (nothing to onboard locally)")
            for index, step in enumerate(item["steps"], start=1):
                print(f"  {index}. {step['action']}")
        return 0
    coverage = _automatic_coverage()
    inventory = coverage["inventory"]
    selected = coverage["entries"]
    if args.skill:
        selected = [entry for entry in selected if entry["skill"] == args.skill]
        if not selected:
            if not inventory["ready"]:
                raise FeedbackError(
                    f"cannot onboard {args.skill!r}: {inventory['error']}"
                )
            raise NotFound(f"unknown installed skill {args.skill!r}")
    try:
        config, configured = _read_privacy_config()
        operator_ready = (
            configured
            and config["automatic_collection"] == "manifest_opt_in"
            and config["retention"]["mode"] != "unset"
        )
    except FeedbackError:
        operator_ready = False
    skills = [
        {"home_state": HOME_CANONICAL, **_onboarding_for_entry(entry, operator_ready)}
        for entry in selected
    ]
    inventory_action_required = not inventory["ready"]
    result = {
        "version": 1,
        "command": "onboard",
        "inventory": inventory,
        "operator_ready": operator_ready,
        "action_required_count": (
            sum(item["action_required"] for item in skills)
            + int(inventory_action_required)
        ),
        "skills": skills,
    }
    if not args.skill:
        # Plugin skills with outboxed notes: listed, never counted as actionable.
        result["no_canonical_home"] = no_canonical_home_skills()
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        if inventory_action_required:
            print(f"inventory: action required ({inventory['error']})")
        for item in skills:
            readiness = "ready" if item["feedback_ready"] else "action required"
            level = item["integration_level"]
            print(
                f"{item['skill']}: {readiness} ({item['status']}; "
                f"level {level['level']} {level['name']})"
            )
            for index, step in enumerate(item["steps"], start=1):
                print(f"  {index}. {step['action']}")
        for item in result.get("no_canonical_home", []):
            print(f"{item['skill']}: {HOME_NONE} (notes stay in the outbox)")
    return 1 if args.check and result["action_required_count"] else 0


def cmd_coverage(args: argparse.Namespace) -> int:
    result = _automatic_coverage()
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        inventory = result["inventory"]
        print(
            f"inventory: {'ready' if inventory['ready'] else 'unavailable'} "
            f"({inventory['source']}, {inventory['count']} capabilities)"
        )
        if inventory["error"]:
            print(f"inventory detail: {inventory['error']}")
        for entry in result["entries"]:
            print(
                f"{entry['skill']}: {entry['status']} — {entry['detail']} "
                f"(level {entry['integration_level']['level']})"
            )
            bypass = [
                item["command"]
                for item in entry["commands"]
                if isinstance(item, dict) and not item["instrumented"]
            ]
            if bypass:
                print(f"  bypassing Feedback: {', '.join(bypass)}")
        print(
            "declared CLI coverage: "
            + ("complete" if result["reliable_cli_complete"] else "incomplete")
        )
        print(
            "portfolio automatic coverage: "
            + ("complete" if result["portfolio_complete"] else "incomplete")
        )
    checked = (
        result["reliable_cli_complete"]
        if args.declared_only
        else result["portfolio_complete"]
    )
    checked = checked and result["inventory"]["ready"]
    return 0 if not args.check or checked else 1
