---
name: presentation
description: >-
  The presentation standard for building talks — briefs, claims, spoken scripts, native pptx
  decks, visuals and delivery records — and the `present` CLI that enforces it: talk scaffolding
  and discovery, a versioned artifact store, scripts with stand-off annotations, an advisory
  claims check, native decks from slides.yaml through a token-driven component library with a
  gallery and diff, delivery records and `present validate`. Declared-but-unbuilt commands exit 3
  (`present explain` says which). Use when creating or inspecting a talk, versioning or approving
  a script or deck, checking claims against a ledger, building a deck, or validating a talk.
  Not for voice or drafting (that is writing) or graphic rendering (that is visuals).
license: Apache-2.0
compatibility: >-
  Requires Python 3.11+ and uv (the launcher resolves PyYAML and jsonschema on first run; a
  cold offline run cannot). LibreOffice is needed only once deck building ships.
metadata:
  version: "0.12.0"
---

# presentation

The **presentation standard** says how a talk is built and recorded: brief → outline → claims →
script → visuals and deck → delivery. This skill owns the standard and the `present` CLI that holds
it. A consumer repository owns only its configuration (`presentations.toml`), its brand tokens,
its library and its talks.

**Built incrementally.** `present explain` marks each command as built or declared. A declared
command explains itself and exits `3`. Never report a declared command as working.

## Run it

`<skill-root>` is the directory holding this file. Every command takes `-j` for one JSON envelope
(`present.command-result` v1).

```sh
<skill-root>/scripts/present doctor                      # prerequisites, neighbours, repository in view
<skill-root>/scripts/present explain [<command>]         # the whole surface, with effects
<skill-root>/scripts/present talk new --format <online|onsite|hybrid|conference> --occasion <o> --country <c> --date YYYY-MM-DD [--dry-run]   # folder = <date>-<format>-<occasion>-<country>
<skill-root>/scripts/present talk list | talk status [<talk>] | talk readme [--check]
<skill-root>/scripts/present talk rename <talk> --to <new-id> [--dry-run]   # git mv + live pointers (receipts and their digests); history untouched
<skill-root>/scripts/present talk next [<talk>] [-j]     # ranked, read-only work queue; each row names the command to run
<skill-root>/scripts/present talk mark [<talk>] --status preparing|delivered|cancelled [--dry-run]   # status transition + README
<skill-root>/scripts/present outline check [<talk>]      # the outline exists; every beat has a time budget and a reason
<skill-root>/scripts/present outline sign [<talk>] --by <name>   # lock the outline (recorded as data) before prose
<skill-root>/scripts/present script list | deck list [<talk>]    # versions per module; from the repository root, every talk
<skill-root>/scripts/present script new <talk>/<module>
<skill-root>/scripts/present script check [<ref>]        # format, anchors, claims, re-voice preservation
<skill-root>/scripts/present script annotate [<ref>]     # anchor resolution, orphans, suggestions
<skill-root>/scripts/present script bump [<ref>] --level patch|minor|major --note "…"
<skill-root>/scripts/present script show [<ref>] [--version V] [--verify]
<skill-root>/scripts/present script approve [<ref>]      # needs a version built from committed src/
<skill-root>/scripts/present claims check [<talk>]       # advisory tiers; --ledger/--script for legacy files
<skill-root>/scripts/present claims list [<talk>]
<skill-root>/scripts/present claims import [<talk>] --file rows.csv [--start N] [--dry-run]   # fact-check rows.csv -> ledger rows + generated corrections log
<skill-root>/scripts/present claims add [<talk>] --claim "…" [--ref <ref|URL>] [--status UNVERIFIED] [--dry-run]   # one ledger row; a missing source is an UNVERIFIED row
<skill-root>/scripts/present sources list|check|unused|add [<talk>] [--max-per-slide N] [--network]   # source register vs deck footers
<skill-root>/scripts/present review status [<talk>]       # docs/reviews indexed against deck versions; open = no later deck
<skill-root>/scripts/present deck new <talk>/<module>        # deck.yaml + a working src/slides.yaml
<skill-root>/scripts/present deck check [<ref>]              # slide IDs vs script headings; argument errors
<skill-root>/scripts/present deck build [<ref>] --note "…" [--dry-run]   # pptx + PDF + contact sheet, pinned
<skill-root>/scripts/present deck build [<ref>] --dry-run --out ~/.cache/present/preview/<deck>   # a look before a version: full-size pages
<skill-root>/scripts/present deck build [<ref>] --dry-run --only <id,id|group:G> --out ~/.cache/present/preview/<deck>   # preview some slides; real kicker and n / N
<skill-root>/scripts/present deck park|unpark <slide-id> [<ref>] [--after <slide-id>] [--dry-run]
<skill-root>/scripts/present workspace new <talk>/<module> --group <G> [--brief-extra FILE]   # a builder's private copy + fragment.yaml + BRIEF.md
<skill-root>/scripts/present deck merge <workspace>/fragment.yaml [--dry-run]                  # merge the builder's hand-back (refuses collisions and local paths)
<skill-root>/scripts/present workspace list | clean (--all | NAME…) [--dry-run]
<skill-root>/scripts/present deck approve [<ref>]            # needs an approved script version
<skill-root>/scripts/present components gallery [--tokens F] [--out DIR] | components diff OLD NEW [--out DIR]
<skill-root>/scripts/present components show <name> [--tokens F]   # one component's YAML shape: sample, args, item shapes, textures, roles
<skill-root>/scripts/present visual new|render|publish|show <slug>   # delegates to visuals; pin in deck.yaml, place with @visual:<slug>
<skill-root>/scripts/present library list|show|bump|promote        # reusable slides/visuals; pin with use: library/slides/<id>@<sel>
<skill-root>/scripts/present claims pin [<talk>] [--apply]          # record exact research:/dataset: versions in the ledger
<skill-root>/scripts/present lesson new|route|list                  # a proven finding → its owning layer (ADR 0012)
<skill-root>/scripts/present delivery record [<talk>] [--date D] [--mark-delivered] [--materialize DIR]
<skill-root>/scripts/present validate [--talk T | --all] # blocking findings = contract violations
<skill-root>/scripts/present schema check <file>         # validate one standard file
```

