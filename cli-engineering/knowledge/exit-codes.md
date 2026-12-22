---
schema_version: 2
id: cli-engineering-exit-codes
uid: knowledge-cli-engineering-exit-codes
title: "Exit codes"
role: knowledge
status: current
summary: "The portfolio exit-code table, the success-class control states 10 to 19, and how to declare them to callers and to Feedback."
created: 2026-12-15
updated: 2026-12-15
routes: [new-cli, cli-review, output-contract]
---

# Exit codes

The exit code is the one signal every caller sees, including shells that never parse JSON. It must
be stable, small and declared.

## The table

| Code  | Class       | Meaning                                                                                  |
| ----- | ----------- | ---------------------------------------------------------------------------------------- |
| 0     | success     | Did what was asked.                                                                      |
| 1     | failure     | Failed, or found a blocking finding (lint error, invalid file, failed check).            |
| 2     | usage       | Bad arguments. argparse already exits 2; keep that meaning and nothing else.             |
| 3     | unavailable | A prerequisite, target or capability is missing, or the command is declared but unbuilt. |
| 4     | refused     | Refused by policy: needs approval, privacy review, or a foreign workspace.               |
| 5     | integrity   | Integrity failure: tampered baseline, digest mismatch, identity conflict.                |
| 10–19 | control     | Success-class states the caller must act on (see below).                                 |
| 127   | runtime     | The launcher could not find its runtime (Python too old, `uv` missing). Print the fix.   |
| 130   | interrupted | Ctrl-C. A `--follow` stream normally ends this way.                                      |

Codes 6–9 are unassigned. skill-feedback uses 6 for "unknown command with close matches"; prefer
2 with `candidates` in the diagnostic, because the class is still usage.

**Never use 2 for anything but usage.** codex-cli and dedup once used 2 for a quota park, doc2md
for paused, research for ambiguous. A caller that retries on usage errors then retries a park
forever, and one that gives up on usage errors abandons a resumable job.

## Control states (10–19)

A control state means _the command succeeded and the result requires action_. It is not a
failure, and wrappers must not count it as one.

Precedents in the portfolio:

- situational-awareness: 10 handoff (context) or wait-for-reset (quota), 11 wrap-up or wind-down;
- team: 10 parked on quota, 11 awaiting human approval, 12 timed out with nothing to report;
- writing: 10 findings present, 12 partial result;
- dedup: 10 duplicates found.

Rules:

1. Allocate from 10 upward, per tool, and give each a short name (`PARKED`, `AWAITING_APPROVAL`).
   Meanings are per tool; the class (success, act on it) is portfolio-wide.
2. Pair every control exit with the same state in the JSON payload (an `action` or `state` field),
   so JSON readers and shell readers agree.
3. **Declare them** in `explain --json` under `exit_codes`, marked as success-class.
4. **Declare them to Feedback**: generate the adapter with `--control-exit-code N` (recorded as
   success with `control_state: true`) or `--success-exit-code N`. Undeclared, every park is
   counted as a failure in the usage ledger.

Code 8 in research (truncated) predates this band; treat it as a control state to migrate into
10–19 at the next breaking release.

## Declaring the table

`explain --json` carries an `exit_codes` object mapping each code (as a string key) to its
meaning; skill-feedback and team do this. Keep the constants in one module (`exits.py`) with a
`MEANING` map and a `SUCCESS_CLASS` set, and build both the help epilogue and `explain` from it.
`cli-engineering lint` warns when `explain --json` has no `exit_codes`.

## Partial results

Decide what partial means before you ship. Quorum, best-effort and fail-fast are all legitimate,
but a missing required contribution never becomes a plain 0. Either fail (1), or return a declared
control state (writing's 12) with the gaps listed in `diagnostics`.
