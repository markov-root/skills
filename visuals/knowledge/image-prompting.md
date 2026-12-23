# Prompting and editing

## Contents

- Prompt contract
- Reference roles
- Generation versus editing
- Iteration
- Text
- Failure diagnosis

## Prompt contract

Write clear visual direction rather than keyword soup. Use this order:

1. **Use:** where the image appears and what it must accomplish.
2. **Scene:** environment, time, background, and depth.
3. **Subject:** identity, count, pose, action, wardrobe, and relationships.
4. **Treatment:** medium, rendering method, materials, texture, and finish.
5. **Composition:** framing, viewpoint, balance, negative space, and crop safety.
6. **Light and color:** source, contrast, temperature, palette, and object-color
   bindings.
7. **Text:** exact quoted copy, placement, hierarchy, and type treatment.
8. **Invariants:** what must remain unchanged in an edit.

State the highest-value constraints concretely. “Warm amber practical lights
against a deep blue sky” is more controllable than “beautiful cinematic
lighting.” Camera and lens terms are high-level visual cues, not physical
guarantees.

Avoid huge prompts that give every detail equal priority. If a request contains
several independent transformations, create an anchor image and edit it in
stages.

## Reference roles

Label each reference explicitly:

| Role | What to transfer |
|---|---|
| `edit-source` | Pixels and structure to preserve while changing named regions |
| `subject` | Identity, shape, clothing, product, or character features |
| `composition` | Placement, pose, camera, silhouette, or negative space |
| `style` | Medium, texture, line quality, lighting, and finish |
| `palette` | Color relationships; bind colors to named objects |

When references conflict, state which role wins. Multiple unlabeled references
invite accidental blending.

## Generation versus editing

Generate when the references are guidance and the scene may be rebuilt. Edit
when the request says to retain the source image while changing specific
content.

For edits:

- Name the changed region or property.
- Restate structural and identity invariants.
- Say which original lighting, camera, geometry, and materials remain.
- Prefer one major change per pass.
- Compare the output to the edit source before continuing.

## Iteration

Use this loop:

1. Generate one anchor or a deliberate candidate set.
2. Select by filename or node ID.
3. Describe the single most important mismatch.
4. Convert that mismatch into a positive instruction.
5. Restate invariants.
6. Edit from the selected anchor.

Do not use “make it better.” Diagnose whether the failure is subject identity,
pose, spatial relation, composition, palette, lighting, style, text, or
technical delivery.

## Text

For normal websites and applications, generate artwork without live copy and
overlay accessible HTML/CSS or native SVG text afterward.

When text is intrinsic to a poster, cover, label, or advertisement:

- Quote the exact string.
- Limit the amount of text.
- Specify location and hierarchy.
- Request no other text, signatures, or watermark.
- Run OCR and inspect manually before acceptance.

## Failure diagnosis

| Symptom | Better next action |
|---|---|
| Identity drift | Edit from the best anchor; strengthen subject reference role |
| Wrong pose/layout | Use a composition reference or staged edit |
| Style overwhelms content | Separate subject and style references; lower style priority |
| Too many missing details | Shorten prompt; stage changes |
| Unwanted lettering | State “no text, captions, signatures, or watermark”; verify with OCR |
| Exact dimensions ignored | Generate for aspect/composition, then resize deterministically |
| Background removal is poor | Generate against a simple contrasting field or use native alpha |
