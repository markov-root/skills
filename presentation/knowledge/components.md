# Components, brand tokens, and when to go custom

## One library, every deck

Decks are assembled from the skill's component library: native charts, quote slides, timelines,
chains, comparisons, numbered cards, statistics in context, contents and section dividers, source
footers, and the rest.

- **The authoritative catalogue is the gallery,** not this file: `present components gallery` <!-- illustrative -->
  renders one slide per component and variant. Each component has a JSON Schema for its
  arguments, and `slides.yaml` is validated against it before anything renders.
- **One component per slide type.** Every chart slide uses the chart component, every quote the
  quote component, and so on, so similar items look identical in every deck.
- **Extend the library generically.** When a deck needs something the library lacks, add a
  general component (with a schema and a gallery entry) rather than drawing it inside one deck.

## What the library offers beyond the obvious (1.1.0–1.2.0)

- Single-module talks: `title_slide` with `speakers` and a `kicker`; one-row contents
  (`section_divider` without `parts`, with `descriptions`), re-shown before each section.
- `quote_slide`: `portrait_img` for a person (a photograph, credited in the footer), `org_logo`
  for an organisation.
- `agent_grid`: `legend`, and speech `bubbles` pointing at one agent's square.
- `chart_xy`: `band` series for uncertainty fans (±1σ/±2σ), drawn behind the lines.
- **The rail-less full-width chart** (lesson 0008): `takeaway_below: true` on a chart slide
  (with no `rail`) drops the side panel and the divider — the visual spans the full content
  width and the takeaway renders as one line under the content; omit `takeaway` and the title
  carries it instead. Default slides that pass a `rail` are unchanged.
- Preview before a version: `present deck build --dry-run --out <dir>` (full-size page PNGs). <!-- illustrative -->
- Promoted from the Japan pilot (1.6.0): `capability_index` (record step lines over greyed
  systems, gutter labels), `waffle`, `score_table` (heat table, provider-icon headers),
  `defense_in_depth`; `chart_xy` series options `step`, `yerr`, `end_label`.
- Added in 1.7.0: `big_number`, `ladder_focus`, `race_lanes`, `number_line_stat`, `closing_slide`,
  the `icon_dot` overlay; `chart_xy` series `context`; `chart_slide` `legend_sync`; and `box`,
  `line`, `text(fit=)`, `poly`, `picture`, `speech_bubble`, `stat_in_context`, `agent_grid`
  (`blocks`), `rail(numbered=)` options (see `COMPONENTS-CHANGELOG.md`).
- Fixed in 1.6.0: year ticks never repeat a year (a `yyyy` axis with `major=365.25` starts on 2
  January), `rail` blocks stop above the note and fail loudly when they cannot fit, `callout`
  grounds are measured. Everything from the pilot list is in 1.8.0 (timeline `planned`/`date_side`/`axis_break`, the
  `section_divider` kicker with `parts`, `hollow` markers, `score_table` `ramp: "bands"`, `callout`
  halo default, the `footer_wraps` warning).
- Added in 1.9.0 (the INALCO beta, task 0038): **charts** take `highlight: [{series, category}]`
  (one bar in the accent, by name; `colors` also reaches any series by name), `data: {file,
  categories, series: [{name, col}]}` (or long `{file, category, series, value}`) so a CSV in `src/`
  feeds a `chart_bar` / `chart_line` with no inline numbers, `reference_line: {value, label}` on
  `chart_bar` / `chart_xy` / `chart_line`, `overlays` (primitives, with `from:`) and `direction:
  lower|higher` ("Lower is better" on the legend row). The `takeaway_below` one-line takeaway no
  longer trips `content_into_footer_clearance`. **Room type:** `chain`, `cards` and `compare` take
  `size: room` (the room scale, see 2.0.0 below). **New:** `quote_pair`,
  `numbered_rows`, `grouped_columns` (a build per column), `continuum`, `equation` (all at room
  size). **Textures:** `hatched` and `dotted` are now clearly different (heavy stripes against a
  50% dot field) and stronger; legend kinds are the texture names (`cx.TEXTURES`), plus `dot`,
  `line`, `dash`, `bar`, `region`.
