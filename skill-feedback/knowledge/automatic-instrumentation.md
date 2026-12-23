# Automatic CLI instrumentation

## Causal path

```text
capability repository owns generated adapter
  -> portable [cli] manifest publishes that ordinary executable
  -> Skill Installer links the public command without Feedback knowledge
  -> public CLI symlink targets the repository adapter
  -> wrapper execs `skill-feedback run`
  -> privacy + global/per-skill opt-out gate
  -> content-free invocation.started append
  -> original target runs with inherited I/O, argv, environment, and cwd
  -> target exit or signal becomes invocation.finished
  -> events become input to date-filtered outcomes and later policy evaluation
```

The adapter does not make event storage part of the skill's domain
implementation. Feedback owns the generated adapter contract and emission
semantics; Installer only links the executable declared by the source.

## Generation and manifest contract

```bash
skill-feedback wrapper software-engineering \
  --feature cli \
  --target skill/scripts/engineering \
  --output skill/scripts/engineering-feedback \
  --apply
```

Commit the adapter and publish it as an ordinary executable:

```toml
[cli]
executables = { engineering = "scripts/engineering-feedback" }
```

The command is dry-run-first and idempotent. It updates only files carrying its
managed marker and refuses unmanaged paths. Targets are stored relative to the
adapter so fresh checkouts can move. `skill-feedback` cannot instrument itself.

Use repeatable `--success-exit-code` for documented nonzero control states. For
example, context-aware codes 10 and 11 mean successful stop/wind-down
decisions; treating them as failures would corrupt downstream evidence.

## Dynamic coverage

```bash
skill-feedback onboard <skill>
skill-feedback onboard --check --json  # <!-- illustrative -->
skill-feedback coverage --json
skill-feedback coverage --check --declared-only  # <!-- illustrative -->
skill-feedback coverage --check  # <!-- illustrative -->
```

Coverage consumes the discovered skills.sh/filesystem inventory on every
process run, so a newly installed or added skill is classified without a
Feedback code change. `SKI_REGISTRY` is an explicit test/operator override only.
Inventory failure is distinct from an empty portfolio and makes both
`coverage --check` and `onboard --check` fail. `--declared-only` verifies every
already-declared CLI crosses a managed adapter. Strict `--check` also fails on
skills with no declared reliable boundary. Those skills must choose a CLI,
MCP/server emission, explicit start/finish, or a future harness activation
callback; they are never silently counted as automatic.

`onboard` uses the same live inventory to explain the next work after skill
creation or installation. It reports adapter readiness and operator privacy
readiness separately. The Feedback skill's routing trigger covers that moment;
Installer remains unaware of Feedback and performs no hidden mutation.

## Privacy and opt-outs

Automatic events require:

1. explicit retention (`--forever` or `--days N`);
2. `skill-feedback collection --manifest-opt-in`; <!-- illustrative -->
3. execution through a generated adapter published by the skill manifest.

Disable globally with `skill-feedback collection --off` or temporarily with <!-- illustrative -->
`SKILL_FEEDBACK_DISABLE=1`. Disable selected skills with
`SKILL_FEEDBACK_DISABLE_SKILLS=name,...`. All disabled paths directly exec the original command.

Events never include command arguments, prompt/output content, environment values, or the working
directory. Session identifiers remain keyed hashes.

## Lifecycle and idempotency

Normal invocations get unique identities and use locked O(1) JSONL appends. A resumable caller may
set `SKILL_FEEDBACK_IDEMPOTENCY_KEY` or pass `--idempotency-key`; start and finish event identifiers
then become deterministic and duplicate retry emissions are suppressed.

Exit zero records `success`; non-zero exit records `failure`; signal termination records
`abandoned`. None of those facts is praise. SIGKILL or host loss can leave only the start event,
which is an explicit incomplete invocation.

## Behavioral boundary

The target inherits stdin, stdout, stderr, argv, environment, and working directory. The runner
returns the same ordinary exit code and re-signals itself when the child dies by signal. The runner
does become the target's parent process, and universal equivalence for process-tree/job-control
behavior is not claimed. Keep a command uninstrumented if it depends on exact parent identity or
unusual process-group semantics. A pseudo-terminal fixture confirms stdin/stdout/stderr remain TTYs
through the wrapper; it does not prove arbitrary terminal job-control behavior.

## System-level review

The implementation was reviewed against:

- boundary values: empty command, invalid manifest references, collection off;
- invalid transitions: finish absent after SIGKILL, duplicate retry events;
- partial completion: interrupted adapter writes, install reconciliation, and wrapper tampering;
- retry/idempotency: stable keys suppress duplicate start and finish;
- concurrency/ordering: ledger and notes use process locks; start precedes target spawn;
- degraded dependencies: telemetry failure fails open to the original target;
- stale state: versioned inventory validation fails closed; `coverage` reports
  direct declared CLIs and missing boundaries when inventory is valid;
