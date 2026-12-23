# Changelog

## 0.14.0 — 2026-12-15

- `SKILL.md` is a router; examples marked for R4; specification moved to `dev/docs`, eight handoffs archived; dev gains a CLI declaration check, installed smoke and lanes; `components.py` split behind a stable facade (tasks: 0045, 0046, 0047).

## 0.13.0 — 2026-12-15

- Records go through the `documentation` CLI instead of `engineering document` (portfolio ADR
  0008): `talk new` and `lesson new` run `documentation new` and `documentation validate`, the
  scaffolded per-talk `docs/engineering.yaml` check runs `documentation validate`, `doctor` reports
  the `documentation` capability, and the override variable is now `PRESENT_DOCUMENTATION`
  (`PRESENT_ENGINEERING` is no longer read). Without `documentation`, `talk new` scaffolds docs
  without records and `lesson new` refuses, as before.

## 0.12.0 — 2026-11-24

The theme release (task 0041; components 2.0.0), from the speaker's review of the INALCO deck v2.1.0
(R-1..R-14). Full notes: `scripts/cli/present_cli/deck/COMPONENTS-CHANGELOG.md`.

- **One type scale from the theme.** Brand tokens gain `type` roles (title, subtitle, heading, head,
  body, body_small, caption, source, quote, kicker, numeral, statement, figure, chart_label) with
  family, size, room size and weight; `deck.yaml` gets `scale: standard|room`. Components read sizes only
  from the roles; a family or size is a one-place edit. `cx.type(role)` for custom modules; `deck check`
  warns `type_off_scale` for explicit sizes in them. **Breaking (components 2.0.0):** the room components
  and `agenda` follow the roles on the standard scale; set `scale: room` for a lecture deck.
- **Parts, progress, contents.** `deck.yaml parts:` feeds the `section_break` progress strip (`part`,
  `progress: equal|proportional`) and the new `contents` component from one list.
- **Model colours and encoding.** Token `roles.models`, `@model:<id>`; charts default to colour encoding
  with textures off (`encoding: color|texture|both`); legend items take a provider logo; `encoding_mixed`.
- **Subtitle and `title_wraps`**; **`term_rows`** (details in and out); **room-size rail** (`rail: {size:
  room}`); **`build: per_item`** for one build per card, row, step or part.
- Deck manifest: `scale`, `parts`, `acknowledge: [type_off_scale]`. Slides schema: `build`.
  43 components, 138 gallery slides.

## 0.11.0 — 2026-11-22

Dated talk folders and a `conference` format (task 0040).

- A talk folder is named `<YYYY-MM-DD>-<format>-<occasion>-<country>`: the presentation date leads,
  so the latest talk sorts last. `present talk new` takes `--date` (required unless a folder name is
  given); `present validate` warns when a folder does not lead with its `talk.yaml` date.
- New `format` value `conference` (CLI choices and `talk.schema.json`).
- `present talk rename <talk> --to <new-id> [--dry-run]`: `git mv` plus every live pointer (`talk.yaml`
  id, the talk's `AGENTS.md` and `docs/README.md`, outline sign-off path, `presentations.toml`, README
  table, and receipt paths with the digests that follow: pins, approvals, delivery `receipt_sha256`).
  Historical records (handoffs, reviews, changelogs, delivery `talk:`) are never rewritten and are listed
  as `left_as_history`. Legacy talks: folder move and manifest entry only.

## 0.10.0 — 2026-11-22

Slide patterns rebuilt from the Minimalist Marketing template (task 0039; repository task 0009).

- Components 1.10.0: slide patterns from the Minimalist Marketing template, rebuilt natively in the
  brand tokens (no template font, palette or art): `agenda`, `section_break` (dark/light, mirror,
  table-of-contents strip), `map_regions` (Natural Earth 110m vendored in `assets/geo/`, highlight
  by ISO code or region, focus presets, dotted style, pins), `funnel`, `pyramid`, `cycle`,
  `progress_ring`, `process_flow`, `table` (native), `layout_grid` plus `zones()` / `grid_cells()`.
  41 components, 114 gallery slides; no 1.9.0 slide draws differently.

## 0.9.0 — 2026-11-22

