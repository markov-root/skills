# Inventory and read-side contract

This document defines how Skill Feedback discovers capabilities, reports
coverage, locates state, and behaves in read-only execution environments.

## Inventory authority

```text
installed skill dirs + SKILLS_HOME/<name>/public artifacts
  -> Feedback filesystem inventory (SKILL.md name discovery)
  -> coverage + onboard + source resolution
  -> stats coverage snapshot
```

Normal execution never invokes an external manager or scans a presumed Skill
Manager checkout registry. Discovery reads each harness skill directory (Claude,
Agent Skills, Codex and `.system`) plus writable source artifacts under
`SKILLS_HOME/<name>/public`. `SKI_REGISTRY` is an explicit test/operator
override; an explicit `SKILL_MANAGER_COMMAND` is honoured only when set, for
compatibility with an instrumented manager. Inventory is ready only when its
discovered source is valid and contains at least one capability.

`coverage --check` and `onboard --check` fail for unavailable inventory.
Human-readable notes remain discoverable through installed harness roots and
the private outbox even when inventory is unavailable.

## Read-side behavior

`list`, `review`, `events`, `stats`, `privacy-check`, and `doctor` do not create
lock files, directories, or change permissions while reading. When an existing
private lock is present and readable, a reader opens it without write access and
takes a shared `flock`. A legacy store without a usable lock is read best-effort
and validated; the next writer creates or repairs the lock before mutation.

Permission repair is explicit through `doctor --fix-permissions`. A plain
doctor invocation reports any mode that differs from the required `0700`
directory or `0600` file contract but does not repair it.

Writers use exclusive private locks and atomic replacement where a complete
artifact must become visible at once. In particular, the session HMAC key is
written to a private temporary file, flushed, and atomically published while
holding a dedicated key lock. No process can observe the key filename before
all 32 bytes are durable.

Privacy migration uses the portfolio-private notes lock. It does not leave a
`.feedback.lock` artifact in capability repositories.

## State-root resolution

`SKILL_FEEDBACK_HOME` always wins. Without it:

1. an existing legacy local store is retained in place so an upgrade never
   strands events or the session key;
2. new Linux installations use
   `${XDG_STATE_HOME:-~/.local/state}/skill-feedback`;
3. macOS uses `~/Library/Application Support/Skill Feedback`;
4. Windows uses `%LOCALAPPDATA%\Skill Feedback`.

Moving an existing legacy store is an explicit future migration, not an
automatic side effect.

## Statistics

Every stats response includes:

- inventory readiness, source, contract version, and count;
- strict portfolio and declared-CLI completeness;
- coverage counts and a per-skill status map;
- a coverage state beside each result group.

When inventory or automatic coverage is incomplete, the limitations list says
that usage denominators are incomplete. Rates remain descriptive and cannot be
used as causal rankings.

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

Ratings (ADR 0023): `stats --by capability|feature|version` adds rating counts per level and the
median level (never a mean; `unknown` kept apart, superseded ratings dropped), never-used declared
features, and the newest two rated versions side by side. Ratings are also split per `--source`
(`ratings.by_source`); when sources differ, the blended median is withheld. `stats` and `digest`
leave out agent and automated praise recorded before 2026-11-21 (before ratings existed; praise
from the user is kept), count it under `excluded.legacy_praise`, and restore it with
`--include-legacy-praise`.

## Store layout, failures, and doctor

Content-free caches (digests of already-checked ledger lines and note texts, derived
feature lists) live in `$SKILL_FEEDBACK_HOME/cache/`. So does doctor's ledger projection
(`ledger-projection.json`): reduced ledger events for a SHA-256-verified prefix of
`events.jsonl`, so doctor parses only appended lines. It holds ledger metadata, never note
text, and any ledger rewrite (delete, retention) deletes it. Safe to delete; they never
change output. `SKILL_FEEDBACK_CACHE=0` turns them off. The launcher caches bytecode in
`${XDG_CACHE_HOME:-~/.cache}/skill-feedback/pycache`, never in the installed copy.

If the store is not writable (a read-only or sandboxed
filesystem), writes stop with a `store_unwritable` error that records nothing;
point `SKILL_FEEDBACK_HOME` at a writable directory or grant write access. The
CLI never changes the mode of a store path it does not own.

Notes for a skill that exists only as an installed copy land in that copy and
are lost on reinstall; `where --json` reports `upgrade_durable: false` for them,
so deliver or collect them before upgrading.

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
