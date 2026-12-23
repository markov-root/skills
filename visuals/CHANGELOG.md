# Changelog

## 0.11.0 — 2026-12-18

- `visuals image` now owns raster generation (generate, edit, variant, grid, codex route, transparent cutout) with lineage manifests; the image-generation skill is folded in and retired (ADR 0010, task 0034).
- Fail-closed outputs: a provider run adopts only its own invocation-scoped PNG, never the newest file in shared Codex state; provider calls have a bounded timeout and detached stdin.
- Fix: edits with reference images pass the prompt after `--`, because codex's `--image` takes several values and swallowed it (found by the live acceptance run).
- Hygiene: `assets/cli.json`, smoke manifest and lanes; shared capabilities split; SKILL.md is a router (tasks 0033, 0037).

## 0.10.2 — 2026-11-22

- State that animation and video are planned, not built, now that the `animate` and `openrouter-video` skills are retired into visuals. (task: 0031)

## 0.10.1 — 2026-11-22

- Fixed the stale "Status at this version (0.9.0)" heading in `SKILL.md` to "Status".

## 0.10.0 — 2026-11-22

Measurement completes (tasks 0011 and 0012), and two fixes.

- `measure`: a **twin-render pixel oracle** gives every visible text line a background and a
  contrast. The frame is loaded in a second browser target with only glyph paint hidden
  (text fill, stroke, shadow, decoration — properties that cannot move layout); the twin's element
  geometry must equal the measured page's or the oracle is refused, and the pixels behind each
  text line are sampled. Image backgrounds, filters, blend modes and partial pseudo-elements,
  previously `null`, are now measured; where CSS composition succeeds, the report also records
  its agreement with the pixels (`css_delta`). The worst-case contrast is taken over every
  sampled pixel. Opacity on an unpainted ancestor group is folded into the text colour; a
  filter, blend mode, or opacity over a painted group leaves contrast `null` with a stated
  reason. The measured page is never modified (the byte-identical screenshot proof is unchanged).
  New report fields: `lines`, `foreground_effects`, `foreground_opacity`, `background_pixels`,
  per-frame `pixel_oracle` and `font_faces`, and per-mark non-colour `channels`.
  `measure` now runs under `uv` (Pillow).
- `check`: the ADR 0004 **clipped-content blocker is evaluated from measured geometry** for
  every visual: visible text whose glyph band, or an annotated data mark, extends past the canvas
  makes `check` exit 1. Line-height half-leading past the edge and decorative full-bleed layers do
  not block (the latter stays the `geometry-overflow` advisory).
- `check` **colour-only-encoding** is now measured: series of annotated marks pass when they
  differ by a non-colour channel (element, dash, marker, pattern, symbol, declared `data-shape`)
  or carry a direct label within the new `check_thresholds.direct_label_max_distance_px`; a
  colour-keyed legend does not count.
- `check` **resolved-font-fallback** decides cases it used to leave unknown, from the page's own
  `@font-face` load status: a failed webfont or an absent system family is a finding; a loaded
  alias rendered by a custom face passes; generic families pass.
- `new` and `render` fail cleanly on a schema-invalid project theme (task 0027): exit 2, the
  offending key and file named, nothing written, no traceback. `render` no longer ships a
  version with `resolution: unavailable` when the declared theme is invalid.
- An independent review before release reproduced six defects in the above, all fixed with
  regression tests (`dev/tests/test_review_regressions.py`): the blocker missed text cut off below
  a long paragraph's 32nd line (the union box is now always tested); SVG text was measured with
  `color` instead of `fill`, and a CSS background contradicted by the pixels was kept (the pixels
  now win above a 3-level tolerance, the overruled value stays on record as `css_overruled`);
  opacity was folded over a group holding a painted sibling (paint anywhere in the group under
  the text now blocks folding); gradient-clipped text (`background-clip: text`) leaked glyph
  paint into the twin (now an explicit unknown); off-screen accessibility text and text already
  cut by an `overflow`-clipping ancestor blocked (text is now cut to `clip_box`, and text that
  never meets the canvas or sits under `clip`/`clip-path` does not block); gradient fills counted
  as a non-colour channel (references now count only by the geometry they draw, and any shared
  mark kind means a shared channel). A failing twin render now leaves `pixel_oracle` unavailable
  instead of aborting `measure`.