- Added in 1.10.0 (task 0039, the slide patterns of the Minimalist Marketing template rebuilt in
  the repository's own brand tokens; its fonts, palette and token file are deliberately not used): **`agenda`**
  (numbered outline cells, `current` lit), **`section_break`** (full-bleed beat shift, `dark` or
  light, `mirror`, `outline` = table of contents along the foot with the current section lit),
  **`map_regions`** (Natural Earth 110m, public domain, vendored with its notice; `highlight` /
  `context` by ISO alpha-3 code or region name (continent, `EU`, `G7`); `focus` preset, window or
  codes; `style: dots`; `pins` one per build), the infographic primitives **`funnel`**,
  **`pyramid`**, **`cycle`**, **`progress_ring`** (ring or pie), **`process_flow`** (`chevron`,
  `line`, `vertical`) and **`table`** (a native table), and **`layout_grid`** with the helpers
  `zones()` / `grid_cells()` that document where things sit (full, title_left, split, thirds,
  quarters, agenda, rail_right, band). Use `present components show <name>` for the YAML shape. <!-- illustrative -->
  Dark and light: `section_break` is the one slide that picks a ground; every other component
  follows the deck's frame.

- Changed in 2.0.0 (task 0041, the theme release, from the INALCO deck review R-1..R-14). **Type:** one
  scale from the brand tokens, `type.roles` (title, subtitle, heading, head, body, body_small, caption,
  source, quote, kicker, numeral, statement, figure, chart_label; each `font | family`, `size`, `room`,
  `weight`), chosen deck-wide by `deck.yaml scale: standard|room`; `size:` on a component overrides it;
  a custom module reads `cx.type("body").size`, never a number (`deck check` warns `type_off_scale`).
  **Parts:** `deck.yaml parts:` is the one list; `section_break` takes `part:` and draws a progress
  strip (`progress: equal|proportional`), `contents` lists the parts once after the intro. **New:**
  `contents`, `term_rows` (one row's detail in a dark square per build, bullets only at the end),
  `progress_strip` (primitive). **Titles:** `subtitle:` on any component slide; `title_wraps` warns at
  build when a title wraps. **Rail:** `rail: {size: room}` widens and enlarges it, `rail_sync: true`
  builds it fact by fact. **Colour:** token `roles.models` (`luna`, `claude`, `gemini`), `@model:<id>`,
  series `model:`; `data:` charts default to `encoding: color` with textures off (`texture` or `both` on
  request); a legend item may end in a provider logo; `highlight` is the exception, not the default.
  **Builds:** a slide-level `build: per_item` (one build per card, row, step, part).

## Brand comes only from tokens

The library holds no colour, font, size or logo of its own. It reads them from the repository's
token file (`presentations.toml` `[brand] tokens`), which follows the `tokens` schema:

- `color.*`: ink, accent, context tints, grounds;
- `font.*`: display and body families, with their font files;
- `size.*`: type and spacing values;
- `logo.*`: logo roles mapped to files.

Without a token file, the skill's neutral defaults apply. A deck's receipt records the token
file's version and hash, so an old deck rebuilds with the brand it was built under. Changing a
brand value means editing the token file and bumping its version. It never means editing a
component. `[enforced: the component library's static check — no literals]`

The visuals theme (CSS custom properties) is generated from the same token file, so charts drawn
as HTML visuals and native slides share one palette.

**Palette roles (documented from the Japan pilot).** Use roles, never colours: `ink` / `black`
(default ink), `brand` (blue, the second series), `brand_grey` (the third), `context` and
`context_line` (de-emphasised marks), `accent` (orange: the ONE highlight on a slide), `muted` /
`label` (grey text). A de-emphasised large figure takes `label` (or `on_dark(70)` on a dark
ground, `cx.on_dark`). Many colours: `cx.sunrise(n)` (the Sunrise ramp), never an ad-hoc list.
Textures, not extra hues, separate series: solid, hatched, backhatched, dotted, faded
(`cx.TEXTURES`; legend swatches use the same names). In `slides.yaml` a role is `"@accent"`, `"@brand"`; a token file lacking a newer
role falls back to ink or muted.

## Declarative decks and the escape hatch

`src/slides.yaml` is an ordered list:

```yaml
- id: firefox-fixes                 # = the script heading
  component: chart_bar
  with: { data: data/fixes.csv, title: "…", source: C-12 }
  builds: [base, highlight]         # progressive reveal as duplicated slides
- id: org-intro
  use: library/slides/org-intro@latest
- id: one-off-diagram
  component: custom                 # escape hatch → src/custom.py
```

- **Quote text values, or use block style.** An unquoted comma inside a flow mapping
  (`with: { title: Fixes, by month }`) silently truncates the text, and no schema can catch it.
- `component: custom` dispatches to `src/custom.py` (or, when `with: {group: <name>}` names an
  existing `src/custom_<group>.py`, straight to that module), and `present deck check` reports <!-- illustrative -->
  every use.
- **The custom-module contract (task 0029).** A module defines `render(prs, base, slide, cx, dk)`
  and may declare a literal `declare = {"with": [...] | {"*": [...], "<fn>": [...]}, "sources":
  "auto" | "manual"}` that `deck check` reads without importing it:
  - `with:` keys are validated against `declare["with"]`; a typo fails `deck check` and the build
    naming the key (`group`, `fn` and `sources` are always allowed). A module with no `declare`
    is not key-checked. A key that is not a string always fails: YAML 1.1 reads an unquoted `on:`
    or `yes:` as `True`, so quote it (`'on':`).
  - `slide["sources"]` arrives already converted (`cx.src` objects; `slide["with"]["sources"]` is
    unchanged), and the footer is drawn for you unless the module drew its own or declared
    `"sources": "manual"`. The slide's sources are listed in `slides.json`.
  - Sibling helpers import normally (`from custom_helpers import shout`): `src/` is on the path
    during a build, and a build writes no `__pycache__`.
  - Pictures a module places with `add_picture` are recorded: ones in `src/` under `data` in
    the build result, ones elsewhere in the repository as receipt inputs.
  - Receipts never hash `__pycache__`, `*.pyc` or any gitignored file under `src/`.
- **Promote a custom slide** into a library component when it is used in a second deck, or when
  a second slide in the same deck needs the same drawing. Promote it into the repository library
  (`library/slides/`) instead when it is a whole recurring slide (an organisation introduction, a
  recurring chart) rather than a reusable drawing; library slides are declarative, so express it
  with components first.

## Reuse without forking

Recurring slides and visuals live in the repository's `library/` and are pinned
(`use: library/slides/<id>@<selector>`, or a visual pin). They are never copied. An adaptation is
a new item that records `derived_from`.

- `present library promote <talk>/<module> --slide <id>` turns a talk slide into a library slide <!-- illustrative -->
  (1.0.0) and rewrites it to `use: …@latest`. `present library promote <talk>/visuals/<slug>` <!-- illustrative -->
  moves a visual and turns its pins into `library: {<slug>: <selector>}` in `deck.yaml`.
- Edit `library/slides/<id>/src/`, then `present library bump`. Talks pinning `@latest` change at <!-- illustrative -->
  their next build; pin an exact version to hold one still. The deck receipt records the version.
- Retire an item with `retired: true` (and a `retired_note`) in its `library-slide.yaml` or
  `library-visual.yaml`. `present validate` blocks talks that still pin it and warns about items <!-- illustrative -->
  no talk pins. `present library list` shows who pins what. <!-- illustrative -->
