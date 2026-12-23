"""Preview and revalidate before delegating effects to Vercel skills."""

from datetime import datetime, timezone
import os
from pathlib import Path
import subprocess
import sys

from .artifacts import Refusal, artifact, cruft, digest, file_changes
from .environment import VERCEL_AGENTS, atomic_json, compatible_binding
from .inventory import observe

# One next step per conflict reason; printed beside the conflict (task 0011).
RESOLUTIONS = {
    "baseline-unknown": (
        "no receipt shows which copy was edited; inspect `skill-manager diff <source> "
        "--text`, then rerun with --accept-installed if the source should win"
    ),
    "installed-only": (
        "the installed copy changed after the last sync; copy out anything listed in "
        "installed_only that is worth keeping, then rerun with --accept-installed"
    ),
    "both-changed": (
        "source and installed copy both changed; copy out anything listed in "
        "installed_only that is worth keeping, then rerun with --accept-installed"
    ),
    "native-override": (
        "a harness directory holds an independent copy or a link elsewhere; compare it "
        "with `skill-manager diff <source> --text`, then delete it so the sync can link "
        "the shared placement there"
    ),
    "broken": "a dangling link or unreadable entry; remove or repair it, then rerun",
    "unavailable": "the entry cannot be read; fix its permissions or remove it, then rerun",
    "foreign-identity": (
        "the installed SKILL.md names a different skill; move that directory aside, "
        "it is not this skill's installation"
    ),
    "live-link": (
        "the shared copy is a live link to the source, and another placement needs "
        "updating, which would replace that link with a copy; recreate the missing "
        "placement link by hand, or delete the shared link to switch to a managed copy"
    ),
    "source-cruft": (
        "development byproducts would be copied into every installation; delete them "
        "from the source (they are regenerable), then rerun"
    ),
}


def conflict(path, reason, **extra):
    return {"path": path, "reason": reason, "resolution": RESOLUTIONS[reason], **extra}


def target_observations(env, name):
    return [
        observe(p / name)
        for p in dict.fromkeys(p for paths in env.roots().values() for p in paths)
    ]


def placement_targets(env, name):
    """Resolved real paths of the placements this sync writes.

    A harness root outside those placements may still hold a link into one of
    them; comparing resolved paths is what distinguishes that from an override.
    """
    resolved = set()
    for path in env.placement(name).values():
        try:
            resolved.add(str(Path(path).resolve()))
        except (OSError, RuntimeError):
            continue
    return resolved


