# Changelog

This changelog records changes to the installable `documentation` Agent Skill artifact.

## 0.7.2 — 2026-12-22

- SKILL.md role-purposes marker no longer names a path inside an HTML comment, which the public-export link check refused as an unparseable autolink.

## 0.7.1 — 2026-12-22

- Re-synced vendored engineering runtime from software-engineering 0.16.0: bounded process output, nested Git discovery, classifier and parser updates.

## 0.7.0 — 2026-12-22

- Role purposes defined once (assets/role-purposes.json) and shown in SKILL.md, roles, new and backfill; lint --mode structure warns when an ADR holds a plan, task table or unchosen options (task 0033).
- backfill --owner, real values instead of template tokens, neighbour fields copied; validate reports leftover template placeholders (document.frontmatter-placeholder), ratcheted to warnings on untouched files (task 0034).
- New renumber verb: preview-first renumber and --retire with id quoting, depends_on, link, index and prose rewrites and a dependency diff (task 0026).
- One fence-aware frontmatter and Markdown parser across query, validate, backfill, reconcile, coverage and lint (task 0014).
- new --register writes the row into the matching status table (task 0035).
- New transition and supersede verbs, preview-first (task 0020, partial).

## 0.6.1 — 2026-12-22

- new allocates records when a role's include glob has a fixed folder and a name prefix (tasks/task-[0-9][0-9][0-9][0-9]-*.md, handoffs/handoff-*.md); --dir naming that folder is accepted, and a title without the prefix is refused with the file name and the fix (task 0032).

## 0.6.0 — 2026-12-19

- `new --dir FOLDER` picks the folder when several match and `--register` appends the index row; a v2 project rooted at the repository root is refused with guidance; advisory `currency.role-gitignored` (task 0021).
- Optional `roles[].allow_empty` suppresses `role-empty`, and a free role name can bind to a contract role (task 0017).
- Knowledge: where records belong in a nested monorepo, and mapping role policy onto an existing layout (task 0019).

## 0.5.0 — 2026-12-19

- `new` and `backfill` accept `--project-root ROOT --docs-root DIR` to author in a tree no manifest adopts (`adopted: false`); other verbs, including `query`, now refuse `--docs-root` instead of ignoring it (task 0012).
- `init --roles task,adr` previews and creates role blocks and index files (0018); `query --role task --all-folders` reports state counts and where each state came from (0004).
- Cross-project relationships (`project:<id>/<role>/<id>`), `new --summary` checked before writing, and additive v1 keys `roles[].distribution` and `docs.currency.local_current_truth` (0016).
- Nested ids match the top-level id; backfill numbers slug ids; findings name the failing record and field; an explicit `--project` decides where `new` writes (0023-0025).

## 0.4.0 — 2026-12-19

- `validate` and `reconcile all` report records per role and untyped Markdown under `docs.include`; `--strict-coverage` makes untyped files errors (task 0028).
- Role selectors and `docs.include` accept ordered `!pattern` exclusions (task 0030); `check` selects its project like `validate` and both name the manifest used (0027).
- `backfill` preserves comments, dates and encodings, dates `created` from the record or its first commit, and writes the extension with `legacy-unknown` history (0009, 0015).
- `validate` runs link and structure checks on changed Markdown again (0008); required sections include nested subsections (0029); `task next` uses the adopted planning order (0022).

## 0.3.1 — 2026-12-15

- Versioned schemas moved into version folders (hygiene rule N4): `assets/schemas/v1/document-graph.schema.json`, `v1/document-metadata.schema.json`, `v2/document-metadata.schema.json`, `v1/documentation-manifest.schema.json`, `v2/documentation-manifest.schema.json`, `v1/documentation-profile.schema.json` replace the `-vN` filenames. Loaders follow; URL `$id` values are unchanged, the byte-frozen v1 manifest keeps its old `$id`, and the v2 manifest and v1 profile `$id` values now name the folder path.

## 0.3.0 — 2026-12-15

- `documentation reconcile ROLE…` (tasks, adrs, lessons, handoffs, release, all) checks records' claims against the repository and Git: done tasks need real evidence and existing cited paths, open tasks cited as shipped are flagged, supersession agrees both ways, at most one current handoff, versions agree. Read-only by default; `--apply` only re-syncs index status cells and `updated` mirrors. 7.5% false positives on a hand-checked ~/Skills sample (task: 0002).

## 0.2.1 — 2026-12-15

- The `software` profile accepts any role name again, with the same findings as software-engineering 0.13.5; profiles can restrict role names with `roles_closed: true` (task: 0005).

## 0.2.0 — 2026-12-15

- Slice 2 (task 0001): software-engineering's old commands forward here. When
  `DOCUMENTATION_LEGACY_COMMAND` names the old command (`document`, `docs`, `task` or `record`) for
  the verb being run, the JSON envelope's `command` carries that old value, so existing `--json`
  consumers see the same stdout; any other value is ignored.
- `knowledge/` ships the documentation guidance moved from software-engineering:
  `documentation-structure.md`, the record, living and meta content standards, and `roadmap.md`,
  with `references/SOURCES.md`. Role templates point at this skill's knowledge files.

## 0.1.0 — 2026-12-15

- First release, split out of software-engineering 0.13.3 (portfolio ADR 0008, task 0081 slice 1).
  The `documentation` CLI runs the same record code with the same results:
  `engineering document VERB` → `documentation VERB` (roles, validate, new, backfill, query, list,
  show, index, graph, trace, explain), `engineering docs` → `documentation check`,
  `engineering task graph|next` → `documentation task graph|next`, `engineering record lint` →
  `documentation lint`. The JSON envelope's `command` field names the new verb.
- `documentation explain` with no identifier, or with `command.*` identifiers, lists or explains
  the CLI's own capabilities; with a record identifier it explains that record's graph node.
- `documentation init [--profile NAME] [--apply]` creates `engineering.yaml` or adds its `docs:`
  section and `docs.profile`, preview-first, without touching other sections.
- `docs.profile` selects a project-type profile from `assets/profiles/`. One profile ships,
  `software`, identical to software-engineering 0.13.3's behaviour. A profile is data (roles,
  folder map, required frontmatter fields, v2 defaults); adding one needs no code change.
- The skill validates only the documentation keys of `engineering.yaml` (`docs`, `task_inventory`,
  v2 projects, and `agent_scheduling`) against its own schemas; other keys pass through.
- The shared CLI library is vendored byte for byte from software-engineering and checked by
  `scripts/check-parity.py`.
