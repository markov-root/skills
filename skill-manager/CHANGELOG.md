# Changelog

## 0.5.0 — 2026-12-18

- SOURCE accepts a bare skill name or workspace directory and resolves it to the artifact, the tracked source, then the hub copy; ambiguous names are refused with candidates (task 0015).
- A refused apply prints each conflict's reason, files and fix, and `--json` includes `conflicts` (task 0016).

## 0.4.0 — 2026-12-15

- `SKILL.md` is a router; usage prints `skill-manager` instead of `_entry.py`; the stale `README.md` is removed (tasks: 0017, 0018).

## 0.3.1 — 2026-12-14

- The skill-feedback adapter records the invoked subcommand as the usage feature (allowlisted names only; any other argument never reaches the ledger), regenerated with skill-feedback 0.14.0 (skill-feedback task 0082).

## 0.3.0 — 2026-11-22

- Add `onboard` to register installed skills the Manager does not track: adopt or install from a source found under `--search`, record Vercel-installed remote skills with their lock entry (`upstream`), and record sourceless installs as `installed-only`; `outdated`, `list`, and `doctor` report those origins without treating them as stale. (task: 0014)

## 0.2.0 — 2026-11-22

- Observe pi as a fourth harness and, after every sync or adopt, link Codex, OpenCode, and pi to the shared copy, naming each in the receipt's `links`. (task: 0009)
- Classify an install that is a link to the selected source as `linked-to-source`, and equal content as `identical` even against an older receipt. (task: 0010)
- Attach a `resolution` to every conflict and print it, and list `installed_only` files that `--accept-installed` would delete; `doctor` names the command for each stale or conflicting skill. (task: 0011)
- Add `outdated`, `commands`, and `adopt`; `list` is one compact row per skill with versions, state, and a pi column (`--verbose` keeps the path detail); `diff` prints a copy shared through a link once. (task: 0012)
- `remove` now works with harness links into the shared copy and deletes them, and reports which paths upstream kept. (task: 0013)
- Refuse development caches in a source (`source-cruft`), accept paths that merely contain a `dev` directory, accept a quoted version with a trailing comment, report the real `--version`, run global upstream operations from home, refuse a launcher `--bin-dir` outside PATH, and report malformed input or defects as `status: error` (exit 4) instead of a refusal. (task: 0013)
- Conflict reason `native override exists outside Vercel placement; reconcile it explicitly` is now `native-override`, and a foreign SKILL.md name is `foreign-identity`.
- Refuse (`live-link`) a sync that would replace a shared copy linked to its source with a frozen copy; harness links are created only after the placement verifies, and `remove` restores them if the upstream cannot run. (task: 0013)
- Contract change: malformed input and Manager defects now exit 4 (`status: error`) instead of 3; `installed_version` is always a string or null, with the full set in `installed_versions`.

## 0.1.2 — 2026-09-19

- Stop refusing a sync when a harness root holds a symlink into a managed placement. Codex and
  OpenCode read only their own skills directory, so `~/.codex/skills/<name>` → `~/.agents/skills/<name>`
  is the supported way to expose the shared copy, not an override of it. Such a link is now reported
  as `linked-to-placement` instead of blocking the plan; an independent copy, or a link resolving
  anywhere else, still conflicts. (task: 0008)

## 0.1.1 — 2026-09-06

- Prefer a verified PATH launcher; resolve portable fallback scripts from the loaded SKILL.md location without assuming an installation directory.


## 0.1.0 — 2026-09-06

- Add cross-harness filesystem inventory, content diffs and reviewed local sync.
- Delegate folder placement and managed removal to Vercel skills.
- Add optional declared PATH launchers, ownership checks and development finish.
