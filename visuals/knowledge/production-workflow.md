# Production workflow

## Project setup

`init` adopts a directory by writing only `visuals.toml`; it will not overwrite an
adopted project. `new` emits a bare master, frame manifest and brief. To wire a
named style, declare paired style and scaffold sections in the project config.
The scaffold can name an existing canvas profile and include project-owned CSS,
scripts and a readiness attribute; it supplies no composition or default style.
A project-relative include is resolved from the new master. A web-root-absolute
include keeps that spelling and must be served from the configured web root.

`theme` reports the source of each resolved token: project config, project theme
folder, read-only user registry, or bundled neutral theme. `theme check` reports
palette-distance and contrast findings against project choices and cited
standards; it does not block delivery.

## Authored render loop

```sh
visuals render diagram --unpublished # <!-- illustrative -->
visuals check diagram # <!-- illustrative -->
visuals publish diagram "$reviewed_version" # <!-- illustrative -->
```

A frame implementing the documented readiness signal must fire it. A timeout
names the frame and leaves the prior published version intact. A page without
that signal uses the bounded compatibility budget; receipts distinguish the
paths. `bump` derives the version from the store; `publish` verifies recorded
frame hashes before moving `latest`.

`check` measures clipped content and surfaces selected advisories, including
contrast and fallback fonts. Review crops and delivery previews; machine
success does not certify that the intended claim is clear to a reader.

## Brief and reader loop

Write at least one explicit `- Q: … | A: …` pair under the brief's acceptance
heading. Start from the dry-run plan, then opt in to an unpublished render
and fresh reader probe. Inspect full frames and delivery-scale previews, revise
the source, and rerun if there is actionable disagreement. The configured
iteration cap bounds cost. A new run can retain earlier evidence. The loop
neither edits the source for you nor moves `latest`. Probe agreement is evidence,
not approval.

## Delivery and provenance

`validate` reports structural clipping, missing or dangling `latest`, absent
receipts, and malformed names as blockers, separately from optional advisories.
It names checks that did not run. `index` derives status from receipts and
content, never mtime, and reports unknowns explicitly. Consumers can use its
JSON rows to resolve the published version and check its receipt digest.

For a presentation talk, run `init` inside the talk's `visuals/` directory.
The talk profile keeps `_shared/` and visual folders there, and joins module
`deck.yaml` manifests. Exact pins that are absent or not published are advisories;
repository-relative references to another talk are external. The presentation
skill owns how the deck consumes the published visual.

`sources verify` re-hashes declared assets, checks provenance and rejects unsafe
SVG content. Preserve input originals and transformation records. `data snapshot`
records the source identity, digest and limitations rather than silently changing
the basis of a claim when an upstream input changes.
