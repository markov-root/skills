---
name: writing
description: >-
  Produce and revise human-facing prose that is clear, specific, true, and in
  the intended voice, avoiding AI "slop" (generic phrasing, false specificity,
  flattened voice, ritual transitions). A risk-calibrated editorial loop: set
  the reader contract, draft or rewrite the whole piece, fix the most
  consequential defect, check release-critical invariants, stop. Routes voice
  and genre by what is being written and never invents a study, statistic, date,
  author, or citation. Use when drafting, rewriting, editing, or reviewing
  essays, articles, explainers, posts, emails, reports, docs, talk scripts, or
  speaker notes for a human audience, and to proofread a file, section or text
  chunk for spelling, grammar, typos, punctuation, Markdown structure and dead
  links with the `writing check` CLI. Do NOT use for machine-facing text or
  prompt authoring (prompt-engineering), for drawing out an under-specified task
  (elicit), or for trivial fully-specified one-liners.
license: Apache-2.0
compatibility: >-
  Instruction-first. Ships a few small stdlib-only measurement scripts
  (fact-integrity/source wall, voice fingerprint, trace map) with no runtime
  service dependencies; the optional Vale style pack additionally needs the Vale
  binary. The opt-in detector screen (scripts/pangram.py) calls the Pangram
  API over the network and needs PANGRAM_API_KEY. Uses the harness's own file
  and shell tools.
metadata:
  author: markov-root
  version: "0.20.0"
---

# writing

This skill is a **risk-calibrated editorial control loop**, not a prose
assembly line. It establishes a reader contract, supplies authoritative voice
and evidence context when needed, diagnoses the most consequential gap in a
draft, applies one bounded revision, and reports only what its checks establish.
The default path is short; higher-stakes work earns stronger evidence and
independent review.

The durable value is **routing and discipline**, not the ability to string
sentences — every capable model can already generate fluent text, and fluent
generic text is exactly the "slop" this skill exists to remove. So the skill
does not try to out-write the base model. It makes the writing _correct for this
reader, true, and in the intended voice_, and it refuses to fabricate
specificity to get there.

## The loop

Four states with a **short default path** and **risk-triggered escalation**.
Most pieces walk Frame → Make → Deliver; Challenge earns its place when the
draft has a real defect or the stakes justify a check.

1. **Frame** — establish only what is _missing_ about the piece.
2. **Make** — produce or revise the whole piece coherently.
3. **Challenge** — diagnose the dominant defect and fix that one thing.
4. **Deliver** — check release-critical invariants, state residual risk, stop.

Hold the loop as a habit of attention, not a checklist: infer and restate what
you can rather than filling out a form. A rigid template re-imposed on every
request _is_ the sameness the skill fights.

### 1. Frame — the reader contract

**First, discover installed voices.** List `knowledge/` and read each module's
`voice_scope` frontmatter before drafting anything, even when the task arrives
framed as setup (bootstrapping a talk folder, scaffolding a script). A matching
scope (for example a `presentation` scope for a talk script, speech, or speaker
notes) overrides the general default.

Before writing, pin down what the piece must do — inferring what you can and
**restating it in one line** for a clear ask, rather than interrogating the user:

- **Reader** — who reads this, and what they already know.
- **Intended effect** — what they should know, feel, or do afterward.
- **Controlling idea** — the single sentence the whole piece serves.
- **Constraints** — length, medium, genre, register, deadline.
- **Evidence mode** — `closed-source` (only supplied facts/IDs) ·
  `research-enabled` (retrieve and freeze an evidence packet before drafting) ·
  `no-source` (explain from supplied facts and reasoning; **no named studies,
  numbers, dates, or citations pulled from memory**).
- **Facts I must not get wrong** — the claims where a mistake is expensive.

If the ask is genuinely under-specified — you cannot name the reader or the
controlling idea — **hand off to the `elicit` skill** rather than guessing.
Route voice and genre now: read [`knowledge/genres.md`](knowledge/genres.md) for
the audience/purpose/medium → voice + bounds mapping, then resolve **whose voice**
governs. Start from the general default
([`knowledge/voice-default.md`](knowledge/voice-default.md)), then **discover any
writeup-specific voice installed locally** — list `knowledge/` and match this
writeup to a module's `voice_scope` frontmatter; if one matches, apply it as an
override on the default. A fresh install carries only the general default, which is
the expected fallback. See [`knowledge/authoring-voices.md`](knowledge/authoring-voices.md).

### 2. Make

