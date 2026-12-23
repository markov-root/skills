# Changelog

## 0.25.0 — 2026-12-19

- Writers resolve feedback paths from the current worktree, never the main checkout (task 0099).
- Qualified cross-project and portfolio task references report their own state; done foreign tasks appear in closable without a false receipt (0098).
- Closure follows digest-verified free-text and archived fork tasks (0095); release-doc receipts can resolve doc-only notes (0096).
- `wrapper --scope feature` records feature-scoped adapters without claiming the skill is instrumented; review explains sidecar/ledger integrity conflicts.

## 0.24.0 — 2026-12-17

- SKILL.md is now a router; detailed recipes moved into knowledge/ (instrumentation, read side, review and closure, privacy) without duplication (task 0094 AC-5).
- The smoke manifest covers the write path in isolated scratch homes (note, run, doctor, review); smoke.sh is a thin entry point over it (task 0094 AC-2).

## 0.23.1 — 2026-12-15

- Examples that are discovery-only, state-dependent or that write real config are marked illustrative; dev gains a smoke manifest (53 cases), lanes with injected-failure meta-tests, and the omnibus test module split by contract (task: 0094).

## 0.23.0 — 2026-12-15

- `--outbox` on recording commands and `where` (or `SKILL_FEEDBACK_NOTE_TARGET=outbox`) never writes into a repository: notes go to the outbox for a later `deliver`; `where --json` reports `target_reason`; the default is unchanged (task: 0027).
- `doctor` reads a persisted, prefix-verified ledger projection: 2.58 s to 1.18 s warm on a 64.6k-event ledger, output byte-identical; deleted on every ledger rewrite; `SKILL_FEEDBACK_CACHE=0` turns it off (task: 0073).

## 0.22.0 — 2026-12-15

- Internal: `cmd_usage.py` splits into `usage_run`, `usage_onboard` and `usage_reports`, and the `run` shim imports `usage_run` directly (module import 65.6 ms to 58.0 ms) (task: 0089).
- Internal: `read_model.py` becomes a facade over `read_body`, `read_delivery`, `read_entries`, `read_tasks` and `read_inspect`, with tighter trust-boundary tests; no read module imports a storage write helper (task: 0090).
- Internal: `cmd_admin.py` splits into `admin_doctor` and `admin_lifecycle`; the session-migration write helper left the read layer. CLI, envelopes and doctor output byte-identical (task: 0091).

## 0.21.0 — 2026-12-15

- `SKILL.md` is a router: review, triage, delivery, cluster, batch and release workflows moved to `knowledge/review-and-closure.md`; instrumentation and read-side detail moved to their knowledge files (task: 0086).
- The standalone `scripts/skill_feedback_stats.py` debug helper is removed; `read_stats.py` is the one stats engine (task: 0086).
- Internal: each command family registers its own parser specs (`cli_options.py` holds the shared options); `cmd_notes.py` splits into record, evidence, review and delivery modules. CLI inventory byte-identical (tasks: 0087, 0088).

## 0.20.0 — 2026-12-15

- `list --body ID` is the canonical flag and `--text ID` its alias; `explain --json` gives every flag an `aliases` list (task: 0093).
- One `--fields` contract, published once under `explain --json` `conventions`; `--fields` without `--json` is now a usage error (exit 2) on `review` and `stats`, and `stats --fields` always keeps `version` (task: 0093).
- `doctor` reports a hand-edited closure status once (`sidecar_status_unbacked`) instead of also raising `status_integrity_conflict` for the same note and field (task: 0093).
- Plugin, MCP and CLI capabilities report `home_state: no_canonical_home` in `where`, `onboard` (now exit 0 instead of 3) and `doctor` `note_storage.no_canonical_home` (task: 0093).
- `coverage` takes declared commands from `assets/cli.json` `commands`; other executables are listed as `undeclared_executables` and not counted; same-name executables no longer overwrite each other; human output names the commands bypassing Feedback (task: 0015).
- Install smoke checks only the fixture's invocation pair; skill-feedback's own self-counted calls (task 0082) made it see three pairs and fail the install verify.

## 0.19.0 — 2026-12-14

- Faster hot path: the launcher caches bytecode under `${XDG_CACHE_HOME:-~/.cache}/skill-feedback/pycache` instead of recompiling every call, and model records load lazily; `run` overhead 146 ms → 81 ms (task: 0073).
- `doctor` caches line validation, secret screening, clean note texts and derived features, keyed by content digests and code hashes; output is byte-identical with caches on, off or cold; `doctor --json` 4.48 s → 2.28 s on a 63k-event store; `SKILL_FEEDBACK_CACHE=0` turns caches off (task: 0073).

