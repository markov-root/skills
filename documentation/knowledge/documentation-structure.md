---
knowledge:
  version: 1
  id: documentation-structure
  summary: Choose documentation roles, locations, authority, lifecycle, and navigation from actual users and project needs rather than a universal tree.
  routes: [documentation-repository-organization]
  sources: [src-documentation-structures]
---

# Documentation Structure Profile

A reusable, opt-in `/docs` profile for version-controlled repositories. Its purpose is to give each
adopted document role one discoverable home so decisions stay decisions, current specifications
remain identifiable, open work is trackable, and historical records do not masquerade as current
truth.

**Project default:** Adopt the role and lifecycle conventions that solve a real discoverability or
currency problem. Keep an ecosystem-native or existing layout when it already makes ownership,
authority, and verification clear. Only move files when the benefit exceeds migration and tooling
cost (see "Moving and maintaining"). Most of the value is in explicit contracts, not file moves.

## Authority before location

No repository-wide slogan such as “code is truth,” “the running system is authoritative,” or “the
spec always wins” is safe for every claim. Declare authority per role and, for important conflicts,
per claim or invariant.

| Role or question                   | Typical authority contract                                                                                                      | Conflict handling                                                                                                 |
| ---------------------------------- | ------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------- |
| Executed behavior                  | The observed, versioned system is evidence of what it currently does, not automatically what it ought to do                     | Compare it with applicable contracts; fix the implementation, contract, or both through the owning change process |
| Product/protocol contract          | An adopted specification, API description, schema, type, or compatibility policy may define required behavior                   | Treat runtime divergence as a defect unless the contract is deliberately versioned or superseded                  |
| Durable data invariant             | The adopted schema and migration/data policy define allowed state; stored data is evidence that may expose a violated invariant | Reconcile through the data owner's recovery or migration procedure                                                |
| Safety, legal, or regulatory limit | Applicable law, regulation, approved safety case, or external standard constrains project documents and code                    | Record applicability and version; obtain qualified review where required                                          |
| Current project specification      | The project-designated current document describes present intent and supported behavior                                         | Update it with the owning change; do not rewrite historical evidence                                              |
| ADR                                | Preserves a decision, context, alternatives, and consequences at a point in time                                                | Keep the accepted body stable; link a correcting or superseding decision and update status metadata               |
| Task                               | Owns work state, linked acceptance criteria, blockers, and durable completion evidence                                          | Status changes in the task; indexes summarize rather than override it                                             |
| Audit or research record           | Preserves dated observations, methods, sources, and evidence limits                                                             | Add a correction or supersession notice; do not convert old observations into current truth                       |
| Lesson or thematic note            | Carries a reusable inference with provenance and stated scope                                                                   | Revise standing notes deliberately; supersede dated lessons when their conclusion no longer applies               |
| Handoff                            | Carries temporary continuation state for a named work boundary                                                                  | Keep exactly one current handoff per adopted scope and supersede it aggressively                                  |
| User documentation                 | Helps a defined audience learn, act, look up, or understand                                                                     | Version and test it against the contracts and product versions it claims to describe                              |
| Code comment or docstring          | Explains a nearby contract, invariant, rationale, unit, lifetime, or generated boundary                                         | Change it with its owner; generated reference remains subordinate to its source                                   |

**Project default:** Record the role owner, current/superseded states, current-truth pointer, review
trigger, and source of material claims where ambiguity would be costly. Task 0035's opt-in
documentation-currency diagnostics can enforce selected indexes and state cardinality, but the
project still decides which roles and documents have authority.

## Role purposes

What each role holds, and what it never holds, is defined once in the skill's
`assets/role-purposes.json`. SKILL.md shows it as a table, and `documentation roles`, `new` and
`backfill` print the chosen role's lines. A repository's own instructions should point to that
definition rather than restate it, so role meanings cannot drift between repositories.

**When the right role is not adopted, adopt it or use a task — never another role.** A migration
plan does not become an ADR because the project has no `plan` role, and an open A/B choice does
not become an ADR before one option is chosen: adopt `plan` (or `research` for the open choice),
or record the work as a task. `documentation lint --mode structure` gives an advisory
`record.structure.adr-holds-plan` finding when an ADR carries numbered plan steps, a task table, or
options with none chosen.

