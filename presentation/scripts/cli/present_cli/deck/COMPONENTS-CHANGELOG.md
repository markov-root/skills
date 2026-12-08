# Component library changelog

`COMPONENTS_VERSION` in `components.py`. Every release that changes how a component draws
carries the `present components diff` summary against the previous release's gallery (task 0016).
An unexplained visible change fails the dev suite.

## 2.0.0 — 2026-11-24

The theme release (task 0041), from the speaker's review of the INALCO deck v2.1.0 (R-1..R-14). **Major:
the type system changes how every converted component draws.**

- **One type scale (R-5).** The brand tokens gain `type`: roles `title`, `subtitle`, `heading`, `head`,
  `body`, `body_small`, `caption`, `source`, `quote`, `kicker`, `numeral`, `statement`, `figure`,
  `chart_label`, each `{font | family, size, room, weight, italic}`; a role with no `room` size is its
  `size` times `type.scale.room` (default 1.4). `deck.yaml` gets `scale: standard|room`; a component's
  `size: standard|room` still overrides it for that component (the default is now the deck's scale).
  Components read sizes only from roles (`cx.type(role)`, `brand.type_spec`): `agenda`, `quote_pair`,
  `equation`, `numbered_rows`, `grouped_columns`, `continuum`, `cards`, `chain`, `compare`, `table`, the
  chart takeaway, axes, legend and data labels, the rail, `section_break`, the title, the footer and the
  page counter. **Breaking:** the 1.9 room components (`quote_pair`, `numbered_rows`, `grouped_columns`,
  `continuum`, `equation`) and `agenda` were drawn at 15-26 pt by default; on the standard scale they now
  follow the roles (11-26 pt), so a lecture deck sets `scale: room` once. `cx.ROOM` is gone;
  `cx.room_scale(size)` returns a bool. `text(role=)` draws a role. `deck check` warns `type_off_scale` for
  explicit point sizes in a custom module (`acknowledge: [type_off_scale]`). Neutral tokens 1.1.0 carry
  the roles and `roles.models`.
- **Parts, progress and contents (R-2, R-3).** `deck.yaml parts:` (strings or `{id, title, description,
  weight}`) is the one list. `section_break` takes `part` (id, title or 1-based number), `parts` and
  `progress: equal|proportional|false`: a strip along the foot with parts passed filled, the current one
  in the accent and taller, the rest ghosted (default `equal` when `part` is given); `progress_strip` is
  the primitive. New `contents` component lists the parts with their descriptions, a build per part.
- **Subtitle and `title_wraps` (R-7).** Every component slide takes `subtitle:` (one line under the title,
  `subtitle` role); a title measured to wrap warns `title_wraps` at build, naming the slide.
- **`term_rows` (R-6).** Rows of short bullets; build k shows rows 1..k and a dark square (the brand's dark
  ground, white text) beside row k with its detail; the last build is bullets only (n + 1 builds).
- **Side rail on the room scale (R-8).** `rail: {size: room}` (or `scale: room`) widens the rail to 4.2 in
  and sets it in the roles; `rail_sync: true` builds it fact by fact. `rail_w()` / `rail_area(side, size)`.
- **Model colours and encoding (R-9).** Token `roles.models` (model id to colour); `@model:<id>` anywhere a
  colour goes; series `model:`; a `data:` series named for a model takes its colour. `data:` series default
  to `encoding: color` with textures off; `encoding: texture` (one colour) and `both` (the pre-2.0 default)
  are opt-in; a chart whose series differ by colour and by texture notes `encoding_mixed`. Legend items
  take a 4th element, a provider logo (a file in `src/` or `@logo:<slug>`). `highlight` stays the exception.
- **`build: per_item` (R-1, R-8).** A slide-level key: n items give n builds (`cards`, `numbered_rows`,
  `chain`, `compare`, `quote_pair`, `grouped_columns`, `equation`, `agenda`, `contents`, `term_rows`,
  `process_flow`, `funnel`, `pyramid`, `cycle`, `table`).

Gallery diff: against 1.10.0, 24 slides added (`quote-pair-room` x2, `numbered-rows-room` x3,
`grouped-columns-room`, `continuum-room`, `equation-room`, `agenda-room`, `cards-subtitle` x3,
`section-break-progress`, `section-break-progress-proportional`, `contents-parts` x4, `term-rows` x4,
`chart-bar-models` x2), 39 changed by the type roles (`agenda` x5, `cards`,
`cards-room`, `chain-room` x3, `chart-bar` x2, `chart-bar-results`, `chart-line`, `chart-xy`,
`chart-xy-band`, `chart-xy-context` x2, `compare`, `compare-room`, `continuum` x4, `equation` x3,
`grouped-columns` x3, `numbered-rows`, `quote-pair`, `section-break-dark`/`-light`/`-mirrored`,
`table-room` x4), 71 changed only by the page counter ("n / 114" is now "n / 138"), 4 same, 0 removed.

## 1.10.0 — 2026-11-22

Slide patterns from the Minimalist Marketing template, rebuilt natively in the brand tokens (task
0039, repo task 0009). The maintainer decided to take the template's *patterns* only: not its
fonts, its black-and-white palette or its token file. Nothing is copied from the template; every
shape is drawn from the library's primitives in the ink, tint and accent roles. Code:
`deck/patterns.py`, re-exported by `components`.

- **`agenda`:** an outline of numbered cells (a bar with the numeral over the name and an optional
  description) with the `current` item lit; 1-4 items in one row, then 3 or 4 per row; builds
  reveal items.
- **`section_break`:** the full-bleed beat shift: a large numeral beside the title on a bar that
  bleeds off one edge, an echo bar at the other. `dark` (brand dark ground, orange numeral, white
  bar) or `dark: false` (white, navy); `mirror`; `subtitle`; `outline` + `outline_on` draw the
  table of contents along the foot with the current section lit.
- **`map_regions`:** a world or regional map from Natural Earth 110m (public domain; vendored as
  `assets/geo/countries-110m.json`, 132 kB, with `NOTICE.md`), Equal Earth projection, one native
  freeform per country. `highlight` and `context` take ISO 3166-1 alpha-3 codes or regions (a
  continent, `EU`, `G7`); `focus` is a preset, a lon/lat window or codes to frame; `style: dots` is
  the dotted world (a dot per `pitch`); `pins` label a country behind a dashed leader, one per
  build.
- **`funnel`** (widths taper, or follow `value`), **`pyramid`**, **`cycle`** (arrows run clockwise,
  `center` line), **`progress_ring`** (`ring` or `pie`, one to four), **`process_flow`**
  (`chevron`, `line`, `vertical`) and **`table`** (a native `a:tbl`: navy header, ruled rows,
  `lit` rows, `widths`, `align`, `size: room`): each with `lit` where one item is the focus, builds
  (`upto`), schema and gallery entries.
- **`layout_grid`** and the helpers `zones(layout, bx, mirror)` and `grid_cells(bx, cols, rows)`:
  document where things sit (full, title_left, split, thirds, quarters, agenda, rail_right, band)
  and give builders the rectangles; the 12-column guide with `columns: true`.

Gallery diff: against 1.9.0, 44 slides added (`agenda` x1, `agenda-four` x4, `section-break-dark`,
`-light`, `-mirrored`, `map-world`, `map-europe-pins` x4, `map-dots`, `funnel` x4, `funnel-data`,
`pyramid` x4, `cycle` x5, `progress-rings`, `progress-pies`, `process-chevron` x4, `process-line`,
`process-vertical`, `table`, `table-room` x4, `layout-split`, `layout-title-left`,
`layout-rail-mirrored`); every pre-existing slide changes only by its `n / N` page counter (at most
156 px); no component that existed in 1.9.0 draws differently.

## 1.9.0 — 2026-11-22

Charts and lecture-room type, from the INALCO beta test (task 0038, friction C1-C8).

- **`chart_bar` `highlight`:** `[{series, category, color (default accent), texture (default solid)}]`
  recolours single bars by name or index; `colors` also takes `{series: {point: colour}}` (the old
  `{point: colour}` form still colours series 0).
- **`data:` reshape** (`chart_bar`, `chart_line`): `data: {file, categories, series: [{name, col,
  color, texture}]}` reads a CSV/JSON in `src/`; the long form `{file, category, series, value,
  styles}` pivots; `sort`/`desc` order the rows. Errors name the file and the missing column.
- **`reference_line: {value, label, axis, dash, color, weight, label_pos}`** on `chart_bar`,
  `chart_xy`, `chart_line`, drawn from the chart's own Plot geometry; charts accept `overlays`
  (`primitive`, `from`, `with`) like panels do.
- **Fix:** the one-line `takeaway_below` takeaway is 0.3 in high and ends on the content bottom, so
  it no longer trips `content_into_footer_clearance`.
- **`direction: lower | higher`** (chart slides): "Lower is better" / "Higher is better" at the
  right end of the legend row (a row is reserved when there is no legend).
- **Textures:** `hatched` and `backhatched` are heavy diagonal stripes, `dotted` a 50% dot field
  (distinct from the stripes in LibreOffice too); a pattern's ink is at least 85% whatever the
  token says (`PATTERN_INK_MIN`). The legend swatches follow.
- **`size: "room"`** on `chain`, `cards`, `compare` (16 pt text, taller chain boxes, 26 pt values);
  `"standard"`, the default, is byte-identical to 1.8.
- **New components:** `quote_pair`, `numbered_rows`, `grouped_columns`, `continuum`, `equation`
  (room size, schema and gallery entries).

Gallery diff: against 1.8.0, 19 slides added (`chart-bar-results`, `chart-xy-reference`,
`chain-room` x3, `cards-room`, `compare-room`, `quote-pair`, `numbered-rows`, `grouped-columns` x3,
`continuum` x4, `equation` x3). Every pre-existing slide changes by its `n / N` page counter (about
51 px); beyond that: the four `takeaway_below` slides (`capability-index`, `chart-xy-hollow`,
`chart-xy-steps`, `chart-xy-wide`: the takeaway line is 0.04 in higher and its box shorter) and the
stacked `chart-bar` (its `hatched` series is heavier). Slides with `chain`, `cards` and `compare` at
the default size are unchanged.

## 1.8.0 — 2026-11-22

The last pilot follow-ups (task 0036).

- **`timeline`:** an event may be `planned: True` (hollow dashed marker and stem, muted text), take
  `date_side: "above"` (with `side: "below"`: the date above the axis, the details below), and
  `w` (widen one event's text). `axis_break: [at, ...]` breaks the axis (a to-scale section beside
  a compressed one); `span.intensity` (0..1) varies the band's tint; `axis_y` is in inches in
  `slides.yaml`, like `box`.
- **`section_divider`:** with `parts` and `part_on` the section kicker becomes "02 · Module ·
  Part" for the slides that follow; `module_on: -1` (an overview) sets no section.
- **`chart_xy` `hollow: True`:** each marker is a native ring (white inside, the series colour
  round it) because LibreOffice drops the outline of a white chart marker.
- **`score_table`:** `ramp: "bands"` with `bands: n` quantises intensity into n steps; `color`
  sets the ramp's strong end.
- **`callout`:** the default ground is now `halo` (was `fill`); `ground="fill"` keeps the box.
- **Footer-wrap warning:** a build warns `footer_wraps` naming the slide when a source label
  is too long for its cell even at the smallest size.

Gallery diff: against 1.7.0, three slides added (`timeline-planned`, `chart-xy-hollow`,
`score-table-bands`); every pre-existing slide is unchanged except its `n / N` page counter.
The callout default appears in no gallery slide (unit-tested).

## 1.7.0 — 2026-11-22

The rest of the component-library follow-ups from the Japan pilot (task 0023).

- **New components, each with a schema and gallery entry:** `big_number` (numeral fitted to one
  line plus a statement, on a dark ground), `ladder_focus` (rising rungs, one lit per build, its
  detail set large), `race_lanes` (attacker and defender lanes on a log-time axis, target markers
  and a window region), `number_line_stat` (one figure as a dot on its scale with reference
  marks), `closing_slide` (dark panel, photograph, QR, contact line), and the `icon_dot`
  primitive (check / question, usable as an overlay).
- **Chart options:** `chart_xy` series `context: True` draws point clouds in a chart behind the
  lines (LibreOffice paints markers over lines otherwise); `chart_slide` `legend_sync` grows a
  legend with the builds in the full legend's cells, with room for all of it from build 1
  (`legend_line(upto=)`).
- **Signatures:** `box(outline=, dash=, radius=, weight=)` (and `fill=None`); `line(dash=)` takes
  named styles (`DASHES`); `poly` (a polygon without the theme shadow); `picture` (an image at a
  given height or width); `text(fit=True)` shrinks a long string to one line; logo role `head`
  for table headers; `on_dark` is public; `speech_bubble(size=, within=, translated=)`;
  `stat_in_context(disp_w=, pitch=, lab_w=)`; `agent_grid(blocks=, total=)` and
  `agent_grid_geometry`; `rail(numbered=True)`; `chain(key_color=)` now also colours the date label.
- **Fix:** a trailing space in a takeaway tuple no longer doubles the space.

Gallery diff: eleven slides added (`big-number`, `ladder-focus` x3, `race-lanes` x2,
`number-line-stat`, `closing`, `agent-grid-blocks`, `chart-xy-context` x2); every pre-existing
slide is unchanged except its `n / N` page counter (55 px in the counter region at the footer),
checked against the 1.6.0 gallery with `present components diff`.

## 1.6.0 — 2026-11-22

Component-library follow-ups from the Japan pilot (task 0023, with task 0029 for the custom-module
contract).

- **Four promoted components, each with a schema and gallery entry:** `capability_index` (all
  systems greyed, one record step line per class, labels in a right gutter; two native charts so
  the lines sit over the dots in LibreOffice too), `waffle` (a unit grid, "16 of 285", one
  geometry across builds), `score_table` (heat/score table on a ramp or diverging around `mid`,
  provider logos in the header, automatic text contrast via `ink_on`), `defense_in_depth`
  (Swiss-cheese layers; each arrow stops at the layer that blocks it, builds add layers).
- **`chart_xy` options:** series `step: True` (+ `extend_to`) for a record staircase, `yerr` for
  error bars, `end_label` for line-end labels in the margin (`gutter_labels` nudges them apart).
  Markers sit only on the given points, never on a step's corners.
- **Fix, year ticks:** a date axis labelled `yyyy` with `major` near 365.25 no longer labels a
  year twice; a `lo` within three days of 1 January moves to 2 January (`snap_year_axis`).
- **Fix, `rail`:** blocks stop above the note and the content bottom (gaps shrink to 0.12 in,
  and a rail that still cannot fit fails naming the overrun instead of overflowing); the note's
  height follows its text; `head` wraps; a block may carry a fourth item, its figure colour.
- **Fix, `callout`:** the ground is sized from the real glyph advances (`text_width`), not a
  character-count estimate; it no longer comes out too wide.
- `label(h=...)` takes a box height.

Gallery diff: five gallery entries added, eight slides (`capability-index`, `waffle` x2,
`score-table`, `defense-in-depth` x3, `chart-xy-steps`); every pre-existing slide is unchanged except
its `n / N` page counter (the gallery grew), reported by `present components diff` as 48 px (53
for `stat-in-context`) confined to the counter at the footer, with nothing above the footer line.
The `rail`, `callout` and year-tick fixes appear in no gallery slide, so they are covered by unit
tests (`dev/tests/test_library_followups.py`).

## 1.5.0 — 2026-11-22

The takeaway side rail is a per-slide choice (lesson 0008, task 0025).

- **`chart_slide` gains the rail-less full-width variant:** `takeaway_below=True` (with no
  `rail_spec`) drops the side panel and the divider — the visual spans the full content width and
  the takeaway renders as one line under the content (or the title carries it when the takeaway is
  omitted). The schema key is `takeaway_below`; the gallery has a `chart-xy-wide` entry. Every
  slide that passes a `rail` (or a takeaway without one) draws exactly as in 1.4.0.

Gallery diff: one new slide (`chart-xy-wide`, the full-width variant); every pre-existing slide is
unchanged except its `n / N` page counter, which shifts because the new slide is inserted before
them — `present components diff /tmp/gal-1.4.0r /tmp/gal-1.5.0r` (neutral tokens) reports every
changed step's pixels confined to the counter region at the footer (e.g. "51 px in [19, 420, 38,
427]"), with no change above the footer line. See `present components diff`.

