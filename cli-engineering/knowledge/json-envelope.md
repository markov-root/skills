---
schema_version: 2
id: cli-engineering-json-envelope
uid: knowledge-cli-engineering-json-envelope
title: "The `--json` envelope"
role: knowledge
status: current
summary: "The portfolio --json envelope (envelope v1) - required keys, diagnostics, next steps, stream discipline and how to evolve it."
created: 2026-12-15
updated: 2026-12-15
routes: [new-cli, cli-review, output-contract]
---

# The `--json` envelope

`--json` output is a contract that orchestration code parses. It has to answer three questions
without reading prose: did it work, what went wrong, and what should I run next.

## Envelope v1

Every `--json` response is **one JSON object on stdout**. It carries these keys beside the
command's own payload keys:

| Key                | Type             | Meaning                                                                 |
| ------------------ | ---------------- | ----------------------------------------------------------------------- |
| `cli`              | string           | The binary name, so a log line identifies its producer.                 |
| `envelope_version` | integer (`1`)    | The envelope's version, independent of the tool's version.              |
| `ok`               | boolean          | True when the command did what it was asked (control states included).  |
| `command`          | string           | The verb that ran (`lint`, `smoke-manifest check`).                     |
| `exit_code`        | integer          | The process exit code, repeated so a captured object is self-contained. |
| `diagnostics`      | array of objects | Coded problems: `{code, severity, message, candidates?}`.               |
| `next`             | array of strings | Commands worth running next, copy-pasteable.                            |

The schema is [`assets/schemas/cli-envelope.schema.json`](../assets/schemas/cli-envelope.schema.json).
It generalises skill-feedback's published envelope (the only one in the portfolio with a schema
before this skill) by freeing the `cli` value; skill-feedback's output already validates against it.

Rules that make it work:

- **Payload keys stay at the top level** and are additive. The envelope never wraps the payload in
  `data`, so readers written before a tool adopted the envelope keep working. (present wraps its
  payload in `data`; that is a valid older shape, not the target.)
- **`diagnostics[].code` is the stable identifier**; `message` is for humans and may change.
  `severity` is `error`, `warning` or `info`. Unknown-value errors carry `candidates`.
- **`next` holds commands, not advice.** "Run `x --apply`" belongs in `next` as `x --apply`.
- **Errors use the same envelope.** A failure prints the envelope with `ok: false`, the non-zero
  `exit_code` and at least one `error` diagnostic. Never print a traceback on stdout under `--json`.
- **One enumerated field when the caller must act.** If the result tells the caller to do
  something (wind down, hand off, wait), add one enum field such as `action`, so a script branches on
  one key. situational-awareness's `action` is the model.

## Streams

- stdout carries the one object, and nothing else. Progress, logs and warnings go to stderr.
- A command that streams many records uses JSON Lines with the envelope as the final line, and
  says so in `explain`.
- Under `--json` there are no colours, spinners or pagers, whatever the terminal.

## Evolving it

- Adding a payload key or a diagnostic code is compatible.
- Removing or renaming a payload key, changing a key's type, or changing what `ok` means is
  breaking. Bump the tool's own result `schema_version` (or the envelope version for envelope
  keys), and keep the old key for a declared window (see `cli-json-contract`, compatibility
  entries).
- Pin the shape with a contract test that parses real output (see `tool-backed-skills`, testing).

## Older shapes you will meet

| Tool                  | Shape                                                                                                         |
| --------------------- | ------------------------------------------------------------------------------------------------------------- |
| software-engineering  | `schema_version, command, status, project_root, errors, next_commands`                                        |
| present               | `envelope, version, status, exit_class, exit_code, effect, data, errors, warnings, next[{argv, effect, why}]` |
| research              | `cli, schema, contract_version, ok, command, data{meta, result}`                                              |
| situational-awareness | `action, binding, exit_code, message, …`                                                                      |

They conform in spirit (one object, coded errors, next steps). Migrate them to envelope v1 by
adding the missing keys, not by removing theirs. `cli-engineering lint` reports which envelope keys
a CLI's `explain --json` is missing.