- Knowledge corpus (task 0028): worked decision examples added — multi-source chart reconciliation
  (`numbers-and-claims.md` §3) and matrix non-score states (§4); a density-at-delivery-size decision
  procedure (`release-check.md` §3); quote-card length and variants, and a visual spine across mixed
  scenes (`composition.md` §6, §8). New sourced technical note on styling `<use>`-cloned SVG marks
  (`annotation.md` §9), routed from `knowledge/INDEX.md` and provenance-registered in
  `references/SOURCES.md` (`src-svg2`, `src-mdn`).


## 0.9.2 — 2026-11-21

- SKILL.md points presentation users to the `presentation` skill's `knowledge/visuals.md`, which
  explains how the two skills divide the work and how a published visual is pinned into a deck.
- Schema examples use a generic talk path instead of a specific talk.

## 0.9.1 — 2026-11-10

- `scripts/visuals` is now a `skill-feedback` adapter (portfolio ADR 0006): each invocation records
  a content-free start/finish event when collection is enabled; the dispatcher moved to
  `scripts/cli/visuals`, the public name is unchanged, and `SKILL_FEEDBACK_DISABLE=1` bypasses it.
  Tests and `smoke.sh` disable collection.
## 0.9.0 — 2026-11-10

Serve the presentation standard as a consumer (task 0026). Config schema stays version 1: both
changes are additive, and existing projects load and validate unchanged.

- New optional `[paths] visuals` key: the directory holding visuals, `_shared/` and scaffolds,
  default `"visuals"`. `"."` puts visuals directly under the project root. `new`, `image`, and
  `data` follow it.
- `paths.consumer_manifest` accepts a list of glob patterns relative to the project root; `..` is
  allowed for this key only. A pattern that matches no file is a consumer-join advisory.
- The consumer join reads `deck.yaml` `visuals:` selectors. `latest` joins the visual. An exact
  `X.Y.Z` that does not exist, or is not the published `latest`, is a consumer-join advisory. A
  repository-relative key to another talk's visual is reported as external (`consumer_external` in
  `validate --json`; `consumer_manifest.external` in `index --json`), never as a finding.
- `init` inside a talk's `visuals/` directory (parent holds `audience/talk.yaml`) writes the talk
  layout: `visuals = "."`, `consumer_manifest = ["../modules/*/deck/deck.yaml"]`, and the
  `consumer-join` check selected. Its JSON report adds `layout`.
- `index --json` rows add `latest` (the published version or null), `receipt` (project-relative
  path of the latest receipt) and `latest_receipt_sha256`, next to the existing `slug` and
  `versions`. The `consumer_manifest` object adds `paths` and `external`. The field contract is in
  `index --help` and pinned by a contract test.

## 0.8.0 — 2026-10-28

- Authored renders can remain unpublished for review. `probe --version` reads
  one immutable version without following `latest`; `publish` checks its receipt
  and frame hashes before atomically promoting it. The normal render path keeps
  its existing publish behavior for compatibility.
- New `improve` command: project-configured cap, dry-run by default, one
  unpublished render and cold-reader probe per executed iteration, sequential
  criterion evidence in `improvement.json`, and explicit author revision
  between invocations. Agreement, disagreement, and not-determinable remain
  separate. It does not edit the master or publish a version.
- Free-form acceptance bullets now report `not-determinable`; factual probe
  checks require explicit `Q: … | A: …` pairs. A real reference probe and a
  public negative control exercised the dispatch path. A public two-iteration
  trial moved a failed open claim to agreement and kept `latest` unchanged.
- The authoring workflow calls for full-size and delivery-size inspection,
  revision against the brief, and explicit promotion after review.

## 0.7.0 — 2026-10-28