## 0.18.0 — 2026-12-14

- The event schema matches the CLI's own validator: all 13 event types, model enums, open objects except the three exact sets; every CLI-written event validates (the old schema rejected 3,050 real ledger events) (task: 0074).
- One capability and feature pattern (`model.py`) and one feedback-home resolver (`storage.resolve_feedback_home`); empty `SKILL_FEEDBACK_HOME` or `XDG_STATE_HOME` now count as unset (task: 0074).
- Readers accept a privacy-review acknowledgement with extra payload keys; writers still emit the exact set (task: 0074).
- Schema `$id`s move off `home.lab` to `https://github.com/markov-root/skills/schemas/skill-feedback/` (task: 0078).
- `wrapper --target` help names the base directory, and the not-a-file error shows the given and resolved paths (task: 0080).

## 0.17.0 — 2026-12-14

- Isolated workers: `SKILL_FEEDBACK_WORKER=1` with a scratch `SKILL_FEEDBACK_HOME` keeps every note pending in the scratch outbox; `deliver --from-store PATH [--apply]` verifies each scratch note against its scratch ledger, imports notes and events once (dedup by entry hash and event id, conflicts block the skill), records content-free provenance, then delivers normally (task: 0076).
- `where` resolves outbox-only skills; `list --json` reports `open` with the same definition as `review --open`; `gate` with no flags uses the newest release; `cluster --group N` selects one listed group; `record`/`triage --upstream` store a privacy-screened `links.upstream` (task: 0092).

## 0.16.0 — 2026-12-14

- Batch triage reports exactly what happened: per-item `written` / `ok (dry-run, not written)` / `unchanged`, a summary line, a read-back check that exits 1 if anything was not stored as reported, and errors that name `receipt_id` (task: 0079).
- Re-applying an identical disposition is a no-op; rejected items are listed one per line (task: 0079).
- `planned` notes may be re-linked to another task or moved to `observed` / `declined` with a rationale; `resolved` still always needs a receipt (task: 0077).
- `review --open` and `cluster` count `open` and `planned` separately; `cluster --ids a,b,c` drafts one group from chosen notes; output into a closed pipe exits 141 without a traceback (task: 0077).

## 0.15.0 — 2026-12-14

- `run` records the target's `exit_code` on every finish (signals as negative numbers); the event schema gains optional `exit_code` and `control_state` (task: 0081).
- `run --control-exit-code N` and `wrapper --control-exit-code N` declare control states (for example timed out or parked): recorded as success with `control_state: true`, never as failure (task: 0081).
- `stats` adds an `exit_codes` block per group (recorded, not recorded, control exits, failures excluding control, counts by code) (task: 0081).

## 0.14.0 — 2026-12-14