## Example layout

```
docs/
  context/     canonical specs + orientation -- the "how it works" reference
  adr/         architecture decision records -- one locked decision each
  tasks/       actionable open work -- decomposed out of ADRs and specs
  lessons/     dated learnings + standing thematic notes
  audits/      point-in-time deep-analysis / audit bundles
  templates/   templates for ADR, task, lesson, folder README
  runbooks/    optional operational response procedures
  privacy/     optional data map, processor inventory, retention policy
  README.md     index + this layout map
```

(Plus the usual repo-root `README.md` and `CONTRIBUTING.md` when those entry points fit the
ecosystem.)

With `engineering.yaml` v2, this layout is a docs project whose `docs_root` equals its root
(`root: docs`, `docs_root: .`), so record folders sit directly in `docs/` rather than one level
down. In a monorepo, per-package projects keep their own records (`<package>/dev/docs`) beside it.
When a parent manifest's role or `docs.include` globs would also claim a nested project's files,
exclude that subtree explicitly with an ordered `!` entry after the selecting glob, for example
`include: ["*/docs/knowledge/*.md", "!skill-a/**"]`. Entries follow GitWildMatch order, so a later
`!pattern` removes what earlier entries selected and a sibling such as `skill-ab/` stays claimed.
Exclusion is explicit rather than automatic: a nested `engineering.yaml` does not silently remove its
subtree from the parent, so the parent manifest shows every boundary it honours.

Reader-facing tutorials, how-to guides, and generated/reference material may receive top-level
folders when volume warrants it. A project may instead keep user documentation beside a package,
in a documentation site source tree, or in another indexed home required by its toolchain.
Diátaxis is a useful user-need taxonomy, not a lifecycle-record schema: ADRs, tasks, audits,
research, lessons, and handoffs do not need to be forced into its four forms. See
the software-engineering skill's `knowledge/documentation.md`.

## What each folder holds

**`context/`** -- The project's designated current specifications and explanations: optionally
numbered docs read in order, plus orientation, architecture, a plain-English FAQ, and scoped context
for collaborators. This is living _current design intent_, not an automatic subordinate of running
code. When implementation, specification, schema, or external constraint disagree, resolve the
conflict according to the declared authority for that claim. Avoid making `context/` an unowned
catch-all.

**`adr/`** -- Architecture Decision Records, often `NNNN-slug.md`. One decision per file. Records
Context -> Decision -> Consequences and enough alternatives to understand the choice. Keep an
accepted decision body stable; permit explicit status, correction, and supersession metadata under
the project's ADR policy. To reverse or materially re-scope a decision, write a new record and link
both directions. Preserve lengthy exploration, dissent, experiments, or unresolved questions in a
separate deliberation/research artifact when compressing them into the ADR would lose useful
history.

**`tasks/`** -- Actionable open work, one per file. ADRs record _decisions_; tasks record _work to do_.
Every record role uses one filename shape, `NNNN-slug.md`, numbered per role and per project, which
is what `documentation new` allocates. Provenance is not encoded in the filename: a task
that a decision or audit left behind names its source in frontmatter `relationships` (for example
`derived-from` an audit, `decided-by` an ADR), so the link survives a re-scope and is queryable by
`documentation trace`.