The measured loop lands, and all three commands ship **partial** — each with the criterion it could
not honestly close named in its own task record. That is the intended outcome of ADR 0003, which
asked for a negative result to be treated as information.

- **New `check` command (task 0012).** Gates over the measurement `measure` produces, with the
  resolution ladder. Every gate is **advisory**: it carries a severity and a selector, is selected
  by project config, and never affects an exit code — ADR 0004's blocking set stays at exactly four,
  and a run that finds fifty problems still exits 0. Thresholds come from the project's config or
  theme, never from a constant in the skill (ADR 0008 §2). **`null` from `measure` surfaces as
  `not-measurable`, a distinct third outcome**, never folded into pass or fail — the gradient case
  `measure` cannot compose would otherwise produce confidently-wrong contrast findings on exactly
  the graphics that most need checking. **Partial:** live execution against the reference corpus and
  broader acceptance derivation are unproven.
- **New `probe` command (task 0013).** Dispatches the delivery-size render plus a minimal prompt to
  a fresh agent with no build context, compares the response against the brief's intended claim, and
  persists failures as per-visual checks that re-run. **Dry-run by default** — the dispatching path
  is behind an explicit flag and no test here spends quota. A probe tests **comprehension, not
  quality**, and is never a verdict on whether a graphic is good. A probe that cannot run says so
  rather than passing by default. **Partial:** the comprehension criterion has not been exercised
  against a real paid invocation.
- **New ADR 0009 (proposed, not ratified)** and **task 0024**: a bounded self-improvement loop.
  Evidence across seven agent-built graphics showed the number of render-and-look cycles predicted
  the quality, and nothing in the skill causes that loop to happen. The decision draws the line that
  makes such a loop admissible: **iterating one graphic toward its own brief is not taste;
  generating candidate designs and picking a winner is.** The first is permitted, bounded and
  opt-in; the second stays forbidden by ADR 0003 and ADR 0004 together.

## 0.6.0 — 2026-10-28

- **New `measure` command (task 0011), and an honest limit.** A read-only instrument evaluated
  inside the rendered document, emitting a selector-keyed report: per text node the content,
  computed and effective size, the font **actually used for glyphs**, contrast and bounding box;
  per element overflow and sibling overlap; and across stage URLs a bounding-box difference table
  that makes the stable-geometry contract computable. It reports; it never judges. No finding, no
  severity, no score — deciding whether a measurement matters is task 0012, and ADR 0004's blocking
  set stays at four.
  **Font fallback is solved correctly.** Computed `fontFamily` retains a face that failed to load,
  so it lies; the instrument reports the platform fonts actually used to draw glyphs instead, and
  adversarial fixtures cover a missing `@font-face` source, a webfont that loads, and a family that
  exists only in the fallback stack.
  **Composited background is NOT solved, and says so.** ADR 0003 named this and font detection as
  the two measurements most likely to be confidently wrong. The available API returns a gradient's
  _stops_ rather than the composited colour behind a label, so unsupported paint returns `null`
  rather than a fabricated value, and a test documents the limitation as a fact. Task 0011 is
  therefore `partial`, not `done` — a negative result recorded rather than papered over.
  `measure` leaves the page's rendered output byte-identical to a render without it.

## 0.5.2 — 2026-10-28

Knowledge improvements driven by evidence, not intuition. Six graphics rebuilt from brief and
knowledge alone were judged _"not what I'd call good, but not bad"_; the diagnosis
(`dev/docs/evidence/0018-parity-five/DIAGNOSIS.md`) found one cause behind six recurring defects:
**every rule in `knowledge/` is a constraint, and thinness is an absence, so no constraint catches
it.** A graphic can satisfy every stated rule and still ship informationally thin. Four changes, all
value-free:

- **`release-check.md` §3b — "Check it is _finished_, not merely correct."** The new step asks for
  the parts list of a finished graphic in its family and names two symptoms that look like restraint
  and are not: an **element present but under-loaded** (a cell carrying one fact where the data
  supports three), and a **region left empty by accident**. Its operative test is to put the graphic
  beside a sibling and ask what the sibling tells a reader that it does not.