def plan(env, source, accept_installed=False):
    src = artifact(source)
    targets = target_observations(env, src["name"])
    state = env.state()
    baseline = state["skills"].get(src["name"])
    if baseline and not compatible_binding(baseline.get("binding"), env.binding()):
        raise Refusal(
            "baseline belongs to a different installation scope or upstream command; "
            "rerun with the --scope, --project-root and --skills-command used for the "
            "original sync, or with the CODEX_HOME/XDG_CONFIG_HOME/CLAUDE_CONFIG_DIR/"
            "PI_CODING_AGENT_DIR values it saw"
        )
    conflicts = []
    comparisons = []
    found_cruft = cruft(src["files"])
    if found_cruft:
        conflicts.append(conflict(src["path"], "source-cruft", files=found_cruft))
    writable = {str(p) for p in env.placement(src["name"]).values()}
    placements = placement_targets(env, src["name"])
    for obs in targets:
        resolved = obs.get("resolved")
        if obs["path"] not in writable:
            if obs["status"] == "absent":
                continue
            # A harness root can hold a link INTO a managed placement, e.g.
            # ~/.codex/skills/X -> ~/.agents/skills/X. Codex, OpenCode and pi read
            # their own directory, so that link is the supported way to expose the
            # shared copy rather than an override of it: it has no independent
            # content, and syncing the placement updates it by construction.
            if obs["status"] == "present" and resolved in placements | {src["path"]}:
                comparisons.append(
                    {
                        "path": obs["path"],
                        "resolved": resolved,
                        "classification": "linked-to-placement"
                        if resolved in placements
                        else "linked-to-source",
                        "changes": [],
                    }
                )
                continue
            conflicts.append(
                conflict(
                    obs["path"],
                    obs["status"]
                    if obs["status"] in ("broken", "unavailable")
                    else "native-override",
                )
            )
            continue
        # An onboarded record (upstream or installed-only) never saw a local
        # source, so it cannot show which side changed: compare as if unknown.
        trusted = baseline and not baseline.get("origin")
        old = baseline.get("targets", {}).get(obs["path"]) if trusted else None
        if obs["status"] == "absent":
            classification = "not-installed"
        elif obs["status"] == "present" and resolved == src["path"]:
            # The install IS the source (a deliberate live link): nothing to copy.
            classification = "linked-to-source"
        elif obs.get("hash") == src["hash"]:
            # Equal content is current whatever an older receipt recorded.
            classification = "identical"
        elif old:
            installed_changed = content_identity(obs) != content_identity(old)
            source_changed = src["hash"] != baseline["source"]["hash"]
            classification = (
                "both-changed"
                if installed_changed and source_changed
                else "installed-only"
                if installed_changed
                else "source-only"
                if source_changed
                else "identical"
            )
        else:
            classification = "baseline-unknown"
        changes = [] if classification == "linked-to-source" else file_changes(src, obs)
        installed_only = [c["path"] for c in changes if c["change"] == "removed"]
        if obs["status"] in ("broken", "unavailable"):
            conflicts.append(conflict(obs["path"], obs["status"]))
        elif obs["status"] == "present" and obs.get("name") != src["name"]:
            conflicts.append(conflict(obs["path"], "foreign-identity"))
        elif (
            classification in ("baseline-unknown", "installed-only", "both-changed")
            and not accept_installed
        ):
            conflicts.append(
                conflict(obs["path"], classification, installed_only=installed_only)
            )
        comparisons.append(
            {
                "path": obs["path"],
                "resolved": resolved,
                "classification": classification,
                "changes": changes,
                "installed_only": installed_only,
            }
        )
    live = [c for c in comparisons if c["path"] in writable and c["classification"] == "linked-to-source"]
    pending = [
        c
        for c in comparisons
        if c["path"] in writable
        and c["classification"] not in ("linked-to-source", "identical")
    ]
    if live and pending:
        # Vercel's add replaces the shared directory, turning a deliberate live
        # link into a frozen copy without saying so.
        conflicts.extend(conflict(c["path"], "live-link") for c in live)
    value = {
        "schema_version": 1,
        "kind": "sync-plan",
        "binding": env.binding(),
        "source": src,
        "targets": targets,
        "baseline_hash": digest(baseline),
        "accept_installed": accept_installed,
        "conflicts": conflicts,
        "comparisons": comparisons,
    }
    value["plan_id"] = digest(value)
    return value


def upstream(env, args):
    invocation = env.command + args
    environment = dict(os.environ, DISABLE_TELEMETRY="1", DO_NOT_TRACK="1")
    # Vercel probes the working directory for project skill roots; a global
    # operation runs from home so a repository's .agents/ cannot capture it.
    cwd = env.home if env.scope == "global" else env.project
    try:
        # stdout/stderr go to stderr to keep --json stdout machine-readable.
        run = subprocess.run(
            invocation,
            cwd=cwd,
            env=environment,
            stdout=sys.stderr,
            stderr=sys.stderr,
            check=False,
        )
    except FileNotFoundError as exc:
        raise Refusal(
            f"upstream executable unavailable: {env.command[0]}; install it first"
        ) from exc
    return {"argv": invocation, "exit_code": run.returncode}


def link_native(env, name, accepted):
    """Leave every installed linked harness resolving to the shared placement.

    Codex, OpenCode and pi read their own directory, so a missing entry there means
    the harness does not see the skill even though the shared copy is current.
    """
    shared = env.shared / name
    results = {}
    for harness, path in env.links(name).items():
        record = {"path": str(path), "target": str(shared)}
        if not env.harness_present(harness):
            results[harness] = {**record, "status": "harness-absent"}
            continue
        try:
            if path.is_symlink() or path.exists():
                ok = path.exists() and str(path.resolve()) in accepted
                results[harness] = {
                    **record,
                    "status": "linked" if ok else "failed",
                    **(
                        {}
                        if ok
                        else {
                            "error": "existing entry does not resolve to the placement"
                        }
                    ),
                }
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            path.symlink_to(shared, target_is_directory=True)
            results[harness] = {**record, "status": "created"}
        except OSError as exc:
            results[harness] = {**record, "status": "failed", "error": str(exc)}
    return results


