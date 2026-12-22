# Changelog

## 0.3.1 — 2026-12-22

- smoke-manifest check accepts an empty manifest for a guidance-only skill with no assets/cli.json, and still rejects a broken declaration (task 0010).

## 0.3.0 — 2026-12-18

- `cli.json` gains an optional `entry_points` map for hooks and other non-PATH entry points; smoke cases can target one and pass `stdin`; skill-manager writes no launcher for them (task 0009).
- `commands` recognises positional choices; R4 reads `bare_form` from `explain --json`; `smoke-manifest check --run --envelope` warns on `--json` cases without an envelope (tasks 0002-0004).

## 0.2.0 — 2026-12-17

- Smoke manifests can cover a write path in isolation: per-case scratch directory (`{scratch}`), `env` (null unsets), seeded `files`, `setup` steps, and `expect.files_exist`/`files_absent`; backward compatible (task 0008).

## 0.1.1 — 2026-12-15

- Unit tests assert a minimum portfolio `cli.json` count instead of a fixed one; `dev/tests/lanes.json` with unit and smoke lanes (task: 0007).

## 0.1.0 — 2026-12-15

- New skill: agent-CLI house-style knowledge (grammar, envelope v1, exit codes and control states, explain/doctor, preview-by-default, idempotency, XDG state, run records, Feedback instrumentation, tool-backed skills), moved from software-engineering's `agent-skills.md` and the CLI survey (portfolio ADR 0008). (task: 0083)
- Publish JSON Schemas for `assets/cli.json`, the R3 smoke manifest and the portfolio `--json` envelope. (task: 0083)
- Add the `cli-engineering` CLI: `validate`, `lint`, `commands`, `smoke-manifest generate|check`, `explain`, `doctor`, behind a skill-feedback adapter. (task: 0083)
