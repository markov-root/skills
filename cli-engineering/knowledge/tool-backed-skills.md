---
schema_version: 2
id: cli-engineering-tool-backed-skills
uid: knowledge-cli-engineering-tool-backed-skills
title: "Tool-backed skills"
role: knowledge
status: current
summary: "Pair a skill with a CLI: one canonical source, a stable contract, safety before exposure, dev versus published shape."
created: 2026-12-15
updated: 2026-12-15
routes: [new-cli, tool-backed-skill, release]
---

# Tool-backed skills

A tool-backed skill pairs `SKILL.md` with a capability, usually a CLI, that you and other agents
keep improving. This file covers the CLI side of that pairing. How to write the skill text itself
(triggers, description, progressive disclosure) stays in software-engineering's
`knowledge/agent-skills.md`.

Moved here from that file under portfolio ADR 0008 (decision D8, migration step 4), and rewritten
against the portfolio's current layout.

## 1. One canonical source, one distribution plane

The skill text and its capability live together in the repository, versioned and reviewed with the
code: `<name>/public/` holds `SKILL.md`, `scripts/`, `knowledge/` and `assets/cli.json`; tests and
records live in `<name>/dev/`. skills.sh places the public folder into each harness; skill-manager
optionally adds PATH launchers from `assets/cli.json`. Never hand-maintain a second copy in a
harness directory; re-sync instead.

## 2. The invocation contract is skill-relative

The portable invocation is the bundled launcher, resolved from the skill's own folder
(`"<skill-root>/scripts/TOOL" …`). A PATH command is a convenience on top, not the contract:
`SKILL.md` tells agents to use the PATH name only after checking that it points at this artifact
(`command -v`, then compare with `assets/cli.json`), and to fall back to the bundled path otherwise.

During development a thin wrapper may bind the command to a live checkout (for a uv project,
`exec uv run --project /path/to/repo TOOL "$@"`). Choose by lifecycle:

| Mechanism                                  | Tracks source     | Use for                                    |
| ------------------------------------------ | ----------------- | ------------------------------------------ |
| wrapper → live checkout                    | live              | a tool under active, agentic change        |
| snapshot install (copy, `uv tool install`) | frozen at install | a stable tool, and every published release |

A snapshot taken mid-refactor makes agents run stale code without noticing. The portfolio's
release path is a verified copy per release (`install-all.sh NAME --verify --apply`), which is a
snapshot on purpose: it is taken after the checks pass.

## 3. Teach the stable contract, not the internals

Separate what agents may depend on from what is in flux:

- **contract:** commands and flags, the `--json` envelope and payload keys, exit codes, the layout
  of anything the tool writes;
- **internals:** config knobs, algorithms, module layout.

`SKILL.md` and `knowledge/` teach the contract and tell agents what not to hand-author. Call the
contract _stable, not frozen_: changed deliberately, with a changelog entry and, when breaking, a
`compat` entry in `assets/cli.json`. Renaming a JSON key or an output field is a contract change
even when it looks like a vocabulary cleanup.

## 4. Self-describing, progressively disclosed

`SKILL.md` carries the invocation, the three to five commands that matter, how to read the result
and the safety guarantees, then points at `TOOL explain --json` and `TOOL --help` for the rest (see
`self-description`). Structured output and a predictable on-disk layout let another agent read the
results without the run's context.

## 5. Safety and operability before exposure

The skill is only as trustworthy as its worst unattended failure. Before you publish it:

- **No spend or credential use outside declared authority.** Allow-list the environment a child
  process needs; gate metered paths behind an explicit opt-in (see `mutation-safety`).
- **Park, don't crash** on a recoverable limit, and make resume skip finished work.
- **Define partial results** (quorum, best-effort, fail-fast) and never turn a missing required part
  into plain success (see `exit-codes`).
- **Version the output and status contracts** so orchestration can branch on them.

## 6. Development shape versus published shape

| Aspect     | Development (this machine)            | Published                                     |
| ---------- | ------------------------------------- | --------------------------------------------- |
| Install    | live wrapper or a verified local copy | skills.sh from the public repo; real releases |
| Paths      | may name a checkout                   | none; resolve from the skill folder or config |
| Invocation | PATH launcher from skill-manager      | the bundled launcher, PATH optional           |

Design `SKILL.md` so only the install stanza differs between the two. Publishing is then a packaging
change, not a rewrite.

## 7. Outputs shared between agents

- One discoverable state root per tool with an override (see `state-and-records`).
- Self-describing artifacts: each output records what produced it (tool, version, inputs).
- Discovery verbs (`list`, `show ID`) over that root, so agents find each other's results.
- Keep durable outputs out of arbitrary checkouts unless the repository owns them; validate
  containment, symlinks, locking and concurrent writers.

## 8. Testing the agent-facing seam

Unit tests of the library are necessary and not sufficient. Also:

- **Smoke the installed artifact**: run each declared command from a fresh directory with a
  timeout and assert a real outcome (the R3 smoke manifest, see `cli-json-contract`). This is what
  catches a broken re-export or a missing flag after a refactor.
- **Pin the contract**: a test that parses real `--json` output and checks the envelope, payload
  keys and exit codes fails when a "harmless" refactor changes what agents depend on.
- **Check documented surface against the parser** (hygiene R4): every command shown in the docs
  either runs in a smoke case or is marked illustrative.
- **Lint against the house style**: `cli-engineering lint TARGET`.