Upgrade from the INALCO beta test and the Japan pilot reviews (tasks 0023, 0026-0037; 0038 where
noted). Components 1.6.0 to 1.9.0: full notes in `scripts/cli/present_cli/deck/COMPONENTS-CHANGELOG.md`.

### Talk workflow

- `present talk next [<talk>] [--limit N]` (0031): a read-only ranked work queue (blocker, high,
  medium, low) from claim concerns, unpinned references, validate findings, unrouted lessons,
  outline state, src changed since the last bump, unapproved versions, stale-pin decks, parked
  slides, newer review files, missing delivery records and re-delivery signals; every row carries
  the exact `argv` to run.
- `present outline check|sign` (0034): the outline locks before prose. `check` requires the outline
  record and, per module, beats with a time budget and a reason; `sign --by NAME` appends the
  sign-off (who, when, SHA-256 of the outline body) to `docs/outline-signoff.yaml`. `present
  validate` warns (never blocks) when a script version exists and the outline is unsigned, changed
  since signing or missing.
- `present talk mark [--status S] [--sync-id] [--dry-run]` and `present delivery record
  --mark-delivered` (0030): status transitions rewrite one `talk.yaml` line and regenerate the
  README; no hint tells an agent to hand-edit YAML (a test scans every `next=` in the source).
- `present script list`, `present deck list`, `present deck park|unpark` (0030): park and unpark
  move slide blocks between `slides.yaml` and `parked.yaml` as text, storing `restore_after`.
- `present review status [<talk>]` (0033): indexes `docs/reviews/*.md` against deck versions;
  reads only version numbers in titles and `## Round <n> (vX → applied in vY)` headings; files
  with no later deck version are open (`review_open` warning); counts optional `R-<n>` item ids.
- Discovery: `script`/`deck` commands resolve from the talk root, `modules/`, a module, an artifact
  or any directory inside one; from the repository root or an ambiguous talk, errors list the
  candidate talks or modules (`errors[].candidates`).
- Envelope, additively: top-level `next: [{argv, effect, why, complete}]` and `next_step` beside
  each error and warning (`effect`: read, write, network, spend, system or manual).
- `present explain` states the exit-code contract (0 ok, 1 error or blocking, 2 usage, 3 declared
  not built) as text and as `data.exit_codes`. `present doctor` reports each neighbour skill's
  version and warns (`neighbour_outdated`) below the minimums in `present_cli/neighbours.py`.

### Claims and sources

- `present claims import --file rows.csv [--start N] [--dry-run]` (0032): ingests a fact-check
  `rows.csv` into `research/claims.md`. Assigns row IDs, updates matched rows, never marks a row
  checked without a source and a verbatim quote, never downgrades a checked row, flags UNVERIFIED
  rows, and is idempotent. Changes to a row's claim, source or status are recorded in
  `research/corrections.yaml`; the Markdown corrections log (between `present:corrections:begin`/
  `end` markers) is generated from it.
- `present claims add <talk> --claim … [--ref …] [--status …] [--notes …] [--dry-run]` (0035):
  appends one ledger row with the next ID. A typed `literature:`/`dataset:` reference must resolve
  or the write is refused; a URL is also accepted; `--ref` is optional only for `UNVERIFIED`.
- `present sources list|check|unused|add [<talk>]` (0028): the source register
  (`research/sources.yaml`) against the footers of declarative decks (`sources add` registers an entry): uncited register entries,
  footer sources missing from the register, short-label collisions, `--max-per-slide N`, and (only
  with `--network`) dead register URLs.
- `script check` and `script bump` reject writing's `[[SOURCE NEEDED: …]]` marker with a dedicated
  `format_source_needed` finding that names the fix (an UNVERIFIED ledger row via `claims add`).
- `knowledge/claims.md`: "One ledger with the writing skill" (status mapping) and "Writing to the
  ledger"; `knowledge/script-format.md` names the `[[SOURCE NEEDED` case.

### Deck building

- `deck build --dry-run --only ID[,ID|group:NAME…]` (0026): builds just those slides (every slide is
  still laid out, so the kicker and `n / N` match the full deck); unknown selectors fail before
  rendering; without `--dry-run` it is refused.