def apply(env, supplied):
    if supplied.get("kind") != "sync-plan" or supplied.get("schema_version") != 1:
        raise Refusal("expected a version 1 sync plan")
    with env.lock():
        current = plan(
            env, supplied["source"]["path"], supplied.get("accept_installed", False)
        )
        if current != supplied:
            raise Refusal(
                "stale or modified plan; source, installed paths, or baseline changed"
            )
        if current["conflicts"]:
            raise Refusal(
                "plan has unresolved conflicts; each conflict names its resolution",
                conflicts=current["conflicts"],
            )
        src = current["source"]
        state = env.state()
        placements = env.placement(src["name"])
        unchanged = all(
            observe(p).get("hash") == src["hash"] for p in placements.values()
        )
        receipt = {
            "schema_version": 1,
            "kind": "sync-receipt",
            "plan_id": current["plan_id"],
            "time": datetime.now(timezone.utc).isoformat(),
            "source": {k: v for k, v in src.items() if k != "files"},
            "binding": env.binding(),
            "status": "in-progress",
            "upstream": None,
        }
        atomic_json(env.state_dir / "last-operation.json", receipt)
        if not unchanged:
            flags = ["--global"] if env.scope == "global" else []
            receipt["upstream"] = upstream(
                env,
                [
                    "add",
                    src["path"],
                    *flags,
                    "--skill",
                    src["name"],
                    "--agent",
                    *VERCEL_AGENTS,
                    "-y",
                ],
            )
        verified = {h: observe(p) for h, p in placements.items()}
        receipt["targets"] = {
            h: {
                "path": o["path"],
                "status": "verified" if o.get("hash") == src["hash"] else "failed",
                "hash": o.get("hash"),
            }
            for h, o in verified.items()
        }
        placed = all(
            v["status"] == "verified" for v in receipt["targets"].values()
        ) and (receipt["upstream"] is None or receipt["upstream"]["exit_code"] == 0)
        if placed:
            accepted = placement_targets(env, src["name"]) | {src["path"]}
            receipt["links"] = link_native(env, src["name"], accepted)
        else:
            # Never point harness links at a placement that failed to appear.
            receipt["links"] = {
                h: {"path": str(p), "status": "skipped"}
                for h, p in env.links(src["name"]).items()
            }
        source_stable = artifact(src["path"])["hash"] == src["hash"]
        success = (
            source_stable
            and placed
            and all(v["status"] != "failed" for v in receipt["links"].values())
        )
        receipt["status"] = (
            ("unchanged" if unchanged else "applied") if success else "partial"
        )
        receipt["source_stable"] = source_stable
        if success:
            state["skills"][src["name"]] = {
                "source": src,
                "binding": env.binding(),
                "targets": {o["path"]: o for o in verified.values()},
                "receipt": current["plan_id"],
            }
            env.save(state)
        atomic_json(env.state_dir / "last-operation.json", receipt)
        return receipt


def adopt(env, source):
    """Record a receipt for an install whose content already equals the source.

    Never copies: it refuses unless every placement is identical or a link to the
    source. Missing native harness links are created as in any sync.
    """
    current = plan(env, source)
    pending = [
        c["path"]
        for c in current["comparisons"]
        if c["classification"]
        not in ("identical", "linked-to-source", "linked-to-placement")
    ]
    if current["conflicts"] or pending:
        raise Refusal(
            "adopt records only an install identical to the source; differing paths: "
            + ", ".join(pending or [c["path"] for c in current["conflicts"]])
            + "; use `skill-manager diff` and `sync` instead"
        )
    return apply(env, current)


def content_identity(observation):
    # Parsed name/version can change with the reader; the content cannot.
    return {k: observation.get(k) for k in ("status", "link", "resolved", "hash")}


