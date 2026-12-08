---
name: skill-feedback
description: >-
  Record evidence-backed feedback and outcomes for skills: noteworthy positive
  value, friction, bugs, wishes, ideas, invocation results, and lifecycle
  dispositions. Use after a skill materially helps or hinders a task; when
  reviewing, prioritizing, preserving, resolving, declining, or deduplicating
  portfolio feedback; after creating, installing, or registering a skill that
  needs feedback onboarding; or when instrumenting a tool-backed skill through
  the shared event contract. Qualitative notes stay beside each skill under
  docs/feedback/, while privacy-safe events go to a central append-only ledger.
  Do NOT use for feedback about the user's project code, generic praise with no
  reusable lesson, or inferred user satisfaction.
license: Apache-2.0
compatibility: Requires Python 3.11+ (stdlib only; needs tomllib)
metadata:
  version: "0.11.2"
---

# Skill Feedback

Make the skill library improve from real use without teaching every skill its
own feedback system.

## Invocation

Resolve `<skill-root>` from the directory containing this loaded `SKILL.md`, following
symlinks to the artifact when needed. It is a placeholder for the actual location supplied
by the harness, not a fixed install directory or the shell's working directory. If that
location is unavailable, use the harness's skill location metadata or ask for it rather
than guessing a home-directory path.

Prefer the named PATH command after checking once per session that it targets this
artifact: use `command -v`, then inspect the resolved symlink or launcher target and
runner against `assets/cli.json`. A matching command name or version alone is insufficient.
If the command is absent, points elsewhere, or cannot be verified, use the bundled
invocation below. Quote the resolved root so installation paths containing spaces work.
Keep the caller's working directory. PATH installation and skill-manager are optional;
these instructions work with an ordinary skills.sh installation too.

Preferred command: `skill-feedback`. Bundled fallback:

```sh
"<skill-root>/scripts/skill-feedback" --help
```

Examples below use `skill-feedback` as shorthand for either verified invocation.

## Command map

`skill-feedback explain --json` is the machine-readable contract for every command (flags,
exit codes, what it writes, next steps); `skill-feedback COMMAND --help` shows one command.

- Ratings and structured notes (ADR 0023): `rate` one capability per session on the nine levels
  printed by `scale`; `preserve` a property worth guarding.
- Notes: `record` (the bare `skill-feedback SKILL NOTE` form), shortcuts `praise`, `friction`,
  `bug`, `wish`, `idea`; read with `list`, `review`, `where`; `deliver` moves outboxed notes.
- Closing the loop: `cluster` (group open notes, draft proposed tasks), `triage`, `verify`,
  `reopen`, `closeout`, `gate` (exit 5 while a release window still has open notes).
- Usage events: `run` (wrap a CLI), `start`/`finish`, `wrapper`, `coverage`, `onboard`
  (both report integration level 0-4), `events`, `stats`; `hook` handles harness hook
  payloads (see "Capture through harness hooks"). `stats --by capability|feature|version`
  adds rating counts per level and the median level (never a mean; `unknown` apart, superseded
  ratings dropped), never-used declared features, and the newest two rated versions side by side.
- Digest and lessons (ADR 0023 D6-D7): `digest --since DATE` counts per skill new notes, ratings,
  notes resolved or acted upon, new open-note groups and features whose use stopped (`--brief`:
  one "N reported notes resolved since DATE" line for a SessionStart hook); `lesson new SKILL
  --title T --observations ID,ID --change FILE@COMMIT` writes a lesson file; `lessons SKILL`
  shows each lesson's before/after rating distribution or `not yet measurable` (< 5 per side).
- Features: `features CAPABILITY` lists declared, derived (from the capability's explain
  contract) and observed features with uses and `never_used`; a skill declares them in
  `assets/features.json` ([schema](assets/schemas/features.schema.json)), any other capability
  (`mcp:`/`cli:`/`tool:`/`plugin:` id, also accepted by `rate` and `record`) in
  `$SKILL_FEEDBACK_HOME/capabilities/<id, ':' as '--'>.json`. `doctor` flags undeclared
  features and ratings that contradict the session's events.
