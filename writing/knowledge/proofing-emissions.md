# Capture and replay writing evidence

Use an analytical capture when a reader or renderer needs the same findings, measurements, and evidence from one revision.

```sh
writing check quality logic citations reading-map sources draft.md --emit --local-only
writing check quality draft.md --emit --only-key KEY --include-text
writing emissions RUN --include-text --all-signals
writing emissions RUN --format jsonl --record finding --reportable-only
```

`writing checks` lists the analytical families and their keys. `writing explain CHECK` gives the key catalogue and each check's scope. `writing contract` identifies the emission profile and the bundled JSON Schemas. The default proofing set also produces an analytical capture when you add `--emit`. Outside capture, `all` runs the legacy proofing checks.

## Captured data

- **Run controls.** The envelope records the original run ID, outcome, language resolution, input revisions, check availability, and counts. A partial capture can retain valid measurements. Inspect each check and observation for its own availability and coverage.
- **Document maps.** A logical document ID survives changes to the draft. Pass `--document-key KEY` to supply that identity for a single input. A separate input SHA-256 identifies the exact revision. Unit IDs identify sections, paragraphs, and sentences. Human locators and legacy line locators are for navigation. Spans contain zero-based half-open code-point and UTF-8 byte ranges. Original line and column are one-based. Detached chunks record their uploaded origin line and use chunk-local character and byte offsets.
- **Text views.** Original coordinates index the ingested revision. Display retains visible citations and omits hidden markup. Prose removes citation-only material and keeps grammatical link anchors. Each projection records ordered transformations and each view reports its own hash and lengths. Files and text chunks receive the same mapping policy. Paragraph roles distinguish prose from tables, lists, and captions for reading metrics.
- **Evidence and decisions.** The catalogue describes each key, its scope, threshold, and gate. Signals record pre-gate results and provenance. Findings reuse the legacy source-offset fields and may add a typed key, unit, span, signal references, and a gate disposition. The finding carries its unit's public `locator` and nullable `legacy_locator`. Typed findings show them in `emission` in JSON and at the top level in JSONL. `reportable` means the finding met that key's evidence policy. Candidate findings remain available for inspection.
- **Measurements.** Aggregates record counts, denominators, and interval methods where applicable. Observations hold Pangram cache alignment, citation evidence, language joins, reading measurements, and provisional engagement features. Producer receipts carry input, model, route, coverage, or cost evidence where available.

A capture retains the full finding population. `--limit`, `--group-by`, and the proofing exclusion filter `--baseline RUN` are capture errors. `writing baseline build NAME FILES…` creates a named distribution from local measured occurrence rates. Attach it with `--reference-baseline NAME`.


## Configure model-backed capture

Use aliases registered in `team` and pass the TOML file with `--config PATH`.
Leave `--local-only` off when the selected prose may be sent to a configured
model provider. A private project or `allow_remote = false` refuses those
calls unless you explicitly pass `--allow-remote`.

```toml
max_cost_usd = 1.0

[emissions]
model_reservation_usd = 0.25

[checks.quality]
models = ["glm", "deepseek"]

[checks.logic]
models = ["glm", "deepseek"]

[checks.citations]
models = ["glm", "deepseek"]
```

- **Quality** runs up to the first two aliases in order. Each receives the
  same selected excerpt and judges the requested units independently. Keys
  with a deterministic screen can also require the local evidence.
- **Logic** uses the first alias to nominate arguments and the second to
  verify anchored proposals. With one alias, nomination still runs and
  separate verification remains unavailable.
- **Citations** uses the first alias to nominate atomic claims and the second
  for source comparison and gap adjudication where those stages are eligible.
  A single alias can run those stages. When `models` is absent, the check uses
  the legacy `model` key, which defaults to `codex-default`.
- **Overrides** — `--model ALIAS` pins the same alias for the run, including
  quality and citation review, and leaves logic with one nomination route.
  Without configured aliases, quality and logic keep their available local
  evidence. An empty citation `models` list disables its model calls.

Model votes use the **verified served model's vendor and family** as their
independence group. For example, Z.ai GLM and DeepSeek are separate groups.
Repeated calls, aliases, versions, and quantizations of the same vendor and
family share one group. An unresolved identity cannot provide independent
support. A deterministic signal has its own provenance. Stage names and
requested aliases do not earn votes. Evidence must address the same
candidate, and contradictory evidence leaves it disputed.

Citation format uses `[checks.citations] style` with the confirmed house
style (`author-year`, `author-year-link`, `inline-link`, `numeric`, or
`footnote`). Use the legal-locator key with `--local-only` to capture
locators without model review. Claim-versus-source can read already-held,
admitted corpus material when `[checks.citations] research = true` and
the project permits that operation. Unreviewed material requires a separate
`include_unreviewed = true` opt-in. The check records the corpus and retrieval
states.

