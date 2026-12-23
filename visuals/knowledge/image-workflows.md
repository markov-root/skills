# Raster workflows

Use `visuals image` for generated and edited raster assets. `visuals image doctor`
reports the Codex and local-tool prerequisites; installed binaries do not prove
that the Codex login or subscription can run image generation. Choose a [profile](image-profiles.md)
and keep the unmodified source and its lineage. For a structured brief use the
[example TOML](../assets/image-example-spec.toml).

These examples only plan. Add `--execute` to make the provider calls; grid may spend on multiple calls.

```sh
visuals image generate --out result.png --prompt 'A blue paper boat' # <!-- illustrative -->
visuals image edit --input result.png --out edited.png --prompt 'Make the sails white' # <!-- illustrative -->
visuals image variant --input result.png --out variant.png --change 'Blue-hour light' # <!-- illustrative -->
visuals image grid --out-dir candidates --prompt 'A paper boat' # <!-- illustrative -->
visuals image codex --out result.png --prompt 'A blue paper boat' # <!-- illustrative -->
visuals image cutout --out boat.png --prompt 'An isolated paper boat' # <!-- illustrative -->
```

`codex` selects the same built-in provider as `generate`. `cutout` requests a
PNG with a transparent background and refuses an opaque result or an entirely
invisible image. Inspect its edges over a light and a dark background before using it.
`generate`, `edit` and `variant` record a prompt sidecar and a manifest with the
provider, source/output and reference hashes, plus relevant tool versions. Grid
makes one set of lineage files per candidate, then uses ImageMagick to make a
labelled contact sheet. Use `image store` instead of `generate` to put an image
in an adopted project's immutable version, with preview, receipt and `latest`.
The older `visuals image <slug>` shorthand still works for non-command slugs.

Technical delivery operations are separate from creative review: `inspect` reads
image metadata; `process` runs web or conditional vector recipes; `validate`
checks dimensions, file budgets or SVG safety. None of those calls Codex.

Every provider call uses a private output directory and detached stdin. If the
exact requested PNG is missing or invalid, the command fails; it never
searches the provider's shared output directory. Set `--timeout` (seconds) or
`VISUALS_IMAGE_TIMEOUT` for the provider deadline; the default is ten minutes
per call. A deadline returns a distinct status and, when available, the provider's stderr tail.
A dry run shows the proposed output, compiled prompt and command template without
calling Codex or writing the output.
