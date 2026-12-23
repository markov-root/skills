# Processing, formats, SVG, and QA

## Tool selection

Prefer direct, mature CLIs:

- libvips for resize, crop, color conversion, and efficient format output.
- ImageMagick for compositing, masks, comparisons, and contact sheets.
- `pngquant` and `optipng` for PNG delivery.
- `cwebp` for WebP.
- Tesseract for required or forbidden text.
- FFmpeg for animation frames and media transforms.
- VTracer for conditional vectorization.
- resvg for rendering SVG during validation.

Python coordinates commands and records results. Use Pillow/NumPy only for
metrics that the installed tools do not expose cleanly.

## Master and derivatives

- Keep the generated source immutable.
- Normalize orientation and delivery color space on a derivative.
- Name outputs by semantic slot and dimensions.
- Record every transform and output hash.
- Never repeatedly re-encode a lossy derivative.

## Format policy

| Use | Preferred formats |
|---|---|
| Exploration master | Original PNG/JPEG from provider |
| Alpha or lossless master | PNG |
| Opaque web image | AVIF and/or WebP |
| Alpha web fallback | WebP plus PNG where needed |
| Editable flat vector | Validated SVG |
| Photographic print | High-quality JPEG/TIFF as requested |

## Conditional SVG

Vectorization is suitable when the source has flat color regions, hard edges,
limited gradients, and modest color count. It is unsuitable for photographs,
painted textures, realistic lighting, hair, foliage, and fine stochastic detail.

Before accepting an SVG:

1. Reject obviously unsuitable inputs.
2. Trace with a pinned VTracer preset.
3. Parse as XML.
4. Allow only the required SVG geometry and paint elements.
5. Reject `script`, `foreignObject`, event attributes, external URLs, data URLs,
   and embedded raster images.
6. Render through resvg or a trusted fallback.
7. Compare the render with the source at the intended display size.
8. Reject rather than disguise a failed trace.

## QA

Automate:

- Decode and MIME/type agreement.
- Dimensions and aspect tolerance.
- sRGB/delivery color space.
- Alpha presence and edge/corner coverage.
- File-size budget.
- Required and forbidden OCR text.
- Output hash and manifest completeness.
- SVG safety and re-rendering.

Inspect visually:

- Subject and reference fidelity.
- Composition and crop safety.
- Anatomy, geometry, perspective, and repeated structures.
- Halos, seams, banding, malformed text, and watermarks.
- Identity coherence and unintended style drift.

Automated similarity is evidence, not semantic proof.