- rollback/removal: the installer manages only the public link; repository adapters
  remain source-owned;
- component interaction: the installer never generates adapters or writes events;
  Feedback never edits installer state.

A live macro-level pass found one semantic interaction that syntax and ordinary
exit-preservation tests missed: context-aware uses nonzero codes as successful
control decisions. The adapter contract now records declared expected exits as
success while preserving the exact process code.

## Measured local overhead

On the development VM on 2026-07-29, 50 instrumented `/bin/true` runs averaged `112.1 ms ± 3.6 ms`.
A second 50-run cohort after the ledger had grown by more than 100 events averaged
`112.3 ms ± 5.3 ms` (range `102.5–132.0 ms`). This supports the intended bounded-history property:
ordinary automatic appends do not scan the ledger. Most cost is Python startup plus two durable
locked appends. The overhead is suitable for human-scale skill CLIs, not for tight inner-loop or
latency-sensitive commands; leave those uninstrumented or measure a more appropriate boundary.

Residual unknowns are provider-specific paid/resume identity, interactive TTY job control beyond
basic TTY inheritance, arbitrary descendant signal trees, and harness-specific pure-text activation
hooks. Those require representative external systems rather than more synthetic wrapper logic.

## Generating and verifying an adapter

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

3. Declare nonzero success and control exits; for a multi-command CLI add
   `--feature-from-subcommand` (details below).
4. Commit the adapter beside the skill in its `scripts/` so skills.sh installs it as an ordinary
   executable.
5. Re-run the command without `--apply` and require `status=current`.
6. Test public invocation, privacy-off fallback, expected exits, ordinary failure, and signals in
   proportion to the command's risk.
7. Run the coverage check below and point each `assets/cli.json` command at the adapter, not the
   raw target.

The flag-level details:

- Exit semantics: add repeatable `--success-exit-code N` for nonzero codes that mean success, and
  `--control-exit-code N` for documented control states (parked, timed out): `run`
  records those as outcome `success` with `control_state: true`. Every finish records
  the integer `exit_code`; `stats` reports a per-group `exit_codes` breakdown and
  `failure_excluding_control`. For a multi-command CLI add `--feature-from-subcommand`: the first
  non-flag argument becomes the feature when it is an allowlisted subcommand, else
  `--feature`; no other argument is recorded. The allowlist is frozen into the adapter
  from repeatable `--subcommand NAME`, else `assets/features.json`, else the target's
  `explain --json` `commands`.
- Optional feature CLI: generate its adapter with `wrapper --scope feature`. Coverage reports
  the command's `scope: feature`; when the declared CLI adapters all emit, the skill's status is
  `feature_scope` and `automatic: false`. This can pass the declared CLI check but not the strict
  skill-activation check. Onboard still calls for a verified activation boundary or explicit
  start/finish.
