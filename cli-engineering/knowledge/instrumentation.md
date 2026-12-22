---
schema_version: 2
id: cli-engineering-instrumentation
uid: knowledge-cli-engineering-instrumentation
title: "Feedback instrumentation"
role: knowledge
status: current
summary: "Instrument a skill CLI with skill-feedback - a generated adapter at the public name, the runtime under scripts/internal/, fail-open pass-through."
created: 2026-12-15
updated: 2026-12-15
routes: [new-cli, cli-review, instrumentation]
---

# Feedback instrumentation

The portfolio measures which skill capabilities are used and how they end, through one event
contract owned by the skill-feedback skill (`feedback-event.schema.json`; no prompts or outputs
are stored). A CLI joins it at its process boundary. Instrumentation must never change what the
caller sees.

## The pattern: adapter at the public name, runtime under `internal/`

```text
public/scripts/TOOL                   generated adapter (the name in assets/cli.json)
public/scripts/internal/TOOL-runtime  the real launcher
public/scripts/tool_package/          the implementation
```

- The **adapter** sits at the public name, so PATH launchers, `assets/cli.json` and the bundled
  fallback invocation all cross it. It is generated, never hand-edited, and carries the marker
  `# skill-feedback-managed-wrapper: v1` plus its metadata.
- The **runtime** under `scripts/internal/` is an ordinary launcher (version check, `sys.path`
  insert, `main()`). Nothing documents it as a public entry point.
- writing (`scripts/writing` → `internal/writing-runtime`) and dedup
  (`scripts/dedup-cli` → `internal/dedup-runtime`) use this layout; skill-manager points its
  adapter at `manager/_entry.py`, which works but leaves the runtime beside the package.

Generate or refresh the adapter with skill-feedback (preview first, then `--apply`):

```sh
skill-feedback wrapper SKILL --feature cli --feature-from-subcommand \
  --target internal/TOOL-runtime --output SKILL/public/scripts/TOOL --apply
```

- `--target` is resolved relative to the adapter's directory, not the working directory.
- `--feature-from-subcommand` records the verb (`lint`, `validate`) as the feature when it is on
  the allowlist captured at generation time: `--subcommand` values, else `assets/features.json`,
  else the target's `explain --json` commands. Re-run the wrapper command after adding a verb.
- Declare control states with `--control-exit-code N` (recorded as success with a control flag)
  or `--success-exit-code N`; see `exit-codes`.

## Guarantees the adapter gives

- **Pass-through.** stdin, stdout, stderr and the exit code are the target's, byte for byte.
- **Fail-open.** If `skill-feedback` is not on PATH (or resolves to the adapter itself), the adapter
  `exec`s the target directly. A skill works with no sibling installed (ADR 0004, hygiene M4).
- **Opt-out.** `SKILL_FEEDBACK_DISABLE=1` suppresses recording. Tests, linters and smoke runs that
  probe a CLI should set it so they do not pollute the usage ledger.

## Other ways in

- **Self-instrumentation**, for a tool that wants per-feature events from inside: mark the entry
  file with `# skill-feedback-self-instrumented: v1` and call skill-feedback's `start` and
  `finish`.
- **`feedback.envelope: true`** in `assets/cli.json` tells skill-feedback the CLI emits envelope v1,
  which raises its integration level (outcomes read from the envelope, not just the exit code).

Check coverage with `skill-feedback coverage --check --declared-only`. It reads the commands
declared in `assets/cli.json` and reports executables that are not declared.
