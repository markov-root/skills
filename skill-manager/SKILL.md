---
name: skill-manager
description: >-
  Inspect installed skills across Claude Code, Codex, OpenCode, and pi; compare
  source artifacts with installed copies; sync reviewed development changes through
  Vercel skills and link every harness directory to the shared copy; find outdated
  installs; onboard, adopt, or remove installs; and manage optional owned PATH
  launchers. Use for skill installation state, stale copies, post-development sync,
  uninstallation, command exposure, and installation health. MCP server
  provisioning belongs to MCPM and install-mcp.
license: Apache-2.0
compatibility: >-
  Python 3.11+ on POSIX. Inventory and diff use only the standard library.
  Placement requires Node 20+ and npx; the default adapter pins Vercel skills 1.5.23.
  An uncached upstream invocation needs network access. PATH exposure is optional.
metadata:
  version: "0.5.0"
---

# Skill manager

Make installed skill state visible and bring reviewed source changes into the installed copies.
Each skill keeps its own runtime and portable invocation. Vercel skills owns placement; MCPM owns
MCP servers.

## Invocation

Resolve `<skill-root>` from the directory containing this loaded `SKILL.md`, following symlinks to
the artifact when needed. It is a placeholder for the location the harness supplies, not a fixed
install directory or the shell's working directory. If that location is unavailable, use the
harness's skill location metadata or ask for it rather than guessing a home-directory path.

Prefer the `skill-manager` PATH command after checking once per session that it targets this
artifact: use `command -v`, then inspect the resolved symlink or launcher target and runner against
`assets/cli.json`. A matching name or version alone is not enough. If the command is absent, points
elsewhere or cannot be verified, run the bundled script, quoting the root so paths with spaces work
and keeping the caller's working directory:

```sh
python3 "<skill-root>/scripts/skill-manager" list
python3 "<skill-root>/scripts/skill-manager" outdated
python3 "<skill-root>/scripts/skill-manager" diff <artifact-directory>
python3 "<skill-root>/scripts/skill-manager" onboard --search <source-root>
```

Every command accepts `--json`, `--scope {global,project}`, `--project-root` and `--state-dir`;
`--help` lists the rest. PATH installation and skill-manager itself are optional for every other
skill.

## Commands

| Command | Use it to | Writes |
| --- | --- | --- |
| `list` | One row per skill: versions, state, harness columns (`--verbose` adds paths) | nothing |
| `outdated` | Skills whose source differs, each with the command that resolves it | nothing |
| `doctor` | Installations, source drift, owned launchers and the last operation | nothing |
| `commands` | What PATH selects for every declared command | nothing |
| `diff SOURCE` | Compare an artifact with its installed copies, including same-version edits | nothing |
| `sync SOURCE` | Preview a sync; `--apply` places it and links Codex, OpenCode and pi | with `--apply` |
| `adopt SOURCE` | Record an install already identical to its source, without copying | receipt only |
| `onboard` | Register installs the Manager does not track (`--search` roots for sources) | with `--apply` |
| `finish SOURCE` | Validate, sync and smoke in one step | with `--apply` |
| `cli SOURCE` | Preview or apply PATH launchers for declared commands | with `--apply` |
| `remove NAME` | Preview removal of an unchanged managed install and its harness links | with `--apply` |

SOURCE is an artifact directory holding `SKILL.md`, a skill workspace (its single `public/` or
`<name>/` artifact is used), or a bare skill name. A bare name resolves to the tracked source, or to
the hub copy for `cli`. The resolved path is printed on stderr. An ambiguous or unknown name is
refused with the candidate paths. A refused apply prints each conflict with its files and fix.

<!-- illustrative --> Mutating forms need the user's authorization: `skill-manager sync --plan <plan.json> --apply`
applies a reviewed plan; `skill-manager cli <installed-artifact> --remove --apply` removes owned launchers.

## Routing

- Scope, statuses, exit codes, conflict reasons and their resolutions, `--accept-installed`,
  `adopt`, `onboard` and removal: [installation contract](knowledge/installation-contract.md).
- Finishing development (`finish`, validation and installed smoke): [development
  workflow](knowledge/development-workflow.md).
- PATH launchers, ownership and adopting existing symlinks: [PATH contract](knowledge/path-contract.md).
- The pinned upstream adapter and re-verification triggers: [sources](references/SOURCES.md).

`--accept-installed` deletes the files listed in `installed_only`: copy out anything worth keeping
first, and use it only once that resolution is authorized. A path observation does not prove a
running harness has reloaded its skills. For a remote source, obtain a reviewed local artifact with
Vercel skills first; the Manager does not resolve remote releases or publish anything.

## Report

Report the selected source, affected harness paths, content differences, apply result and the
checks actually performed. Keep unavailable provenance and runtime checks explicit. Feedback
onboarding is optional: if `skill-feedback` is available, use its `onboard` command and privacy
policy.
