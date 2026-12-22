---
schema_version: 2
id: software-engineering-cli-workflows
uid: reference-software-engineering-cli-workflows
title: "engineering CLI workflows"
role: reference
status: current
summary: "Lifecycle, adoption, publication and dependency-evidence, open-code-review and documentation procedures behind SKILL.md."
created: "2026-12-18"
updated: "2026-12-18"
owner: agent
supersedes: ""
superseded_by: ""
---

# engineering CLI workflows

The detailed procedures behind the steps in [`../SKILL.md`](../SKILL.md). `engineering explain` is
the live, complete command list; `engineering explain IDENTIFIER` gives one capability's triggers,
prerequisites, effects, evidence, limits and next commands.

## Lifecycle in an adopted repository

A repository adopts the skill by declaring `engineering.yaml`. Prefer the aggregate lifecycle:

```text
engineering start --intent "..." --paths ...
# implement the change
engineering finish RUN_ID
```

`start` records the authority, pre-existing changes and baseline check results before an edit;
`finish` re-runs the selected checks and fitness functions, compares them with the immutable
baseline and seals the evidence. Treat the sealed finish report as deterministic evidence for the
causal review, not a replacement for it. When the project adopts semantic reviewers, `finish` also
records their cited opinions, omissions and unknown causal links in a separate section. They stay
model opinions; a no-finding result does not establish correctness.

When a finish reports `incompatible` (authority drift, a concurrent commit in the declared paths,
or a baseline that is no longer an ancestor of HEAD), follow its `next_commands`: inspect the
concurrent change, then start a replacement run.

## Adopting a repository

In a repository without `engineering.yaml`, `engineering suggest-manifest --markdown` returns
provenance-labelled review candidates. Never treat them as policy until they have been reviewed and
added to the manifest. `engineering init` previews a minimal manifest; `engineering init --apply`
creates it and refuses to overwrite an existing one.

## Publication and dependency evidence

Before a public repository publication decision, run
`engineering inspect publication --target github --project-root PATH`. It runs the bounded
security and privacy layers plus Agent Skill repository ignore and index hygiene when applicable;
plain `engineering inspect` executes nothing. Treat findings and unavailable or truncated coverage
as blockers for review, and a pass only as scoped evidence, not publication permission or proof
that no risk exists.

When production-only, full, dev, transitive, or forge/provider dependency evidence must be
compared, pass each reviewed local artifact with a repeatable `--dependency-evidence PATH`. The
report keeps those populations, source identities, timestamps, applicability, limitations and
unmatched alerts separate and never broadens one population's pass. It imports evidence only; it
does not authenticate to a forge or remediate dependencies.

## Automated diff review (open-code-review)

Before reporting completion, get a second reader on the diff through OCR's own skills:
`open-code-review-delegate` by default (OCR selects files and rules, your own model reviews,
nothing extra leaves the machine), or `open-code-review` (native pipeline) when the repository or
user has approved an OCR provider. Use only a provider the user approved, for example a ChatGPT-plan
sign-in (`ocr auth login --provider chatgpt`, then `ocr config set provider chatgpt`); never route
OCR through Claude subscription credentials. Where those skills conflict with this one, this one
wins:

- do not install or upgrade `ocr` yourself; ask the operator;
- do not drop findings silently: report which you fixed, which you rejected and why;
- apply fixes only within the task's scope. A confirmed finding outside it becomes a task record
  (`documentation new task`, or the repository's own tracker), not just a line in your report.

After native OCR runs, `scripts/reviewers/ocr_usage.py` appends their time and token use to the
user's OCR ledger. If `ocr` or the skills are unavailable, say so. To record OCR in `finish`,
declare the bundled `scripts/reviewers/ocr_adapter.py` as a reviewer
(`engineering explain adapter.semantic-reviewer`).

## Records and documentation

Records, tasks and documentation validation belong to the `documentation` skill and its
`documentation` CLI (portfolio ADR 0008): `documentation roles`, `new`, `validate`, `check`,
`task next`, `query --role task --compact`, `backfill`, `graph` and `trace`. In an inherited
repository, `documentation query --role task --json` reconstructs task, decision and handoff state
without writes. The old `engineering document|docs|task|record …` commands still forward there with
a deprecation line on stderr; use the new names. `finish` and `doctor` run
`documentation check --json` when the manifest declares `docs`. If `documentation` is not
installed they report `skipped: documentation not installed`, `finish` fails and `doctor` reports
an error. That is never a pass.

## Distribution

Vercel `skills` distributes the complete skill folder; it does not install Python dependencies or
register a shell command. Treat an unavailable prerequisite, check, inspection layer or reviewer
as unavailable; do not manufacture approval or claim enforcement that the CLI did not report.