- **`source-credit.md` §1 — the attribution band is a contract element, not decoration.** Where a
  project reserves a band, a graphic in that family carries it; moving the credit into the body is
  the same defect wearing a different shape. Four of six rebuilds dropped or degraded it.
- **`composition.md` §2 — a title-band canvas is an instruction.** A canvas profile reserving a band
  for a container's title _means the container owns the title_, and a graphic rendered to it must
  not draw one. Two rebuilds drew one anyway.
- **`axes-and-sidebar.md` §1 and new §2b — axis craft.** Place an axis title as a title (rotated, or
  below the ticks) rather than as a floating note above the plot, which reads as commentary and
  leaves the axis unlabelled. And put ticks on a familiar step rather than on the data range divided
  by the tick count, which produces arbitrary multiples a reader cannot estimate from.

Two of the six defects are deliberately **not** fixed here: an unreachable project palette, and
which parts a finished graphic of a family contains. Both are project properties, not properties of
explanatory graphics, and ADR 0008 §2 keeps them out of the artifact. The skill supplies the
question; a declared style's `description` supplies the answer.

## 0.5.1 — 2026-10-28

- **The config reader accepts the TOML the schema advertises (task 0022).** `_read_toml_tracked`
  was a hand-rolled line-tracking parser that accepted a subset of the language it claimed to read:
  an array of inline tables — the natural way to write `scaffold.<style>.includes`, and the shape
  the schema _requires_ — failed with "unsupported TOML value" in both single- and multi-line form,
  as did a quoted key in a table header. Values now come from stdlib `tomllib` with a separate
  declaration-line index, so the `file:line` citation that justified the hand-rolled parser is
  preserved while the language is no longer second-guessed.
- **A config error is one line and exit `2`, not a traceback.** It names the file, line, key and
  expectation, which is what `SKILL.md`'s own exit-code contract always claimed. Previously a
  malformed `visuals.toml` produced a Python stack trace into `config.py`.
  Non-regression: 28/28 comparable visuals still reproduce byte-identically, 0 differing,
  0 non-deterministic.

## 0.5.0 — 2026-10-28

- **New `knowledge/` layer (task 0018), discharging the obligation ADR 0002 created and ADR 0007
  unblocked.** Eight routed files — numbers and claims, composition, progressive builds, encoding
  and colour, annotation, axes and commentary, source credit, release check — carrying the
  transferable judgment the skill previously had none of. At 0.4.0 the skill had eleven commands and
  no answer to "how should this graphic be made"; the bare scaffold was 38 lines against a reference
  master of 1,062.
  **Nothing in it is executed, and no gate implements it** (ADR 0007 rule 2): the blocking set is
  still exactly the four ADR 0004 conditions, the advisory set is unchanged, and no command reads a
  knowledge file at runtime. **It ships no colour, typeface, or measurement** (ADR 0008 §2) — every
  rule names its level (core / medium / style) and its authority, which is either a row in
  `references/SOURCES.md` or an explicitly-marked _attributed example_ recording one named corpus's
  choice and binding nobody. `SOURCES.md` gains rows for WCAG 2.2 SC 1.4.1 and for the Creative
  Commons BY 4.0 licence's §3(a)(1) attribution conditions, both verified against the primary text.
- **New named styles (task 0019), implementing ADR 0008's style level.** A project declares
  `[styles.<name>]` tables carrying a prose description in `visuals.toml`; a visual names at most one
  with a `style:` line in its `BRIEF.md`, reusing the seam the scaffold already writes rather than
  adding a per-visual config file. An unknown style is an **advisory** finding naming the declared
  styles — the blocking set stays at four — and `index` gains a style column in both text and JSON.
  **Four non-goals, each with a guard test**: no inheritance, no resolution ladder, no bundled
  styles, no default style. Applied to the reference corpus, four declared families (line-chart,
  matrix, fact-slide, compositional) cover all 30 masters with zero style advisories, and the audit
  tool resolves all eleven of the mining report's practice-versus-standard contradictions into
  5 style-scope errors, 3 belonging at medium or core level, and 3 genuine disagreements that remain
  the portfolio owner's decision.
