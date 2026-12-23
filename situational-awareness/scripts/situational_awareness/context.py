"""Resolve session identity and build the context reading shared by both commands."""

import os

from situational_awareness import config, core, registry


def build_reading(session, provider_name=None, policy_override=None):
    if provider_name:
        provider = registry.get(provider_name)
        path = provider.locate(session)
    else:
        provider, path = registry.detect(session)
    if provider is None or path is None:
        return None, None, None, None
    raw = provider.read(path)
    # Another session may be running a different model with a different window.
    env_sid = os.environ.get("CLAUDE_CODE_SESSION_ID")
    is_current = session in (None, "current") or (env_sid is not None and session == env_sid)
    window, source = config.resolve_window(provider.name, raw, is_current=is_current)
    sid = provider.resolve_session_id(session, path)
    policy = config.resolve_context_policy(provider.name, policy_override)
    return provider, path, core.build_reading(provider.name, sid, raw, window, source, policy), raw