- `wrapper --feature-from-subcommand [--subcommand NAME…]` generates adapters that record the invoked subcommand as the feature when it is on an allowlist captured at generation time (explicit names, `assets/features.json`, or the target's `explain --json`); any other argument never reaches the ledger (task: 0082).
- The CLI counts its own uses (one started and finished pair per call, appended directly, never through `run`), so `features skill-feedback` shows real use; `run` and `hook` are marked not self-counted; `SKILL_FEEDBACK_SELF_COUNT=0` turns only self-counting off (task: 0082).

## 0.13.0 — 2026-12-14

- `stats` (all `--by` views) and `digest` report ratings per `--source` (`ratings.by_source`) and withhold the blended median when sources differ (task: 0085).
- Agent and automated praise recorded before 2026-11-21 (ADR 0023) is left out of default aggregates, counted under `excluded.legacy_praise`, and restored with `--include-legacy-praise`; praise from the user is always kept (task: 0085).
- The Stop-hook prompt says to record the owner's own judgement with `rate --source explicit_user` (task: 0085).

## 0.12.0 — 2026-12-14

- `review --closable [SKILL]` lists notes whose linked task is done but which are still open, planned or fix_candidate, each with the exact `verify` → `triage` closing steps (or marked placeholders and a reason when no test or release can be named); the session-start hook adds one "N notes closable" line when N > 0 (task: 0083).
- Task links resolve `task-NNNN-*.md` names and finished tasks kept in a `done/` subfolder, so their notes no longer read `not_found` (task: 0077).

## 0.11.2 — 2026-11-22

- `rate --features` accepts every manifest feature name (dots and underscores, such as `talk.list`), so the Stop hook's suggested command runs as printed.
- The Stop hook suggests only names `rate` accepts, falling back to `activation` when a run target or recorded `--feature` is not a feature name.
- MCP tool features keep their underscores (`browser_take_screenshot`), so they match manifest entries; earlier events keep their hyphenated names.

## 0.11.1 — 2026-11-22

- The launcher never writes bytecode, so running an installed copy no longer leaves `__pycache__` in it. (task: 0056)

## 0.11.0 — 2026-11-22

- `record --from FILE` and `triage SKILL --from FILE [--dry-run]` validate a whole JSON batch before writing any item. (task: 0065)
- `verify --release X --test ID` records a release-tied receipt, and `gate SKILL --since DATE|--release X` exits 5 while a release window still has open notes. (task: 0066)
- Notes, `run` and `start` capture the skill version and copy kind automatically, plus harness, model and sandbox when the environment states them. (task: 0067)
- `closeout` reports observed and declined dispositions separately. (task: 0068)
- `run` writes the started event without fsync and loads only what it needs, cutting per-call overhead by 15-30%. (task: 0034)
- `run` exports `SKILL_FEEDBACK_INVOCATION_ID`, `--invocation last` links a note to the latest same-session call, and `stats` reports per-feature health. (task: 0038)
- An unexpected failure of a wrapped command prints the exact friction command to record it. (task: 0040)
- Add `features CAPABILITY`, feature declarations in `assets/features.json` with features derived from a capability's explain contract, and capability ids (`mcp:`, `cli:`, `tool:`, `plugin:`) for notes and ratings. (task: 0058)
- `onboard` and `coverage` report integration levels 0-4, `run` records the diagnostic codes of a declared JSON envelope, and doctor flags ratings that contradict the session's events. (task: 0064)
- Doctor findings share one typed shape, doctor exits 5 on errors, and `doctor --acknowledge` records reviewed historic findings so the store can reach green. (task: 0045)
- `doctor --json` and `events --json` default to bounded summaries with `--detail`, continuation offsets and `--fields`. (task: 0049)
- `--feature` filters `events`, `delete`, `export` and `stats`. (task: 0033)
- One portable lock layer, a concise `store_unwritable` error for read-only stores, readers that skip unknown event types, and doctor runtime and store reports. (task: 0027)
- Inventory scans once per process and resolves duplicate declarations deterministically. (task: 0019)
- Add `skill-feedback hook claude-code ...` and `assets/claude-code-hooks.json` to record skill and MCP uses and ask once per session for missing ratings. (task: 0059)
- Standalone CLIs and MCP servers record uses under capability ids. (task: 0061)
- `stats --by capability|feature|version` reports rating distributions and median levels, and `digest --since DATE` summarises a window. (task: 0060)
- `lesson new` and `lessons` record lessons linked to observations and a commit, with their measured effect. (task: 0062)
- Appended note files end with one newline, `--source agent` means `agent_judgment`, and wrapper targets and `test:` evidence no longer depend on the working directory. (task: 0070)
- Help explains when to use friction, wish or idea, and recording prints where the owner reviews the note. (task: 0026)
- Refresh the dated OpenRouter routing claims in the capability-scaling knowledge. (task: 0071)
- The skill declares its own features so their use is measured. (task: 0072)

## 0.10.0 — 2026-11-21

- `list` and `review` show for every note its linked task, that task's status, and whether the note was acted upon, and `review` adds per-skill follow-through counts; ledger-verified notes no longer lose their task links. (task: 0036)
- Add `cluster SKILL|--all`, which deterministically groups open notes and with `--draft-tasks --apply` writes proposed task drafts that cite the note ids. (task: 0036)
- Add `review SKILL --open --text`, which shows open notes grouped and privacy-screened, each body rendered through a sandboxed isolation provider. (task: 0041)
- Events record their `origin` (interactive, test, scheduled, automation); `stats` and `events` exclude test traffic unless `--include-test` is given; Claude Code sessions and harnesses are now detected. (task: 0037)
- Notes resolve to a skill's source workspace even when its artifact uses a deviating folder layout, and plugin skills record to the pending outbox. (task: 0069)
- A failed ledger append rolls back the note it belonged to, so recording never leaves an orphan note. (task: 0046)
- A filesystem failure is reported as a typed `io_error` instead of a traceback. (task: 0046)
- The CLI handlers and read model are split into modules of under 1,400 lines each with a locked import graph. (task: 0054)

## 0.9.0 — 2026-11-21

- One command table drives dispatch, `--help`, `help`, and `explain [COMMAND] --json`, and an unknown first word close to a command exits 6 with candidates instead of recording a note. (task: 0042)
- Every `--json` output, errors included, carries the additive envelope `cli`, `ok`, `command`, `exit_code`, `diagnostics`, `next`, and exit codes now separate usage (2), not found (3), privacy review (4), integrity (5), and unknown command (6). (task: 0043)
- Options may sit anywhere around the note, and `idea`, `wish`, and `bug` join `praise` and `friction` as shortcuts. (task: 0031)
- `run --help` documents the run boundary's options before requiring `--`. (task: 0032)
- `run` reports a missing or non-executable target as exit 127 or 126 without a traceback, and `finish` refuses unknown invocation ids (unless `--allow-unknown`) and is idempotent. (task: 0047)
- `--help` and SKILL.md list every command, guarded by a test. (task: 0051)
- Add `rate` (nine named utility levels per capability per session), `scale`, `preserve`, structured fields (`--what-happened`, `--fix`, `--property`, `--guard`, `--outcome-wanted`, `--beneficiary`), and a linter that refuses formulaic structured notes and warns on legacy ones. (task: 0057)
- Allow a note to move from open to observed for every kind, and back to open on recurrence. (task: 0068)

## 0.8.5 — 2026-11-21

- The qualitative privacy screen now passes forms that name no one. These are a bare `~/` path, a version-labelled quad, a `.local` file name, a `git@host:owner/repo` remote and a `--flag:`. Each finding now carries a 1-based `column` beside `line`, and messages read `kind at line:column L:C`. The review-binding hash is unchanged. (task: 0048)

## 0.8.4 — 2026-11-21

- review and doctor read the event ledger once per call instead of once per skill, and doctor parses each skill's notes once; on an 8.7k-event ledger review drops from 9.2 s to 1.1 s and doctor from 12.3 s to 1.4 s, with byte-identical output. (task: 0044)

## 0.8.3 — 2026-11-21

- Coverage accepts a self-instrumented boundary marked `# skill-feedback-self-instrumented: v1`. (task: 0030)

## 0.8.2 — 2026-11-21

- Append ledger events without parsing and validating the whole ledger, so instrumented calls no longer slow as the ledger grows. (task: 0029)

## 0.8.1 — 2026-09-06

- Declare the optional skill-feedback PATH command for Manager ownership and document verified PATH preference with a location-independent bundled fallback.

## 0.8.0 — 2026-08-25

- Add `decision.logged` and `decision.outcome` records that freeze policy context before a choice and attach the observed result later without backfilling. (task: 0025)
- Add `readiness`, which reports gates for decision logging, assignment overlap, and outcome coverage and links an owned, budgeted acquisition task when a gate is insufficient. (task: 0025)
- Add `evaluate --as-of`, which writes an immutable versioned manifest with a stable ledger digest so pinned manifests are never silently overwritten. (task: 0025)
- Force abstention and prediction-audit output when propensity, overlap, outcome, temporal, integrity, or censoring conditions are unsupported, and emit causal claims only when the predeclared estimator passes. (task: 0025)
- Add frozen task-specific decision profiles with hard constraints, a primary rule, secondary thresholds, Pareto and sensitivity reporting, and a named human tie-break in place of universal weighted scores. (task: 0025)
- Reconcile retention and integrity with content-free tombstones that mark post-deletion censoring, invalidate affected evaluation populations, and exclude origin-conflicted or unverified records. (task: 0025)
- Add maintainer-authorized pilot records and seeded dry-runs that verify mechanics without counting as evidence. (task: 0025)
- Emit owned acquisition plans for the blocked 0007 label corpus and 0008 decision-overlap evidence, which authorize acquisition work only. (task: 0025)

## 0.7.0 — 2026-08-22

- Resolve each `--evidence` reference at record time into a content-free typed receipt (`test:`, `invocation:`, `commit:`; `task:`/`user:` conservative; untyped is unverified) without storing artifact bytes. (task: 0024)
- Stratify `stats` by evidence source with a versioned eligibility matrix so `agent_judgment` and `automation` stay raw-only and never score, keeping raw and eligible counts distinct. (task: 0024)
- Add `privacy_missingness`, which reports per task-class label coverage and abstains on under-covered strata instead of borrowing from better-observed ones. (task: 0024)
- Bind `verify` receipts to the artifact via `check_digest` and `artifact_binding` (`bound`/`unbound`/`conflicting`), add `closeout.verified_and_bound_outflow`, and treat binding as advisory since the verifier never executes the check. (task: 0024)

## 0.6.0 — 2026-08-22

- Add content-free `activation.receipt` and `activation.closeout` events that record every skill consultation, including pure-text ones. (task: 0023)
- Link an observation to an invocation only when `--invocation` resolves to exactly one `invocation.started`, leaving absent, invalid, or ambiguous handles unlinked with a diagnostic. (task: 0023)
- Report `capability_executions`, `decision_episodes`, and `executions_per_episode` in `stats` and never treat process outcomes as task reward. (task: 0023)
- Suppress per-use rates and cross-skill ordering unless a group meets the versioned coverage policy, with `stats --allow-partial-descriptive` emitting a labelled `non_comparable` view. (task: 0023)
- Add `observation_link_rate`, a `capture_mechanisms` stratum, and top-level `activation_receipts` completion and dropout by harness and closeout. (task: 0023)

## 0.5.0 — 2026-08-16

- Breaking: a receipt now authorizes only its matching transition (`resolved` and `reopen` need a `resolution` receipt, `preserve` a `preservation` receipt), and a wrong-purpose receipt is refused like a missing one. (task: 0028)
- Breaking: refuse `resolved` to `open` through `triage` so reopening must go through `reopen` with a recurrence and a superseding receipt. (task: 0028)
- Count only closures backed by a verified receipt in `verified_outflow`, surface legacy prose-only resolves as `population.legacy_unverified_outflow`, and count a verified `preserve` as outflow. (task: 0028)
- Resolve a verifier check only to an existing regular file other than the receipt itself, and return a typed `invalid verification receipt` (exit 1) for an unreadable receipt instead of a traceback. (task: 0028)
- Make `doctor` flag any feedback whose `.status.json` asserts a closed or verified state that the ledger does not back. (task: 0028)

## 0.4.0 — 2026-08-16

- Breaking: `triage --status resolved` requires a passing verification receipt via `--receipt-id`, and illegal transitions are rejected atomically with no event or projection written. (task: 0022)
- Add `verify <skill> <id> --receipt PATH`, which validates a typed receipt and records `verification.recorded` without executing the declared check. (task: 0022)
- Add `reopen`, which returns a verified item to `open` with a recorded recurrence and the superseded receipt preserved. (task: 0022)
- Add `closeout --skill`, which reports inflow, verified outflow, verified-close and reopen rates, oldest-open age, and time-to-verification. (task: 0022)
- Breaking: replace the `preserved_with_test` guard in `stats` with `declared_with_test` and `verified_with_test`. (task: 0022)
- Dedupe a keyed `triage --idempotency-key` transition to exactly one ledger event under concurrent resolution. (task: 0022)

## 0.3.0 — 2026-08-15

- Breaking: `list` and `review` emit a body-free metadata view, with note bodies reachable only through an explicit `--body`/`--text` opaque handle redeemed by a sandboxed inspection provider. (task: 0021)
- Breaking: privacy review is a sealed `privacy.review.acknowledged` event requiring a one-use operator capability, and `--privacy-reviewed` no longer attests review. (task: 0021)
- Treat the append-only ledger as the sole authority, with any divergence in Markdown headers or sidecars reported as a blocking `doctor` conflict. (task: 0021)
- Make `deliver` promote only origin-verified, preauthorized bytes after a fresh privacy re-screen and block tampered, missing, or duplicate-origin records. (task: 0021)
- Make `retention --apply` emit a content-free `observation.tombstoned` event instead of silently truncating the ledger. (task: 0021)
- Split the executable into a stdlib-only `skill_feedback/` package behind a thin shim with an AST-enforced import boundary. (task: 0021)

## 0.2.0 — 2026-08-02

- Remove retired adapter-publishing guidance because adapters are now committed beside the skill in `scripts/` and installed by skills.sh as ordinary executables.

## 0.1.1 — 2026-08-02

- Resolve skill inventory from installed skills.sh directories or `SKILLS_HOME/<name>/public` instead of the retired Skill Manager, honoring a Manager only when `SKILL_MANAGER_COMMAND` is set. (task: 0018)

## 0.1.0 — 2026-08-02

- Relocate into the canonical Skills monorepo B-workspace layout with no behavior change.
