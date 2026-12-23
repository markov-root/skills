# Review, triage, and closing the loop

How qualitative notes move from `open` to a task, a release receipt, and `resolved`. The
`SKILL.md` router keeps the entry commands; this document holds the full workflow. The
machine-readable flag contract is `skill-feedback explain --json`. <!-- illustrative -->

## Contents

1. Review commands
2. Isolated workers
3. Turn open notes into tasks
4. Link a cluster group in one call
5. Release receipts and the release gate
6. Versions, recorders, and statuses

## 1. Review commands

```bash
skill-feedback review
skill-feedback review --json --kind friction
skill-feedback list debate --json
skill-feedback deliver                  # preview all pending notes
skill-feedback deliver debate --apply   # verify canonical copy, then prune outbox
skill-feedback privacy-check            # audit qualitative prose
skill-feedback privacy-check debate --json
skill-feedback privacy-check debate --acknowledge ID \
  --note "Reviewed for local storage"      # dry-run
skill-feedback privacy-check debate --acknowledge ID \
  --note "Reviewed for local storage" --apply
skill-feedback events --skill debate --limit 20
skill-feedback events --skill research --feature dataset --json  # 200 newest by default
skill-feedback stats --after 2026-07-01T00:00:00Z --group-by skill
skill-feedback stats --feature dataset --fields groups,population --json
skill-feedback review --json --fields id,status   # slim entries (one --fields contract:
                                                  # explain --json conventions; needs --json)
skill-feedback doctor --json                      # bounded summary; --detail for every finding <!-- illustrative -->
skill-feedback coverage --json
skill-feedback onboard <skill> --json
skill-feedback triage debate ID --status planned \
  --note "Promoted to task-0042" --task task-0042
skill-feedback triage debate ID --status preserve \
  --note "Protected by resume regression test" --test test_resume
skill-feedback triage debate ID --status duplicate \
  --note "Same root cause" --duplicate-of OTHER_ID
skill-feedback triage hcom ID --status planned --note "Fix lands upstream" \
  --upstream https://example.org/hcom/issues/12   # also on record; links.upstream
```

`list --json` reports `open` and `status_counts` with the `review SKILL --open` definition
(status open, kind friction, bug, wish or idea; planned apart). `--upstream` is
privacy-screened like every link and shown by `list`.

`review [SKILL] --closable [--json]` lists notes still open, planned or fix_candidate whose task is
done, each with closing `steps`: the exact `verify --release X --test PATH` when the task's
evidence names a test and a release is dated on or after completion, otherwise placeholders plus
`reasons`. The Claude Code SessionStart hook adds "N notes closable" when N > 0.

Digest and lessons (ADR 0023 D6-D7): `digest --since DATE` counts per skill the new notes, ratings,
notes resolved or acted upon, new open-note groups and features whose use stopped (`--brief`
prints one "N reported notes resolved since DATE" line for a SessionStart hook).
`lesson new SKILL --title T --observations ID,ID --change FILE@COMMIT` writes a lesson file, and
`lessons SKILL` shows each lesson's before/after rating distribution, or `not yet measurable`
when either side has fewer than 5 ratings.

## 2. Isolated workers

A delegated agent that must not write the real store or the skill sources records into a
scratch store; the integrator imports it later:

```bash
export SKILL_FEEDBACK_HOME="$PWD/.feedback-scratch" SKILL_FEEDBACK_WORKER=1  # worker
skill-feedback deliver --from-store PATH          # integrator: preview the import
skill-feedback deliver --from-store PATH --apply  # import, then deliver as usual
```

Worker mode holds every note in the scratch outbox (`delivery=pending`) and refuses to run
without `SKILL_FEEDBACK_HOME`. The import authenticates each scratch note against its origin
event in the scratch ledger and re-screens it, skips notes already present (same entry hash),
blocks a skill on any conflict, appends scratch events by `event_id`, and records
content-free provenance in `$SKILL_FEEDBACK_HOME/store-imports.json`. It only reads the
scratch store; delete it yourself afterwards. Imported notes are ordinary pending notes, so
they reach a writable source by normal delivery or else stay in the real outbox.

A task that must leave repositories untouched but may use the real store opts in per call
with `--outbox` on `record`, its kind shortcuts and `rate`, or for a whole session with
`SKILL_FEEDBACK_NOTE_TARGET=outbox`. The note and its event are recorded as usual, but the
note is held in `$SKILL_FEEDBACK_HOME/note-outbox/<skill>` as `delivery=pending`, exactly
like a note for an unwritable source, until `deliver SKILL --apply` moves it. The flag and
the variable behave identically. Either one combined with `--dir`, or any other variable
value than `default` or `outbox`, is a usage error (exit 2). Without either, notes still land
beside the skill. `where SKILL --json` reports the effective `directory` and its
`target_reason`: `default`, `explicit_dir`, `unwritable_fallback`, `opt_in_flag`,
`opt_in_env`, `worker_mode`, `plugin_no_source` or `outbox_only`. The list is also under
`explain --json` `conventions.note_target`.

## 3. Turn open notes into tasks