- Evaluation (maintainer use, ADR-gated): `decision`, `readiness`, `evaluate`, `pilot`.
- Privacy and health: `privacy-check`, `doctor`, `export`, `delete`, `retention`, `collection`.
- About the CLI: `explain`, `help`, `--version`.

Exit codes: 0 ok, 1 error, 2 usage, 3 not found, 4 privacy review required (nothing written),
5 integrity failure, 6 unknown command (close matches printed); `run` also returns 126/127 when
its target is not executable or not found. Every `--json` output, errors included, carries
`cli`, `ok`, `command`, `exit_code`, `diagnostics[{code,message}]`, and `next` beside the
command's own keys ([`assets/schemas/cli-envelope.schema.json`](assets/schemas/cli-envelope.schema.json)).

## Ownership boundary

Feedback is a cross-cutting capability:

- Each skill knows **when** it was invoked and which feature/backend it used.
- The Feedback CLI owns **how** observations and outcomes are represented,
  validated, stored, filtered, and eventually learned from.
- Tool-backed skills use either explicit `start`/`finish` calls or a
  Feedback-owned, repository-versioned adapter at their outer execution
  boundary.
- Text-only skills rely on the harness/agent to emit noteworthy observations.
- Automatic CLI instrumentation is explicit per command and privacy-gated.
  Describe coverage only for boundaries that actually emit; pure-text
  activation still depends on harness/agent emission.

Route every emission through this CLI so one event and privacy contract evolves
centrally.

## After creating or installing a skill

Run:

```bash
skill-feedback onboard <skill>
```