Produce or revise the **whole piece coherently**. Outlining is an optional
technique, not an admission gate. A holistic rewrite is allowed to beat a
sequence of narrow repairs — it can resolve coupled problems and preserve rhythm
at the same time. Write in the resolved voice, not a flattened committee voice;
consult [`knowledge/ai-tells.md`](knowledge/ai-tells.md) for the patterns to
avoid _as review judgment_ (context decides — these are not a banned-word list).

When specificity is needed, it is **evidence-bounded**. Never invent an author,
study, year, or number to sound concrete: false specificity survives casual
review and is worse than visible vagueness. Where a claim needs support you do
not have, drop a marker `[[SOURCE NEEDED: <claim>]]` and keep going (inside a talk
the marker has another home; see the fact-integrity floor below) — see
[`knowledge/specificity.md`](knowledge/specificity.md).

### 3. Challenge — diagnose, then one targeted revision

Find the **dominant** failure and make **one targeted revision at a time**,
selected by _defect_, not by a fixed altitude schedule. Return **no more than
three consequential findings, each anchored to a span**. A review must add
information or an oracle _not already in the draft_; "no material defect found"
is a valid, honest result.

Revision is selected by defect type — read [`knowledge/revision.md`](knowledge/revision.md):

- **Reconceive** — the controlling idea, framing, or structure is wrong.
- **Substantiate** — a claim is unsupported, vague, or over-stated.
- **Clarify** — the meaning is right but the reader will not get it.
- **Polish** — voice, rhythm, and mechanics, last.

> **Provisional default (ADR 0005, not doctrine):** defect-driven revision is
> the current prior because its evidence base is stronger; ordered structure →
> sentence editing is a heuristic _within_ a full edit, not a mandatory pipeline.
> The marginal-return evaluator (roadmap) may overturn this — do not present it
> as settled.

#### Review dimensions — 3 gates + 2 screens

Each labeled by **evidence class**, so a proxy is never mistaken for proof:

1. **Reader/task fit** _(review signal)_ — does a representative reader get the
   point and reach the intended effect? Absorbs structure, genre, usefulness. A
   reverse outline lives here: write each paragraph's one-line claim, then check
   that each advances the controlling idea and earns its place.
2. **Claim integrity** _(hard gate on markers; review signal on truth)_ — are
   material claims supported and appropriately qualified? **Only unresolved
   required source markers are a hard gate** (`scripts/source_wall.py`);
   resolving a marker is not itself proof the claim is true.
3. **Voice & preservation** _(review signal)_ — does it keep protected meaning,
   idiolect, and genre-appropriate surface? Absorbs lexical hygiene.
   After a re-voice pass over a slide-sectioned script, `scripts/revoice_check.py
BEFORE.md AFTER.md` lists every number, direct quotation, and `## <slide-id>`
   heading the new version lost or altered (exit 1 on loss); `--annotations`
   also flags stand-off anchors whose quoted span is gone.

Two **screens** — reported as **divergence from the author's own same-genre
baseline**, never as a score, never as a gate: readability/length and lexical
hygiene / rhythm density. Apply both by reading, with the catalogue in
[`knowledge/ai-tells.md`](knowledge/ai-tells.md). The scripted screens
(readability, hedges, connectives, openers, the Vale cliché pack and their panel)
were removed in 0.13.0: on real before/after edits they flagged at chance, below
an unaided careful read (audit 0008). For a talk with an accepted baseline, the
voice fingerprint (`scripts/voice_fingerprint.py`) remains. A screen flags for
review; it never blocks and never auto-fixes.

**Detector screen (opt-in; only when the user asks).** `scripts/pangram.py check
DRAFT.md --provenance agent|human|agent-human-edit|human-agent-edit` sends the
prose to the Pangram API and lists the most AI-like windows with line anchors. It
is one detector's opinion, never a gate, and never a verdict about who wrote the
text (ADRs 0006, 0009). It costs money and sends text to a third party, so run it
only on request (`--dry-run` shows words and cost first; `--no-log` for text that
must not be kept). Every check is logged to a private corpus. Always pass the true
`--provenance`, and `--pair-of <id>` when checking a revision of an earlier check;
those rows are the dataset. It reads `.md`, `.tex` (markup stripped) and plain
text, and reports the six-category reading (AI, likely AI, AI-assisted, likely
AI-assisted, likely human, human) with an OK/Review/Rewrite status.
`corpus style`, `corpus terms` and `corpus mine` turn the corpus into evidence for
[`knowledge/ai-tells.md`](knowledge/ai-tells.md); `corpus import` and `corpus label`
bring in earlier Pangram results and add provenance later. Respond to
flagged windows with the real fix (see "Detector signals" there), not word
laundering.

#### Critics veto, never approve; the writer closes

