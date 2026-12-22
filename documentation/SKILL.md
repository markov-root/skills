---
name: documentation
description: >-
  Create, validate and query a project's typed records and documentation through the
  `documentation` CLI: tasks, ADRs, research notes, lessons, handoffs, plans and audits, plus
  living documents such as specifications, guides and indexes. Use when allocating a new record,
  validating records, indexes, currency and links before reporting work done, backfilling
  frontmatter on an existing document, finding the next ready task or projecting the task graph,
  tracing which decisions, tasks and evidence link to a record, linting record structure, or
  declaring a project's documentation profile. Works for any project type that keeps records in
  engineering.yaml-governed folders, not only software. Do not use it to judge whether prose is
  true, for code quality or test strategy (software-engineering), or for human-facing prose
  style (writing).
license: Apache-2.0
metadata:
  author: markov-root
  version: "0.7.2"
---

# Documentation

Typed records and documentation for any project, through one CLI: `documentation`. It reads the
`docs`, `task_inventory` and v2 `projects` sections of the project's `engineering.yaml` and nothing
else. Records keep the `engineering_document:` frontmatter key and the index stays under
`.engineering/` (ADR 0008 D7), so existing projects work unchanged.

## Command map

| Need                                                         | Command                                                                                                          |
| ------------------------------------------------------------ | ---------------------------------------------------------------------------------------------------------------- |
| Which roles and templates can this project adopt?            | `documentation roles`                                                                                            |
| Create a record (number, ID, UID, dates allocated for you)   | `documentation new ROLE --title TITLE` (`--dir FOLDER` picks an include folder; `--register` adds the index row) |
| Add the queryable core to an existing document               | `documentation backfill PATH --role ROLE --title T --summary S` (`--owner NAME` fills both owner fields)         |
| Validate records, indexes, currency and links                | `documentation validate` (`--base REF` ratchets; `--strict-coverage` fails on Markdown no role types)            |
| Validate Markdown structure plus adopted role policy         | `documentation check`                                                                                            |
| Next ready task; the task DAG                                | `documentation task next`, `documentation task graph`                                                            |
| Task and handoff inventory, compact ready/blocked buckets    | `documentation query --role task --compact`                                                                      |
| Find, show, index records                                    | `documentation list`, `show ID`, `index`                                                                         |
| Relationships between records, checks and fitness rules      | `documentation graph`, `trace ID`, `explain ID`                                                                  |
| Record structure lint or advisory quality-review prompts     | `documentation lint --mode structure`                                                                            |
| Do records' claims hold (paths, tests, commits, versions)?   | `documentation reconcile ROLE…` (`--apply` for mechanical fixes)                                                 |
| Change a record's state (history, dates, index cell)         | `documentation transition ID --to STATE --reason R [--evidence E]` (previews; `--apply` writes)                  |
| Supersede a record by another of its role                    | `documentation supersede ID --by ID --reason R` (previews; `--apply` writes)                                     |
| Rename legacy records to NNNN-slug, or retire and close gaps | `documentation renumber ROLE [--retire ID]` (previews; `--apply` writes)                                         |
| Declare the docs section and the project's profile           | `documentation init [--profile NAME] [--apply]`                                                                  |
| What can this CLI do?                                        | `documentation explain` (`explain command.NAME`) <!-- illustrative -->                                           |

Every command takes `--json` (one versioned object on stdout), `--project-root PATH` and
`--debug`. Record verbs also take `--project ID` to select one project of a version 2 manifest.
In a tree no manifest adopts, `new` and `backfill` accept `--project-root ROOT --docs-root DIR`
to author with the built-in role defaults; the result says `adopted: false`, and every other
verb refuses `--docs-root`.
Planning values for `query --compact --planning-filter/--planning-order` come from one `x-planning`
carrier per task: frontmatter `x-planning:`, `engineering_document.extensions.x-planning`, or a
body line `- X-Planning: field=value; field=value`, checked against `task_inventory.planning`.
Exit codes: 0 done, 1 findings, 2 invalid invocation or policy, 3 a prerequisite is unavailable
(for example no Git to compute changed paths), 70 an internal error.

## Working rules

- Run `documentation roles` before authoring a role you have not used in this project, and
  `documentation validate` before reporting documentation work complete.
- Create records with `documentation new`; never copy a template and hand-mint its number, ID,
  UID or dates. The allocator leaves scope, criteria, evidence and approval for you to write.
- The validator checks recorded structure and consistency, not whether the prose is true.
  A clean run is not evidence that the work it describes was done.