Each task carries an explicit Status. Repositories using the
`documentation query --role task` contract use
`todo` / `partial` / `blocked` / `done`, plus a “Done when” section and durable completion evidence
before `done`. `tasks/README.md` is the index, split by actionable and blocked state with a short
“not tracked here (decided against)” section so deliberate omissions are explained, not mistaken
for oversight. Use requirements and traceability (the software-engineering skill's `knowledge/requirements-and-traceability.md`) when criteria
need stable identifiers or relationships beyond one task.

**`lessons/`** -- `NNNN-slug.md` dated learnings (the date lives in frontmatter `created`, the source
record in `relationships`), plus _standing_ thematic notes without a number (e.g.
`methodology.md`, `process-engineering.md`, `deliberately-rejected.md`). This is the reasoning that did
not fit in an ADR, and one possible place to look when a decision seems puzzling. A project may use
a dedicated `research/` or `deliberation/` role instead; index whichever role owns that history.

**`audits/`** -- Point-in-time audit and deep-analysis reports, `NNNN-slug.md`, with any bulky
supporting files in a sibling folder of the same stem. The full worked artifact as produced.
Learnings distilled from an audit go to `lessons/`; work it surfaces goes to `tasks/` with a
`derived-from` relationship to the audit.

**`handoffs/`** -- Session continuation records, `NNNN-slug.md`. Exactly one is `current` per
project and the rest are `superseded`; the validator fails a project with two
(`currency.current-multiple`, `record.structure.handoff-ambiguous`). A repository that wants one
continuation stream across several projects declares the `handoff` role in one project only.

**`templates/`** -- Templates for new ADRs, tasks, lessons, and folder READMEs. These set the
going-forward standard; apply them to new artifacts, not retroactively to the back catalogue.

## Which record, if any? Decide worthiness before allocating

Before creating any record, route the content by **consequence and audience** — not by line count,
template availability, or the fact that a template exists. Six routes, with contrasting examples:

| Situation                                                                                                 | Route                                                                                               | Contrast                                                                                                                                                                                                                                                   |
| --------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Consequential architecture choice: expensive to reverse, crosses boundaries, or constrains future choices | ADR (or the project's equivalent decision record)                                                   | "Adopt an event bus between billing and shipping" earns one; a module-local retry helper usually does not — but consequence, not topic, decides: a helper that establishes a shared reliability contract or crosses a boundary can be architectural        |
| Durable nonarchitectural policy the project will live under for a long time                               | A decision record in the project's existing taxonomy (policy/standard entry or ADR-equivalent role) | A 12-month support window or a data-retention default is durable policy worth recording durably; whether it is also architecture depends on what it constrains — the record decision follows consequence and the project's taxonomy, not the topic's label |
| Work to do, including ordinary scheduling                                                                 | Task or plan state                                                                                  | "Run the migration after Friday's release" is schedule, not decision                                                                                                                                                                                       |
| Current requirements or intended behavior                                                                 | Specification (living document), kept current                                                       | "The API accepts at most 100 items per page" lives in the spec, updated with the change                                                                                                                                                                    |
| Implementation-local detail without independent work value                                                | PR description, review thread, or code comment                                                      | A helper's naming dies with the branch that justifies it; but a bug or refactor with independent work value earns a task even when the change is small — value, not size, decides                                                                          |
| Nothing durable at stake                                                                                  | No record                                                                                           | Routine coordination needs no artifact, and silence about it is correct, not drift; session narration that a successor genuinely needs belongs in scoped operational continuity (a handoff), neither nowhere durable nor in a decision record              |

Calibrations that guard both over- and under-documentation:

- **A postponement is usually task state.** "Defer this to Monday" earns no decision record. It
  earns one only when the deferral establishes a durable rule with consequence ("we do not ship X
  until Y is true") — the test is whether acting otherwise would require _changing course_ through
  a new decision, or merely doing the work later. A prior accepted commitment still constrains
  timing until it is changed: relocate future work going forward rather than silently revoking it.
- **A genuine long-term architectural exclusion is a real decision.** "This store never holds
  customer PII" is as load-bearing as any positive choice. Do not dismiss a record because it is
  phrased as an exclusion, and do not promote a trivial one because it is phrased positively.
- **A proposed option is not a prohibition.** Until accepted under the project's policy, a
  `proposed` record is an option under consideration — cite it as input, never as operative
  authority. If the choice matters, drive it to acceptance or rejection.
- **A superseded record never overrides its successor.** Check status and `superseded_by` before
  citing any decision; history informs, the successor governs.
- **Absence of an ADR is not absence of a decision** (see
  the software-engineering skill's `knowledge/architecture.md`); **presence of an ADR is not worthiness by itself** — a
  well-formed record still needs the warrant its content standard describes.

After routing, **open the selected role's content standard before authoring** so the record is
written to its bar, not just filed in its folder.

## Record quality bars

Each record role's template carries a short "quality bar" -- an imperative reminder of what makes a
good instance of that role, placed as a comment the author reads and then deletes. The bars are
guidance, not gates: they shape authoring at the point of creation and scale to the record's
consequence (a one-line lesson does not need every property). Template compliance is explicitly
distinct from semantic warrant: a record that satisfies every structural check can still fail its
role's content standard, and fixing the template never substitutes for the content judgment.

The bars now point to the fuller per-role content standard, which states each role's telos, content
properties, discriminating test, and exemplar/anti-example:

- [`documentation-record-content-standards.md`](documentation-record-content-standards.md) -- the
  seven record roles (task, ADR, audit, research, lesson, handoff, plan).
- [`documentation-living-content-standards.md`](documentation-living-content-standards.md) -- the
  eight living roles (specification, knowledge, reference, standard, guide, roadmap, changelog,
  runbook).
- [`documentation-meta-content-standards.md`](documentation-meta-content-standards.md) -- the two
  meta-roles (index, template).

In brief:

- **Task** -- independent, valuable, right-sized to one session / one reviewable PR, testable, ready,
  a vertical slice; done means every acceptance criterion has durable evidence; oversized work is
  split by vertical slice under a parent epic.
- **ADR** -- one architecturally-significant decision, with context, alternatives, and consequences
  (including the negative and neutral ones); immutable after acceptance and superseded via a new
  linked record.
- **Audit** -- dated, traceable observations; explicit objective, scope, and what was not tested;
  method before conclusions; findings kept separate from recommendations; append-only after completion.
- **Research** -- a decision-relevant question, a protocol-like method, sources with access dates,
  claims typed by strength; it informs decisions but is not a decision.
- **Lesson** -- timestamped, with provenance and an explicit scope of applicability (use when… / do
  NOT use when…), an actionable inference with a retrieval trigger and a review/expiry condition.
- **Handoff** -- exactly one current per scope, self-contained for a cold reader, continuation-state
  over history, with owned action items and preserved agent context.
- **Plan** -- an execution-plan / progress log: objective, bankable checkpoints, an append-only
  progress log with evidence, and a present resume point, so work resumes from evidence rather than
  the conversation.

**Cross-cutting properties of any good durable record.** Every bar above is an instance of the
shared invariants that the per-role standards expand: purpose-bound; dated and versioned;
evidence-linked; method-transparent; limits-aware; append-only or traceably revised, so corrections
preserve provenance; actionable without overstating authority (distinguish evidence, interpretation,
recommendation, and ownership); and optimized for the next reader, whether cold human or agent (top
summary, structure, links).

## Source discipline

Do not cite every sentence merely because it is non-obvious. That creates citation noise and an
unmaintainable freshness burden.

**Project default:** Cite a primary source close to a claim when the claim is material to a
decision, volatile, externally normative, legal/regulatory, safety-relevant, quantitatively
specific, or reasonably contested. Record the version/status, verification date, and re-verification
trigger when freshness matters. Project decisions, preferences, heuristics, and examples should be
labelled as such; they need rationale and override conditions rather than decorative citations.

An ADR's sources support its factual premises. They do not outsource the project decision to an
authority that never made that decision.

## Cross-linking conventions

- Link with **relative paths**; a link-checker must be able to resolve every `.md` link from its file's
  own directory.
- In repositories adopting this profile, link each derived task to its source through a frontmatter
  `relationships` entry, and give each source ADR a one-line pointer back:
  `## Open work` -> "Tracked as a task (this ADR remains the decision of record): `tasks/NNNN-...`".
- **Do not gut an ADR to extract a task.** Duplicate the actionable item into `tasks/` and leave the
  decision, rationale, and consequences in the ADR. Consequences are part of the record, not a to-do
  list.
- **Decided-against work is recorded**, not silently dropped: note it in the relevant ADR and in
  `tasks/README.md` so the absence of a task is itself traceable.
- House voice: short, plain sentences and consistent punctuation. Do not impose a punctuation ban
  that the corpus itself does not follow.

## Voice and hygiene -- what does not belong in a repo

Everything committed—docs, comments, config, sample data—may be read by collaborators, auditors,
automation, or future maintainers. Private artifacts may later become public (a repository changes
audience, an export allowlist ships, an archive leaks); access-controlled repositories can
legitimately contain bounded operational context. Write for the artifact's real audience and keep
credentials and private keys out of Git. There are two kinds of cleanup:
**content and voice** (reword) and **must-never-commit** (remove from the current tree). If a secret
entered history, rotate/revoke it first; then use an approved, coordinated history-rewrite procedure
when reducing historical exposure is warranted. Rewriting history does not make an exposed secret
trustworthy again. Run the current-tree sweep before a repo is first pushed or shared outside the
team, and apply the content rules on every PR thereafter.

### Publication boundaries are three separate questions

"Should this be committed?", "who may read it?", and "does this release need it?" are independent
judgments that use different evidence. Collapsing them into one rule produces both leaks and
needlessly hidden records:

1. **Version-control safety** — may this content exist in this repository? Keep real credentials
   out of Git. For other restricted material, check whether the project's permissions cover this
   storage and access arrangement. Permission to retain a private copy does not imply permission
   to redistribute it; evaluate the proposed export separately. Correctly licensed content is
   ordinary tracked source, not a reason for exclusion by itself. Track material when its durable
   value justifies retention within the permitted boundary.
2. **Audience / access boundary** — who is this record written for? A private source repository,
   a public source repository with contributor-facing records, and an access-controlled operations
   space are all legitimate. **There is no role-to-privacy rule:** an ADR, task, audit, or plan may
   be a valuable public contributor record, and a handoff or runbook may be legitimately private.
   A project may also be private-only by posture; that is a boundary choice, not a documentation
   defect. Making the posture findable for future collaborators is worthwhile — a decision record
   is one good home for it, not an automatic requirement.
3. **Release / export membership** — does this installed or distributed payload need this file?
   Declared exports (an install allowlist, a package, an image) are decided by consumer need, not
   by what Git tracks. Tracking, history, and export membership are different populations; see
   release engineering (the software-engineering skill's `knowledge/release-engineering.md`) and
   git and versioning (the software-engineering skill's `knowledge/git-and-versioning.md`).

Classify content, not labels: the answer comes from the specific audience and sensitivity of the
words on the page. Inappropriately exposed sensitive content inside a nominally public record is
still a defect (remediate it under the applicable policy; rotate/revoke exposed credentials).
Operational detail inside a correctly scoped private runbook is still legitimate. Neither the role
name nor the presence of host paths decides by itself.

When authoring a record that will face outside contributors, keep load-bearing constraints and
decision rationale while dropping irrelevant author-machine detail (hostnames, session narration,
agent names). The same details are appropriate in an operational record scoped to the people and
systems they describe — see "No internal-environment leakage" below for the runbook case. Record
worthiness (whether the record should exist at all) is a separate prior question from where it
may travel.

### Write as the institution, not the author or the tool

- **Institutional voice for institutional decisions.** State project decisions as the project's,
  while preserving authorship, testimony, accountability, or tool/model provenance when it is
  materially relevant.
  Bad: "an agent (me) declared the data fabricated"; "I reached the wrong conclusion." Good: "an
  earlier review treated the data as unsourced; that was incorrect."
- **Avoid transcript debris.** Remove irrelevant session narration. Keep agent/model/tool identity,
  prompts, versions, and limitations when the artifact evaluates an agent product, records generated
  provenance, or needs reproducibility/auditability.
- **Commit attribution is the project owner's only.** Do not add an AI co-author trailer
  (`Co-Authored-By: <model>`) unless the owner asks for it. Set a per-repo `user.name` / `user.email`
  so commits are not mis-attributed to a global identity.
- **House voice:** short, plain sentences with consistent punctuation.

### Roles, not people

Prefer durable roles and role inboxes for long-lived operational ownership. Preserve named authors,
deciders, approvers, copyright holders, contacts, or accountable individuals when attribution is
required or useful; add dates/roles so the record can age honestly.

| Place                                         | Bad                    | Good                             |
| --------------------------------------------- | ---------------------- | -------------------------------- |
| ADR `Deciders:`                               | `Jane Doe (CTO)`       | `<Org> (tech lead)`              |
| Task `Owner:`                                 | `Jane`                 | `<Org> tech lead` / `unassigned` |
| README maintainer, `pyproject` authors        | `Jane <jane@personal>` | `<Org> (contact@org)`            |
| Dataset provenance / validator / review notes | `validator (jane)`     | `validator (<Org>)`              |
| Code docstrings, comments, fixture data       | `# ask Jane`           | `# ask the tech lead`            |

Keep a real contact reachable. A role inbox is usually more durable; a consented personal address
may be appropriate for an individual-maintained/open-source project.

### Naming other organisations

Avoid borrowed prestige as marketing. Preserve required license/copyright attribution and honest
design provenance, inspiration, compatibility, benchmark, or comparison evidence. Never scrub a
copying/source admission when doing so would conceal intellectual-property obligations or mislead
readers; instead clarify what was reused and under what permission.

### No internal-environment leakage

Public distributable docs use placeholders and omit private IPs, usernames, hostnames, and internal
topology. Access-controlled operational runbooks may require exact endpoints/topology to be usable;
classify them, restrict access, avoid credentials, and keep a sanitized public counterpart when one
is needed.

### Reversed decisions and loaded words

When a decision is reversed, record a clean **superseding** decision in institutional voice while
preserving the original decision body and its provenance. Add a prominent neutral correction or
supersession notice when a title or claim could cause present harm if read out of context. Rename a
misleading slug only through a reviewed migration that preserves redirects or updates inbound
links; history preservation does not require keeping a harmful current index label.

### Stale records of discarded work

A frozen audit or note about code that no longer exists keeps a prominent banner at the very top --
"SUPERSEDED -- none of this still applies" -- so it cannot be mistaken for the current system. Keep
it for history; do not let it read as live.

### Secrets, and what must never reach git

This is non-negotiable and separate from voice: these are **removed entirely and kept out of
history**, not reworded.

- **Never commit a real secret of any kind:** API keys, tokens, passwords, private keys, production
  database credentials, `.env` files, or anything held in a secrets manager. Config reads secrets
  from the environment; settings carry **no hardcoded fallback secret** and default production
  `DEBUG` to false. A read-only/public app should hold no secrets at all.
- **Baseline `.gitignore`:** env files (`.env`, `.env.*` except a sanitised `.env.example`);
  dependency dirs (`node_modules/`, `.venv/`); caches (`__pycache__/`, `.pytest_cache/`,
  `.ruff_cache/`, `.mypy_cache/`); build output (`dist/`, `.vite/`, `staticfiles/`); generated
  artifacts (compiled translations `*.mo`, coverage `.coverage` / `htmlcov/`, `*.egg-info/`); local
  databases (`db.sqlite3`); OS/editor noise (`.DS_Store`, `.idea/`, `.vscode/`, `*.swp`); merge
  leftovers (`*.orig`); a scratch dir for throwaways (e.g. `scripts/_scratch/`); and any fetched
  third-party source you are not licensed to redistribute.
- **Keep the source, ignore the build:** commit `.po`, ignore `.mo` (rebuilt on setup/deploy);
  commit source CSS/JS, ignore the bundled output. Commit a sanitised `.env.example`, never `.env`.
- **Scan before the first push or before sharing -- working tree _and_ full history.** A secret
  committed then deleted still ships in history. Confirm `.env`-style files were never committed;
  confirm no sensitive file types were ever added (`.pem`, `.key`, `.pfx`, `.p12`, `.sqlite3`); grep
  the tree and every commit for high-signal patterns (`SECRET_KEY=`, `BEGIN .* PRIVATE KEY`, `sk-`,
  `AKIA`, `ghp_`, `xoxb-`, bearer tokens). If a real secret ever landed in history, **rotate it** --
  a private repo does not undo exposure.

### One-off scripts and scratch

Throwaway scripts (one-time migrations, scrapers, mockups) do not accumulate in a shared `scripts/`.
Put them in a gitignored scratch dir, or mark them with a header (`# ONE-SHOT (date): <purpose>;
safe to delete once <X>`) and remove them once their output is committed. A `scripts/catalog.md`
records which scripts are durable and why.

## Adopt a per-skill dev/docs tree in a monorepo

A repository-root `engineering.yaml` governs only the trees its roles include. A `dev/docs` tree
of one package inside a monorepo is not adopted just because it sits below that manifest, and
`documentation new` refuses when an unadopted numbered tree for the role is at least as near the
working directory as the adopted one. The refusal names the manifest it resolved. Adopt the tree
in one of two ways:

1. **Own manifest.** Put an `engineering.yaml` in the package's `dev/` with its own
   `docs.currency.roles`. Commands run from inside `dev/` resolve that manifest first, so the tree
   is validated and allocated on its own.
2. **Manifest-v2 project.** Register the package in the root manifest under
   `docs.currency.projects` (`id`, `root`, `docs_root: dev/docs`, `roles`) and select it with
   `--project ID`. An explicit `--project` decides where `new` writes, whatever the working
   directory.

Whole-repository `validate` reports zero findings for a tree it does not adopt; read the coverage
block before treating that as a pass.

## Where a record belongs in a nested monorepo

A monorepo keeps two levels of records: portfolio records about the whole repository, and project
records about one package, skill or deck. Put a record at the lowest level whose owners must accept
it:

- **Portfolio level** (`docs/` at the repository root): decisions, standards and tasks that bind
  more than one project or change a shared contract. Examples are the layout every project
  follows, a shared CLI convention, or the catalog.
- **Project level** (`<project>/dev/docs/`, or the project's own `docs/`): everything that changes
  only that project, including its own decisions inside the space a portfolio decision leaves
  open.
- **Refining or superseding upward.** A project ADR may refine a portfolio ADR for that project
  and links to it. It should not supersede the portfolio ADR: a project's owners have no
  authority over the other projects that ADR binds. To overturn a portfolio decision, write a
  new portfolio ADR. Change a portfolio
  standard in its own record, not by a project exception, unless the standard provides an
  exception mechanism (for example a hygiene-exceptions file).
- **One current handoff per project.** A handoff belongs to the project whose work it continues.
  A portfolio handoff exists only for work that spans projects.
- **Linking across projects.** Use repository-relative Markdown links between records of
  different projects. In frontmatter, use a project-qualified target
  (`project:<id>/<role>/<record-id>`) wherever the manifest registers the projects.

Worked examples:

- **This skills monorepo.** Portfolio ADRs, tasks, standards and the catalog live in `docs/`. Each
  skill keeps its records in `<skill>/dev/docs/`, under its own `<skill>/dev/engineering.yaml`
  (the own-manifest pattern above), and runs `documentation validate` from `<skill>/dev`. A
  decision about how all skills are laid out is a portfolio ADR. A decision about one skill's CLI
  is that skill's ADR, and it links to the portfolio ADR it works within. The root manifest is
  still version 1.
- **An Anki deck monorepo.** A version 2 manifest registers one project per deck (`root: german`,
  `docs_root: dev/docs`) plus a cross-deck project (`root: docs`, `docs_root: "."`). Records that
  bind several decks, such as the deck standard and shared-core decisions, sit in the cross-deck
  project. A German-only card-design decision is a `german` ADR, allocated with
  `documentation new adr --project german`. <!-- illustrative -->

To move a version 1 monorepo to version 2 projects, register each project under
`docs.currency.projects` with its `root`, `docs_root` and record `roles`. Move the per-project role
declarations out of the root `roles`, keep the repository-wide living roles at the root, then
compare `documentation validate` findings before and after. Do the move as its own commit.

## Map role policy onto an existing layout

Declare the tree you have instead of moving it. Each `docs.currency.roles` entry accepts:

- `include` globs anywhere in the project. `documentation new` writes into the index's folder when
  the include selects it, else into the one literal folder the globs name. When the globs name
  several folders (one per item, say), choose with `new ROLE --dir FOLDER`.
  `new --register` appends the index row, copied from the index's last record row.
- `id_prefix_digits: 0` for unnumbered, slug-named documents, and no `index` for a role that keeps
  none.
- `allow_empty: true` for a role adopted before its first record, so `currency.role-empty` is not
  reported.
- A free label bound to a contract role, such as `name: debate-round` with
  `contract: {version: 1, role: research}`. Its records are typed and validated as research.
  A vocabulary name (`task`, `adr`, …) binds only to itself.
- `distribution: local` for a role whose folder is deliberately gitignored. Any other role whose
  folder Git ignores gets the advisory `currency.role-gitignored`, because a fresh clone would
  carry none of its records.

A manifest-v2 project root must be a strict subdirectory of the repository. A single-project
repository uses a version 1 manifest.

## Moving and maintaining (when you reorganise)

1. Use `git mv` for convenience and keep moves separable from semantic edits where practical. Git
   stores snapshots and detects renames heuristically; the command does not create a special
   history-preservation record.
2. Files that move _as a block_ keep their relative cross-links for free; only cross-boundary links break.
3. After moving, run the link-checker and drive internal breakage to **zero** before committing.
4. **Sweep the whole repo, not just `docs/`** -- code, schemas, `CONTRIBUTING.md`, and configs reference
   docs paths too, and a docs-only check will miss them.
5. Do the **structural move** and any **interpretive edits** (e.g. task extraction) as **separate
   commits**, so the low-risk move is banked even if the interpretive pass needs rework.
6. On a solo/local repo, do the work on a branch (local isolation, trivial rollback) and keep an
   off-machine backup remote.

**Renumbering records.** `documentation renumber ROLE` moves legacy names (`task-0001-a.md`,
`2026-01-05-a.md`) onto `NNNN-slug.md`, and `--retire ID` removes a record and closes the gap. It
previews by default and writes only with `--apply`. In one pass it rewrites frontmatter ids
(always quoted, because YAML reads an unquoted `0057` as the octal number 47), `depends_on`, `role:NNNN`
targets, `Label NNNN` mentions, the record's own H1, relative links and index rows, and bumps
`updated` only on touched files. The preview carries a before/after dependency diff. Collisions
are refused; unresolvable links and mentions of a retired record are reported, never dropped.

**Legacy lifecycle history.** A record migrated without evidence of its past transitions declares
`transition_history: legacy-unknown` with `transitions: []`; the validator rejects any asserted
transition under that value, so do not reconstruct events you cannot evidence. Keep what the old
record said about its lifecycle in the body as one status line (`- Status: accepted · Date:
2026-11-24`); its leading status must match the frontmatter `status`, and backfill refuses a
contradiction.

## Sources

- [Diátaxis](https://diataxis.fr/) — four user-documentation needs and forms; verified 2026-07-30;
  re-verify before changing this taxonomy.
- [Michael Nygard, “Documenting Architecture Decisions”](https://cognitect.com/blog/2011/11/15/documenting-architecture-decisions)
  and [MADR](https://adr.github.io/madr/) — decision context, status, supersession, and multiple
  legitimate storage/categorization choices; verified 2026-07-30.
- Ecosystem examples in the software-engineering skill's `knowledge/repository-structure.md` show why this profile
  cannot replace package, build, publication, or ownership conventions.

## Appendix: link-checker

A minimal resolver (stdlib Python). Reports every relative `.md` link that does not resolve from its
file's location. Skips http(s)/mailto/anchors and (intentionally) non-`.md` targets.

```python
import re
from pathlib import Path

ROOT = Path(".")  # repo root
files = sorted((ROOT / "docs").rglob("*.md")) + [ROOT / "README.md"]
link_re = re.compile(r"\]\(([^)]+)\)")
broken = []
for f in files:
    if not f.exists():
        continue
    for m in link_re.finditer(f.read_text(encoding="utf-8", errors="replace")):
        tgt = m.group(1).strip().split()[0]
        if tgt.startswith(("http://", "https://", "mailto:", "#")):
            continue
        path = tgt.split("#")[0]
        if not path or not path.endswith(".md"):
            continue
        if not (f.parent / path).resolve().exists():
            broken.append((str(f.relative_to(ROOT)), tgt))
for src, tgt in broken:
    print(f"BROKEN  {src} -> {tgt}")
print(f"\nbroken: {len(broken)}")
```

Pair it with a repo-wide stale-path sweep after any move, e.g.:

```
rg -nN --glob '!.git' --glob '!.venv/**' 'docs/<old-pattern>' | rg -v '<new-pattern>'
```