- **Exit codes:** `0` ok, `1` error (including blocking findings), `2` usage, `3` declared but
  not implemented; `present explain` (`data.exit_codes`) is the machine-readable contract.
- **Effects:** every command declares whether it reads, writes, uses the network or spends money.
  Check with `present explain <command>` before running anything that writes.
- **Discovery:** `present` finds the repository by walking up to `presentations.toml`, and the
  talk or artifact from the working directory. It never counts parent directories. Where the
  working directory cannot decide, the error lists the candidate talks or modules; `-j` carries
  `next: [{argv, effect, why}]` with the exact command to run.

## Route to the knowledge you need

| Task | Read |
| --- | --- |
| Starting a talk, or orienting across skills (who owns each step, which command) | [`knowledge/lifecycle.md`](knowledge/lifecycle.md) |
| Deciding what comes next; stages and locks | [`knowledge/protocol.md`](knowledge/protocol.md) |
| Re-delivering a delivered talk, or reusing its material for a new one | [`knowledge/redelivery.md`](knowledge/redelivery.md) |
| Versions, semver levels, pins, approval, delivery | [`knowledge/artifact-contract.md`](knowledge/artifact-contract.md) |
| Writing or editing a script file | [`knowledge/script-format.md`](knowledge/script-format.md) |
| What the spoken words must do; loading the voice | [`knowledge/script-standard.md`](knowledge/script-standard.md) |
| Claims, the advisory tiers, licence, the mapping to the writing skill's statuses | [`knowledge/claims.md`](knowledge/claims.md) |
| Designing or reviewing a deck | [`knowledge/deck-standard.md`](knowledge/deck-standard.md) |
| Components, brand tokens, custom slides, reuse | [`knowledge/components.md`](knowledge/components.md) |
| Recording a proven improvement and routing it | [`knowledge/feedback-loop.md`](knowledge/feedback-loop.md) |

The index is [`knowledge/INDEX.md`](knowledge/INDEX.md). The schemas are in
[`assets/schemas/`](assets/schemas/) (JSON Schema 2020-12), and `present schema list` maps each one
to its file.

## Standing rules for agents

- **Scripts hold only spoken words.** Never add a bracketed marker, comment or stage direction to
  a script. Claims, notes and cues go in `annotations.yaml`.
- **Load the voice before drafting.** Use the writing skill's presentation-voice profile. Never
  invent a register.
- **Claims are advisory: flag, don't fix.** Report a concern, and never rewrite the speaker's
  framing for technical correctness unless asked. Licensed simplifications are legitimate.
- **Edit `src/`, then bump or build.** Never edit a version folder, never move `latest` by hand,
  never copy a version to make a variant.
- **Native decks.** Charts and diagrams are native components. An HTML visual is used only for
  what native shapes cannot draw.
- **Legacy talks** (listed under `[legacy]` in `presentations.toml`) follow their repository's
  older conventions. Never migrate them implicitly.
- **When asked what to do next on a talk, run `present talk next` first.**
- **A script carries no `[[SOURCE NEEDED]]` marker.** Record the gap with `present claims add …
  --status UNVERIFIED`. Never hand-edit the corrections log in `research/claims.md`; `present
  claims import` generates it.
- **Parallel building.** Fan out builders with `workspace new`, not hand-made copies; merge only
  with `deck merge`; never hand-edit `slides.yaml` to merge a fragment.
- **Intentional custom slides.** Acknowledge one with `with: {ack: custom_used}` (or
  `acknowledge: [custom_used]` in deck.yaml) so `deck check` stays quiet.
- **Type and parts come from one place.** Sizes are the brand tokens' `type` roles at the deck's
  `scale:` (deck.yaml); never size text per slide, and read `cx.type(role)` in a custom module
  (`deck check` warns `type_off_scale`). List the talk's `parts:` once in deck.yaml: `contents` and
  every `section_break` progress strip read it. A title that wraps (`title_wraps`) gets a `subtitle:`.
- **Never fake a pass.** A missing neighbour or prerequisite is `capability_unavailable`; say so.

## Neighbours

The skill integrates its neighbours only through their commands, and reports
`capability_unavailable` when one is missing:

- `visuals`: HTML visuals, rendering and publishing (how the two skills work together, from a
  drawn graphic to a pinned slide: [`knowledge/visuals.md`](knowledge/visuals.md));
- `writing`: the voice, and the lossless re-voice check `scripts/revoice_check.py`;
- `software-engineering`: the `engineering` record allocator and validator.