- `documentation reconcile tasks|adrs|lessons|handoffs|release|all` checks what records claim
  against the repository. An open task it reports as shipped is a finding to review; it never
  changes a status, and `--apply` only re-syncs index status cells and `updated` mirrors.
- Validation that reports `unavailable` (exit 3) is not a pass.

## Role purposes

Pick the role by what the content is. When the role it needs is not adopted, adopt that role or
record the work as a task; never file it under another role. `new`, `backfill` and `roles` print
these lines, and `lint --mode structure` warns when an ADR carries plan or task content. The
source is `assets/role-purposes.json`; repositories point here instead of restating it.

<!-- role-purposes:begin generated -->

| Role            | Holds                                                                                                     | Never holds                                                                            |
| --------------- | --------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------- |
| `task`          | One bounded unit of work: problem, scope, acceptance criteria, state and completion evidence.             | A decision's rationale, a multi-step plan across tasks, or current specification.      |
| `adr`           | One consequential decision: context, the chosen option, consequences and rejected alternatives.           | A migration plan, step list, task table or schedule, or options with none chosen.      |
| `audit`         | A dated, bounded inspection: objective, scope, method, and findings kept apart from recommendations.      | The fixes themselves or work tracking; work it surfaces goes to tasks.                 |
| `research`      | A decision-relevant question answered by a stated method, dated sources and bounded uncertainty.          | The decision itself (an ADR) or the follow-up work (tasks).                            |
| `lesson`        | A reusable inference drawn from experience, with provenance and stated scope.                             | A session log, incident timeline or to-do list.                                        |
| `handoff`       | Temporary continuation state for one work boundary: where things stand and what to do next.               | Durable decisions, lessons or specifications; move those to their own roles.           |
| `plan`          | How to carry out complex work: objective, ordered steps and an append-only progress log.                  | The architectural decision behind it (an ADR) or per-unit acceptance evidence (tasks). |
| `specification` | Current required behaviour, qualities and failure semantics, kept true with each change.                  | How it came to be, open work, or decisions still being argued.                         |
| `knowledge`     | Reusable vocabulary, trade-offs and explanatory synthesis on a topic.                                     | Project policy, dated observations or decisions.                                       |
| `reference`     | Precise lookup facts (interfaces, options, schemas, names) against a declared canonical source.           | Tutorials, rationale or opinion.                                                       |
| `standard`      | Adjudicable rules a bounded population of work is held to, and how conformance is checked.                | The decision that set the rule (an ADR) or how-to steps (a guide).                     |
| `guide`         | Steps that lead a defined reader to a defined outcome.                                                    | Exhaustive reference, decision rationale or work tracking.                             |
| `roadmap`       | Direction: sequenced intended outcomes, dependencies and calibrated commitment.                           | A dated feature queue with owners; that is tasks or a plan.                            |
| `changelog`     | What materially changed in each release and what its readers must do.                                     | Commit logs, work in progress or design rationale.                                     |
| `runbook`       | A closed-loop operational procedure for a recognizable condition: trigger, steps, verification, rollback. | Design rationale or a one-time migration plan.                                         |
| `index`         | A complete, current map of a scoped record population with summaries and state.                           | Authoritative content of its own; the linked record wins.                              |
| `template`      | The skeleton and authoring prompts for new documents of one role.                                         | A real instance's content.                                                             |

<!-- role-purposes:end -->

## Profiles

`docs.profile: NAME` in `engineering.yaml` selects a project-type profile: the roles the project
may adopt, the folder of each record role, extra required frontmatter fields, and defaults for
version 2 projects. Absent means `software`, the only profile shipped so far, which behaves exactly
as software-engineering 0.13.3 did. A profile is a data file in `assets/profiles/`; it can select
among the shipped role contracts but cannot define a new one.

## Knowledge

Read only what the task needs:

- `knowledge/documentation-structure.md`: which role a piece of writing belongs in, where it
  lives, record-worthiness, authority and lifecycle;
- `knowledge/documentation-record-content-standards.md`,
  `knowledge/documentation-living-content-standards.md` and
  `knowledge/documentation-meta-content-standards.md`: what a good instance of each role contains
  (each role template links its section);
- `knowledge/roadmap.md`: a roadmap as a direction record, not a feature queue.

External provenance for these files is in `references/SOURCES.md`.

## Relation to software-engineering

This skill was split out of software-engineering (portfolio ADR 0008). Its old commands
`engineering document|docs|task|record …` now forward here with a deprecation line on stderr and
unchanged stdout and exit codes; they disappear once no caller uses them. Use `documentation …` in
new instructions. software-engineering's `finish` and `doctor` run `documentation check --json`.
