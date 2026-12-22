---
name: cli-engineering
description: >-
  Design and check agent-facing command-line tools against the portfolio house style: command
  grammar and naming, the --json envelope, exit codes including control states, explain and
  doctor, preview-by-default with --apply, idempotency, XDG state, run records and skill-feedback
  instrumentation. Owns the assets/cli.json schema and the `cli-engineering` CLI, which validates
  cli.json files, lints a CLI by running its discovery calls, derives its command list from its own
  parser, and drafts or checks the installed-artifact smoke manifest. Use when building, reviewing
  or releasing a CLI that agents call, when a skill declares or changes assets/cli.json, or when
  hygiene rules R2-R4 are in play. Do not use for general code quality or tests (software-engineering)
  or for records and docs (documentation).
license: Apache-2.0
compatibility: Requires Python 3.11+ (stdlib only)
metadata:
  author: markov-root
  version: "0.3.1"
---

# cli-engineering

The one home for how agent-facing CLIs in this portfolio behave (portfolio ADR 0008, D8). Other
skills' CLIs are implementations that conform to it; the hygiene standard and software-engineering
link here instead of restating the rules.

## Invocation

Resolve `<skill-root>` from the directory containing this `SKILL.md`. Prefer `cli-engineering` on
PATH after checking once that it points at this artifact (`command -v cli-engineering`, then
compare with `assets/cli.json`); otherwise run the bundled `"<skill-root>/scripts/cli-engineering"`
with the same arguments. Every command takes `--json` and prints one envelope v1 object.

| Command                                         | What it does                                                                                                                          | Writes         |
| ----------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------- | -------------- |
| `cli-engineering validate [PATH…]`              | `assets/cli.json` against the schema plus file checks (targets exist, `exec` targets executable); no PATH = every skill under the cwd | nothing        |
| `cli-engineering lint TARGET`                   | Runs `--help`, `--version`, `explain --json` and one unknown flag; reports house-style gaps                                           | nothing        |
| `cli-engineering commands TARGET`               | Parser-derived command and option list (walks `--help`; `--source explain` reads `explain --json`)                                    | nothing        |
| `cli-engineering smoke-manifest generate SKILL` | Drafts smoke cases for uncovered commands; `--apply` writes `dev/tests/smoke-manifest.json`                                           | with `--apply` |
| `cli-engineering smoke-manifest check SKILL`    | R3 coverage; `--documented` adds the R4 docs comparison; `--run` executes the cases, each in a scratch directory removed afterwards   | nothing        |
| `cli-engineering explain [ID]` / `doctor`       | Contract and readiness                                                                                                                | nothing        |

TARGET is a skill folder (every declared command), an executable file, or a command on PATH. Probes
run from a temporary directory with `SKILL_FEEDBACK_DISABLE=1`. Exit codes: 0 ok, 1 finding or
invalid, 2 usage, 3 not found or nothing checked.

## Knowledge routing

Read only the file the decision needs:

| Deciding…                                                           | Read                                                                 |
| ------------------------------------------------------------------- | -------------------------------------------------------------------- |
| a binary name, verb grammar, flags                                  | [`knowledge/grammar-and-naming.md`](knowledge/grammar-and-naming.md) |
| what `--json` prints                                                | [`knowledge/json-envelope.md`](knowledge/json-envelope.md)           |
| exit codes, control states (10–19), partial results                 | [`knowledge/exit-codes.md`](knowledge/exit-codes.md)                 |
| `explain`, `doctor`, `--help`, `--version`, the command registry    | [`knowledge/self-description.md`](knowledge/self-description.md)     |
| a command that changes things: `--apply`, plans, spend, idempotency | [`knowledge/mutation-safety.md`](knowledge/mutation-safety.md)       |
| where config, state and run records live                            | [`knowledge/state-and-records.md`](knowledge/state-and-records.md)   |
| skill-feedback instrumentation of a CLI                             | [`knowledge/instrumentation.md`](knowledge/instrumentation.md)       |
| `assets/cli.json`, launchers, the smoke manifest                    | [`knowledge/cli-json-contract.md`](knowledge/cli-json-contract.md)   |
| pairing a skill with a CLI: contract, safety, dev vs published      | [`knowledge/tool-backed-skills.md`](knowledge/tool-backed-skills.md) |

Schemas: [`assets/schemas/cli.schema.json`](assets/schemas/cli.schema.json),
[`smoke-manifest.schema.json`](assets/schemas/smoke-manifest.schema.json),
[`cli-envelope.schema.json`](assets/schemas/cli-envelope.schema.json). Sources:
[`references/SOURCES.md`](references/SOURCES.md).

## Reading results

`lint` reports one check per rule with `status` pass, `info`, `warning` or `error` and the
knowledge file that states the rule; only errors fail. `validate` lists each file's problems with a
JSON pointer. A run that checked nothing exits 3 with `no_coverage`, never 0.

## Limits

- `lint` and `commands` execute the target. They call only discovery forms, which a conforming CLI
  keeps read-only; do not point them at a tool whose `--help` has side effects.
- `commands` reads argparse-style help. A CLI with hand-written help falls back to
  `explain --json` in `auto` mode, and reports `no_subcommands` when neither works.
- The schema validator implements the JSON Schema subset the bundled schemas use and refuses a
  schema that needs more.
