"""Harness hook payloads mapped to capability uses and rating prompts (ADR 0023 decision 4).

Pure functions over the JSON a harness hook receives; the CLI layer does the reading and
appending. Claude Code is the first harness: ``PostToolUse`` records a use of a skill or
MCP tool, ``Stop`` asks once per session for ratings still missing, and ``SessionStart``
recovers ratings missed when a session ended abruptly. Harnesses without hooks follow
the same protocol from their instruction files.
"""

from __future__ import annotations

import re

# Task 0074: the feature (and capability) patterns have one owner, the model.
from .model import FEATURE_NAME_PATTERN
# MCP server names arrive with a launcher prefix when served through a proxy.
_MCP_LAUNCHER_PREFIXES = ("mcpm_", "plugin_")


def _slug(value: str, keep: str = ".-") -> str:
    slug = re.sub(rf"[^a-z0-9{keep}]+", "-", value.strip().lower()).strip("-._")
    return slug[:64] or "unknown"


def _feature_slug(value: str) -> str:
    """A feature keeps underscores so an MCP tool name matches its manifest entry."""
    return _slug(value, keep="._-")


def capability_for_tool(
    tool_name: str, tool_input: dict | None
) -> tuple[str, str] | None:
    """(capability, feature) for a recorded tool call, or None when it is not tracked.

    Skills: ``Skill`` with ``{"skill": "name"}`` -> (name, "activation"); a plugin skill
    ``plugin:skill`` -> ("plugin:plugin" or "plugin:plugin.skill", "activation").
    MCP: ``mcp__<server>__<tool>`` -> ("mcp:<server>", "<tool>"). Built-in harness tools
    are not tracked here: every Read or Bash call would swamp the ledger, and skill CLIs
    run through Bash are already counted by their own run boundary.
    """
    tool_input = tool_input or {}
    if tool_name == "Skill":
        name = str(tool_input.get("skill") or tool_input.get("name") or "").strip()
        if not name:
            return None
        if ":" in name:
            plugin, _, skill = name.partition(":")
            plugin, skill = _slug(plugin), _slug(skill)
            capability = (
                f"plugin:{plugin}" if plugin == skill else f"plugin:{plugin}.{skill}"
            )
            return capability, "activation"
        return _slug(name), "activation"
    if tool_name.startswith("mcp__"):
        parts = tool_name.split("__")
        if len(parts) < 3:
            return None
        server, tool = parts[1], "__".join(parts[2:])
        for prefix in _MCP_LAUNCHER_PREFIXES:
            if server.startswith(prefix):
                server = server[len(prefix) :]
        return f"mcp:{_slug(server)}", _feature_slug(tool)
    return None


def tool_call_failed(tool_response) -> bool:
    """Best-effort failure flag from a PostToolUse response (never raises)."""
    if isinstance(tool_response, dict):
        if tool_response.get("is_error") or tool_response.get("isError"):
            return True
        if tool_response.get("success") is False:
            return True
    return False


def unrated(used: dict[str, set[str]], rated: set[str]) -> dict[str, list[str]]:
    """Capabilities used this session with no rating yet, each with its features."""
    return {
        capability: sorted(features)
        for capability, features in sorted(used.items())
        if capability not in rated
    }


def rating_request(missing: dict[str, list[str]]) -> str:
    """The instruction a Stop or SessionStart hook hands the agent."""
    lines = [
        "skill-feedback: before ending, rate each capability you used this session "
        "(one line each; see `skill-feedback scale` for the nine levels):",
    ]
    for capability, features in missing.items():
        # Only names `rate --features` accepts: a run target or a recorded
        # --feature is stored verbatim and may not be a feature name.
        valid = [feature for feature in features if FEATURE_NAME_PATTERN.fullmatch(feature)]
        feature_list = ",".join(valid) or "activation"
        lines.append(
            f"  skill-feedback rate {capability} --features {feature_list} "
            f'--level <level> --what-happened "<observable evidence>"'
        )
    lines.append(
        "Use --level unknown when the effect cannot be judged. Add friction/bug notes "
        "with --fix for anything that needs work."
    )
    # Task 0085: owner judgements are scarce; capture them under their own source.
    lines.append(
        "If the owner stated their own judgement of a capability this session, "
        "record it with --source explicit_user (their words as --what-happened)."
    )
    return "\n".join(lines)