## 1.4.0 — 2026-11-12

The maintainer's round-5 review of the pilot deck (v2.3.0.)

- **`SOURCES` table footer:** a caps `SOURCES` label, then one equidistant cell per source (at
  least four cells, so positions repeat from slide to slide), hairline ticks between cells; labels
  stay italic, muted and hyperlinked. New primitive `cell_row(...)`: the one table-of-cells system,
  shared with legends.
- **Legends are tables:** `legend_line` places items in equidistant cells (the widest item's width),
  wrapping by whole cells; `legend_rows` counts the same grid. `_swatch` is the shared swatch drawer.
- **Palette restored (round 4 over-corrected):** new roles `BLUE` (`brand`), `BRAND_GREY`
  (`brand_grey`), `BLACK` (`black`), each falling back to an older token file's ink/muted. Default
  series inks: black/navy, brand blue, brand grey and their shades; orange stays the one highlight.
- **`sunrise(n, role)`:** n colours sampled end to end from the token score ramp (OKLab), `fill` as
  is, `line` deepened for use on white; for slides that genuinely need many colours.

Gallery diff: every framed slide with sources changes (footer table); charts with legends change
(cell grid); see `present components diff`.

## 1.3.0 — 2026-11-12

The maintainer's review of the pilot deck (v2.2.0.)

- **Footer format:** `Hendrycks et al., Jan 2023; METR, Nov 2025`. There is no "Sources:" prefix;
  labels are italic, in the muted grey, and separated by `; `. `cx.src` / `cx.dataset` and the YAML
  source objects accept `short` (e.g. "Hendrycks et al., Jan 2023").
- **Orange is the highlight only:** structural accents use `SOFT`, a gradation of the ink.
  Affected: the takeaway rule, the quote glyph and rule, the term kicker, the section kicker and
  the speech-bubble caption.
- **More room under the title:** content starts at 1.18 in (was 1.0).
- `title_slide`: the title is set at 54 pt (was 36). `speakers` entries may be
  `{name, role, photo}`; the photo is drawn as a circle beside the name.

Gallery diff: every framed slide changes (content top, footer); see `present components diff`.

## 1.2.0 — 2026-11-12

The maintainer's review of the pilot deck (v2.0.0) (pilot, task 0013). Visible on every framed slide.

- **Compact sourcing:** the footer is one line of short, linked labels (`Publisher, Mon YYYY`;
  datasets `Publisher data to Mon YYYY`); the full references (title, date, URL) are written to
  the speaker notes. `Source` gains `.short`; `kit.set_sources` / `set_notes` keep notes and
  references together. A source is cited once, in the footer, never again inline.
- **Frame:** the mark sits in the left column again (top), and every framed slide carries its
  position `n / N` at the foot of that column (`frame.finish`).
- **Section kickers:** after a one-row contents slide, each slide shows `NN · Section` in the
  accent above its title (the deck build adds it; `frame.section_kicker`).
- **Spacing:** the content area ends at 6.62 in (was 6.78), leaving a constant 0.32 in above the
  footer hairline on every slide.
- **Label grounds** use the `surface` role (the slide's own white), not `background` (a grey).
- `section_divider`: `descriptions`, one short line per item, set inside its box.
- `quote_slide`: larger portraits (1.45 in) and quote logos.

Gallery diff: every framed slide changed (frame mark, counter, footer, content bottom); see
`present components diff` between the 1.1.0 and 1.2.0 galleries.

## 1.1.0 — 2026-11-12

Single-module talks and the pilot briefing (presentation task 0013, the pilot). Every change is
additive: a deck that declares none of the new arguments draws exactly as under 1.0.0.

- `title_slide`: `module_n` is optional; `kicker` replaces the "Module N of M" label;
  `speakers: ["Name · Role", …]` sets several presenters side by side.
- `section_divider`: `parts` and `part_on` are optional; a talk with one agenda shows one row.
- `quote_slide`: `portrait_img` (a person's photograph, drawn as a circle) instead of `org_logo`
  for people; organisations keep their logo.
- `agent_grid`: `legend` under the grid; `bubbles` — speech bubbles whose tails point at one
  agent's square, which is ringed in the accent (new primitive `speech_bubble`).
- `chart_xy`: a series with `band: [(x, lo, hi)]` draws a filled uncertainty band behind the
  lines (new primitive `band_shape`).

Gallery diff: 23 same · 0 changed · 5 added · 0 removed (added: title-speakers, contents-single,
quote-portrait, agent-grid-bubbles, chart-xy-band).

## 1.0.0 — 2026-11-10

- First release: the consumer's first deck library, copied and tokenised (task 0015). Every
  colour, font, size and logo comes through `brand.py` by semantic role. With that consumer's
  tokens, the 17-component gallery's 128 package parts are byte-identical to the frozen legacy
  library's output (`dev/tools/legacy_identity.py`).
- Catalogue (declarable from `slides.yaml`): chart_xy, chart_line, chart_bar, chain, compare,
  cards, stat_in_context, term, timeline, agent_grid, pipeline, screenshot, quote_slide,
  title_slide, one_thing, section_divider, walk_slides. Primitives (text, label, box, rule, line,
  dot, logo, annotate, region, value_label, callout, legend_line, rail, panel_lead, takeaway,
  halo, texture) are for `custom.py`.
- Retired (left in the legacy library, talk-specific): `lifecycle`, `ladder`; the team-template
  helpers `tiles`, `highlight_tiles`, `set_tiles`, `drop_caption_sources`, `flatten`.
- `title_slide` no longer carries speaker, date or event defaults; they are talk content.
- Gallery: `gallery` built from the neutral tokens, sha256 of the slide XML recorded by task 0016.
