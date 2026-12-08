---
name: situational-awareness
description: >-
  Give an agent full awareness of its own budget — CONTEXT window and subscription
  QUOTA — and what to do about it. Use when you want to know how full your context
  is, how much usage/quota/limit is left (5-hour + weekly), whether to offload, wrap
  up, write a handoff, or stop before a limit binds; or to check another session /
  subagent by id. Provides: `context-check` (context occupancy + forecast + fit),
  `usage-check` (subscription quota — 5h/weekly, burn-rate, ETA, --mark pacing), and
  `cache-check` (cache-hit ratio, trend, and bust detection), and `budget` (fused
  view that picks the BINDING axis). Ordinary checks read local harness state with
  no ambient API keys; explicit refresh, pacing, and feedback options can invoke a
  local CLI or write local metadata. Providers: Claude Code, codex, and OpenCode
  (including its OpenRouter sessions). This skill
  SUBSUMES the old `usage-check` skill.
license: Apache-2.0
metadata:
  version: "0.5.0"
---

# situational-awareness

Answers "how much budget do I have, and what should I do about it?" across context,
subscription quota, and prompt-cache efficiency. The model can't introspect these;
the commands read the on-disk data the harness already writes.

## Invocation

Resolve `<skill-root>` from the directory containing this loaded `SKILL.md`, following
symlinks to the artifact when needed. It is a placeholder for the actual location supplied
by the harness, not a fixed install directory or the shell's working directory. If that
location is unavailable, use the harness's skill location metadata or ask for it rather
than guessing a home-directory path.

Prefer the named PATH command after checking once per session that it targets this
artifact: use `command -v`, then inspect the resolved symlink or launcher target and
runner against `assets/cli.json`. A matching command name or version alone is insufficient.
If the command is absent, points elsewhere, or cannot be verified, use the bundled
invocation below. Quote the resolved root so installation paths containing spaces work.
Keep the caller's working directory. PATH installation and skill-manager are optional;
these instructions work with an ordinary skills.sh installation too.

Preferred commands: `context-check`, `usage-check`, `cache-check`, and `budget`.
For each command, the bundled fallback is `"<skill-root>/scripts/<cmd>"` with the
same arguments; for example:

```sh
"<skill-root>/scripts/budget" --json
```

Examples below use the bare command names as shorthand for either verified invocation.

## Commands

### `context-check` — context window

```bash
context-check                  # your session: model · window · used · % remaining → action
context-check --json           # machine-readable (parse action / remaining_pct)
context-check <session-id>     # another session / subagent (auto-detect provider)
context-check --all            # fleet: context across ALL recent sessions/subagents
context-check --forecast       # ~turns until wrap_up / handoff (from real growth)
context-check --fits 80000     # would 80k more tokens fit? (or --fits-files a b c)
context-check --handoff        # print a pre-filled handoff doc to complete & save
context-check --quiet; echo $? # gate: 0 continue · 11 wrap_up · 10 handoff · 3 no-data
context-check --policy conservative # override provider workflow policy
context-check --hook            # lifecycle handler for prompt budget + compaction recovery
```

Claude Code and OpenCode keep the conservative handoff ladder because compaction recovery is more
lossy in observed use. Codex defaults to continuous compaction: keep durable task/decision/test docs
current below 60%, never stop solely on a context percentage, and after compaction re-read applicable
instructions plus active task/checkpoint docs. Override with `--policy conservative` when automatic
compaction is disabled or the task needs stricter preservation.

### `usage-check` — subscription quota (ported from the old skill; a Pareto upgrade)

```bash
usage-check                    # 5h + weekly: % left, reset clock, burn-rate, ETA→90%
usage-check --json             # action ∈ continue|wind_down|wait_for_reset; binding; forecast
usage-check --provider codex   # force source attribution when auto-detection is unavailable
usage-check --provider openrouter  # OpenRouter credits: remaining credit + action (key from env or pi auth)
usage-check --quiet; echo $?   # gate: 0 continue · 11 wind_down (+--fail-on-warn) · 10 wait · 3 no-data
usage-check --mark LABEL       # per-iteration calibration → learns %/cycle, iters_left
usage-check --wait             # if wait_for_reset, poll until the window resets
```

