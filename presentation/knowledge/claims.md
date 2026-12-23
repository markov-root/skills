# Claims: advisory tiers, licence, and flag-don't-fix

## The ledger

One ledger per talk, `research/claims.md`: a Markdown table `ID | Claim | Source | Status | Notes`.
IDs match the repository's pattern (`[claims] id_pattern`, default `C-\d+[a-z]?`).

| Status | Meaning | May be spoken? |
| --- | --- | --- |
| `VERIFIED` | read at the primary source; figure or quotation checked verbatim | yes |
| `SECONDARY` | a reliable secondary source only | yes |
| `SOFT` | judgement, estimate or characterisation, deliberately not a fact | yes, worded as a view |
| `UNVERIFIED` | asserted but not yet checked | reported as a high concern |

A **load-bearing claim** is any number, date, quotation, attribution, named institution or
factual assertion about a third party. Each one gets a row, and the script cites it through an
annotation anchor, never inline.

Keep one table, or repeat the header after any blank line: a blank line ends a Markdown table, and
rows after it are reported as unread. `[enforced: present claims list — every unread row reported
by line]`

## One ledger with the writing skill

Inside a talk, the `writing` skill's claim ledger **is** `research/claims.md`: never keep a second
one. Writing's four states map onto the four statuses, so either skill can read the other's row:

| writing status | ledger status | how to record it |
| --- | --- | --- |
| `supported` | `VERIFIED` (primary source checked) or `SECONDARY` (reliable secondary only) | pick by the source's rank |
| `partial` | `SECONDARY` or `SOFT` | word the claim to what the source supports; `SOFT` when it stays a view |
| `conflict` | `UNVERIFIED` | Notes start `CONFLICT:` and name both sources; the speaker decides |
| `missing` | `UNVERIFIED` | Source `none yet`; Notes say what is needed |

Writing's other ledger fields have a home too: `source_id` is the **Source** cell (a URL or a
`literature:`/`dataset:` reference), the supporting passage and scope go in **Notes** (a verbatim
quotation), and report-versus-inference is the status itself (`SOFT` is inference). Draft only from
`VERIFIED`/`SECONDARY`; qualify `SECONDARY` and `SOFT` as the table above says; never render
`UNVERIFIED` as fact.

**A missing source has one home in a talk.** `writing` drops `[[SOURCE NEEDED: …]]` markers in
ordinary prose; a script carries no marker of any kind. Record the gap as an `UNVERIFIED` row and
anchor it, or keep it as an annotation:

```sh
# <!-- illustrative -->
present claims add <talk> --claim "the claim, in its spoken words" --status UNVERIFIED [--notes "what is needed"]
```

Then anchor the new ID in `src/annotations.yaml` and delete the marker. `present script check` <!-- illustrative -->
refuses a `[[SOURCE NEEDED` marker (`format_source_needed`) and names this command. The claims
check reports the open row as a high concern until it is verified. `[enforced: present script check]`

## Writing to the ledger

Both commands take `--dry-run` and never touch a byte outside the rows they add or replace.

- **`present claims add <talk> --claim "…" --ref <ref> --status <S> [--notes …]`** appends one row <!-- illustrative -->
  with the next ID. `--ref` is a typed reference (`literature:`/`dataset:`, aliases accepted and
  written canonically) or an `http(s)` URL; a typed reference must resolve through the neighbour
  CLI, and an unresolved one refuses the write. `--ref` may be omitted only for `UNVERIFIED`.
  A claim already in the ledger is reported, never duplicated.
- **`present claims import --file rows.csv [--start N]`** ingests a fact-check `rows.csv`. <!-- illustrative -->
  Columns: `step, band, claim, figure, publisher, title, date, url, research_ref, quote, locator,
  status, note`; optional `id` (update that row) and `correction` (why it changed). A row matches an
  existing one by `id`, else by its claim text; otherwise it gets a new ID (above the highest in
  use, or from `--start`). Rules: import **never marks a row checked without evidence**: a
  `VERIFIED`/`SECONDARY` row lacking a source and a verbatim `quote` is held at `UNVERIFIED`; an
  `UNVERIFIED` csv row never downgrades a row already checked (reported, left as is); and
  `UNVERIFIED` rows are flagged in their Notes and listed in the result. Re-running the same file
  changes nothing.
- **The corrections log is generated.** When import changes a row's claim, source or status, it
  appends the old and new values (with the `correction` or `note` as the reason) to
  `research/corrections.yaml` and regenerates the section between the
  `present:corrections:begin`/`end` markers in `claims.md`. Never edit that section or the YAML by
  hand; a hand-written "do not repeat" list sits outside the markers. `[enforced: present claims
  import]`