- **`new` can scaffold to a project's declared system (task 0021), implementing ADR 0007 rule 4.**
  A project may declare `[scaffold.<style>]` for a style it also declares, carrying stylesheet and
  script `includes`, a `readiness` choice (`ready`, `rendered`, `none`), a `footer` element with
  attributes, and an existing `canvas` profile. `new --style <name>` emits exactly that wiring —
  web-root-absolute includes preserved, project-relative ones resolved to the new master's depth —
  so a new graphic starts connected to its project's visual system instead of to a bare canvas.
  **The skill bundles no style, include, readiness value, or footer**, and `new` with no `--style`
  emits output **byte-identical to 0.4.0's**, guarded by a committed fixture test rather than by
  review — ADR 0007 names rule 4 as the one most likely to erode, so erosion now fails a check.
  A `--style` naming an undeclared style is a usage error listing what is declared, never a silent
  fall back to bare. Verified end to end on a scratch copy of the reference corpus: the scaffolded
  master rendered through the **readiness-signal** path with no unresolvable-reference warning and
  no hand-editing.
- **`init` discovery fixes (task 0020).** `init` now emits `web_root` when a master carries a
  root-absolute asset reference that does not resolve under the project root, and names which
  reference drove the choice — previously the first render after adopting a corpus that references a
  repository-root asset produced a degraded frame, and the operator had to already know about a key
  `init` never mentioned. Contract paths that discovery did not find are written and reported as
  explicitly unfound rather than silently inheriting the neutral scaffold's placeholders. `validate`
  prints `source-registry entries: not checked` instead of a measured-looking `0` when the
  `source-registry` advisory check did not run.
  Verified end to end: on a scratch copy of the reference corpus, `init` followed by `render` with
  **no hand-editing** reproduces a visual's five frames byte-identically to its committed version.

## 0.4.0 — 2026-09-23

- New `sources` and `data snapshot` commands (task 0008): attribution and dataset provenance.
  `sources` re-hashes every declared asset against its recorded digest, requires https provenance
  rather than prose, keeps the untransformed original of a transformed asset with a description of
  the transform, and scans SVG assets for five distinguishable kinds of active or external content.
  `add` computes digests itself and never accepts one from the caller, and writes nothing when the
  entry it was asked to add does not meet the contract. `data snapshot` records source identity,
  upstream URL, byte size, sha256, both timestamps, what the dataset measures, and a **required,
  non-waivable** `limitations` array — the corpus records limitations in 7 of 25 visuals (audit F9)
  and this makes the best-practised case the only case. A re-run over unchanged inputs is
  byte-identical apart from timestamps; a changed upstream digest is reported prominently rather
  than silently absorbed. Against the reference corpus, `sources verify` reproduces the audit F2
  prose-provenance finding, and `data snapshot` reproduces the corpus's own hand-written sha256 and
  byte count exactly. The source-registry contract now lives in one place with two consumers:
  `validate`'s advisory layer delegates to it rather than keeping a second copy.
- New `index` command (task 0009): portfolio status derived from the store on disk, replacing the
  hand-maintained status prose the corpus keeps in `VISUALS-BRIEF.md` and a 38 KB `HANDOFF.md`
  (audit F5, F6). One row per visual including nested families, with current version, disk-counted
  frames, content-based staleness, per-visual finding counts, and the consumer join in **both**
  directions. **Staleness never consults mtime**: it compares theme token digests, git-anchored
  input content, and per-frame artifact hashes, and where no baseline exists it reports `unknown`
  and names every missing instrument rather than guessing. Anomalies are rows with named causes and
  a completed run exits 0 — a status view, not a gate (ADR 0004), with a drift-guard test asserting
  no score, rank, or grade key can ever appear in the output.