Review can only **halt** — raise a blocking objection on fact or coherence. It
can never **pass** a draft. There is no standing multi-model panel: a committee's
consensus is the _Maximum Consent-Bland Set_ and sands off the very edge and
voice the skill protects. Default review is a single same-model, multi-lens
advisory pass (clarity / fact / reader-pull). Reserve true cross-vendor `debate`
for high-stakes or fact-adversarial pieces.

Declared **edges** — stances or stylistic choices the writer intends to hold —
are review-only: a softening finding against a declared edge does not block.
**Precedence:** an edge protects style and stance only. A **fact-or-coherence
veto against the substance of a declared edge still blocks** — the fact gate is
the moat and the edge ledger must never shield a false claim from it.

### 4. Deliver — completion checklist

Not a report template — a short honesty check:

- [ ] The piece serves the controlling idea; a reader gets the intended effect.
- [ ] Every material claim is supported, qualified, or marked — **no unresolved
      `[[SOURCE NEEDED: …]]` markers** in final mode (run `scripts/source_wall.py
--final`; the bare `[[SOURCE NEEDED]]` form is accepted too).
- [ ] No fabricated study, number, date, author, or citation.
- [ ] Proofed: `scripts/writing check FILE` ran and every `error` is fixed or
      deliberately kept (see **Proofing** below).
- [ ] Voice is the resolved voice; protected spans intact.
- [ ] **One line of residual risk** — the voice/edge/uncertainty you knowingly
      kept. "Done" is the writer accepting with that statement, not a panel
      signing off.

## Proofing — `scripts/writing`

Objective errors (spelling, grammar, agreement, wrong or missing words,
punctuation, typography, Markdown structure, dead links, source markers) are
checked by the `writing` CLI, not by eye (ADR 0010; measured in research 0004).
One verb, any scope:

```bash
scripts/writing check FILE.md                      # default set: copyedit grammar spelling markdown sources
scripts/writing check grammar spelling FILE.md:120-180   # isolated checks on a line range
scripts/writing check copyedit --text "…" --origin FILE.md:42   # a chunk you just drafted
scripts/writing check all docs/ --format text      # every check; opt-in ones listed as skipped
```

Read the findings (`--format text` is the cheapest: `path:line:col: severity
check/rule: message → fix [id]`), fix what is wrong, then `scripts/writing rerun
RUN` to see fixed / new / persisting. `scripts/writing fix RUN --ids …` previews
chosen single-replacement fixes and writes only with `--apply`, behind byte-level
guards, with `fix undo`. Teach correct names once with `words add`; keep a
deliberate choice with `ignore ID --reason`. Findings are evidence, not verdicts:
the tool never rewrites style or resolves disagreements between engines.

- **Comments:** reviewer comments and tracked deletions (Google Docs, Word, CriticMarkup,
  LaTeX `\todo`, …) are masked by default and counted in the report.
  `--include-comments` checks them. Legacy copyedit can still send masked comments
  to its model. Use `scripts/writing check copyedit FILE --emit` for the
  masked prose input or `--local-only` to skip model calls.
  `scripts/writing explain comments` lists the formats.
- **Spelling variant:** en-US vs en-GB is detected from the prose (Oxford
  -ize with -our reads as en-GB) and reported as `# language: … (detected)`;
  too few markers falls back to en-US and says so. `--lang en-GB|en-US` or
  `language = "…"` in `.writing.toml` pins it, and a pinned variant that
  disagrees with the text raises `language-mismatch`.
- **Privacy:** `copyedit` (and opt-in `ai`) send text off the machine. Use
  `--local-only`, or set `private = true` in the project's `.writing.toml`.
- **Trust the report's own checks:** a check that is `partial`, `parked`,
  `unavailable` or `failed` (exit 12) did not cover everything — say so rather
  than calling the text clean. Coverage, masked text and model fallbacks are in
  the envelope.
- **Analytical capture:** `scripts/writing check quality logic citations reading-map FILE --emit --local-only`
  seals findings and their evidence for replay. Use `scripts/writing explain emissions` for filters,
  complete export, and the optional display snapshot. [Capture and replay guide](knowledge/proofing-emissions.md)
- Surface: `scripts/writing explain [workflow|integrity|config|privacy]`,
  `scripts/writing doctor`. Engines (LanguageTool via Docker, rumdl, lychee,
  `team` for copyedit) are optional; missing ones are reported, never faked.
  LanguageTool starts for the run that needs it and is removed afterwards (about
  10 s added); `writing engine start languagetool` keeps it up between runs
  until `writing engine stop`.

## Escalation triggers

Rigor scales with risk. Escalate past the short path only when a trigger fires:

- High-stakes or dense factual claims → a claim/source check and the source wall.
- Long or multi-section piece → an argument/trace map before line-editing.
- Publication or a series → a voice + preservation review; cross-document
  consistency for a maturing body of work.
