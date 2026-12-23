"""One CLI registry; human output and a versioned JSON envelope."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from .artifacts import Refusal, artifact, identity
from .environment import HARNESSES, Environment, atomic_json
from .inventory import compact, inventory
from .inventory import observe
from .launchers import cli_apply, cli_plan, command_inventory, health
from .onboard import onboard
from .sync import adopt, apply, plan, remove

# Drift states that need no action: no local source exists to compare against.
SETTLED = {"current", "upstream", "no-source"}

COMMANDS = {
    "list": "Show installed skills, versions, source state and harness exposure",
    "outdated": "List managed skills whose source differs from the installed copy",
    "diff": "Compare an exact source artifact with installed copies",
    "sync": "Preview or apply a source-to-install synchronization",
    "adopt": "Record a receipt for an install already identical to its source",
    "onboard": "Register installed skills the Manager does not track yet (preview; --apply)",
    "doctor": "Report observed installation and owned PATH health",
    "commands": "Show declared skill commands and what PATH selects for each",
    "cli": "Preview or apply declared optional PATH launchers",
    "remove": "Preview or remove unchanged managed installations",
    "finish": "Validate, plan/sync, and run an installed-artifact smoke command",
}
HARNESS_LABELS = {
    "claude-code": "Claude",
    "codex": "Codex",
    "opencode": "OpenCode",
    "pi": "Pi",
}
STATUS_LABELS = {
    "present": "ok",
    "absent": "-",
    "broken": "BROKEN",
    "ambiguous": "AMBIG",
}


def release():
    try:
        return identity(Path(__file__).resolve().parents[2])["version"] or "unknown"
    except (OSError, ValueError):
        return "unknown"


def parser():
    root = argparse.ArgumentParser(prog="skill-manager", description=__doc__)
    root.add_argument(
        "--version", action="version", version=f"skill-manager {release()}"
    )
    commands = root.add_subparsers(dest="command", required=True)
    for name, help_text in COMMANDS.items():
        p = commands.add_parser(name, help=help_text)
        p.add_argument("--json", action="store_true")
        p.add_argument("--scope", choices=["global", "project"], default="global")
        p.add_argument("--project-root", type=Path, default=Path.cwd())
        p.add_argument("--state-dir", type=Path)
        p.add_argument(
            "--skills-command",
            help="JSON argv for the upstream CLI; default pins skills@1.5.23",
        )
        if name == "onboard":
            p.add_argument(
                "targets",
                nargs="*",
                help="skill names or source artifact directories; default: every unmanaged install",
            )
            p.add_argument(
                "--search",
                action="append",
                default=[],
                type=Path,
                help="directory holding <name>/public, <name>/<name> or <name> sources (repeatable)",
            )
            p.add_argument("--apply", action="store_true", help="perform the plan")
        if name in ("list", "doctor", "remove", "outdated", "commands"):
            p.add_argument("name", nargs=None if name == "remove" else "?")
        if name in ("diff", "sync", "finish", "cli", "adopt"):
            p.add_argument("source", type=Path, nargs="?" if name == "sync" else None)
        if name == "list":
            p.add_argument(
                "--verbose", action="store_true", help="also print every observed path"
            )
        if name in ("sync", "finish", "cli", "remove"):
            p.add_argument(
                "--apply", action="store_true", help="perform the reviewed operation"
            )
        if name in ("diff", "sync", "finish"):
            p.add_argument(
                "--accept-installed",
                action="store_true",
                help="explicitly replace differing installed files after reviewing them",
            )
        if name == "diff":
            p.add_argument(
                "--text",
                action="store_true",
                help="include bounded unified diffs for UTF-8 text files",
            )
        if name in ("sync", "finish"):
            p.add_argument(
                "--plan",
                type=Path,
                help="write preview here, or read it with sync --apply",
            )
        if name == "cli":
            p.add_argument("--bin-dir", type=Path, default=Path.home() / ".local/bin")
            p.add_argument(
                "--adopt-existing",
                action="store_true",
                help="adopt an exact target symlink or the exact legacy portfolio uv wrapper",
            )
            p.add_argument("--remove", action="store_true")
        if name == "finish":
            p.add_argument(
                "--validate-command",
                required=True,
                help="JSON argv; {source} expands to artifact path",
            )
            p.add_argument(
                "--smoke-command",
                required=True,
                help="JSON argv; {installed} expands to installed artifact",
            )
    return root


def argv_command(encoded, replacements):
    argv = json.loads(encoded)
    if (
        not isinstance(argv, list)
        or not argv
        or not all(isinstance(s, str) for s in argv)
    ):
        raise Refusal("check command must be a nonempty JSON argv")
    return [replace_tokens(s, replacements) for s in argv]


def replace_tokens(text, replacements):
    for token, value in replacements.items():
        text = text.replace("{" + token + "}", str(value))
    return text


def finish(env, args):
    src = artifact(args.source)
    validation = argv_command(args.validate_command, {"source": src["path"]})
    checked = subprocess.run(
        validation, stdout=sys.stderr, stderr=sys.stderr, check=False
    )
    if checked.returncode:
        return {
            "status": "failed",
            "validation": checked.returncode,
            "sync": "not-run",
            "smoke": "not-run",
        }, 1
    if artifact(args.source)["hash"] != src["hash"]:
        raise Refusal(
            "validation changed the source artifact; review and validate it again"
        )
    current = plan(env, args.source, args.accept_installed)
    if args.plan:
        atomic_json(args.plan, current)
    if not args.apply:
        return {
            "status": "planned",
            "validation": 0,
            "plan": current,
            "smoke": "not-run",
        }, 3 if current["conflicts"] else 0
    synced = apply(env, current)
    if synced["status"] == "partial":
        return {
            "status": "partial",
            "validation": 0,
            "sync": synced,
            "smoke": "not-run",
        }, 1
    installed = env.shared / src["name"]
    smoke = argv_command(args.smoke_command, {"installed": installed})
    result = subprocess.run(
        smoke,
        env=dict(os.environ, INSTALL_DIR=str(installed), SKILL_NAME=src["name"]),
        stdout=sys.stderr,
        stderr=sys.stderr,
        check=False,
    )
    installed_stable = artifact(installed)["hash"] == src["hash"]
    paths = [p for p in health(env) if p["skill"] == src["name"]]
    success = (
        result.returncode == 0
        and installed_stable
        and all(p["status"] == "healthy" for p in paths)
    )
    return {
        "status": "passed" if success else "failed",
        "validation": 0,
        "sync": synced,
        "smoke": result.returncode,
        "path_health": paths,
        "installed_stable_after_smoke": installed_stable,
        "feedback": "optional: run skill-feedback onboard " + src["name"],
        "session_reload": "not verified; restart or reload the harness as required",
    }, 0 if success else 1


def origin_drift(env, name, record):
    """State of a skill recorded without a local source (upstream or installed-only)."""
    origin = record["origin"]
    observed = [observe(p) for p in env.placement(name).values()]
    present = [o for o in observed if o["status"] == "present"]
    versions = sorted({o.get("version") or "unknown" for o in present})
    changed = not present or any(o["hash"] != record["source"]["hash"] for o in present)
    if changed:
        status = "changed"
        step = "the only installed copy changed since onboarding; inspect it with `skill-manager list --verbose`"
    elif origin["kind"] == "upstream":
        status = "upstream"
        step = (
            f"from {origin.get('source', 'a remote source')}; `npx skills check` reports "
            "upstream updates (never update a local fork this way)"
        )
    else:
        status = "no-source"
        step = (
            "give it a source, then `skill-manager onboard <source> --apply` "
            "(adopts an identical copy; a differing one is listed for review)"
        )
    return {
        "name": name,
        "status": status,
        "origin": origin,
        "source": record["source"]["path"],
        "source_version": record["source"].get("version"),
        "installed_version": versions[0] if len(versions) == 1 else None,
        "installed_versions": versions,
        "next": step,
    }


def drift(env, name, record):
    """Source state of one managed skill, with the command that resolves it."""
    if record.get("origin"):
        return origin_drift(env, name, record)
    source = record["source"]["path"]
    try:
        current = plan(env, source)
    except (OSError, ValueError, RuntimeError) as exc:
        return {
            "name": name,
            "status": "unavailable: " + str(exc),
            "source": source,
            "next": "restore the source, or `skill-manager remove " + name + "`",
        }
    if current["conflicts"]:
        status, step = "conflict", f"skill-manager diff {source} --text"
    elif any(c["changes"] for c in current["comparisons"]):
        status, step = "stale", f"skill-manager sync {source} --apply"
    else:
        status, step = "current", None
    installed = sorted(
        {c.get("version") or "unknown" for c in current["targets"] if c["status"] == "present"}
    )
    return {
        "name": name,
        "status": status,
        "source": source,
        "source_version": current["source"]["version"],
        "installed_version": installed[0] if len(installed) == 1 else None,
        "installed_versions": installed,
        "next": step,
    }


def drifts(env, name=None):
    return [
        drift(env, skill, record)
        for skill, record in sorted(env.state()["skills"].items())
        if name in (None, skill)
    ]


def installed_roots(result):
    """Installed artifact directory per skill, preferring the shared placement."""
    roots = {}
    for obs in result["observations"]:
        if obs["status"] == "present" and obs.get("category") == "user":
            name = obs.get("name")
            if name and (name not in roots or "/.agents/" in obs["path"]):
                roots[name] = obs["resolved"]
    return roots


def resolve_source(env, value, installed=False):
    """Resolve a skill name or workspace directory to its artifact (task 0015).

    An artifact directory (holding SKILL.md) is used as given. A workspace directory resolves to
    its single ``public/`` or ``<name>/`` artifact. A bare name resolves to the hub copy for verbs
    that act on the installed copy, else to the one source the Manager's receipts track. Anything
    else is refused with the candidate paths.
    """
    path = Path(value).expanduser()
    if (path / "SKILL.md").is_file():
        return path
    name = path.name
    candidates = []
    if path.is_dir():
        candidates = [
            c for c in (path / "public", path / name) if (c / "SKILL.md").is_file()
        ]
    bare = str(value) == name and name not in ("", ".", "..")
    if not candidates and bare:
        hub = env.shared / name
        record = env.state()["skills"].get(name) or {}
        tracked = record.get("source", {}).get("path")
        if installed and (hub / "SKILL.md").is_file():
            candidates = [hub]
        elif tracked and (Path(tracked) / "SKILL.md").is_file():
            candidates = [Path(tracked)]
        elif (hub / "SKILL.md").is_file():
            candidates = [hub]
    if len(candidates) == 1:
        print(f"skill-manager: resolved {value} to {candidates[0].absolute()}", file=sys.stderr)
        return candidates[0].absolute()
    if candidates:
        raise Refusal(
            f"{value} is ambiguous; pass one artifact path: "
            + ", ".join(str(c.absolute()) for c in candidates),
            candidates=[str(c.absolute()) for c in candidates],
        )
    raise Refusal(
        f"no installable artifact found for {value}: it is not a directory holding SKILL.md, "
        "a workspace with public/SKILL.md, a tracked source or a hub copy; pass the artifact "
        "path, for example <skill>/public",
        candidates=[],
    )


def execute(args):
    command = json.loads(args.skills_command) if args.skills_command else None
    env = Environment(args.scope, args.project_root, args.state_dir, command)
    if getattr(args, "source", None) is not None:
        args.source = resolve_source(env, args.source, installed=args.command == "cli")
    if args.command in ("list", "doctor"):
        result = inventory(env, args.name)
        roots = installed_roots(result)
        result = compact(result)
        bad = bool(result["unavailable_roots"]) or any(
            s["divergent"]
            or any(
                h["status"] in ("broken", "ambiguous") for h in s["harnesses"].values()
            )
            for s in result["skills"]
        )
        result["source_drift"] = drifts(env, args.name)
        states = {d["name"]: d for d in result["source_drift"]}
        for skill in result["skills"]:
            known = states.get(skill["name"])
            skill["state"] = known["status"] if known else "unmanaged"
            skill["source_version"] = known.get("source_version") if known else None
        if args.command == "list":
            result["verbose"] = args.verbose
        if args.command == "doctor":
            result["path_health"] = health(env)
            result["commands"] = command_inventory(env, roots)
            result["upstream_executable"] = shutil.which(env.command[0])
            result["last_operation"] = (
                json.loads((env.state_dir / "last-operation.json").read_text())
                if (env.state_dir / "last-operation.json").exists()
                else None
            )
            bad |= (
                any(x["status"] != "healthy" for x in result["path_health"])
                or any(x["status"] not in SETTLED for x in result["source_drift"])
                or result["upstream_executable"] is None
                or (result["last_operation"] or {}).get("status")
                in ("partial", "in-progress")
            )
        result["status"] = "issues" if bad else "observed"
        return result, 1 if bad else 0
    if args.command == "outdated":
        found = drifts(env, args.name)
        outdated = [d for d in found if d["status"] not in SETTLED]
        unmanaged = sorted(
            s["name"] for s in inventory(env, args.name)["skills"] if not s["managed"]
        )
        return {
            "status": "outdated" if outdated else "current",
            "outdated": outdated,
            "current": [d["name"] for d in found if d["status"] == "current"],
            "without_local_source": [
                {"name": d["name"], "status": d["status"], "next": d["next"]}
                for d in found
                if d["status"] in ("upstream", "no-source")
            ],
            "unmanaged": unmanaged,
            "unmanaged_next": "skill-manager onboard --search <source-root> registers them"
            if unmanaged
            else None,
        }, 1 if outdated else 0
    if args.command == "commands":
        roots = installed_roots(inventory(env, args.name))
        found = command_inventory(env, roots)
        return {
            "status": "observed",
            "commands": found,
            "limitations": [
                "Only commands declared in an installed skill's assets/cli.json are listed."
            ],
        }, 0
    if args.command == "onboard":
        result = onboard(env, args.targets, args.search, args.apply)
        # 3: something needs review before it can be registered; 1: an apply failed.
        pending = set(result["needs_attention"]) - set(result["failed"])
        return result, 3 if pending else 1 if result["failed"] else 0
    if args.command == "adopt":
        result = adopt(env, args.source)
        return result, 1 if result["status"] == "partial" else 0
    if args.command == "finish":
        return finish(env, args)
    if args.command == "remove":
        result = remove(env, args.name, args.apply)
        return result, 1 if result["status"] == "partial" else 0
    if args.command == "cli":
        result = cli_plan(
            env, args.source, args.bin_dir, args.adopt_existing, args.remove
        )
        if args.apply:
            result = cli_apply(env, result)
        return result, 3 if result["status"] == "conflict" else 0
    if args.command == "sync" and args.apply and args.plan:
        if args.source or args.accept_installed:
            raise Refusal("apply a saved plan without a source or resolution flags")
        result = apply(env, json.loads(args.plan.read_text()))
        return result, 1 if result["status"] == "partial" else 0
    if args.source is None:
        raise Refusal("provide an exact artifact source or a saved sync plan")
    result = plan(env, args.source, args.accept_installed)
    if args.command == "diff" and args.text:
        from .textdiff import text_diffs

        result["text_diffs"] = text_diffs(result)
    if args.command == "sync" and args.plan:
        atomic_json(args.plan, result)
    if args.command == "sync" and args.apply:
        result = apply(env, result)
        return result, 1 if result["status"] == "partial" else 0
    code = (
        3
        if result["conflicts"]
        else 1
        if args.command == "diff" and any(c["changes"] for c in result["comparisons"])
        else 0
    )
    return result, code


def human_inventory(result):
    header = f"{'Skill':28} {'Installed':10} {'Source':10} {'State':11}"
    print(header + " " + " ".join(f"{HARNESS_LABELS[h]:8}" for h in HARNESSES))
    for s in result["skills"]:
        installed = s.get("installed_version")
        if installed is None and len(s.get("installed_versions", [])) > 1:
            installed = "MIXED"
        cells = " ".join(
            f"{STATUS_LABELS.get(s['harnesses'][h]['status'], s['harnesses'][h]['status']):8}"
            for h in HARNESSES
        )
        state = s["state"] if not s["divergent"] else "DIVERGENT"
        print(
            f"{s['name']:28} {installed or '?':10} {s.get('source_version') or '-':10} "
            f"{state[:11]:11} {cells}"
        )
    if result.get("verbose"):
        for obs in result.get("observations", []):
            if obs["status"] == "present":
                print(
                    f"  {obs.get('name')}: version={obs.get('version') or 'unknown'} "
                    f"hash={obs['hash'][:12]} {obs['path']}"
                )
    for drift_item in result.get("source_drift", []):
        if drift_item["next"] and drift_item["status"] not in SETTLED:
            print(
                f"{drift_item['status']}: {drift_item['name']} -> {drift_item['next']}"
            )
    unmanaged = [s["name"] for s in result["skills"] if s["state"] == "unmanaged"]
    if unmanaged:
        print(
            f"{len(unmanaged)} unmanaged (no receipt); "
            "`skill-manager onboard --search <source-root>` registers them"
        )
    if result.get("unavailable_roots"):
        print("unavailable_roots: " + json.dumps(result["unavailable_roots"]))
    for item in result.get("path_health", []):
        if item["status"] != "healthy":
            print(f"launcher {item['status']}: {item['path']}")
    for item in result.get("commands", []):
        if item.get("status") in ("unmanaged", "owned-broken") or item.get("error"):
            print(
                f"command {item.get('status', 'error')}: {item.get('command', item.get('skill'))}"
            )
    last = result.get("last_operation")
    if last and last.get("status") in ("partial", "in-progress"):
        print(
            f"last operation {last['status']}: inspect last-operation.json before retrying"
        )


def human_plan(result):
    print("Source:", result["source"]["path"])
    shown = {}
    for c in result["comparisons"]:
        key = (c.get("resolved"), json.dumps(c["changes"], sort_keys=True))
        if c.get("resolved") and key in shown:
            print(f"{c['classification']}: {c['path']} (same copy as {shown[key]})")
            continue
        shown[key] = c["path"]
        print(c["classification"] + ": " + c["path"])
        for change in c["changes"]:
            print(f"  {change['change']:8} {change['path']}")
    for c in result["conflicts"]:
        print("CONFLICT:", c["path"], c["reason"])
        for path in c.get("files", []) + c.get("installed_only", []):
            print("  " + path)
        print("  fix: " + c["resolution"])
    for entry in result.get("text_diffs", []):
        print(entry.get("diff", entry.get("note", "")))


def human(result):
    print("skill-manager:", result.get("status", result.get("kind", "result")))
    if "skills" in result:
        human_inventory(result)
    elif "comparisons" in result:
        human_plan(result)
    elif result.get("command") == "outdated":
        for d in result["outdated"]:
            print(
                f"{d['name']:28} {d.get('installed_version') or '?':10} -> "
                f"{d.get('source_version') or '?':10} {d['status']}: {d['next']}"
            )
        for d in result.get("without_local_source", []):
            print(f"{d['name']:28} {d['status']}: {d['next']}")
        if result["unmanaged"]:
            print(
                f"{len(result['unmanaged'])} unmanaged: "
                + ", ".join(result["unmanaged"])
            )
            print(result["unmanaged_next"])
    elif result.get("command") == "onboard":
        for item in result["items"]:
            detail = item.get("error") or item.get("next") or item.get("source") or item.get("installed") or ""
            outcome = f" -> {item['result']}" if "result" in item else ""
            print(f"{item['name']:28} {item['action']:8} {item.get('origin', '-'):15} {detail}{outcome}")
            reasons = {}
            for c in item.get("conflicts", []):
                reasons.setdefault((c["reason"], c["resolution"]), []).append(c["path"])
            for (reason, resolution), paths in reasons.items():
                print(f"  CONFLICT {reason}: " + ", ".join(paths))
                print(f"  fix: {resolution}")
        if result["kind"] == "onboard-plan" and result["items"]:
            print("preview only; rerun with --apply to register")
    elif result.get("command") == "commands":
        for item in result["commands"]:
            if item.get("error"):
                print(f"{item['skill']:28} error: {item['error']}")
            else:
                print(
                    f"{item['command']:28} {item['status']:12} "
                    f"{item['selected_on_path'] or '-'}"
                )
    else:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    if result.get("status") == "refused":
        human_refusal(result)


def human_refusal(result, cap=5):
    """Name each conflict, its files (capped) and its fix on stderr (task 0016)."""
    for c in result.get("conflicts", []):
        files = c.get("files", []) + c.get("installed_only", [])
        more = f" (+{len(files) - cap} more)" if len(files) > cap else ""
        print(f"CONFLICT {c['reason']}: {c['path']}", file=sys.stderr)
        if files:
            print(f"  files: {', '.join(files[:cap])}{more}", file=sys.stderr)
        print(f"  fix: {c['resolution']}", file=sys.stderr)


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        result, code = execute(args)
    except (Refusal, OSError, ValueError, RuntimeError) as exc:
        # RuntimeError: Path.resolve() on a symlink loop is bad input, not a defect.
        details = getattr(exc, "details", {})
        result, code = {"status": "refused", "error": str(exc), **details}, 3
    except (KeyError, TypeError, AttributeError) as exc:
        # Not a policy refusal: a malformed input file or a Manager defect.
        result, code = (
            {
                "status": "error",
                "error": f"{type(exc).__name__}: {exc}",
                "next": "check any --plan file you supplied; otherwise report it with "
                "`skill-feedback bug skill-manager`",
            },
            4,
        )
    except KeyboardInterrupt:
        result, code = (
            {
                "status": "interrupted",
                "next": "inspect doctor and last-operation receipt before retrying",
            },
            130,
        )
    result = {"schema_version": 1, "command": args.command, **result}
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        human(result)
    return code
