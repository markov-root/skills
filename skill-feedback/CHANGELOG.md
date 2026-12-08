# Changelog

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