- Legal, policy, or adversarial context → a qualified or genuinely independent
  (cross-vendor `debate`) reader.

## Fact-integrity floor (the moat)

Specificity is evidence-bounded and the truthfulness floor is mechanical.
Fabricated support is a **veto**, never averaged against prettier prose:
"missing evidence is not a style defect." Before prose, keep a **claim ledger**
for checkable propositions (claim → source → supporting passage → status:
`supported | partial | conflict | missing`); draft only from `supported`, qualify
`partial`, and never render `missing` as fact. **Inside a talk, the ledger is
the talk's `research/claims.md`** (owned by the `presentation` skill): do not keep a
second one. Use its statuses (`supported` → `VERIFIED`/`SECONDARY`, `partial` →
`SECONDARY`/`SOFT`, `conflict`/`missing` → `UNVERIFIED`; the full mapping is in the
presentation skill's `knowledge/claims.md`), and a missing source is an
`UNVERIFIED` row (`present claims add`), never a `[[SOURCE NEEDED]]` marker in a
script. Outside a talk this skill stays generic. The **specificity ladder** for a
vague claim is a decision, never decoration: _source-backed detail → narrower
entailed claim → concrete mechanism/example → honest uncertainty → deletion_ — it
**must never propose** an author, study, year, or number. Full method:
[`knowledge/specificity.md`](knowledge/specificity.md). Deterministic support:
`scripts/source_wall.py` (blocks final mode on unresolved markers).

**When you cannot establish something, say so.** Mark it, narrow the claim, or cut
it, and state the uncertainty plainly. "I can't verify this from the supplied
evidence" is a correct, expected result — reach for it instead of writing a
confident sentence you cannot support.

## Voice

The skill ships **one** voice — the general default — and treats every
writeup-specific voice as a **local, dynamically-discovered override**. It governs
prose quality directly, with no external document to point at (ADR 0007). Resolve
voice at Frame:

- **General default (always present)** —
  [`knowledge/voice-default.md`](knowledge/voice-default.md): plain, specific, and
  tuned to avoid AI "tells" ([`knowledge/ai-tells.md`](knowledge/ai-tells.md)).
  This is what a fresh install writes in, and the floor every other voice refines.
- **Writeup-specific voices (local only)** — a personal default, a house style, a
  genre/format profile. These are **not hardcoded here**; they are **discovered
  dynamically** from what is installed: list `knowledge/` and read each module's
  `voice_scope` frontmatter, then load the one whose scope matches this writeup as
  an override on the default. None installed (e.g. a fresh public checkout) → the
  general default, as expected.
- **Add a new one** — when a voice recurs, capture it once as a reusable module;
  method in [`knowledge/authoring-voices.md`](knowledge/authoring-voices.md).

`scripts/voice_fingerprint.py` measures a draft against _accepted_ passages, so
voice stays measurable without an AI detector, and the skill never emits an
"AI-written" verdict about an author. (An opt-in self-adversarial detector screen
on your _own_ draft is a separate, deliberate choice — ADR 0006,
`scripts/pangram.py`.)

Writeup-specific voice modules are tagged `visibility: private`: they install
locally but are **excluded from any public export**, and `SKILL.md` never links to
them directly (discovery is dynamic), so a public export carries only the general
default and never a dangling link (the token-gate and the publish preflight guard
both boundaries).

## Knowledge routing

Load the smallest relevant set; do not read all of these for a short piece. These
modules always ship:

- [`knowledge/voice-default.md`](knowledge/voice-default.md) — the general default
  voice (the floor every writeup-specific voice refines).
- [`knowledge/authoring-voices.md`](knowledge/authoring-voices.md) — how
  writeup-specific voices are discovered locally, and how to author a new one.
- [`knowledge/genres.md`](knowledge/genres.md) — genre bounds, obligations, and
  the audience/purpose/medium → voice routing table.
- [`knowledge/ai-tells.md`](knowledge/ai-tells.md) — the AI-tell catalogue, as
  review judgment.
- [`knowledge/specificity.md`](knowledge/specificity.md) — evidence modes, claim
  ledger, and the specificity ladder.
- [`knowledge/revision.md`](knowledge/revision.md) — defect-selected revision,
  the deviation discipline, and ordered editing as a heuristic.

**Writeup-specific voice / style / format modules** (a personal voice, a house
style, a genre profile) are **local-only and discovered dynamically** by their
`voice_scope` frontmatter — they are not listed here and may be absent in a given
install. See [`knowledge/authoring-voices.md`](knowledge/authoring-voices.md).

Provenance for load-bearing claims: [`references/SOURCES.md`](references/SOURCES.md).
