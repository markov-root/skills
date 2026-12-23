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
  version: "0.25.0"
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
"<skill-root>/scripts/skill-feedback" --help  # <!-- illustrative -->
```

Examples below use `skill-feedback` as shorthand for either verified invocation.

## Command map

`skill-feedback explain --json` is the machine-readable contract for every command (flags, <!-- illustrative -->
exit codes, what it writes, next steps); `skill-feedback COMMAND --help` shows one command. <!-- illustrative -->

| Job                    | Commands                                                                                                                                  | Read next                                                                                        |
| ---------------------- | ----------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------ |
| Record a note          | `record` (the bare `skill-feedback SKILL NOTE` form), `praise`, `friction`, `bug`, `wish`, `idea`                                         | [Record observations](#record-observations) below                                                |
| Rate and protect       | `rate` one capability per session on the nine levels printed by `scale`; `preserve` a property (ADR 0023)                                 | [Rate every capability you used](#rate-every-capability-you-used) below                          |
| Read notes             | `list`, `review`, `where`; `deliver` moves outboxed notes                                                                                 | [`knowledge/review-and-closure.md`](knowledge/review-and-closure.md)                             |
| Close the loop         | `cluster`, `triage`, `verify`, `reopen`, `closeout`, `gate` (exit 5 while a release window has open notes), `digest`, `lesson`, `lessons` | [`knowledge/review-and-closure.md`](knowledge/review-and-closure.md)                             |
| Instrument a skill     | `run` (wrap a CLI), `start`/`finish`, `wrapper`, `coverage`, `onboard`, `hook`, `features`                                                | [`knowledge/automatic-instrumentation.md`](knowledge/automatic-instrumentation.md)               |
| Read usage             | `events`, `stats`                                                                                                                         | [`knowledge/inventory-and-read-side-contract.md`](knowledge/inventory-and-read-side-contract.md) |
| Evaluate (maintainers) | `decision`, `readiness`, `evaluate`, `pilot` (ADR-gated)                                                                                  | `explain --json` (per-command contract)                                                          |
| Privacy and health     | `privacy-check`, `doctor`, `export`, `delete`, `retention`, `collection`                                                                  | [`knowledge/privacy-controls.md`](knowledge/privacy-controls.md)                                 |
| About the CLI          | `explain`, `help`, `--version`                                                                                                            | this section                                                                                     |

Exit codes: 0 ok, 1 error, 2 usage, 3 not found, 4 privacy review required (nothing written),
5 integrity failure, 6 unknown command (close matches printed); `run` also returns 126/127 when
its target is not executable or not found. Every `--json` output, errors included, carries
`cli`, `ok`, `command`, `exit_code`, `diagnostics[{code,message}]`, and `next` beside the
command's own keys ([`assets/schemas/cli-envelope.schema.json`](assets/schemas/cli-envelope.schema.json)).

To link a feedback note to a task in another local workspace, pass `--task SKILL:task-NNNN`
(or `portfolio:task-NNNN` for the monorepo's own task folder) to `triage`. `review` shows the
linked task state or explains why it cannot resolve the link.

## Ownership boundary

- Each skill knows **when** it was invoked and which feature or backend it used.
- This CLI owns **how** observations and outcomes are represented, validated, stored, filtered,
  and learned from. Route every emission through it so one event and privacy contract evolves
  centrally.
- Tool-backed skills emit through explicit `start`/`finish` calls or a Feedback-owned,
  repository-versioned adapter at their outer execution boundary. Automatic CLI instrumentation is
  explicit per command and privacy-gated; describe coverage only for boundaries that actually
  emit.
- Text-only skills rely on the harness or the agent to emit noteworthy observations.
- After creating or installing a skill, run `skill-feedback onboard <skill>`; when building a
  tool-backed skill, generate its adapter with `skill-feedback wrapper` (steps in
  [`knowledge/automatic-instrumentation.md`](knowledge/automatic-instrumentation.md)).
- Own portable contracts, private context, evidence, outcomes, privacy and evaluation; treat
  frontier models, routers and orchestrators as interchangeable backends. Read
  [`knowledge/capability-scaling.md`](knowledge/capability-scaling.md) before adding ML, RL, model
  selection, or multi-agent policy to this loop.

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
skill-feedback codex-cli - --kind idea --feature usage-report <<'EOF'  # <!-- illustrative -->
Include token counts in JSON output so callers can budget without a second call.
EOF
```

Choose the kind by what you observed: **friction** = existing behaviour made real use
slower, harder, unsafe, or incomplete; **wish** = a wanted outcome is missing (state the
need, no solution required); **idea** = a proposed mechanism or experiment (a hypothesis,
not outcome evidence). A problem plus its fix is one friction note, not two. **bug** = wrong
output, a crash, or a contract violation. Text output ends with `id=… delivery=… owner_view=…`
so the note can be followed.

Praise defaults to positive signal and non-actionable `observed` status; friction and bugs
default to negative signal and actionable `open` status. Use `preserve` when a positive property
is important enough to protect with a regression test or design constraint. For feedback about
this skill itself, use the same commands with features such as `record`, `review`, `triage`,
`delivery`, `instrumentation`, `privacy`, or `meta-feedback`.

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
useful fix.

