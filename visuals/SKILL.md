---
name: visuals
description: >-
  Produce slides, posters, figures, diagrams, and charts under a production
  contract. `render` captures a frame manifest in headless Chrome into immutable
  versions with SHA-256 receipts; `bump` and `publish` manage versions. `measure`
  reports selector-keyed geometry, glyph fonts, and the background and contrast
  behind every text line (from pixels where CSS cannot say). `check` blocks on
  content clipped by the canvas and evaluates selected advisories (contrast, type
  size, colour-only encoding, font fallback) with a contact sheet and crops.
  `probe` runs cold-reader checks; `improve` drives bounded revision toward a
  brief. `validate` separates four blocking conditions from advisories. `new`
  scaffolds a bare canvas; `index`, `sources` and `data snapshot` track status and
  provenance; `image` generates and edits raster assets with lineage; `init` adopts a project. No command
  ranks designs. For chart design use dataviz; for UI review use ux-engineering.
license: Apache-2.0
compatibility: >-
  Requires Python 3.11+ (stdlib only for the dispatcher); `uv` for the
  render-weight commands (`render`, `bump`, `measure`, `check`, `improve`, `image`); Chrome or Chromium for
  the authored-render engine. Codex with built-in image generation and ImageMagick are needed for live raster generation.
metadata:
  version: "0.11.0"
---

# visuals

Use this skill to make an explanatory graphic reproducible and ready for delivery,
or to generate and process raster assets with lineage. Use dataviz for chart
choice, ux-engineering for interface critique, and presentation to author a talk
or deck. Motion and video are not implemented. No command ranks designs.

Run the bundled `scripts/visuals` from your project directory, or use `visuals`
on PATH after checking it targets this artifact. `visuals doctor --json` <!-- illustrative -->
reports dependencies; `visuals --help` <!-- illustrative --> lists live commands.

| Goal | Commands | Read next |
| --- | --- | --- |
| Adopt a project; start a master | `init`, `new`, `theme` | [Project setup and styles](knowledge/production-workflow.md#project-setup) |
| Capture, inspect and publish a version | `render`, `bump`, `measure`, `check`, `publish` | [Authored render loop](knowledge/production-workflow.md#authored-render-loop) |
| Test what a graphic conveys | `probe`, `improve` | [Brief and reader loop](knowledge/production-workflow.md#brief-and-reader-loop) |
| Audit integrity, citations and consumer pins | `validate`, `index`, `sources`, `data snapshot` | [Delivery and provenance](knowledge/production-workflow.md#delivery-and-provenance) |
| Generate, edit, compare or deliver raster assets | `image` | [Raster workflows and lineage](knowledge/image-workflows.md) |
| Choose composition, encoding or annotation | — | [Knowledge index](knowledge/index.md); read [numbers and claims](knowledge/numbers-and-claims.md) before putting values on a graphic |

Keep the project rules above the knowledge defaults: design judgment is advisory,
never a render gate. Browser renders wait on the declared readiness signal and
record content hashes. Generated outputs have provider lineage, not authored
measurement evidence. `image`, `probe` and `improve` preview before they spend;
inspect the plan and opt in with `--execute` only on approval.