The model gateway uses a shared admission budget across checks. It estimates
each reservation from the actual UTF-8 prompt and schema size and an output
allowance. `model_reservation_usd` is the maximum estimate allowed for
one call. The default `model_parallelism` is 8 (configurable from 1 to 8).
The default `model_timeout_s` is 240
seconds, and `model_retries` is 1. Retries are bounded and apply to transport
failures and timeouts. Quality and logic use bounded paragraph windows.
Citation nomination can review five paragraphs in one call while keeping
claim quotes inside their own paragraph.

The gateway releases each in-flight reservation when the attempt ends and
records the reported charge. If an attempt might have reached a paid provider
and its charge is unknown, the gateway keeps a prompt-sized estimate of that
exposure in the admission budget. `summary.model_calls` reports calls,
successes, timeouts, retry attempts, parked requests, reported spend, and
unreconciled estimates by check. The provider bills the actual request, so
the admission budget is an estimate rather than a hard provider-side limit.

For low-latency OpenRouter review, use aliases in `team/models.toml` whose
`ref` ends in `:off` or `:low`. For example, assign
`openrouter:z-ai/glm-5.3-flash:off` to the alias `glm-off` and use that alias
in the writing config. The installed Team adapter passes the thinking suffix
to Pi. Its call interface has no provider output-token limit. The writing
gateway's output allowance estimates cost and does not limit generation.

## Recheck an edited draft

After a capture made by the cache-capable CLI, run the same check selection
and config with `--changed-since RUN`:

```sh
writing check quality logic citations reading-map sources draft.md \
  --emit --changed-since RUN --config capture.toml
```

The previous run is read-only. Cached decisions are admitted only when the
paragraph identity, selected evidence text, model binding and served family,
prompt and schema, and cache policy match. Citation nominations can reuse
an unchanged paragraph independently. Quality and logic also use surrounding
paragraphs as evidence, so a change can invalidate their section-local
windows. The checker anchors reused decisions to the current source and
issues current-run signal IDs that point at receipts with origin provenance.

The owner-only cache is sealed alongside the run and follows its retention.
A run made by an older CLI can still be opened but has no reusable decisions.
Omit `--changed-since` to force fresh evidence. `--local-only` permits exact
cache hits and skips model calls for misses. Check `summary.model_calls` for
model-call counts, wall time and cache-hit rate by family.

## Promote an editorial key

Promotion is a per-key, versioned policy decision. A reportable finding must
meet the policy's independent-group requirements and have anchored supporting
evidence. The policy's `promoted` field must also be enabled. Model-backed keys
with unvalidated gates can retain candidates and signal receipts.

Compare prespecified gates and single signals on human-reviewed examples,
with whole documents or revision families held out. Measure precision,
recall, coverage, abstentions, joint errors, and cost. Apply the key's
existing thresholds and record the owner-approved trade-off before
promoting it. Replaying a model or increasing the number of aliases
does not supply held-out evidence.

## Replay

Replay opens the sealed run and validates its manifest and data. It keeps the original outcome and source-run summary even when a selection yields zero findings. Updated drafts are new revisions and do not affect replay.

- Repeat `--key KEY` to select any of the supplied keys. `--unit sentence|paragraph|section`, `--reportable-only`, and `--section LOCATOR` further constrain the selection. A short section ID or a unique human locator selects that section and its descendants.
- Replay shows supporting signals and the evidence referenced by findings in scope, including disputed or withheld gates. Use `--all-signals` to include rejects, abstentions, and unavailable signals in scope. Replay leaves the sealed capture intact.
- Selection receipts count selected rows. Maps, the original populations represented in domain observations, and producer receipts stay available to resolve references. `--record TYPE` restricts the JSONL body to a record type, keeping the header and footer.
- `--include-text` on capture stores display text in an owner-only run directory. Supply `--include-text` again to retrieve it. The original source body is excluded. Display snapshots follow the run store's retention policy.
- **JSON** provides one envelope. Use `writing emissions RUN --include-text` to export the renderer input. Keep key, unit, section, and disposition filters off that export. Use `--all-signals` when scoring or auditing the full signal population.
- **JSONL** emits one compact UTF-8 record per line, in sequence. A footer records the emitted counts for all types, the omitted signal counts by verdict, and the SHA-256 of every preceding line including its LF. A missing footer, changed order, or digest mismatch invalidates the stream. Types are `header`, `document`, `section`, `paragraph`, `sentence`, `catalogue`, `signal`, `finding`, `aggregate`, `observation`, `provenance`, and `footer`.
- **Text** shows a human summary and selected findings. Use JSON or JSONL for stable machine consumption.

```sh
writing emissions RUN --format jsonl |
  jq 'select(.record=="finding" and .gate.disposition=="reportable")'
```

`--local-only` skips model calls and uses local link checks. Citation format and legal locators can run independently from citation judgment. Pangram capture reuses a matching verified local cache entry. If a dependency or required signal is unavailable, the capture records its state and reason.