## Rate every capability you used

Claude Code prompts for ratings through hooks (setup in
[`knowledge/automatic-instrumentation.md`](knowledge/automatic-instrumentation.md#harness-hooks)).
Harnesses without hooks (Codex, pi, OpenCode) follow the same protocol from their instruction
file: before ending a session, run `skill-feedback rate CAPABILITY --features F1,F2 --level LEVEL
--what-happened "..."` once for each skill, MCP server (`mcp:<server>`), or wrapped CLI used,
with `--level unknown` when the effect cannot be judged. When the owner states their own
judgement of a capability ("team saved me an hour", "that review was useless"), record it as
`rate ... --source explicit_user` with their words as `--what-happened`; it is reported apart from
your `agent_judgment` ratings. Never relabel your own assessment as theirs.

## Review and close the loop

```bash
skill-feedback review
skill-feedback review --json --kind friction
skill-feedback list debate --json
skill-feedback deliver                  # preview all pending notes
skill-feedback events --skill debate --limit 20
skill-feedback stats --after 2026-07-01T00:00:00Z --group-by skill
skill-feedback triage debate ID --status planned \
  --note "Promoted to task-0042" --task task-0042
```

Statuses are `open`, `observed`, `preserve`, `planned`, `resolved`, `declined`, and
`duplicate`; raw notes are immutable and a status sidecar records dispositions. `stats` uses
invocation starts as the use denominator, never produces a scalar ranking, and reports an
incomplete denominator when inventory or coverage is incomplete; require separate causal evidence
before changing routing policy.

## Data and privacy

Notes live in `<skill-repo>/docs/feedback/YYYY-MM-DD.md`, or in the private outbox under
`$SKILL_FEEDBACK_HOME/note-outbox/` when the source is read-only or unknown; machine events live in
`$SKILL_FEEDBACK_HOME/events.jsonl`. `SKILL_FEEDBACK_HOME` is an explicit override; without it new
installations use the platform-local state directory (on Linux,
`${XDG_STATE_HOME:-~/.local/state}/skill-feedback`). The full data map is in
[`knowledge/privacy-controls.md`](knowledge/privacy-controls.md).

Privacy invariants:

- The event ledger excludes note bodies, prompts, outputs, and command lines by default. It stores
  hashes, local references, structured metadata, and evidence references. Keep tags, evidence
  references, IDs, and backend fields free of secrets and sensitive user content.
- Content capture is fixed off. Automatic collection defaults off and requires both explicit
  retention plus `manifest_opt_in`; each command must also opt in by executing through a
  Feedback-owned adapter. Use `SKILL_FEEDBACK_DISABLE=1` for an environment-scoped global opt-out
  or `SKILL_FEEDBACK_DISABLE_SKILLS=name,...` for selected skills.
- Pattern screening is a limited guardrail: agents decide whether a proper name, project name, or
  combination of harmless-looking details identifies someone, and generalize before recording.
  Manual Markdown edits can only be detected after the write. Likely secrets cannot be acknowledged
  and must be removed or redacted.
- Read-only commands never create the store's lock or state files, change modes, or repair state.
- Telemetry deletion covers the private event ledger; repository notes, Git history, previous
  exports, and backups have separate owner-managed lifecycles.

Privacy controls (`privacy-check`, `export`, `retention`, `collection`, `delete`, `doctor`) are
local and dry-run-first; their commands are in
[`knowledge/privacy-controls.md`](knowledge/privacy-controls.md).

## Knowledge

| Read                                                                                             | When                                                                                                                    |
| ------------------------------------------------------------------------------------------------ | ----------------------------------------------------------------------------------------------------------------------- |
| [`knowledge/review-and-closure.md`](knowledge/review-and-closure.md)                             | Triage, isolated workers (`deliver --from-store`), clustering, batch dispositions, release receipts, digest and lessons |
| [`knowledge/automatic-instrumentation.md`](knowledge/automatic-instrumentation.md)               | Onboarding, adapters, `run`/`start`/`finish`, hooks, features, self-counting, linkage and envelope capture              |
| [`knowledge/inventory-and-read-side-contract.md`](knowledge/inventory-and-read-side-contract.md) | Inventory authority, read-side behavior, locking, statistics and ratings, store layout, `doctor` findings, event paging |
| [`knowledge/privacy-controls.md`](knowledge/privacy-controls.md)                                 | The data map, retention, export, deletion and collection gates                                                          |
| [`knowledge/feedback-v2-contract.md`](knowledge/feedback-v2-contract.md)                         | The versioned event envelope and its semantics                                                                          |
| [`knowledge/capability-scaling.md`](knowledge/capability-scaling.md)                             | Before adding routing, learning or multi-agent policy                                                                   |

The event JSON Schema is
[`assets/schemas/feedback-event.schema.json`](assets/schemas/feedback-event.schema.json); every
event the CLI writes validates against it, and its objects are open so readers ignore unknown keys.

## Routing boundaries

- Route feedback about the user's project code to that project's tracker.
- Store praise only for a specific reusable capability-level lesson.
- Keep private prompts and outputs outside training data.
- If a safe fix is tiny and already in scope, fix it and then record the
  resolution only when the history will be useful.
