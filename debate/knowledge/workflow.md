---
schema_version: 2
id: workflow
uid: knowledge-debate-workflow
title: "Running a debate: workflow, panels, materials and results"
role: knowledge
status: current
summary: "How a debate project moves from doctor to result.json: commands, panels, strict inputs, materials, resume limits and result fields."
created: 2026-12-17
updated: 2026-12-17
---

# Running a debate: workflow, panels, materials and results

Read this when you are about to run a debate and need more than the command map in `SKILL.md`.
The protocol shape (the `rounds:` block) is in [round types](round-types.md).

## Where debates live

One self-contained directory per debate under `$DEBATE_HOME` (or `--out DIR`) holds both the inputs
(`items/`, `debate.yaml`, `cast.yaml`, `materials/`, `prompts/`) and the outputs
(`runs/<run-name>/result.json`, `metrics.json`, per-call traces). With neither override, the default
is the platform user-data directory: `$XDG_DATA_HOME/debate` (or `~/.local/share/debate`) on Linux,
`~/Library/Application Support/debate` on macOS, and `%LOCALAPPDATA%\debate` on Windows. A bare
`<slug>` resolves against that home.

## The sequence

```bash
debate doctor                          # capabilities + smallest runnable panel; NO model call
debate panels                          # every configured panel
debate new <slug> --panel <p> --item paper.md --question "…"
# edit items/v0.1.0.md (the debated item) and debate.yaml (question + criteria)
debate cost <slug>                     # dry run: resolved plan, reducer, token estimate; NO spend
debate plan <slug> --json              # the exact immutable plan, policies, provenance and hashes
# <!-- illustrative -->
debate run <slug> --run-name R --lean  # SPENDS: runs/<R>/ (default R = panel name)
debate resume <slug>                   # continue a paused or crashed run from its cache
debate show <slug>/runs/<R>            # options, disagreements, gate, metrics, dropped voices
debate status                          # every recorded debate and its stop reason
```

`cost` and `run` share one resolver and one backend preflight: when a selected panel is not
runnable, both stop with a remediation message before a run directory exists. Run `cost` first.

### `doctor`

`debate doctor --json` emits schema `debate.doctor` version `1.0.0` (`backends[]`, `panels[]`,
`smallest_runnable_panel`, `debates_home`, `environment`); the contract ships at
`assets/schemas/doctor.schema.json`. Exit `0` means at least one panel is runnable; exit `1` means
every panel is blocked. Authentication checks make no prompt or model call but may contact a
vendor endpoint: probes are bounded to five seconds, and OpenRouter uses `GET /api/v1/key`. Under an
air gap, firewall denial, timeout or unrecognized status output, authentication is unknown and
dependent panels stay blocked rather than reported ready.

### Resume and forks

If a run paused (`PAUSED` on a quota hit) or crashed, `debate resume <slug>` finishes it from the
run's cache, or re-run the same `<slug> --run-name R`. Exact reuse validation is pre-alpha: do not
treat resume as a crash-consistency or no-recharge guarantee. To compare panels or drafts on one
item, fork a run with `--panel P --run-name P` or `--item items/v0.2.0.md --run-name v2`.

### Strict inputs

New scaffolds are strict version `1.0.0` inputs. Keep `schema_id` and `schema_version` at the top
of `debate.yaml`, `cast.yaml` and `materials/manifest.yaml`; do not remove or hand-bump them.
Unversioned projects from older releases load through an in-memory compatibility path. Unknown or
misspelled fields, unsafe or duplicate IDs, incompatible backend knobs, and paths that escape the
project fail before a run directory or backend is created.

## Choosing a panel

- **Research exploration:** a cross-vendor panel can reduce shared-provider correlation, but
  agreement is still not proof or calibrated truth. Inspect the trace and residual disagreement.
- **Development or smoke work:** use the smallest panel `debate doctor` reports. `smoke-cc` uses a
  remote Claude CLI subscription; `smoke-or` makes four inexpensive metered OpenRouter calls. One
  voice is not a real panel, and monovendor agreement is weak evidence.

A voice may carry a `persona` in `cast.yaml` (`persona: threat-modeller`, or inline text): an expert
lens, off by default. Use expertise only, never a stakeholder or ideological persona, which injects
advocacy a steelman must avoid. Backend-enforced per-voice knobs live under `call_policy`:
OpenRouter accepts `temperature`, Claude Code accepts `timeout_s`, Codex accepts `timeout_s` and
`reasoning_effort`; unsupported combinations are rejected.

## Grounding on sources

To make the panel cite a corpus, add sources to `$DEBATE_HOME/<slug>/materials/manifest.yaml`, then
fetch and pin them and cache abstracts. `materials` takes the project directory, not a bare slug.
`fetch` only downloads; `prep` and `all` call a model to write abstracts, so they spend:

```bash
debate materials fetch "$DEBATE_HOME/<slug>"   # download + SHA-pin manifest sources; no model call
# <!-- illustrative -->
debate materials all "$DEBATE_HOME/<slug>" --backend <available-backend>   # SPENDS: also writes abstracts
```

Modes (in `debate.yaml`): `context` injects abstracts, `disk` lets CLI voices open files, `search`
lets voices search the web. During pre-alpha, fetch only trusted URLs: redirect, private-network
and size hardening and prompt-injection isolation are incomplete.

## Reading the result

`$DEBATE_HOME/<slug>/runs/<R>/result.json`:

- `options[]`: the generated set, each `{id, statement, rationale, confidence}` (for a steelman,
  the distinct lines of argument, strongest single-source ones preserved, not voted down);
- `summary` and `disagreements[]` (cruxes the panel could not dissolve);
- `panel`: voices, vendors, the `monovendor` flag and any `dropped` voices;
- `gate` (deterministic checks) and `dynamic_rounds` (stop reason, completeness).

`debate contract` prints the full input and output contract. `debate eval <dataset> <predictions>`
scores supplied per-profile predictions against ground truth with no model call (the live sweep
that produces predictions is research-horizon work).
