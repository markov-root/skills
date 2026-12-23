# Provider capabilities

## Capability contract

Treat each backend as an adapter that declares:

- Text-to-image and edit support.
- Maximum and role semantics for references.
- Aspect, size, quality, and format controls.
- Native transparency.
- Seeds and their reproducibility limits.
- Negative prompt support.
- Mask/inpaint/outpaint support.
- Job IDs, asynchronous operation, and retry semantics.
- Provenance metadata.

Reject unsupported requested controls explicitly.

## Codex built-in image generation

Use this as the v1 default. It uses the authenticated ChatGPT/Codex session and
does not require an API key. It supports generation, edits, and multiple visual
references, but exact dimensions and public seed control are not guaranteed.
Generate for aspect and composition; resize locally for exact delivery.

On Codex, call the native `image_gen` tool directly. On another harness, use
the bundled Codex adapter reached by `visuals image codex`.

## Future adapters

- ComfyUI: JSON workflow API with explicit workflow, model, sampler, seed, and
  local reference inputs. Suitable when a capable GPU service exists.
- `comfy-cli`: maintained agent/CLI surface for local ComfyUI and hosted partner
  nodes. Requires separate credentials or infrastructure.
- Hosted image APIs: add only after recording privacy, retention, cost, model
  version, and parameter semantics.
- Remote conversion APIs: keep separate from generation adapters.

Do not assume that one provider's “negative prompt,” seed, reference weight, or
style parameter has an equivalent on another provider.
