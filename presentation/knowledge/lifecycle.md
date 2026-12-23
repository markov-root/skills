# The lifecycle across skills: who owns each step, and what feeds the next

Each step names the command, owner, and output the next step reads. Run
`present explain <command>` for the current syntax and effects; declared-only entries are planned. <!-- illustrative -->

Run `present talk status [<talk>]` first: it says where the talk is. Run `present doctor` once per <!-- illustrative -->
session: it shows which neighbour skills are installed.

## The map

| # | Step | Command(s) | Owner | Feeds the next step |
| --- | --- | --- | --- | --- |
| 1 | **Brief** | `present talk new --format … --occasion … --country … --date YYYY-MM-DD` (folder `<date>-<format>-<occasion>-<country>`; `present talk rename` if the date moves); fill `audience/talk.yaml` (each fact with a `source`), file `correspondence/` and `materials/`; `present talk readme`; `present talk next` | presentation | facts and promised content for the outline | <!-- illustrative -->
| 2 | **Outline** | hand-write `docs/0001-outline.md`; the maintainer signs it off; `present outline check`, `present outline sign` | presentation | the beats each need claims | <!-- illustrative -->
| 3 | **Research and claims** | `research dataset …`, `research literature …`; then `present claims list`, `claims check`, `claims pin [--apply]`; `present claims add`, `claims import`, `present sources` | `research` for evidence, presentation for the ledger | a ledger whose rows hold canonical `dataset:` / `literature:` references | <!-- illustrative -->
| 4 | **Script and voice** | load the voice (below); `present script new`, edit `src/script.md` and `annotations.yaml`, `script check`, `script annotate`, `script bump --level … --note …`, `script approve`; `present script list` | `writing` for voice, presentation for format | an approved script version; its headings are the slide IDs | <!-- illustrative -->
| 5 | **Visuals** | `present visual new <slug>`; see [visuals integration](visuals.md) for render and publish; `visuals check`, `visuals measure` | `visuals` through presentation | published visual versions the deck pins with `@visual:<slug>` | <!-- illustrative -->
| 6 | **Deck** | `present deck new`, edit `src/slides.yaml`, `deck check`, `deck build --note …` (`--dry-run --out DIR` to look first); `deck build --only <group>`, `deck merge`, `workspace new\|list\|clean`, `deck list`, `deck park\|unpark` | presentation | a pptx, PDF and contact sheet pinned in a receipt | <!-- illustrative -->
| 7 | **Review rounds** | edit `src/` by hand from `docs/reviews/*.md`, then `deck build`; `present review status` | presentation | the next deck version; the review file records which version it was raised against | <!-- illustrative -->
| 8 | **Approval** | `present script approve`, then `present deck approve` (a deck needs an approved script version) | presentation | the versions that may be delivered | <!-- illustrative -->
| 9 | **Delivery** | `present delivery record [--date D] [--materialize DIR]`; set `status: delivered`, `present talk readme` | presentation | an immutable record of what `latest` was | <!-- illustrative -->
| 10 | **Lessons** | `present lesson new`, `lesson route`, `lesson list` | presentation, then the owning skill via `skill-feedback` | a fix in the layer that owns it | <!-- illustrative -->
| 11 | **Reuse** | `present library list`; see [components and reuse](components.md) | presentation | library slides and visuals pinned by the next talk | <!-- illustrative -->
| 12 | **Re-delivery** | [`redelivery.md`](redelivery.md) | presentation, with `research` and `writing` | a new delivery record |

Records (ADRs, tasks, handoffs) use the `documentation` CLI:
`documentation new <role> --title "…"`, `documentation validate`. End each session
with `present validate`. <!-- illustrative -->

## Neighbours: the concrete facts a fresh agent needs

**The voice profile (step 4).** The writing skill's presentation voice is private, so writing's
`SKILL.md` never names it. Find it this way: list writing's `knowledge/` directory (for example
`ls ~/.agents/skills/writing/knowledge/`), read each file's frontmatter, and pick the one whose
`voice_scope` mentions presentations, talks or speaker notes. At the time of writing that is
`presentation-voice.md`, but match on `voice_scope`, not on the name. Read the whole file before
drafting. Never invent a register. Writing's `[[SOURCE NEEDED]]` markers and its own claim-ledger
status words (supported / partial / conflict / missing) do **not** go into a talk: scripts hold only
spoken words, and the claims ledger is `research/claims.md` with this skill's tiers.

**Research (step 3).** `research` is one command over two stores. Reference what you use by its
canonical `dataset:…` or `literature:…` string; `present claims pin` records the exact version. <!-- illustrative -->
If a research command exits `127`, the message names the variable to set:
`RESEARCH_DATASETS_REPO` (the datasets checkout) or `RESEARCH_DB_REPO` (the literature corpus).
Set it to the checkout. Run `research doctor` to see each backend. Follow the `next[].argv` in a
research JSON envelope instead of guessing the next command. Do not read the stores directly.

**Visuals (step 5) versus presentation: two version models.**

| | presentation (`script`, `deck`, `library`) | visuals |
| --- | --- | --- |
| Create a version | `bump` or `build` | `render` (or `bump`) |
| What moves `latest` | the same command, immediately | `publish <slug> <vX.Y.Z>` after it checks the receipt and frames; `render --unpublished` holds `latest` back |
| What a deck sees | `latest` or an exact pin | the **published** `latest` only; an exact pin must be published |

So a visual you rendered is invisible to the deck until published. Drive both through
`present visual render` and `present visual publish`, and pin the exact visual version once the deck is approved. <!-- illustrative -->

## What each handoff needs to be true

- Step 4 starts only on a signed outline (step 2) and claim rows for its beats (step 3).
- Step 5 and 6 start only on an approved script version: slide IDs come from script headings.
- Step 8 approves what step 6 built. The deck records the exact version of every input it used.
- Step 9 records versions, not copies. Materialise files outside the repository when needed.