- `present deck merge <fragment.yaml> [--into REF] [--src DIR] [--replaces a,b] [--after id]
  [--dry-run]` (0026): merges a builder's fragment into a deck (replaces placeholders, copies
  `custom_<group>.py`, `data/`, `img/`, keeps the header comment) and refuses, leaving the deck
  unchanged, on id collision, missing placeholder, duplicate id, missing custom module,
  schema-invalid result or any machine-local absolute path. It lists every file with its action
  (`copy`/`identical-skip`) in text and `data.file_actions`; `__pycache__` and `*.pyc` never travel.
- `present workspace new|list|clean` (0027): private builder workspaces under
  `~/.cache/present/workspaces/` (never `/tmp`) with a trimmed one-talk copy, a starter
  `fragment.yaml` and a generated `BRIEF.md`; the talk's `docs/` and `research/claims.md` are copied
  in read-only as context (0037). `clean` removes only registered workspaces whose marker nonce
  matches, never follows symlinks.
- Custom modules (0029): a module may declare `declare = {"with": [...], "sources": "auto"|"manual"}`;
  `with:` keys are validated (a typo fails naming the key); `with.group` loads `src/custom_<group>.py`
  directly; `src/` is on the import path; `slide["sources"]` arrives converted and the footer is
  drawn automatically (opt out with `"sources": "manual"`); sources are listed per slide in
  `slides.json`; pictures a module places are recorded. A build no longer writes `__pycache__`.
- Reproducible receipts: inputs exclude `__pycache__`, `*.pyc` and gitignored files under `src/`.
- Beta-test friction (0037): `slides.yaml` is pre-validated and fails as `slides_yaml_invalid`
  naming file, line and slide; `present components show <name>` prints one component's argument
  schema, item shapes, docstring, textures, colour roles and sample YAML; `components gallery` warns
  (`tokens_neutral`) when it used neutral tokens, shows each component's final build on the contact
  sheet and writes each slide's sample YAML to `<out>/yaml/`; `deck build --dry-run --out DIR` writes
  `pages/manifest.json|txt` (page, slide id, build n/N) and a versioned `slides.json` carries the
  same rows; `with: {ack: custom_used}` or `acknowledge: [custom_used]` in deck.yaml acknowledges an
  intentional custom slide.
- Components 1.6.0-1.8.0 (0023, 0036): `capability_index`, `waffle`, `score_table`, `defense_in_depth`,
  `big_number`, `ladder_focus`, `race_lanes`, `number_line_stat`, `closing_slide`, `icon_dot`;
  `timeline` `planned`/`date_side`/`axis_break`, `section_divider` kicker with `parts`, `chart_xy`
  options (`step`, `yerr`, `end_label`, `context`, `hollow`), `callout` default ground `halo`,
  `footer_wraps` warning; fixes to year ticks, `rail` bounds and `callout` grounds.
- Components 1.9.0 (0038): chart `highlight`, `data:` reshape from a CSV, `reference_line`, chart
  `overlays`, `direction`, a one-line `takeaway_below` that fits the footer clearance, stronger and
  distinct `hatched`/`dotted` textures, `size: room` for `chain`/`cards`/`compare`, and the new
  `quote_pair`, `numbered_rows`, `grouped_columns`, `continuum` and `equation` components (31
  components, 70 gallery slides).

## 0.8.0 — 2026-11-22

Tasks 0024 and 0025, and the Japan pilot closed (tasks 0013, 0014).

### References (task 0024)

- Canonical references (portfolio ADR 0006 as amended; research ADR 0008 decision 5): the CLI
  parses and emits `literature:<ref>[@vN]` and `dataset:<id>[@<release>][.<table>][#<key>]`.
  The aliases `research:`, `lit:` (literature) and `data:` plus the old `/table` separator
  (dataset) are still read and are never emitted; `claims pin` writes canonical text; old receipts
  and snapshots read unchanged. Datasets resolve through the unified `research` CLI
  (`research dataset …`), falling back to a standalone `datasets` binary only when `research` is
  absent — until now a missing `datasets` binary degraded every `dataset:` reference to
  `capability_unavailable`. `present doctor` reports which backend serves the dataset surface.