- New `image` command (task 0014): the generative delegate. Carries no provider knowledge and
  delegates to the `image-generation` skill (ADR 0006), which is capability-detected and never a
  hard dependency — when absent the command exits 3 naming every location checked, never a
  traceback and never a silent no-op. **Dry-run by default**; the paid call is behind `--execute`.
  A generated artifact enters the same immutable store as an authored render and is distinguishable
  from one by its receipt alone, with no measurement vocabulary applied to a stochastic engine
  (ADR 0003). Delegate detection constants now live in one module shared with `doctor`.
- Fixed: a uv-backend command (`render`, `bump`, `image`) printed a raw `FileNotFoundError`
  traceback when `uv` itself was absent from PATH. An absent prerequisite is now exit 3 with a named
  cause, which is the contract `doctor` exists to report. Latent since 0.2.0.
- Fixed: `SKILL.md`'s body still claimed only `doctor` and `theme` were implemented, three commands
  and two releases after that stopped being true.

## 0.3.0 — 2026-09-23

- New `validate` command (task 0007): exactly four blocking conditions, guarded by a test that
  enumerates the blocking set and fails if its size changes — the drift guard for ADR 0004.
  Project-selected advisory checks that never affect the exit code, and which reports the checks it
  did **not** run, so a quiet report is distinguishable from a narrow one. Source-registry re-hashing
  with https-provenance and SVG active-content scanning; both-direction consumer-manifest
  reconciliation; every finding names what would make it pass. Against the reference corpus it
  reports a classified superset of that corpus's own validator — all 17 of its HTML errors plus 6
  masters its single-level glob never reached (audit F2, F6).
- New `new` command (task 0006): opinion-free scaffolding. Contract wiring at the correct relative
  depth including nested families (the corpus hardcodes `../../`, audit F2/F6), a form-not-example
  `BRIEF.md`, a project shared stylesheet derived once from the single token source and never
  rewritten, and a `--force` that fills only absent files and never overwrites. The rendered scaffold
  is a bare canvas with a source-credit band and one identifying string: two scaffolds of different
  kinds are byte-identical apart from the selected canvas profile (ADR 0004, audit F8).
- Fixed: the `init` scaffold emitted `theme = "default"`, a name resolving nowhere, so a fresh
  init-only project could not be scaffolded. It now names the bundled `neutral` theme, and a test
  asserts the scaffold's theme reference actually resolves.

## 0.2.0 — 2026-09-23

- New `render` and `bump` commands (task 0005): readiness-signalled authored
  rendering into immutable versioned output — per-frame SHA-256 receipts,
  automatic 640px previews and contact sheet, `latest` repointed only after
  every frame succeeds, two-pass determinism check. A page that implements the
  readiness signal but never fires it fails loudly and names the frame, rather
  than silently capturing a half-rendered page on a timeout; the receipt records
  which path was taken. `bump patch|minor|major` derives the version from the
  existing directories — it is never hand-supplied (audit F5).
- New `init` command (task 0003): adopt a project by writing `visuals.toml`
  (canvas profiles, contract paths, pre-render hooks) and nothing else. Geometry
  and contract only — no key may express a colour, type scale, or layout
  (ADR 0004). Verified against the reference corpus: 1702 files checksummed
  before and after, zero modified.
- New `theme` command (task 0004): four-step theme resolution per ADR 0005 with
  per-token resolution-step reporting; bundled brand-neutral default theme;
  derived CSS block and machine-readable palette generated from the single
  token source; `theme check` — independent palette validator (CIEDE2000
  adjacent-pair distance, WCAG 2.2 contrast), advisory and never blocking
  (ADR 0004). Threshold provenance in `references/SOURCES.md`.

## 0.1.1 — 2026-09-22

- `doctor` also capability-detects the `image-generation` delegate as a PATH command; uv re-exec routing proven by fixture test. (task 0002 follow-up)

## 0.1.0 — 2026-09-19

- First release: `visuals` CLI skeleton — single static command registry, weight-routed dispatcher, working `doctor` with per-item readiness verdicts (task 0002).