```bash
skill-feedback review hcom --open --text --limit 20  # grouped, privacy-screened text
skill-feedback cluster hcom                  # groups: ids, count, dates, features
skill-feedback cluster --all                 # per skill: open, oldest open, groups
skill-feedback cluster hcom --draft-tasks    # preview one proposed task per group
skill-feedback cluster hcom --draft-tasks --apply   # write drafts; never approves
skill-feedback cluster SKILL --ids fb-a,fb-b --draft-tasks   # one draft from chosen notes
skill-feedback cluster hcom --group 2 --draft-tasks --apply  # only listed group 2
```

`cluster` groups open friction, bug, wish and idea notes not yet linked to a task
(`--include-tasked` adds tasked and planned ones) by word overlap plus feature: deterministic, no model call,
single-link at cosine `--threshold` 0.25. Drafts land in the skill's task folder
(`dev/docs/tasks/`) marked proposed, not approved (state `todo`), cite every note id, and never
overwrite; after reviewing one, link its notes with the printed `triage ... --status planned --task task-NNNN` command. Shared terms (`--terms`)
and note text (`review --text`) are body-derived and opt-in: text is rendered only by an
isolated bubblewrap inspector (ADR 0017 R7), a note the privacy screen flags shows as
`[held: kinds]`, and without a sandbox the text is reported unavailable.

`list` and `review` give every note `task` (the linked task, normalised to `task-NNNN`),
`task_status` (that task file's own frontmatter status, `not_found` if missing) and
`acted_upon` (status fix_candidate/resolved/preserve, or the linked task is done);
`review` adds per-skill `follow_through` counts: open, tasked, task_done, acted_upon,
untouched. Open means status `open`: `review --open` and `cluster` count `planned` notes
apart (`planned`), so a fully triaged skill shows 0 open. A planned note may move to another
task (`planned` again), `observed`, `declined` or `fix_candidate`; a rejection names the
allowed targets.

## 4. Link a cluster group in one call

`record --from FILE` and `triage SKILL --from FILE [--dry-run]` take a JSON array ('-' reads
stdin). Every item passes the single-item checks (fields, privacy screen, structured-note rules,
transition legality, in file order) before anything is written; one invalid item writes nothing
and exits 2 naming it (one stderr line per item, first 20). The envelope's `items[]` carries each
result. Human output ends `dry-run: nothing written` or `written N of M`; a written batch is read
back and exits 1 if the sidecar does not hold what it reported. Re-applying an identical
disposition is a no-op (`unchanged`). A `resolved` item needs `"receipt_id"` from `verify`; the
error names it and any verified receipt for that note (never bound implicitly).

```bash
cat > /tmp/group.json <<'EOF'
[{"id": "fb-…a1", "status": "planned", "task": "task-0101", "note": "Grouped into task 0101."},
 {"id": "fb-…b2", "status": "duplicate", "duplicate_of": "fb-…a1", "note": "Same root cause."},
 {"id": "fb-…c3", "status": "observed", "note": "Real, minor; reopen on recurrence."}]
EOF
skill-feedback triage hcom --from /tmp/group.json --dry-run --json   # plan only
skill-feedback triage hcom --from /tmp/group.json --json
```

Record items take the `record` flags as keys (`skill`, `kind`, `note`, `feature`,
`what_happened`, `level`, `tags`, ...); command-line flags are the defaults.

## 5. Release receipts and the release gate

```bash
skill-feedback verify SKILL ID --release 1.4.0 --test dev/tests/test_x.py::test_y
skill-feedback gate SKILL --release 1.4.0      # or --since YYYY-MM-DD [--until DATE]
```

A release receipt binds the CHANGELOG release (`## 1.4.0 — YYYY-MM-DD`) and the test file's
digest, so a note fixed by an earlier release can reach `resolved`. `gate --release X` checks
notes dated from the previous (earlier-dated) release up to X's date, exclusive; it exits 5
listing the ids still `open`, else 0. With no window flag it gates on the newest
CHANGELOG release.

For a documentation-only fix, use `verify --release X --doc PATH` instead of `--test`. <!-- illustrative -->
`PATH` is relative to the released artifact. The ledger-backed note must link to a done task
in the same skill that names the document and does not name a test. The verifier checks the
file against the local Git commit introducing the dated CHANGELOG entry and rejects unreleased
edits, ambiguous release history, and unchanged documentation. The receipt is marked `release-doc`;
resolution still requires passing its ID to triage. No Git history is fetched and no test code runs.

## 6. Versions, recorders, and statuses

A note recorded without `--skill-version` takes `metadata.version` from the SKILL.md the CLI
resolves (source first, else the installed copy) and records which copy; `list` shows
`skill_version`, `artifact_copy`, an older separate `installed_version` (`installed_stale`), and
`recorder` (harness, model from `SKILL_FEEDBACK_MODEL`/`ANTHROPIC_MODEL`/`OPENAI_MODEL`, sandbox
from `SKILL_FEEDBACK_SANDBOX`/`CODEX_SANDBOX`), each null when absent.

Actionable review excludes praise by default. Raw notes are immutable except for
documented semantic privacy remediation that preserves the stable feedback ID
and content-free hash lineage; a status sidecar records ordinary dispositions.
Statuses are `open`, `observed`, `preserve`, `planned`, `resolved`, `declined`,
and `duplicate`.
