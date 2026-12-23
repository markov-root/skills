# Read a budget and act

Use `budget --json` when the next decision depends on both context and quota. Inspect `binding`,
`action`, and the reported session, provider and data quality. The more urgent usable axis binds;
cache and optional `spend` never change the action. If spend is absent, budget can still decide.
Neither `continue` nor a low percentage is evidence about the caller when source identity is
unverified. A quota window marked `available: false`, a stale reading, and exit `3` are unknown.

| Axis | Exit 0 | Exit 11 | Exit 10 |
| --- | --- | --- | --- |
| Context | Continue under the selected policy | Wrap up current work and checkpoint | Hand off before further work |
| Quota | Continue, or advisory warning without a gate flag | Wind down (requires the quota warning gate for `usage-check`) | Wait for reset or restore credits |

## Context and handoffs

```bash
context-check --json
context-check --all               # <!-- illustrative -->
context-check --forecast          # <!-- illustrative -->
context-check --fits 80000        # <!-- illustrative -->
context-check --fits-files a b    # <!-- illustrative -->
context-check --handoff          # <!-- illustrative -->
```

A forecast extrapolates recent stored turns; it is not a turn budget. The fit helper uses the
current window estimate; if the next input won't fit safely, reduce it, split it, or offload the
bulky read. A handoff scaffold is printed for review, not written to the project automatically;
it summarises local Git status, recent commit subjects and open work, so review it before sharing.
JSON output shows home-directory paths with `~` and hides the parent directories of other absolute
paths.

Claude Code and OpenCode default to conservative context actions: 60% or more remaining means
continue, 40% up to 60% means wrap up, and below 40% means handoff. Codex defaults to continuous
compaction: keep durable task, decision and test state current below 60%, and re-read it after
compaction without handing off solely because of the percentage. Use the conservative override
when compaction is not reliable for the task:

```bash
context-check --policy conservative  # <!-- illustrative -->
```

## Quota and pacing

```bash
usage-check --json
usage-check --provider codex       # <!-- illustrative -->
usage-check --provider openrouter  # <!-- illustrative -->
usage-check --quiet --fail-on-warn  # <!-- illustrative -->
usage-check --mark LABEL           # <!-- illustrative -->
usage-check --wait                 # <!-- illustrative -->
```

Claude Code reads its captured statusline. Codex reads limit events from a transcript; do not
substitute another harness's reading. The OpenRouter route calls the key API with the user's key,
not a model. A capped key reports a real reset when its response supplies a period; lifetime or
uncapped states do not imply a reset clock. The key stays private; see the installed parser's help
and local configuration before using this network route.

For an intentional gate use the warn/max settings and the warning-gate flag above. Near reset the
quota policy can raise its effective stop threshold to spend the remaining allocation; inspect the
`relaxation` object before assuming the usual threshold applies. Examples of the documented knobs:

```bash
usage-check --warn-5h 80 --max-5h 90 --warn-7d 80 --max-7d 90  # <!-- illustrative -->
usage-check --forecast --window 1800 --max-age 900             # <!-- illustrative -->
usage-check --no-reset-relax                                  # <!-- illustrative -->
usage-check --relax-ceiling 99.9 --relax-fraction 0.4286       # <!-- illustrative -->
```

Ordinary local reads do not need a key. Marking stores pacing data locally. Refresh can launch a
minimal Claude turn in a private tmux session when local data is stale, which costs some quota and
needs a directory Claude Code already trusts. It is not a Codex quota refresh. Confirm a fresh
reading before acting:

```bash
usage-check --refresh --provider claude-code  # <!-- illustrative -->
```
