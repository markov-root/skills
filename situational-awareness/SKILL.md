---
name: situational-awareness
description: >-
  Check an agent's context window, subscription quota, or prompt-cache health before long or
  batched work, when approaching a limit, or when deciding whether to checkpoint, hand off,
  or wait for reset, or to check another session or subagent by id. Use context-check for
  Claude Code, Codex, and OpenCode transcripts; usage-check for Claude Code or Codex quota and
  explicit OpenRouter key credits; cache-check for advisory cache telemetry; budget for the
  binding context or quota action. OpenCode and Pi have no supported local subscription quota
  source here, and Pi has no bundled context reader. Subsumes the old usage-check skill. Do not
  use for general performance profiling, or to treat another session's reading as your own.
license: Apache-2.0
compatibility: Python 3.11+ and Bash; no runtime Python packages required.
metadata:
  version: "0.6.1"
---

# Situational awareness

Choose the axis before acting. Context recovery and quota reset are different remedies. Cache
health and cumulative team spend are advisory, not permission to start or stop work.

| Need | PATH command (if registered) | Read |
| --- | --- | --- |
| Which axis binds? | `budget --json` | [Read a budget and act](knowledge/budget-workflow.md) |
| How full is this session; will more input fit? | `context-check --json` | [Context and handoffs](knowledge/budget-workflow.md#context-and-handoffs) |
| How much quota is left; when does it reset? | `usage-check --json` | [Quota and pacing](knowledge/budget-workflow.md#quota-and-pacing) |
| Is the prompt cache helping? | `cache-check --json` | [Cache efficiency](knowledge/cache-efficiency.md) |
| Automatic prompt or post-compaction guidance | `context-check --hook` <!-- illustrative --> | [Continuity hooks](knowledge/continuity-hooks.md) |
| Collect Claude Code rate-limit snapshots | Bundled `scripts/statusline-capture` (harness hook, not a PATH launcher) | [Statusline capture](knowledge/continuity-hooks.md#claude-statusline-capture) |

Use a PATH command only after checking its launcher against [the declaration](assets/cli.json).
Otherwise invoke the named executable under `scripts/` in the artifact holding this `SKILL.md`.
Skills installation alone does not register PATH launchers.

```bash
"<skill-root>/scripts/budget" --json
```

Exit `3`, stale data, or mismatched session/provider identity means **unknown**, not available
headroom. Verify the source before acting on `continue`; do not trust a fallback transcript as
proof of caller identity. Control codes `10` and `11` require action, not retrying as a failure.
See [provider sources](references/SOURCES.md) for the guidance's provenance.
