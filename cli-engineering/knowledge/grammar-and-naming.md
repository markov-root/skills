---
schema_version: 2
id: cli-engineering-grammar-and-naming
uid: knowledge-cli-engineering-grammar-and-naming
title: "Grammar and naming"
role: knowledge
status: current
summary: "How to name an agent-facing CLI binary, shape its verb grammar, and keep namespaces apart as the surface grows."
created: 2026-12-15
updated: 2026-12-15
routes: [new-cli, cli-review]
---

# Grammar and naming

An agent learns a CLI from its name, its `--help` and its `explain` output, then guesses the rest.
Every naming choice below exists to make the guess right.

## The binary

- **One short binary per capability, named for the noun or job, not the skill.** `engineering`,
  `present`, `visuals`, `research`, `dedup`, `team`. A skill may ship several binaries only when
  they are genuinely separate tools that callers pick between (situational-awareness ships
  `budget`, `usage-check`, `context-check`, `cache-check`; each answers one question).
- **Lowercase kebab-case, 1–64 characters** (`[a-z0-9]+(-[a-z0-9]+)*`). skill-manager refuses any
  other declared name, so a name outside this pattern cannot reach PATH.
- **Check PATH before you pick a name.** `command -v NAME` must be empty or already yours. A
  collision with a system tool is a support burden forever.
- **The program name in `--help` is the public name.** An argparse parser built inside
  `_entry.py` prints `usage: _entry.py …` unless you pass `prog=`. Agents copy usage lines
  verbatim, so a wrong `prog` becomes a wrong command in someone's transcript.

## Verb grammar

- **`tool <verb>` while the surface is small** (about ten verbs or fewer):
  `skill-manager list|diff|sync|doctor`.
- **`tool <noun> <verb>` once it grows**, grouping verbs by the object they act on:
  `present script new|bump|approve`, `research dataset …`. Switch when a flat verb list starts
  needing prefixes to stay readable, not before.
- **Reserve the meta verbs.** `explain`, `doctor`, `help` (and `version` if you expose it as a verb)
  are never domain verbs. A router that dispatches namespaces (`research dataset …` versus
  `research literature …`) must also reserve the namespace words, and test that no backend adds a
  command with that name.
- **Verbs are imperative and stable**: `validate`, `lint`, `sync`, `show`. Prefer one verb with a
  flag to two verbs that differ by one behaviour (`sync --apply`, not `sync` and `sync-apply`).
- **One spelling per concept across the portfolio.** Use `explain`, not `contract` (the older
  form in debate, dedup and doc2md). Use `--apply`, not `--yes` or `--dry-run`-as-opt-in.

## Flags

- `--json` on every command that reports anything. A global `-j/--json` is fine when the parser
  accepts it before the verb; accept it after the verb too, because agents put it there.
- Long flags are the contract; short flags are a convenience for humans. Never give a short flag
  to a destructive option.
- Repeatable options (`--subcommand NAME` given twice) beat comma lists: no quoting problems, and
  the parser validates each value.
- Positional arguments are for the thing acted on (`lint TARGET`, `validate PATH…`); everything
  else is a named flag.

## Namespaces stay separate

CLI verbs, Python module names and PATH binaries are three namespaces (hygiene rule N5). A verb
called `commands` does not require a module called `commands.py`, and renaming a module never
changes the contract. Stability is promised only for the surface declared in `assets/cli.json` and
described by `explain`.

## Unknown input

An unknown verb or flag exits 2 (usage) with the parser's message on stderr and, where cheap, the
closest matches (`did you mean: sync`). It never falls through to a default verb, because a typo
then performs a real operation.