def removal_agents(env, name, accepted):
    """Universal agents safe to name in an upstream remove, and what keeps the copy.

    Vercel keeps the shared copy while any other detected agent's install path
    exists, and a universal agent's install path IS the shared copy, so one
    detected universal agent (``~/.gemini`` alone makes gemini-cli one) keeps it
    forever. Naming those agents too lets the copy go; but a global remove also
    deletes each named agent's own directory entry, so an agent is named only when
    that entry is absent or is this installation.
    """
    named, kept_by = [], []
    for agent, directory in env.universal_dirs().items():
        if agent in VERCEL_AGENTS:
            continue
        entry = Path(directory) / name
        if Path(directory) == env.shared or not (entry.exists() or entry.is_symlink()):
            named.append(agent)
        elif entry.exists() and str(entry.resolve()) in accepted:
            named.append(agent)
        else:
            kept_by.append(str(entry))
    return named, kept_by


def remove(env, name, do_apply=False):
    state = env.state()
    previous = state["skills"].get(name)
    if not previous or not compatible_binding(previous.get("binding"), env.binding()):
        raise Refusal("removal requires a Manager receipt for this scope")
    current = target_observations(env, name)
    owned = previous["targets"]
    placements = placement_targets(env, name)
    links = []
    for obs in current:
        if obs["status"] == "absent":
            continue
        if obs["path"] in owned:
            if content_identity(obs) != content_identity(owned[obs["path"]]):
                raise Refusal(
                    f"{obs['path']} changed since the last sync; preserve it and inspect"
                )
            continue
        # A harness link into the placement is the documented exposure, not a
        # foreign install; it is removed with the placement it points to.
        if (
            obs["link"]
            and obs["status"] == "present"
            and obs.get("resolved") in placements
        ):
            links.append(obs["path"])
            continue
        raise Refusal(
            f"{obs['path']} is not owned by this install; preserve it and inspect"
        )
    if any(x.get("skill") == name for x in state["launchers"].values()):
        raise Refusal(
            "remove this skill's owned PATH launchers first: "
            "skill-manager cli <installed-artifact> --remove --apply"
        )
    extra_agents, kept_by = removal_agents(env, name, placements)
    result = {
        "kind": "remove-plan",
        "name": name,
        "targets": current,
        "links": links,
        "upstream_agents": [*VERCEL_AGENTS, *extra_agents],
        "status": "planned",
    }
    if kept_by:
        # Not refused: the harness copies still go; the shared one stays, and says why.
        result["shared_copy_kept_by"] = kept_by
    if (previous.get("origin") or {}).get("kind") == "installed-only":
        result["warning"] = f"{name} has no source anywhere; removal deletes its only copy"
    if not do_apply:
        return result
    with env.lock():
        if (
            target_observations(env, name) != current
            or env.state() != state
            or removal_agents(env, name, placements) != (extra_agents, kept_by)
        ):
            raise Refusal("removal state changed; retry the preview")
        # Unlink our harness links first: Vercel keeps the shared copy while any
        # other detected agent's directory still holds the skill, and pi's
        # directory (.pi/skills) is one it checks.
        unlinked = []
        for path in map(Path, links):
            if path.is_symlink():
                unlinked.append((path, os.readlink(path)))
                path.unlink()
        flags = ["--global"] if env.scope == "global" else []
        try:
            run = upstream(
                env, ["remove", name, *flags, "--agent", *result["upstream_agents"], "-y"]
            )
        except BaseException:
            for path, target in unlinked:
                if not (path.exists() or path.is_symlink()):
                    path.symlink_to(target)
            raise
        after = target_observations(env, name)
        remaining = [o["path"] for o in after if o["status"] != "absent"]
        result.update(
            kind="remove-receipt",
            upstream=run,
            targets=after,
            status="removed" if run["exit_code"] == 0 and not remaining else "partial",
        )
        if remaining:
            result["remaining"] = remaining
            result["resolution"] = (
                "Vercel keeps the shared copy while another agent it detects still "
                "holds the skill; check `npx skills list -g`, and delete what no "
                "harness on this machine reads. A re-sync restores the harness links."
            )
        if result["status"] == "removed":
            del state["skills"][name]
            env.save(state)
        atomic_json(env.state_dir / "last-operation.json", result)
        return result
