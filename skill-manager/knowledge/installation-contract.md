# Installation contract

The command envelope has `schema_version: 1`, `command`, and command-specific
fields. Exit 0 means a clean observation, ready plan, or verified operation;
1 means differences (`diff`) or health/apply/check failures; 2 is argparse usage;
3 means conflict, stale evidence, malformed input, or unavailable prerequisite;
4 (`status: error`) means a malformed plan file or a Manager defect rather than a
policy refusal (0.1.2 reported these as 3); a symlink loop is still a refusal (3); 130 means interrupted. Read `status` as well as the exit code.
`outdated` exits 1 when any managed skill differs from its source.

Global scope is the default. `--scope project --project-root PATH` uses the
project's discovery roots. Global observation covers `.agents/skills`, Claude's
native skill root, Codex's native skill root including `.system`, OpenCode's
native skill root, and pi's (`$PI_CODING_AGENT_DIR/skills`, default
`~/.pi/agent/skills`). Environment overrides for their documented configuration
locations are respected. Project observation covers `.agents/skills` and each
harness's native project directory (`.pi/skills` for pi). Vercel places the
shared copy and Claude's link; Codex, OpenCode, and pi read their own directory,
so after every successful sync or adopt the Manager leaves each of them holding a
link to the shared placement. It creates a missing link, accepts one that already
resolves there, and reports `harness-absent` (not a failure) when the harness's
configuration directory does not exist. Links are made only after the placement is
verified; after a failed placement they are `skipped`, so a retry starts clean. The
receipt's `links` map names each.

`list` shows one row per skill with installed and source versions, a state
(`current`, `stale`, `conflict`, `unmanaged`, or `DIVERGENT`), and one column per
harness; `--verbose` adds every observed path and hash. `outdated` lists managed
skills whose source differs, each with the command that resolves it.

`present` means a readable artifact at an observed path. `absent`, `broken`,
`unavailable`, and `ambiguous` remain distinct observations. Two independent
copies exposed to one harness are ambiguous even when equal. Manager does not
guess precedence. User-installed plugins and remote/platform-hosted skills outside
these filesystem roots are outside coverage. Bundled system skills are observed
separately and never adopted for sync/removal by discovery alone.

Identity accepts a scalar top-level YAML name and a scalar metadata.version.
Unsupported name syntax is reported rather than evaluated. This is a bounded
identity reader, not a YAML or Agent Skills validator. Missing versions remain
unknown. Complete file manifests contain SHA-256 hashes, sizes and permission
bits. Nested links are observed without traversal and rejected in source artifacts.
VCS and Python bytecode caches excluded by the pinned upstream installer are
excluded consistently. Other generated files remain significant; keep runtime
state outside installable artifacts. Development byproducts the installer would
copy (`.ruff_cache`, `.pytest_cache`, `.mypy_cache`, `.tox`, `.nox`, `.venv`,
`node_modules`, `.ipynb_checkpoints`, `.DS_Store`, stray `*.pyc`/`*.pyo`) are a
`source-cruft` conflict. A path is refused as a development tree only when it lies
under a skill workspace's `dev/` directory (one with a sibling holding SKILL.md). Binary changes are metadata-only in diffs.

Manager retains only its own baselines and launcher ownership. Global state lives
under `$XDG_STATE_HOME/skill-manager/v1` or `~/.local/state/skill-manager/v1`; project
state is `.skill-manager/v1` in the project. `--state-dir` explicitly overrides it.
The versioned directory keeps retired Manager state untouched. State records local source paths and file manifests, so keep it private. Read-only
commands do not initialize state. Apply uses an exclusive POSIX advisory lock,
atomic state writes, and an operation receipt. A lock coordinates Manager processes
using that same state directory; it cannot lock editors or upstream invocations
outside Manager. Source/target fingerprints are checked before and after effects.

`sync` accepts an exact local artifact and delegates to a pinned
`npx --yes skills@1.5.23 add` with telemetry disabled and explicit targets. A
global operation runs the upstream from the home directory, so a repository's own
`.agents/` cannot capture it. The
`--skills-command` JSON argv override supports an already installed CLI for
offline/cached use. It is trusted operator configuration, executed without a shell.
Changing scope or adapter invalidates existing plans/baseline bindings. Manager
does not install missing system prerequisites.