### The takeaway rail is a choice (task 0025; components 1.5.0)

- The takeaway side rail is a per-slide choice, not a template (lesson 0008):
  `knowledge/deck-standard.md` states the rail-is-a-choice rule with its boundary — the rail only
  when it carries content the main area lacks; tables, lists and full-width diagrams take the full
  width; a one-line takeaway goes in the title or a line under the content; step slides keep a
  case panel that holds data. No knowledge file requires a side panel on every slide.
- Chart slides gain the rail-less full-width variant: `takeaway_below: true` (with no `rail`) on
  `chart_slide` / any chart component drops the panel and divider, spans the visual across the
  full content width, and puts the takeaway in a line under the content (or in the title, when
  `takeaway` is omitted). Schema key documented; gallery entry `chart-xy-wide`; slides that pass
  a `rail` are pixel-identical in geometry (proven by shape-level test).

## 0.7.2 — 2026-11-21

- New `knowledge/visuals.md`: how `presentation` and `visuals` work together, when a drawn visual is
  warranted (native first), the `present visual new|render|publish|show` path, deck pins and
  `@visual:` placement, versions, reuse through `library/`, and which skill checks what.
- Changelogs and a code comment name talks generically instead of naming specific talks.

## 0.7.1 — 2026-11-20

- Deck data snapshots accept both datasets exit conventions for an incomplete page: a
  `datasets select` that exits 8 (contract 0.4) or exits 0 with `meta.complete: false`
  (contract 0.5, research-datasets ADR 0008) is refused as `data_too_large`, so a truncated
  table is never snapshotted as if whole.

### Pilot rounds 1–2 (task 0013)

Committed on 2026-11-12 under an `Unreleased (pilot, task 0013)` heading while `SKILL.md`
declared 0.7.0; 0.7.1 is the first release that contains it.

- Components 1.1.0 (additive; every 1.0.0 gallery slide unchanged): two presenters and a kicker
  on `title_slide`; one-row contents on `section_divider`; `portrait_img` on `quote_slide`;
  `legend` and speech `bubbles` on `agent_grid`; uncertainty `band` series on `chart_xy`.
  Contents labels shrink to fit instead of breaking a word.
- Components 1.2.0 (the maintainer's review of the pilot deck (v2.0.0); visible on every framed
  slide): compact one-line footers with full references in the speaker notes; the mark back in
  the left column with an `n / N` counter; section kickers above titles; a constant 0.32 in
  clearance above the footer; white label grounds; larger quote portraits and logos;
  `section_divider` `descriptions`. `knowledge/deck-standard.md` states the rules.
- `validate`: a version whose live input (the brand token file) changed after it was built gets
  `receipt_pin_since_changed` (info), not `receipt_pin_changed` (blocking): a token bump no
  longer fails every older deck version. Receipt-to-receipt pins stay blocking.