Thresholds `--warn-5h/--max-5h/--warn-7d/--max-7d` (default 80/90), `--window`,
`--max-age`, `--fail-on-warn`, `--forecast`, `--refresh`. As a reset approaches, the effective stop
threshold ramps from the configured max toward a 99.9% ceiling over the final ~43% of each window
(72h weekly / ~2.1h five-hour), so an allocation is spent down instead of stopping early while its
reset is imminent — e.g. 95% weekly with <24h left keeps working rather than `wait_for_reset`.
Default-on and reported under `relaxation` in `--json`; disable with `--no-reset-relax`, tune with
`--relax-ceiling`/`--relax-fraction`. Claude quota comes from its statusline
capture: point Claude Code's `statusLine` command at `scripts/statusline-capture`, which caches the
JSON for usage-check (keeping the highest figure per window across sessions and ignoring renders
without rate limits) and then renders `~/.claude/statusline-command.sh` (override with
`SITUATIONAL_AWARENESS_STATUSLINE_RENDER`). Codex quota comes from the active transcript and follows live reset epochs. A provider may
expose only one window; unavailable windows stay `n/a`. OpenCode quota remains unavailable unless
its upstream exposes a normalized subscription window. OpenRouter (`--provider openrouter`) reads
its credits API live (`/api/v1/key`, no model call): a period-capped key (limit_reset
monthly/weekly/daily) reports remaining credit from `limit_remaining` (never lifetime `usage` vs a
period cap) and the next reset in UTC — binding `credits`; exhausted → `wait_for_reset` with a
real reset time. A lifetime cap or pay-as-you-go key (no limit) reports `resets_at: null` (top-up
is the only reset) or exits 3 with a status detail. The key resolves
from `OPENROUTER_API_KEY`, then pi's `auth.json`, then
`~/.config/situational-awareness/openrouter.env` (0600) — never printed, never a shared house key.

### `budget` — fused view (context + quota, one binding action)

```bash
budget                         # [ctx 67% · 5h 58% wk 11% · cache 92% · spend $0.42] → quota binding
budget --json                  # {binding, action, context{…}, quota{…}, cache{…}, spend{…}}
```

Neither number alone tells you what to do: compacting fixes context but not quota;
waiting for reset fixes quota but not context. `budget` picks whichever binds and adds
cache as an advisory efficiency axis. When the `team` CLI is on PATH it adds team's
cumulative call spend (`team spend --json`, its published contract) as a second advisory
axis; when team is absent the axis degrades to `spend: no_data` — it never blocks.

### `cache-check` — prompt-cache efficiency

```bash
cache-check                    # recent/current hit ratio, trend, read/write/uncached tokens
cache-check --json             # structured status + confidence-labelled cache-bust events
```

Cache health changes cost and latency, not permission to work, so it never overrides
context/quota exit actions.

## Cache-efficient agent behavior

These rules are safe across the supported providers; provider-specific mechanics and dated sources
live in `references/0001-cache-optimization-findings.md`.

- Keep the stable prefix stable: system/developer instructions, tool schemas, model, and effort.
- Append changing task state and user-specific content after stable context instead of rewriting it.
- Keep models, effort, and prefix-loaded tools stable mid-task; change them when the benefit
  justifies a cache rebuild.
- Compact at a task boundary and preserve the parent prefix when the harness supports it.
- Run `cache-check --json` after an unexpected latency/cost increase or configuration change. Treat a
  measured drop as real, but trust a proposed cause only in proportion to its `confidence`.

## Automatic awareness

Claude Code can use `context-check --hook` on `UserPromptSubmit` to inject a
`[situational-awareness] …` line only after its window starts filling. Claude Code and Codex can use the
same handler on `SessionStart(source=compact)` to continue the current task, re-read durable
instructions/task state, and preserve completed work. This recovery path returns continuation
context without a handoff or blocking decision. Read `references/continuity-hooks.md` when enabling
or verifying hooks.

Writing a conservative-policy handoff? Run `context-check --handoff`; it stamps live context %,
changed files, and open tasks with the standard baked in.

## Notes

- Ordinary checks read local harness state and require no ambient API keys. `usage-check --refresh`
  does nothing while the reading is fresh; when it is stale it runs one minimal interactive Claude
  turn (haiku, no tools, hooks or MCP servers) in a private tmux session from the current directory
  and stores the rate limits it reports, so it works from cron or systemd with no live session. It
  costs a little quota, needs `tmux`, and the current directory must already be trusted by Claude
  Code (otherwise it times out and the reading stays stale); `--mark` writes local pacing data; configured feedback adapters
  can write privacy-screened lifecycle metadata.
- Context number is one turn stale and resets on compaction; statusline-based window
  detection applies only to your current session.
- Quota is provider-attributed. Use a quota reading only when its provider matches the active
  harness.
- JSON renders home-directory paths with `~` and hides parent directories for other absolute paths.
- Review `--handoff` output before sharing it: it intentionally summarizes local Git status,
  recent commit subjects, and open work.
