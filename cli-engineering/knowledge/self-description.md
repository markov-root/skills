---
schema_version: 2
id: cli-engineering-self-description
uid: knowledge-cli-engineering-self-description
title: "Self-description: `--help`, `explain`, `doctor`"
role: knowledge
status: current
summary: "Make a CLI self-describing with --help, explain --json and a read-only doctor, built from one command registry."
created: 2026-12-15
updated: 2026-12-15
routes: [new-cli, cli-review]
---

# Self-description: `--help`, `explain`, `doctor`

A skill's `SKILL.md` should be short because the tool can describe itself. That only works if the
self-description is complete, machine-readable and generated from the same source as the parser.

## One registry

Define each command once, as a `CommandSpec` record (name, summary, use-when, effects, whether it
is implemented, arguments, handler). Build the argparse tree, the dispatch table, `--help` and
`explain` from that list (docs/architecture.md). Two catalogues describing the same commands will
drift; this is the most common defect in hand-written `explain` output.

Split the registry by family once there is more than one command family: each family's module
registers its commands, and the entry point only assembles them (hygiene rule M2). A one-command
tool stays one file.

## `explain [ID] --json`

The machine catalogue. Use the name `explain`, not `contract`. Without an ID it lists every
command; with one it returns that command alone. Each command entry carries:

- `name`, `summary`, `use_when`, and `not_for` where a neighbour command is easily confused;
- `usage` and `flags` (name, required, repeatable, choices), derived from the parser;
- `effects`: `reads`, `writes`, `network`, `spend`, `executes`. Say "none" explicitly rather than
  omitting the key; an omitted effect reads as unknown;
- `implemented`: false for a declared-but-unbuilt command, which then exits 3 and names the task
  that will build it;
- `next`: what usually follows.

At the top level, add `exit_codes` (see `exit-codes`) and, for tools with a release identity,
`version`. Wrap the whole thing in the envelope (`json-envelope`), so `explain` itself passes the
checks it describes.

## `doctor`

A read-only readiness report: runtime version, required binaries, credentials present (never their
values), state directory writable, schema versions of stored data. Rules:

- **It never spends and never mutates.** A doctor that "fixes" things is a different verb
  (`repair --apply`).
- **It cannot manufacture availability.** A probe that could not run reports `unknown`, not `ok`.
- **Itemise.** One entry per check with `status` (`ok`, `warn`, `fail`, `unknown`) and a fix line.
- Exit 0 when ready, 3 when a prerequisite is missing.

Every provider-dependent skill needs one (portfolio ADR 0003 P5); for data-holding skills it is
also the front door for checking and migrating the store (ADR 0004).

## `--help`

Argparse help is the human view and the parser-derived truth. Keep it honest:

- `prog` is the public binary name (see `grammar-and-naming`).
- Every subcommand appears in the choices list with a one-line summary.
- `--json`, `--apply` and other contract flags appear in each subcommand's own help.

`cli-engineering commands TARGET` walks `--help` recursively to produce the parser-derived command
and option list that hygiene rule R4 checks documentation against. A CLI whose help does not list
its subcommands cannot be checked that way.

## `--version`

Print the release identity. For a skill's CLI that is `SKILL.md` `metadata.version` (hygiene rule
R1), read at runtime from the artifact rather than duplicated in code. A bundled component with
its own version namespace declares it in `assets/cli.json` (see `cli-json-contract`).