- **`present sources list`, `present sources check`, and `present sources unused`** reads `research/sources.yaml` against the <!-- illustrative -->
  `sources:` of each declarative deck. `unused`: register entries no footer cites. `check`: footer
  sources missing from the register, label collisions that drop a link (two different pages under
  one `short`, in the register or on one slide), `--max-per-slide N` crowded footers, and with
  `--network` only, register URLs that do not answer. Python (`custom*.py`) decks are not read, and
  the command says so. `[enforced: present sources check]`

## Citing by reference

A `Source` cell may cite the evidence by a typed reference instead of, or beside, free text.
The reference then resolves through its owner's CLI:

Write the canonical forms (portfolio ADR 0006 as amended 2026-11-21; research ADR 0008 decision 5).
The older aliases are accepted as input and never emitted:

| Canonical reference | Cites | Accepted aliases | Resolved by |
| --- | --- | --- | --- |
| `literature:<ref>[@vN]` | a corpus record, e.g. `literature:deepmind/frontier-safety@v1` | `research:<ref>[@<version>]`, `lit:` | `research cite` |
| `dataset:<id>[@<release>][.<table>][#<key>]` | a dataset release, table or row, e.g. `dataset:chips@20261110T000000Z-bbbb.by_lab#Alpha` | `data:`, and the old `/<table>` separator | `research dataset releases/get`, or a standalone `datasets` binary |

- **Draft without a version; pin before you approve.** `present claims pin` lists the exact <!-- illustrative -->
  version each unpinned reference resolves to. Add `--apply` to write them into the ledger. It
  rewrites only the reference text and leaves every other byte alone. `[enforced: present claims
  pin — dry run unless --apply]`
- **`claims check` resolves every reference.** A reference that does not resolve is
  `source_unresolved` (medium). A pinned reference older than the current version or release is
  `source_newer_available` (low). Treat that as a prompt to re-read the newer evidence, which
  serves the recency rule.
- **A missing CLI is reported, never passed.** The check still runs and reports
  `capability_unavailable` once per missing CLI, naming how many references went unchecked.
  Neither CLI is consulted for a ledger that holds no references of its type. `present doctor` <!-- illustrative -->
  shows where each CLI was found. Set `PRESENT_RESEARCH_CLI` or `PRESENT_DATASETS_CLI` to point
  at one explicitly, or to an empty value to switch it off.
- **Deck data uses the same references.** In `slides.yaml`, `"dataset:<id>[@<release>].<table>"`
  stands for the table's rows and `…#<key>` for one row (`data:` and the old `/<table>` form are
  accepted aliases). `{from: "dataset:…", column: <name>}` stands for one column. `deck build`
  snapshots each one into `src/data/` with its release, every row's reference and its sha256,
  records it in `src/data/datasets.lock.json`, and lists it in the receipt under
  `inputs.datasets` (the receipt's `reference` is always the canonical form). Later builds read
  the snapshot and never query the dataset surface, so a rebuild works without it. An unpinned
  reference keeps its first release until you delete its lock entry. Commit the snapshot with the
  deck. `[enforced: present deck build — an edited snapshot is refused]`

## The check is advisory

`present claims check` detects numbers, quotations and names in the spoken text and matches them <!-- illustrative -->
to `claim` anchors:

| Tier | Concern |
| --- | --- |
| high | a number, quotation or named attribution with no anchor; a cited `UNVERIFIED` row |
| medium | an orphaned or ambiguous anchor; an anchor to a missing row or a malformed ID; a source reference that does not resolve |
| low | a `SOFT` row worded as fact; a ledger row no script cites; a ledger row that cannot be read; a source that cites an older version than the current one |

- **Concerns never block** unless the repository sets `blocking_tiers` (e.g. `["high"]`).
  Approval records the counts either way.
- **Licence is legitimate.** A speaker may round, simplify or dramatise to land a point. Record it
  as `licence:` on the claim anchor. A licensed span is listed as licensed and never reported as a
  concern.
- The detectors are heuristics. They miss spelled-out numbers and unknown single-word
  organisations, and they report some names that are not attributions. Read the concern, do not
  just count it.

## Flag, don't fix

**Report a claim concern to the speaker; never rewrite their framing for technical correctness
unless they ask.**

- Do not soften a strong statement into a hedged one. Qualifiers belong in notes and Q&A
  preparation, not in the spoken sentence. Keep an in-line hedge only where leaving it out would
  make the sentence false.
- Do not re-litigate how the speaker describes their own organisation or role.
- When a claim is wrong, say what is wrong and what the source says. The speaker decides the
  wording.
