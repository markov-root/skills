# Changelog

This changelog records changes to the installable `situational-awareness` Agent Skill artifact.

## 0.6.1 — 2026-12-18

- `statusline-capture` is declared as a hook in `cli.json` `entry_points` and covered by a smoke case (cli-engineering 0.3.0).

## 0.6.0 — 2026-12-18

- Launchers run `python3 -B`, so using an installed copy no longer writes `__pycache__` into it (task 0022).
- The four commands are wrapped by skill-feedback adapters with declared control states; `assets/cli.json`, a 17-case isolated smoke manifest (scratch homes and synthetic transcripts) and lanes (tasks 0033, 0034).
- SKILL.md is a router; the budget workflow lives in `knowledge/budget-workflow.md`; `statusline-capture` is documented as an artifact-only hook, not a PATH command.

## 0.5.0 — 2026-12-04

- New `scripts/statusline-capture`, the Claude Code `statusLine` command, replacing the
  machine-local `~/.claude/usage/statusline-capture.sh`. Every session wrote that one cache, so the
  cached quota flipped between sessions' lagging snapshots and a new session's first render (no
  `rate_limits`) blanked it, giving quota-gated jobs false deltas and unknown readings. The capture
  now keeps the highest figure per reset window, never steps back to an earlier window, ignores
  payloads without rate limits, serialises writers with a lock, and keeps the throttled, bounded
  history. `usage-check --refresh` stores its probe reading through the same path.

## 0.4.0 — 2026-12-04

- `usage-check --refresh` now works with no interactive session (cron, systemd). The old nudge ran
  `claude -p /usage`, which never runs the statusline, so a stale reading stayed stale. It now does
  nothing while the reading is fresh, and otherwise runs one minimal interactive turn (haiku, no
  tools, no settings, hooks or MCP servers) on a private tmux socket in the current directory,
  stores the reported rate limits in `latest.json` plus one history sample, and kills the session.
  Costs a little quota; needs `tmux` and a directory Claude Code already trusts.

## 0.3.0 — 2026-11-24

- `usage-check --provider openrouter`: OpenRouter key credits from the key endpoint (`limit`,
  `limit_reset`, `limit_remaining`); the period cap drives `continue`/`wind_down`/`wait_for_reset`
  with a real `resets_at` (next day/week/month start, UTC). The key is read from the environment,
  pi's auth file or a 0600 env file and is never printed. No cap → exit 3 `no_limit`.
- `budget` shows team spend (`team spend --json`) as an advisory `spend` axis; it never changes the
  binding axis or the action, and degrades to `no_data` when `team` is absent.
- `__version__` realigned with the artifact version.

## 0.2.2 — 2026-09-06

- Prefer a verified PATH launcher; resolve portable fallback scripts from the loaded SKILL.md location without assuming an installation directory.

## 0.2.1 — 2026-09-06

- Declare optional CLI entry points for skill-manager PATH exposure; portable invocation stays available.

## 0.2.0 — 2026-08-19

- `usage-check`/`budget` now relax the quota stop threshold as a reset approaches: the effective
  max used% that still returns `continue` ramps linearly from the configured max (90%) toward a
  99.9% ceiling over the final ~43% of each window (72h weekly / ~2.1h five-hour). Near reset the
  tools no longer hard-stop (`wait_for_reset`/exit 10) at, e.g., 95% weekly with <24h to reset —
  the intent is to spend down to ~99.9% before an allocation is wasted at reset. Default-on; the
  warn→max band shifts up together so `warn` never drops below its configured value.
- Conservative by construction: relaxation is skipped when reset time is unknown, and the effective
  threshold is never below the configured max. Disable with `--no-reset-relax`; tune with
  `--relax-ceiling` and `--relax-fraction`.
- JSON output gains a `relaxation` object (`enabled`, `ceiling`, `fraction`, `effective`
  thresholds, `active`); the human view adds a `relax` line and targets the effective max in its
  ETA. Exit-code contract is otherwise unchanged.

## 0.1.1 — 2026-08-02

- Relocated to the per-skill workspace layout (`Skill-Situational-Awareness/situational-awareness/`
  plus a sibling `dev/` factory) with the Python runtime bundled under `scripts/situational_awareness/`;
  installed command behavior is unchanged.
- Bundled `THIRD_PARTY_NOTICES.md` inside the artifact so notices ship with the published skill.
- Moved dated cache-mechanics research into the artifact `references/` so SKILL.md routes stay
  self-contained.

## 0.1.0 — 2026-07-26

- Provider-aware context, subscription quota (5h + weekly), prompt-cache, and continuity budgeting
  with `context-check`, `usage-check`, `budget`, and `cache-check`; stdlib-only runtime.