- Relative targets: a relative `--target` is resolved from the directory that contains
  `--output` (the adapter's parent), not cwd.
- Coverage: run `skill-feedback coverage --check --declared-only`. A skill's `assets/cli.json` <!-- illustrative -->
  `commands` are its declared CLI, so point each at the adapter, not the raw target;
  without that file, a Feedback adapter in `scripts/` makes every executable there
  count. Other executables are listed as `undeclared_executables`, never counted.

A hand-written boundary that already routes every call through `skill-feedback run` itself
(for example a router whose feature depends on its arguments) declares that with the line
`# skill-feedback-self-instrumented: v1` in its first 4 KB; coverage counts it as instrumented
and `wrapper --apply` never treats it as a generated adapter.

The adapter must be committed beside the skill in its `scripts/`. skills.sh
places it as an ordinary executable and contains no Feedback-specific policy. For MCP,
text-only, paid, resumable, exact-parent, or unusual process-group capabilities,
select and verify the real emission boundary; classify CLI adapter coverage
only after the public path crosses that boundary.

## Invocation linkage and envelope capture

`skill-feedback run` exports `SKILL_FEEDBACK_INVOCATION_ID` to the wrapped command. After an
unexpected non-zero exit (not a declared success or control exit code) it prints one stderr line with the exact
`skill-feedback friction <skill> --invocation <id> --what-happened ... --fix ...` command; the
line is suppressed when collection is off, `SKILL_FEEDBACK_DISABLE` is set, or the origin is
`test`. `--invocation last` links a note to the skill's newest `run` call, only when it is
within `SKILL_FEEDBACK_LINK_WINDOW_MINUTES` (default 30) and not another session's; the envelope
reports `invocation_attached` or `invocation_last_unavailable`. Linkage is never inferred
without that explicit handle.

`run` and `start` record the skill version from the resolved SKILL.md, as `record` does. When the
skill's `assets/cli.json` declares `"feedback": {"envelope": true}` and stdout is not a terminal,
`run` tees stdout byte for byte and records only `ok`, deduplicated `diagnostics[].code` (at most 32) and `meta.complete`/`data.meta.complete` from the last JSON document in its final 1 MB;
otherwise the child inherits stdout unchanged.
## Explicit start and finish

A wrapper that cannot use `run` joins execution facts to later observations with an explicit pair:

```bash
invocation_id="$(skill-feedback start codex-cli \
  --feature research --model gpt-5.5 --source automation)"

skill-feedback finish codex-cli "$invocation_id" \
  --outcome success --duration-ms 1830 --source automation \
  --evidence test:research-contract
```

Record only backend fields actually known at the boundary. Use null provider and model values for
opaque routers.

## Onboarding a skill

After creating or installing a skill, run `skill-feedback onboard <skill>`. It resolves the skill
from the installed skill directories (skills.sh places skills under each harness's skill folder)
and the writable source artifacts under `SKILLS_HOME/<name>/public`, then returns the current
boundary, operator-policy readiness, exact next actions, verification gates and the integration
level (0-4, as `coverage` reports it). `skill-feedback onboard --check --json` after a batch <!-- illustrative -->
installation returns one machine-readable portfolio receipt. Inventory failure is an explicit
failing gate with an unavailable population. A future skill appears automatically once installed
or present under `SKILLS_HOME`, so Feedback runtime code stays inventory-agnostic. `SKI_REGISTRY`
(and an explicit `SKILL_MANAGER_COMMAND`, for compatibility with an instrumented Manager) is
reserved for explicit test and operator integrations.

## Harness hooks

Claude Code records uses without the agent calling this CLI: merge the `hooks` block of
[`assets/claude-code-hooks.json`](../assets/claude-code-hooks.json) into the harness settings
(through update-config or the dotfiles repo). `skill-feedback hook claude-code EVENT` reads the
hook JSON from stdin and always exits 0 (set `SKILL_FEEDBACK_DEBUG=1` to see errors on stderr).

| Hook event              | What it records or prints                                                                                                                                                                              |
| ----------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `post-tool-use`         | One started plus one finished event for each Skill activation (feature `activation`) and each `mcp__<server>__<tool>` call (capability `mcp:<server>`, feature `<tool>`; an `mcpm_` prefix is dropped) |
| `post-tool-use-failure` | The same pair with outcome `failure`                                                                                                                                                                   |
| `stop`                  | Once per session, every capability used in the session (hook-recorded or `run`-wrapped) that has no `rate` yet                                                                                         |
| `session-start`         | Ratings earlier sessions missed, notes resolved since the last session start for capabilities used, and "N notes closable" when `review --closable` finds any                                          |

Nothing is recorded when collection is off or `SKILL_FEEDBACK_DISABLE` is set; origin `test` uses
are tagged and never prompted for.

Any standalone CLI on PATH records uses like a skill once collection is on: call it as
`skill-feedback run cli:<name> -- /abs/path/<name> ARGS` (or put that line in a small wrapper
script earlier on PATH). Output and exit code pass through byte-identical; `start`/`finish` and
`rate` accept the same `cli:`/`mcp:` ids.

## Features

`skill-feedback features CAPABILITY` lists declared, derived (from the capability's explain
contract) and observed features with uses and `never_used`. A skill declares its features in
`assets/features.json` ([schema](../assets/schemas/features.schema.json)); any other capability
(an `mcp:`, `cli:`, `tool:` or `plugin:` id, also accepted by `rate` and `record`) declares them in
`$SKILL_FEEDBACK_HOME/capabilities/<id, ':' as '--'>.json`. `doctor` flags undeclared features and
ratings that contradict the session's events.

## Self-counting

The `skill-feedback` executable stays self-exempt in automatic coverage, because wrapping it would
recurse. The CLI counts its own uses instead: each command appends one started and finished pair
(feature = the command name, actor `skill-feedback-self`) under the usual gates (collection on, no
`SKILL_FEEDBACK_DISABLE`, not test origin); `SKILL_FEEDBACK_SELF_COUNT=0` turns only this off.
`run` and `hook` are not self-counted (each call already writes events for the capability it
serves); `features skill-feedback` marks them `counted: false` and keeps them out of `never_used`.