Each placement comparison is classified `not-installed`, `linked-to-source` (the
install is a link to the selected source), `identical` (equal content, whatever an
older receipt recorded), `source-only`, `installed-only`, `both-changed`, or
`baseline-unknown`; a harness link into the placement is `linked-to-placement`.
`installed_only` lists files present only in the installed copy, which
`--accept-installed` would delete: copy out anything worth keeping first. Every
conflict carries a `resolution`:

| Reason | Resolution |
| --- | --- |
| `baseline-unknown` | Inspect `diff --text`; rerun with `--accept-installed` if the source should win. |
| `installed-only`, `both-changed` | Copy out what `installed_only` lists if worth keeping, then `--accept-installed`. |
| `native-override` | Compare the harness-directory copy, delete it; the sync then links the placement there. |
| `broken`, `unavailable` | Remove or repair the dangling or unreadable entry. |
| `foreign-identity` | Move aside a directory whose SKILL.md names another skill. |
| `source-cruft` | Delete the listed byproducts from the source. |
| `live-link` | The shared copy links to the source and another placement needs updating, which would replace the link with a copy: recreate the missing placement link by hand, or delete the shared link to switch to a managed copy. |

`adopt <source>` records a receipt for an install already identical to (or linked
to) the source without copying, and refuses otherwise.

`onboard [NAME|SOURCE ...] [--search DIR ...] [--apply]` registers installs without a
receipt (default: every one). For each it looks for a source given as a path, then
under each search root as `<name>/public`, `<name>/<name>`, or `<name>`. A local
source is adopted when the install equals it, installed when absent, and reported
as `review` with its conflicts when they differ. With no local source, Vercel's
lock entry (`$XDG_STATE_HOME/skills/.skill-lock.json` or `~/.agents/.skill-lock.json`;
`skills-lock.json` in project scope) records the skill as `upstream` with its source,
commit, and path; otherwise it is `installed-only`. Either way the installed copy is
its own baseline, so `outdated` reports `upstream` or `no-source` (no action needed)
until that copy changes (`changed`). A local source found first takes precedence over
a lock entry, which keeps a local fork from being treated as its upstream. A shared
placement that is itself a link to a source artifact is adopted as that local source.
An onboarded record never saw a local source, so a later `sync` or `onboard <source>`
adopts an identical source (dropping the origin) but treats a differing one as
`baseline-unknown`: replacing what may be the only copy needs `--accept-installed`.
Removal of an `installed-only` record warns that it deletes the only copy. A missing
`--search` root is refused; an install with an independent copy in a harness directory,
a broken placement, or a source naming another skill is `blocked`; an install held only
in Claude's directory is recorded without harness links. Exit 3 means something needs
review, 1 means an apply failed.

Plans contain exact content manifests and intended paths. They do not contain
file bodies. Apply re-derives the whole plan and rejects stale or altered input.
Installed modifications and missing baselines require reviewed resolution; repair
native overrides outside Vercel's placement separately. Applying identical content
skips Vercel and records verified baseline adoption. Repeating sync is a verified
no-op. No operation claims cross-tool atomicity or automatic rollback.

Removal delegates to Vercel only for unchanged installations covered by a Manager
receipt. Harness links into the placement are part of the installation: they are
listed in the preview and deleted once removal leaves them dangling. It preserves
unknown/modified paths and refuses while owned launchers remain. Vercel keeps the
shared copy while any other agent it detects still holds the skill, and a detected
"universal" agent (one reading `.agents/skills`, such as gemini-cli whenever
`~/.gemini` exists) always does. Removal therefore also names those agents
(`upstream_agents`), except one whose own global directory holds an entry that is
not this installation: Vercel would delete that entry, so the preview lists it in
`shared_copy_kept_by` and the result is `partial` with the `remaining` paths. Public release/export and MCP configuration never occur as a side effect.
