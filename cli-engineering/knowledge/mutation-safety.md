---
schema_version: 2
id: cli-engineering-mutation-safety
uid: knowledge-cli-engineering-mutation-safety
title: "Mutation safety: preview, apply, idempotency"
role: knowledge
status: current
summary: "Preview by default and act on --apply, saved plans, separate spend gates, idempotent re-runs and write safety for agent CLIs."
created: 2026-12-15
updated: 2026-12-15
routes: [new-cli, cli-review, mutation]
---

# Mutation safety: preview, apply, idempotency

An agent will run your command, read only the exit code, and move on. Commands that change
anything must therefore be safe to run by mistake.

## Preview by default

- A mutating command **prints its plan and changes nothing** unless given `--apply`. The plan is
  the same data the apply step will act on, in the same envelope.
- **`--apply` is the portfolio's one opt-in word** (`engineering init`, `skill-manager sync`,
  `skill-feedback wrapper`, `present claims pin`). Do not invent `--yes`, `--commit` or `--write`.
  A tool where `--dry-run` is the opt-out (`present talk rename`) is the older
  convention; migrate it when the surface next breaks.
- **Saved plans.** For expensive or reviewed changes, let preview write a plan (`--plan-out
plan.json`) and apply consume it (`--apply --plan plan.json`). Apply refuses a plan whose inputs
  changed since it was written (compare digests), with exit 5.
- **Spend is a separate gate.** A command that costs money or quota uses its own opt-in
  (`--execute` in visuals) or a separate no-spend planning verb (`debate cost`, `debate plan`).
  `--apply` alone never authorises spend.

## Write safety

Hygiene rule R6: a CLI that writes files never overwrites or deletes existing user data without an
explicit flag (`--force`, `--overwrite`) or a declared in-place mode. Test both the refusal and the
opt-in. Concretely:

- create new files with exclusive open (`open(path, "x")`) or write-to-temp-then-rename;
- merge rather than replace when a file mixes generated and hand-written content, and say which
  keys you own;
- never write beside the installed copy of the skill (installed artifacts are replaced on sync);
- refuse paths that escape the declared root after resolving symlinks.

## Idempotency

Running the same command twice must be safe, and the second run should report "nothing to do"
rather than doing it again.

- Detect the target state before acting (`already linked`, `already current`) and report it as a
  success with a diagnostic, not as an error.
- Give operations that create records a stable key (content digest, or an idempotency key from the
  caller) so a retried call does not create a duplicate.
- Make resume skip completed work. A run that parked on quota must not re-charge finished calls
  when resumed.
- Hold a lock for the read-decide-write window when two agents can run the command at once, and
  fail with exit 3 (not 1) when the lock is held, naming the holder.

## Park, don't crash

A recoverable limit (quota, rate limit, a held lock) writes a resumable marker and exits with a
declared control state (see `exit-codes`) and a `next` entry that resumes. A traceback is never the
user interface.

## Receipts

After an apply, write a receipt: what changed, before and after digests, the plan it came from.
skill-manager's `last-operation.json` is the model. Receipts are what make an apply auditable and
reversible.
