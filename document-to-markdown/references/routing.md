# Routing guidance

`doc2md` chooses the extraction route; callers choose a policy profile, not an engine.

## How a route is chosen today

`doc2md plan INPUT` shows the result of the first two steps without extracting.

1. The input's media type is detected from its bytes.
2. Every installed adapter that declares that media type is eligible, in a fixed preference order:
   the format's own adapter (`pdf`, `html` or `docx`) before `plaintext`, then any other adapter
   (`pandoc`). At most three are tried.
3. Each eligible adapter runs and is assessed; the selected result is the best `ok` attempt (else
   the best `degraded` one) by quality score. If none is usable the result is `failed`, or `paused`
   when an attempt was cancelled or timed out.

This order is a fixed heuristic, not yet benchmark-derived; benchmark-promoted routing is planned.

## Profiles

| Profile    | What it changes today                                             |
| ---------- | ----------------------------------------------------------------- |
| `balanced` | Default.                                                          |
| `fast`     | Same routes as `balanced` for now.                                |
| `fidelity` | Same routes as `balanced` for now.                                |
| `private`  | Forbids every network fetch, even with `--allow-network`.         |

The planned intent: `fast` adds budgets and cheaper fallbacks, `fidelity` allows slower layout and
OCR routes. Profiles will describe policy and budgets; they do not bind a format to a dependency.

## Escalation rule (planned)

Today every eligible adapter runs (step 3 above). The planned ladder escalates only when the current attempt produces a diagnosed reason:

- static HTML is thin or a client-rendered shell;
- PDF lacks a usable text layer or has broken reading order;
- table/formula/code structure is materially lost;
- the returned bytes contradict the declared type;
- the adapter errors, times out, exceeds memory, or violates a policy constraint.

Record every attempt. Do not discard a cheaper usable result merely because a more expensive route
exists.

## Generative extraction

No generative or VLM route exists yet. When one is added it is never the silent default and
requires:

1. explicit user or profile permission;
2. disclosure of provider, cost, and data egress;
3. a provenance tier distinct from extractive/OCR text;
4. post-conversion checks for unsupported invention;
5. a deterministic fallback or a clearly failed result.