- `deck build` warns `content_into_footer_clearance` for any shape that ends below the content
  bottom (advisory; found by the pilot's builders, who each wrote their own bounds script).
- `deck build --dry-run --out DIR` keeps a preview (pptx, PDF, contact sheet, full-size page
  PNGs) outside the repository; before, a dry run could not be looked at.

## 0.7.0 — 2026-11-11

- Visuals integration (task 0009): `present visual new|render|publish|show` delegate to the
  visuals CLI from `<talk>/visuals/`; `deck.yaml` `visuals:` pins (local or cross-talk) resolve to
  exact versions in the receipt; `@visual:<key>[/<frame>]` places a frame; approval refuses
  unpublished visuals; the visuals theme is generated from the token roles.
- Repository library (task 0019): `library list|show|bump|promote`; `use:` / `library:` pins
  resolved to exact versions; `library-item` schema with `retired`/`derived_from`; validate
  reports `library_pin_retired`, `library_pin_unresolved` (blocking) and `library_unused`.
- The improvement loop (task 0020): `present lesson new|route|list`, lessons in
  `<talk>/docs/lessons/` routed once to their owner through skill-feedback or as a consumer task;
  `talk status` shows open lessons; `knowledge/feedback-loop.md`.
- Per-leaf feedback (task 0021): a content-free event naming the command that ran, tagged
  `present-leaf`; `doctor` reports the adapter and collection state.
- Typed references (task 0022): `research:`/`dataset:` sources resolved by `claims check`
  (`source_unresolved`, `source_newer_available`); `present claims pin`; `dataset:` deck data
  snapshotted into `src/data/` with release and sha256, so rebuilds need no datasets CLI.

## 0.6.1 — 2026-11-10

- Fix: derived monochrome logos were cached inside the consumer's `logos/navy/` folder, so a
  gallery or build left untracked files in the repository. They now go only to the per-user cache
  (`~/.cache/present/logos/<token-hash>/`).

## 0.6.0 — 2026-11-10

- Component library 1.0.0 behind brand tokens: 17 declarable components with argument schemas,
  colours by semantic role (tokens `roles`), a neutral token set. (task 0015)
- `present components gallery|diff`: rendered gallery, per-component pixel diff with crops,
  deterministic renders, a release fingerprint check. (task 0016)
- `present deck new|import|build|approve|show|check`: pinned script and tokens in receipts, notes
  from the resolved script version, PDF and contact sheet, external imports. (task 0008)
- Declarative decks: `slides.yaml` with `@role`/`@data:`/`@date:` values, overlays, `reveal`,
  `custom.py` and `build.py` escape hatches, validation that names the slide and field. (task 0017)

## 0.5.1 — 2026-11-10

- `scripts/present` is now a `skill-feedback` adapter (portfolio ADR 0006): every invocation
  records a content-free start/finish event when collection is enabled. The real launcher moved
  to `scripts/cli/present`; the public name is unchanged. `SKILL_FEEDBACK_DISABLE=1` bypasses it.

## 0.5.0 — 2026-11-10

- The knowledge layer: `knowledge/` (protocol, artifact contract, script format, script standard,
  claims, deck standard, components) consolidating the scattered conventions, briefs and agent
  memory into one brand-neutral copy; `SKILL.md` rewritten as the router;
  `references/SOURCES.md`. (task 0012)

## 0.4.0 — 2026-11-10

- `present validate`: the standard-1 contract (layout, schemas, receipts, latest, approvals,
  spoken-words-only scripts, claims gate, one current handoff, absolute paths, symlink loops) and
  loose legacy checks scoped to files changed since a talk was listed. (task 0010)
- `present delivery record|list`: immutable records of what latest was, with approval state and
  receipt digests; `--materialize` outside the repository. (task 0011)

## 0.3.0 — 2026-11-10

- Stand-off annotations: TextQuoteSelector-style resolution (exact, then normalised, with
  prefix/suffix disambiguation), ambiguity and orphan reporting with deterministic re-anchor
  suggestions; `present script annotate`. (task 0018)
- The advisory claims check: a tolerant ledger parser that reports every row it cannot read by
  line, number/quotation/name detectors measured on a real script, high/medium/low concerns,
  licensed spans, `blocking_tiers`; `present claims check|list`, with `--ledger`/`--script` for
  legacy files. (task 0006)
- The script kind: `present script new|check|bump|show|approve`; versions hold `script.md`,
  `speaking.md`, `notes.md` and resolved annotations; approval records concern counts; writing's
  `revoice_check.py` runs as the preservation layer when installed. (task 0007)

## 0.2.0 — 2026-11-10

- `present talk new|list|status|readme`: scaffold a standard-1 talk (staged, renamed into place,
  never overwriting; records allocated through `engineering` when installed), list talks with
  legacy and unclassified folders, flag past talks with no delivery record, and regenerate marked
  README blocks. (task 0004)
- The artifact store: immutable `vX.Y.Z/` versions with SHA-256 receipts, `latest` moved by
  atomic rename, an `.incomplete` crash marker, guards (including the `m2-design` loop), verify,
  and approvals bound to the receipt digest. (task 0005)

## 0.1.0 — 2026-11-10

- First artifact: JSON Schemas for the presentation standard, the `present` launcher with the
  command-result envelope, `doctor`, `explain` and `schema list|check`; the remaining command surface is declared
  and exits 3. (tasks 0002, 0003)
