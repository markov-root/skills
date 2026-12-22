---
schema_version: 2
id: cli-engineering-cli-json-contract
uid: knowledge-cli-engineering-cli-json-contract
title: "`assets/cli.json` and the smoke manifest"
role: knowledge
status: current
summary: "The assets/cli.json declaration and schema, launchers, runners, components, compat entries and the R3 smoke manifest with isolated scratch cases."
created: 2026-12-15
updated: 2026-12-18
routes: [new-cli, cli-review, cli-json, release]
---

# `assets/cli.json` and the smoke manifest

`assets/cli.json` declares a skill's launchable commands. skill-manager reads it to write PATH
launchers, skill-feedback reads it to find what to instrument, `SKILL.md` uses it to verify that a
PATH binary points at this artifact, and the hygiene checks (R1, R2, C5) read it. The schema is
[`assets/schemas/cli.schema.json`](../assets/schemas/cli.schema.json) (JSON Schema 2020-12);
`cli-engineering validate` applies it plus the file-system checks a schema cannot express.

## Shape

```json
{
  "schema_version": 1,
  "commands": {
    "tool": { "runner": "exec", "path": "scripts/tool" }
  },
  "feedback": { "envelope": true },
  "components": {
    "dmlib": {
      "commands": ["dm"],
      "version_source": "scripts/dmlib/__init__.py"
    }
  },
  "compat": [
    {
      "surface": "tool old-verb",
      "replaced_by": "tool new-verb",
      "remove_when": "zero callers in the recorded rg sweep",
      "owner": "tool maintainers"
    }
  ]
}
```

| Key                 | Required | Meaning                                                                                        |
| ------------------- | -------- | ---------------------------------------------------------------------------------------------- |
| `schema_version`    | yes      | `1`.                                                                                           |
| `commands`          | yes      | Binary name → `{runner, path, args?}`. The `path` is the command's **target**.                 |
| `commands.*.runner` | yes      | `exec` (target is executable, mode 755), `python3`, `bash`, or `uv` (`uv run --script`).       |
| `commands.*.path`   | yes      | Relative path under `scripts/`, no `..`. Must exist; an `exec` target must be executable.      |
| `commands.*.args`   | no       | Extra fixed arguments after the target.                                                        |
| `entry_points`      | no       | Non-PATH executables (hooks) → `{kind, runner, path, args?}`; see below.                       |
| `feedback.envelope` | no       | `true` when every `--json` output is envelope v1 (see `instrumentation`).                      |
| `components`        | no       | Bundled components with their own version namespace (hygiene R1): commands + `version_source`. |
| `compat`            | no       | Compatibility shims and aliases with `remove_when` and `owner` (hygiene C5).                   |

**Command objects are closed** (`runner`, `path`, `args` only). skill-manager refuses any other key
in a command object, so per-command metadata such as a version source or a removal trigger lives in
the top-level `components` and `compat` maps instead. A skill with no CLI ships no `cli.json` (R2).

### Entry points: hooks and other non-PATH executables

Every `commands` entry becomes a PATH launcher. An executable that a harness runs by absolute path,
such as a Claude Code `statusLine` hook, belongs under `entry_points` instead, so it is declared
and smoke-tested without appearing on PATH:

```json
{
  "schema_version": 1,
  "commands": { "budget": { "runner": "exec", "path": "scripts/budget" } },
  "entry_points": {
    "statusline-capture": {
      "kind": "hook",
      "runner": "exec",
      "path": "scripts/statusline-capture"
    }
  }
}
```

- Entry objects are closed: `kind` (today only `hook`), `runner`, `path` and `args`, with the same
  meaning and the same `validate` checks as a command (target exists under `scripts/`, `exec`
  targets executable). A name may not also be a command name.
- skill-manager writes launchers from `commands` only, so an entry point never reaches PATH.
- `lint` and `commands` never probe an entry point; only smoke cases run one. Hygiene R2 validates
  entry points and R3 requires a real smoke case for each, which can feed a hook its payload
  through `stdin` (below).

## Launchers and runners

Prefer, in order: a stdlib Python launcher (`runner: exec`, shebang `#!/usr/bin/env python3`); a
PEP 723 script run by `uv run --script` with an adjacent `.lock`; a plain shim. The launcher:

- resolves its own location through symlinks, so a PATH symlink or a copied install both work;
- checks the interpreter version and exits 127 with a one-line fix when it is too old;
- never writes bytecode into the artifact (see `state-and-records`).