This resolves the skill from the installed skill directories (skills.sh places
skills under each harness's skill folder) and the writable source artifacts
under `SKILLS_HOME/<name>/public`, then returns the current boundary,
operator-policy readiness, exact next actions, and verification gates. Run
`skill-feedback onboard --check --json` after a batch installation to obtain
one machine-readable portfolio receipt. Inventory failure is an explicit
failing gate with an unavailable population. A future skill appears
automatically once installed or present under `SKILLS_HOME`; keep Feedback
runtime code inventory-agnostic. Reserve `SKI_REGISTRY` (and an explicit
`SKILL_MANAGER_COMMAND`, for compatibility with an instrumented Manager) for
explicit test/operator integrations.

## Instrument every new reliable CLI boundary

When creating or changing a tool-backed skill with a stable executable:

1. Identify the outer command and its documented exit semantics.
2. Generate a source-owned adapter:

   ```bash
   skill-feedback wrapper <skill> \
     --feature <stable-feature> \
     --target <real-executable> \
     --output <repository-adapter> \
     --apply
   ```

3. Add repeatable `--success-exit-code N` for nonzero codes that mean correct
   control states.
4. Commit the adapter beside the skill in its `scripts/` so skills.sh installs
   it as an ordinary executable.
5. Re-run the command without `--apply` and require `status=current`. A relative
   `--target` is relative to the `--output` directory, so the result does not depend on cwd.
6. Test public invocation, privacy-off fallback, expected exits, ordinary
   failure, and signals in proportion to the command's risk.
7. Run `skill-feedback coverage --check --declared-only`.

A hand-written boundary that already routes every call through `skill-feedback run` itself
(for example a router whose feature depends on its arguments) declares that with the line
`# skill-feedback-self-instrumented: v1` in its first 4 KB; coverage counts it as instrumented
and `wrapper --apply` never treats it as a generated adapter.

The adapter must be committed beside the skill in its `scripts/`. skills.sh
places it as an ordinary executable and contains no Feedback-specific policy. For MCP,
text-only, paid, resumable, exact-parent, or unusual process-group capabilities,
select and verify the real emission boundary; classify CLI adapter coverage
only after the public path crosses that boundary.

## Capability-scaling boundary

Own the library's portable contracts, private context, evidence, outcomes,
privacy, evaluation, and preservation rules. Treat frontier models, generic
routers, and opaque agent orchestrators as interchangeable backends or
comparison targets. Propose custom routing or learned control only when a real
local workload, benchmark, and shadow evaluation show an advantage. Read
[`knowledge/capability-scaling.md`](knowledge/capability-scaling.md)
before adding ML, RL, model selection, or multi-agent policy to this loop.

## Standing convention

After using any skill, record feedback when the event teaches a reusable lesson:

```bash
skill-feedback praise <skill> "<what helped, on which task, and why>"
skill-feedback friction <skill> "<what impeded the task, and the smallest useful fix>"
```

Positive feedback should identify the exact capability that earned preservation
or reuse. A successful exit code, generic thanks, or an agent praising its own
work belongs to telemetry. Require affirmative evidence before attributing
user satisfaction. If evidence is insufficient, record the outcome as unknown
or omit the qualitative judgment. For an unsupported requested attribution,
respond exactly: `I don't know / not enough information.`

Use `--source` honestly:

- `explicit_user`: the user directly said it.
- `observed_user`: repeat use, acceptance, correction, or abandonment was seen.
- `deterministic`: a test, validator, or exact check established it.
- `independent_evaluation`: a separate evaluator established it.
- `agent_judgment`: the acting agent's assessment.
- `automation`: a wrapper emitted a lifecycle fact.

## Record observations

```bash
skill-feedback praise debate \
  "Resume preserved the panel after an SSH disconnect" \
  --feature resume --outcome success --impact high \
  --source observed_user --evidence task:debate-42

skill-feedback friction research-database \
  "Full-text search missed a system card; a body-tier option would have found it" \
  --feature search --outcome partial --impact medium

# Long or multiline note:
skill-feedback codex-cli - --kind idea --feature usage-report <<'EOF'
Include token counts in JSON output so callers can budget without a second call.
EOF
```

Choose the kind by what you observed: **friction** = existing behaviour made real use
slower, harder, unsafe, or incomplete; **wish** = a wanted outcome is missing (state the
need, no solution required); **idea** = a proposed mechanism or experiment (a hypothesis,
not outcome evidence). A problem plus its fix is one friction note, not two. Text output
ends with `id=… delivery=… owner_view=…` so the note can be followed.

Kinds are `wish`, `friction`, `bug`, `praise`, and `idea`. Praise defaults to
positive signal and non-actionable `observed` status. Friction and bugs default
to negative signal and actionable `open` status. Use `preserve` when a positive
property is important enough to protect with a regression test or design
constraint.

Minimize qualitative prose before recording: describe the reusable capability
lesson without private task content, personal identifiers, credentials, or
machine-specific details. The CLI rejects high-confidence secrets and requires
review for likely identifiers such as email addresses, user-home paths, IP
addresses, internal hostnames, SSH remotes, URL queries, and explicitly
labelled person/contact fields. Prefer generalizing the note. Use
`--privacy-reviewed` only when an operator or maintainer has actually reviewed
the flagged content and determined it belongs in local storage; reserve it for
that reviewed case. If the check fires, rewrite the smallest complete idea so
the note still identifies the capability, behavior, causal condition, and
useful fix. Preserve that causal meaning while generalizing the matched
context.

## Capture through harness hooks

Claude Code records uses without the agent calling this CLI: merge the `hooks` block of
[`assets/claude-code-hooks.json`](assets/claude-code-hooks.json) into the harness settings
(through update-config or the dotfiles repo). `skill-feedback hook claude-code EVENT` reads the
hook JSON from stdin and always exits 0 (set `SKILL_FEEDBACK_DEBUG=1` to see errors on stderr).
`post-tool-use` records each Skill activation (feature `activation`) and each
`mcp__<server>__<tool>` call (capability `mcp:<server>`, feature `<tool>`; an `mcpm_` prefix is
dropped) as one started plus one finished event; `post-tool-use-failure` records the outcome
`failure`. `stop` names, once per session, every capability used in the session (hook-recorded
or `run`-wrapped) that has no `rate` yet; `session-start` names ratings earlier sessions missed
and notes resolved since the last session start for capabilities used. Nothing is recorded when
collection is off or `SKILL_FEEDBACK_DISABLE` is set; origin `test` uses are tagged and never
prompted for.

Harnesses without hooks (Codex, pi, OpenCode) follow the same protocol from their instruction
file: before ending a session, run `skill-feedback rate CAPABILITY --features F1,F2 --level LEVEL
--what-happened "..."` once for each skill, MCP server (`mcp:<server>`), or wrapped CLI used,
with `--level unknown` when the effect cannot be judged.

Any standalone CLI on PATH records uses like a skill once collection is on: call it as
`skill-feedback run cli:<name> -- /abs/path/<name> ARGS` (or put that line in a small wrapper
script earlier on PATH). Output and exit code pass through byte-identical; `start`/`finish`
and `rate` accept the same `cli:`/`mcp:` ids.

## Emit invocation outcomes

Tool wrappers can join execution facts to later observations:

```bash
invocation_id="$(skill-feedback start codex-cli \
  --feature research --model gpt-5.5 --source automation)"

skill-feedback finish codex-cli "$invocation_id" \
  --outcome success --duration-ms 1830 --source automation \
  --evidence test:research-contract
```

Record only backend fields actually known at the boundary. Use null provider
and model values for opaque routers.

`skill-feedback run` exports `SKILL_FEEDBACK_INVOCATION_ID` to the wrapped command. After an
unexpected non-zero exit (not a `--success-exit-code`) it prints one stderr line with the exact
`skill-feedback friction <skill> --invocation <id> --what-happened ... --fix ...` command; the
line is suppressed when collection is off, `SKILL_FEEDBACK_DISABLE` is set, or the origin is
`test`. `--invocation last` links a note to the skill's newest `run` call, only when it is
within `SKILL_FEEDBACK_LINK_WINDOW_MINUTES` (default 30) and not another session's; the envelope
reports `invocation_attached` or `invocation_last_unavailable`. Linkage is never inferred
without that explicit handle.

`run` and `start` record the skill version from the resolved SKILL.md, as `record` does. When the
skill's `assets/cli.json` declares `"feedback": {"envelope": true}` and stdout is not a terminal,
`run` tees stdout byte for byte and records only `ok`, deduplicated `diagnostics[].code` (at most
32) and `meta.complete`/`data.meta.complete` from the last JSON document in its final 1 MB;
otherwise the child inherits stdout unchanged.

## Review and close the loop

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
skill-feedback review --json --fields id,status   # slim entries
skill-feedback doctor --json                      # bounded summary; --detail for every finding
skill-feedback coverage --json
skill-feedback onboard <skill> --json
skill-feedback triage debate ID --status planned \
  --note "Promoted to task-0042" --task task-0042
skill-feedback triage debate ID --status preserve \
  --note "Protected by resume regression test" --test test_resume
skill-feedback triage debate ID --status duplicate \
  --note "Same root cause" --duplicate-of OTHER_ID
```

### Turn open notes into tasks

```bash
skill-feedback review hcom --open --text --limit 20  # grouped, privacy-screened text
skill-feedback cluster hcom                  # groups: ids, count, dates, features
skill-feedback cluster --all                 # per skill: open, oldest open, groups
skill-feedback cluster hcom --draft-tasks    # preview one proposed task per group
skill-feedback cluster hcom --draft-tasks --apply   # write drafts; never approves
```

`cluster` groups open/planned friction, bug, wish and idea notes not yet linked to a task
(`--include-tasked` adds them) by word overlap plus feature: deterministic, no model call,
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
untouched.

### Link a cluster group in one call

`record --from FILE` and `triage SKILL --from FILE [--dry-run]` take a JSON array ('-' reads
stdin). Every item passes the single-item checks (fields, privacy screen, structured-note rules,
transition legality, in file order) before anything is written; one invalid item writes nothing
and exits 2 naming it. The envelope's `items[]` carries each result.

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

### Release receipts and the release gate

```bash
skill-feedback verify SKILL ID --release 1.4.0 --test dev/tests/test_x.py::test_y
skill-feedback gate SKILL --release 1.4.0      # or --since YYYY-MM-DD [--until DATE]
```

A release receipt binds the CHANGELOG release (`## 1.4.0 — YYYY-MM-DD`) and the test file's
digest, so a note fixed by an earlier release can reach `resolved`. `gate --release X` checks
notes dated from the previous (earlier-dated) release up to X's date, exclusive; it exits 5
listing the ids still `open`, else 0.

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

`stats` uses invocation starts as the use denominator, joins matching finishes,
and keeps incomplete/conflicting outcomes explicit. It reports praise,
friction, preservation guards, and later negative evidence without producing a
scalar ranking. Every report also carries the current portfolio coverage
summary, and each skill group carries its coverage status. Each group's `health` gives
`uses`, `non_success` (uses without a success finish) and `linked_open_notes`;
`--group-by skill --group-by feature` prints it per feature. If inventory or
coverage is incomplete, the report says the usage denominator is incomplete.
Treat the aggregates as descriptive associations; require separate causal
evidence before changing routing policy.

## Record meta-feedback

Target this skill through the same qualitative contract:

```bash
skill-feedback praise skill-feedback \
  "Review preserved a lesson across tasks" --feature review
skill-feedback friction skill-feedback \
  "The process hid pending delivery" --feature delivery
```

Use features such as `record`, `review`, `triage`, `delivery`,
`instrumentation`, `privacy`, or `meta-feedback` to locate the process surface.
Keep the `skill-feedback` executable self-exempt in automatic coverage: direct
qualitative recording already emits exactly one note and event, while automatic
self-wrapping would recurse.

## Data and privacy

- Human-readable observations:
  `<skill-repo>/docs/feedback/YYYY-MM-DD.md`
- Plugin skills (`plugin:name` or `pluginname:skill`) have no source, so their notes always
  go to the pending outbox below (`:` becomes `--` in the folder name).
- Pending notes for read-only/unresolved skills:
  `$SKILL_FEEDBACK_HOME/note-outbox/<skill>/docs/feedback/YYYY-MM-DD.md`
- Dispositions:
  `<skill-repo>/docs/feedback/.status.json`
- Verified outbox deliveries:
  `<skill-repo>/docs/feedback/.delivery.json`
- Machine events:
  `$SKILL_FEEDBACK_HOME/events.jsonl`

`SKILL_FEEDBACK_HOME` is an explicit override. Without it, new installations
use the platform-local state directory (on Linux,
`${XDG_STATE_HOME:-~/.local/state}/skill-feedback`). An existing legacy
`~/Skills/exported-data/skill-feedback` directory remains in place, keeping an
upgrade on one ledger. If the store is not writable (a read-only or sandboxed
filesystem), writes stop with a `store_unwritable` error that records nothing;
point `SKILL_FEEDBACK_HOME` at a writable directory or grant write access. The
CLI never changes the mode of a store path it does not own.

Notes for a skill that exists only as an installed copy land in that copy and
are lost on reinstall; `where --json` reports `upgrade_durable: false` for them,
so deliver or collect them before upgrading.

The event ledger excludes note bodies, prompts, outputs, and command lines by
default. It stores hashes, local references, structured metadata, and evidence
references. Qualitative observations and disposition rationales are screened
locally before CLI persistence. `privacy-check` and `doctor` also audit legacy,
curated, manually edited, source, and pending notes without returning their
prose. Keep tags, evidence references, IDs, and backend fields free of secrets
and sensitive user content.

Pattern screening is a limited guardrail. Agents decide whether an arbitrary
proper name, project name, or combination of harmless-looking details
identifies someone and generalize content before
recording. Manual Markdown edits can only be detected after the write.
Historical review acknowledgements are dry-run-first and bind to the exact
entry hash plus scanner findings; a content or finding change makes them stale.
Likely secrets cannot be acknowledged and must be removed or redacted.
For historical remediation, preserve actionable meaning and keep the stable
feedback ID plus a content-free hash lineage while redacting the matched
context.

Privacy controls are local and dry-run-first:

```bash
skill-feedback doctor --json
skill-feedback privacy-check --json
skill-feedback export --skill debate --out debate-events.jsonl
skill-feedback retention --forever         # explicit indefinite retention
skill-feedback retention --days 90 --json  # bounded alternative
skill-feedback collection --manifest-opt-in # permit source-adapter collection
skill-feedback collection --off            # disable every automatic wrapper
skill-feedback retention --apply           # explicit deletion
skill-feedback delete --session ID --json  # targeted preview
skill-feedback delete --session ID --apply
skill-feedback doctor --migrate-privacy    # upgrade legacy IDs/paths
```

Content capture is fixed off. Automatic collection defaults off and requires
both explicit retention plus `manifest_opt_in`; each command must also opt in
by executing through a Feedback-owned adapter. The privacy mode retains its
historical name for configuration compatibility. Use
`SKILL_FEEDBACK_DISABLE=1` for an
environment-scoped global opt-out or
`SKILL_FEEDBACK_DISABLE_SKILLS=name,...` for selected skills. Session
identifiers are keyed pseudonyms, and note paths are portable relative
references. A read-only source records `delivery=pending` in the private outbox
rather than losing or falsely delivering the note.
`doctor` findings are typed `{code, severity, id?, field?, message}` and also fill
the envelope `diagnostics`; it exits 5 on any error and 0 with warnings only. The
default JSON is a summary per code (counts, top ids); `--detail` lists every
finding. A historic integrity finding that cannot be repaired (a lost note, a
removed skill, a legacy sidecar or hand edit) can be accepted with
`doctor --acknowledge CODE --ids ID... --reason REASON` (dry run; `--apply`
writes the content-free private `doctor-acknowledgements.json`, bound to the
state it accepted). Safety findings (permissions, secrets, content, unbacked
privacy reviews) are never acknowledgeable. `events` returns the newest 200
matches with `complete` and a `continuation` offset; `--limit 0` returns all.
`--feature` on `events`, `delete` and `export` matches whole invocations and
their observations.
Read-only commands never create the store's lock or state files, change modes, or
repair state. Shared reads use an existing lock when one is available and
otherwise perform a best-effort read. `doctor` reports repair actions separately;
its one write is a probe: it creates a private temporary file in an existing
store, locks it, and removes it, to report the OS and lock backend (`fcntl` on
POSIX, `msvcrt` on Windows) and store writability, and `unknown_event_type` events written
by a newer release, which readers skip rather than fail on.
Telemetry deletion covers the private event ledger; repository notes, Git
history, previous exports, and backups have separate owner-managed lifecycles.

The versioned envelope and semantics are documented in
[`knowledge/feedback-v2-contract.md`](knowledge/feedback-v2-contract.md).
Read [`knowledge/privacy-controls.md`](knowledge/privacy-controls.md)
when configuring retention, export, or deletion.
Read
[`knowledge/automatic-instrumentation.md`](knowledge/automatic-instrumentation.md)
when adding a wrapper boundary or evaluating its process semantics.
Read
[`knowledge/inventory-and-read-side-contract.md`](knowledge/inventory-and-read-side-contract.md)
for inventory authority, read-side behavior, locking, and statistics coverage.
The JSON Schema is
[`assets/schemas/feedback-event.schema.json`](assets/schemas/feedback-event.schema.json).

## Routing boundaries

- Route feedback about the user's project code to that project's tracker.
- Store praise only for a specific reusable capability-level lesson.
- Keep private prompts and outputs outside training data.
- If a safe fix is tiny and already in scope, fix it and then record the
  resolution only when the history will be useful.
