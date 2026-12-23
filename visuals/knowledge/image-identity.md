# Visual identity and consistency

## Identity capsule

Use a compact, reusable identity capsule instead of pasting an ever-growing
prompt into every generation:

```toml
[identity]
intent = "quiet confidence; editorial rather than promotional"
palette = ["ink=deep navy", "paper=warm ivory", "signal=coral"]
shape_language = "broad geometric masses with one fine organic accent"
line_quality = "crisp outer silhouette; sparse engraved interior detail"
texture = "subtle paper grain; no plastic gloss"
lighting = "large soft source from upper left; restrained contrast"
composition = "asymmetric, generous negative space, one dominant focal group"
avoid = ["generic gradients", "busy decoration", "stock-photo smiles"]
```

Translate the capsule into provider syntax at generation time. Keep its semantic
meaning stable even when models or APIs change.

## Consistency ladder

Use the least expensive level that works:

1. Reuse the same capsule and prompt structure.
2. Reuse palette and composition references.
3. Edit from an approved anchor.
4. Use multiple labeled references.
5. Use a backend with explicit reference strength, structural control, or
   adapter support.
6. Train or configure a dedicated identity adapter only when the volume and
   consistency requirement justify it.

Prompt repetition alone is not a guarantee of consistent identity.

## Identity exploration

Build a small matrix rather than random samples:

- Rows: composition or application.
- Columns: treatment, material, or palette.
- Keep the subject and intent constant.
- Select one direction and promote it to the anchor.

Validate the chosen identity on dissimilar uses such as a hero illustration,
portrait/cutout, texture, and small mark. An identity that only works in one
scene is an image style, not yet a system.

## Handoff

An identity handoff should contain:

- Capsule and avoid-list.
- Approved anchors and reference roles.
- Representative prompts.
- Palette values and contrast notes.
- Cropping and negative-space rules.
- Known failure modes.
- Provider/backend and generation metadata.