With Feedback instrumentation, the declared target is the generated adapter and the launcher moves
to `scripts/internal/` (see `instrumentation`).

## The smoke manifest (hygiene R3)

`dev/tests/smoke-manifest.json` maps every declared command to at least one case that runs the
**installed** target from a fresh working directory with a timeout and asserts the outcome of a
real operation. Its schema is
[`assets/schemas/smoke-manifest.schema.json`](../assets/schemas/smoke-manifest.schema.json).

```json
{
  "schema_version": 1,
  "cases": [
    {
      "id": "validate-own-declaration",
      "command": "tool",
      "argv": ["validate", "--json"],
      "timeout_seconds": 30,
      "network": false,
      "expect": { "exit_code": 0, "json": { "ok": true } },
      "covers": ["validate", "--json"]
    }
  ]
}
```

- `argv` must do something real; a case that only passes `--help`, `--version` or `explain` does
  not count as coverage.
- `{artifact}` in an argv item is replaced by the artifact path, so a case can point the tool at
  its own files without hard-coding a location.
- `covers` lists the documented commands and options the case exercises. Hygiene R4 compares this
  list (plus the argv) with what `SKILL.md`, `knowledge/` and `references/` show; anything shown but
  not covered must be marked `<!-- illustrative -->`.
- `prerequisites` names binaries the case needs; a missing one is reported as unavailable, not as a
  failure.

### Covering a write path in isolation

Every case runs in its own fresh scratch directory: it is the working directory of each step, it
is substituted for `{scratch}`, and it is deleted after the case, pass or fail. Nothing carries
over between cases. Without further fields a case still inherits the caller's environment
(including `HOME`) with `SKILL_FEEDBACK_DISABLE=1` set, so a positive write would land in the real
store. To prove a write path on the installed copy, redirect the state into the scratch:

```json
{
  "id": "note-written-and-read-back",
  "command": "tool",
  "env": {
    "HOME": "{scratch}",
    "TOOL_STATE": "{scratch}/state",
    "TOOL_REGISTRY": null
  },
  "files": { "skills/fixture/SKILL.md": "---\nname: fixture\n---\n" },
  "setup": [["note", "fixture", "--text", "smoke note"]],
  "argv": ["list", "fixture", "--json"],
  "timeout_seconds": 60,
  "expect": {
    "exit_code": 0,
    "json": { "count": 1 },
    "files_exist": ["state/events.jsonl"],
    "files_absent": ["state/*.tmp"]
  }
}
```

- `env` is applied last, on top of the inherited environment and the runner's
  `SKILL_FEEDBACK_DISABLE=1`; `{scratch}` and `{artifact}` expand in its values, and `null` removes
  a variable. A case that sets `SKILL_FEEDBACK_DISABLE` to `null` to observe recording must also
  point the tool's state directory into `{scratch}`.
- `files` seeds text files under `{scratch}` (relative paths only) before anything runs.
- `stdin` is text fed to the asserted run (a hook's JSON payload; `{scratch}` and `{artifact}`
  expand). Without it, and for setup steps, stdin is empty. A case's `command` may name a declared
  command or a declared entry point.
- `setup` lists argv vectors for the **same declared command**, run in order with the case's
  environment and timeout; each must exit 0, or the case fails naming the step and the asserted
  command is not run. Setup cannot run other binaries: the checker runs only operations a
  skill declared in its own manifest.
- `expect.files_exist` and `expect.files_absent` are glob patterns relative to `{scratch}`, checked
  after the asserted command.

`cli-engineering smoke-manifest generate SKILL` drafts cases for uncovered commands (preview;
`--apply` writes), `smoke-manifest check SKILL` verifies coverage statically, and `--run` executes
the cases against the artifact. `--run --envelope` also warns `envelope_keys_missing` for each
case that passes `--json` but prints no envelope v1 object, which `lint` cannot see because it
calls only `explain --json`. `cli-engineering commands TARGET` produces the parser-derived
command and option list used for the coverage comparison; a positional argument's choices are
listed as `choices` (entries with `kind: choice`), not as subcommands. When `--documented` compares
the docs with the parser, a CLI whose `explain --json` declares a `bare_form` (for example
`"tool SKILL NOTE  (same as: record SKILL NOTE)"`, or `{"verb": "record"}`) has a non-verb first
word read as that verb's positional instead of an unknown verb.

## Versioning the declaration

Adding a command, a component or a compat entry is compatible. Renaming or removing a declared
command is a breaking change to the skill (MAJOR, or a called-out break before 1.0) and should go
through a `compat` entry for at least one release.
