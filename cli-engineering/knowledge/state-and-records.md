---
schema_version: 2
id: cli-engineering-state-and-records
uid: knowledge-cli-engineering-state-and-records
title: "State, config and run records"
role: knowledge
status: current
summary: "Where an agent CLI keeps config, state and run records - env override, XDG directories, marker-file discovery and sealed run directories."
created: 2026-12-15
updated: 2026-12-15
routes: [new-cli, cli-review, state]
---

# State, config and run records

Several agents on one machine read and write the same tool's data. Location and format have to be
predictable without asking anyone.

## Resolution order

For each kind of data, resolve in this order and stop at the first hit:

1. an explicit flag (`--home DIR`), for tests and one-off runs;
2. a tool-specific environment variable (`DEBATE_HOME`, `SKILL_FEEDBACK_HOME`);
3. the XDG base directory for the kind of data;
4. the XDG default when the variable is unset.

| Kind                             | XDG variable      | Default               |
| -------------------------------- | ----------------- | --------------------- |
| user configuration               | `XDG_CONFIG_HOME` | `~/.config/TOOL`      |
| durable data the user would miss | `XDG_DATA_HOME`   | `~/.local/share/TOOL` |
| state: ledgers, receipts, runs   | `XDG_STATE_HOME`  | `~/.local/state/TOOL` |
| regenerable caches               | `XDG_CACHE_HOME`  | `~/.cache/TOOL`       |

Rules:

- **Never write beside the installed copy.** The skill folder is replaced on every sync, and may be
  read-only. That includes `__pycache__`: set `sys.dont_write_bytecode = True` in the launcher or
  point `sys.pycache_prefix` under the cache directory.
- **Never write in `/tmp` for anything that must outlive the run.** Temporary files go through
  `tempfile` and are cleaned up in a `finally`.
- **Version stored data.** Every stored JSON document carries `schema_version`. A reader that
  meets a newer version refuses with exit 3 and says which tool version it needs; an older one is
  migrated by an explicit `doctor --migrate --apply` style verb, never silently on read
  (portfolio ADR 0004).
- Validate containment, permissions and symlinks before writing under a resolved root.

## Project configuration

Project-scoped config is found by walking up from the working directory to a marker file
(`engineering.yaml`, `presentations.toml`, `visuals.toml`). When more than one candidate matches,
list them and exit 2; never pick one silently. Accept `--project-root` to skip the walk.

There is no portfolio-wide profile system to inherit. Presets are per domain (`engineering inspect`
profiles, `debate --panel`); add one only when users repeat the same flag set.

## Run records

A command that does long, expensive or multi-step work records each run under
`STATE/runs/<run-id>/`:

- `run.json`: `schema_version`, tool and version, argv (secrets redacted), start and end times,
  outcome and exit code;
- the inputs' digests, so the run can be compared with a re-run;
- per-step raw and parsed output, so a failure can be diagnosed without re-running and paying again;
- for resumable work, a step cache keyed by input digest.

Run IDs sort by time (a UTC timestamp prefix plus a random suffix). Seal a completed run by
writing a digest manifest last, so a half-written run is distinguishable from a finished one
(software-engineering's `.engineering/runs/<id>/` is sealed this way; debate's runs are resumable
with a per-call cache). Expose them with `runs list` and `runs show ID`, and print the run directory
in the envelope's payload so the caller can find it.
