# Re-delivering a delivered talk, and reusing its material

A delivered talk is frozen: its versions are immutable and its delivery record is never edited.
Improving it months later means new versions and a new record. Nothing is overwritten.

## Re-delivery: the exact sequence

Run from the talk (or pass `<talk>`).

1. **Orient.** `present talk status`, `present delivery list`, `present lesson list --open`. <!-- illustrative -->
   Read the previous `delivery/<date>.yaml`: it names the script and deck versions that were
   delivered. Read the lessons and review files from that delivery first.
2. **Open a new handoff** (`documentation new handoff …`), so the work has one current record.
3. **Recency re-research.** At the pace of AI, results go stale within months, so newest evidence
   comes first ([`script-standard.md`](script-standard.md)). For each load-bearing figure, query
   `research dataset …` and `research literature …` for newer releases and newer studies. Date
   every figure and its model generation. Drop what newer work has superseded.
4. **Re-read what moved.** `present claims check` reports `source_newer_available` (low) for each <!-- illustrative -->
   pinned reference older than the current version. Re-read the newer source before deciding;
   flag, do not fix, and never rewrite the speaker's framing. Update the ledger row and record
   the change in the talk's correction notes, if it keeps any. `present claims import` and `present sources` help with rows <!-- illustrative -->
   and `sources.yaml`.
5. **Refresh the pins.** `present claims pin` (dry run), then `present claims pin --apply` once <!-- illustrative -->
   you accept the newer versions. A talk is not approvable with unresolved references.
6. **Edit `src/`, never a version folder.** Change `src/script.md`, `annotations.yaml` and
   `src/slides.yaml`. Load the voice again (see [`lifecycle.md`](lifecycle.md)) for any new spoken text.
7. **Re-voice check.** `present script check` compares the new text with the previous version and <!-- illustrative -->
   flags a number, quotation or slide heading that was lost. Every flagged loss must be deliberate.
8. **Bump.** `present script bump --level minor --note "…"` (use `major` when the argument <!-- illustrative -->
   changes), then `present deck check` and `present deck build --note "…"`. <!-- illustrative -->
   Look at the full-size pages before approving.
9. **Approve.** `present script approve`, then `present deck approve`. Each needs a version built <!-- illustrative -->
   from committed `src/`, so commit first.
10. **New delivery record.** After the talk, `present delivery record --date <date>`. It writes a <!-- illustrative -->
    new file next to the old one. Set `status: delivered` if needed and run `present talk readme`. <!-- illustrative -->
11. **Lessons.** Turn what this delivery proved into `present lesson new`, and route each with <!-- illustrative -->
    `present lesson route`. Then `present validate`, and supersede the handoff. <!-- illustrative -->

## Reusing a delivered talk for a NEW talk

Start the new talk with `present talk new`. Then survey the delivered talk for what is reusable. <!-- illustrative -->
Do not copy a version folder, and do not fork a talk.

- **Slides and visuals:** `present library promote <talk>/<module> --slide <id>` and <!-- illustrative -->
  `present library promote <talk>/visuals/<slug>`. The library item is pinned from both talks <!-- illustrative -->
  (`use: library/slides/<id>@<selector>`), so a fix reaches both. Pin an exact version to hold
  one still. `present library list` shows who pins what. <!-- illustrative -->
- **Claims:** claim rows are talk-local. Copy a row **by reference**: take the canonical
  `dataset:` or `literature:` reference and the source, not the old verdict. Then re-run
  `present claims pin` and `claims check` in the new talk, so the evidence is re-read at <!-- illustrative -->
  today's version. `present claims import` does this copy. Check the old talk's <!-- illustrative -->
  ledger notes for corrections first: a correction recorded there applies to the same fact here.
- **Script:** reuse the judgement, not the sentences. Read the old `script.md` for its argument
  structure, its beats and the examples that proved a point, then write the new spoken text in the
  voice for this audience and occasion. The re-voice check compares versions of one script only, so
  it will not warn you about copied prose.  Read the new talk's audience notes first.
- **Records:** do not reuse the old talk's outline, handoff or delivery record. They belong to
  that event.
