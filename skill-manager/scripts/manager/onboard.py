"""Register installed skills that have no Manager receipt (task 0014).

A skill gets one of three origins. A local source artifact is adopted when the
install already equals it, or installed when absent; a differing install is
reported, never overwritten. A skill Vercel installed from a remote source is
recorded with its lock entry. A skill with no source anywhere is recorded as
installed-only, so later edits to the only copy are still noticed.
"""

from datetime import datetime, timezone
import json
import os
from pathlib import Path

from .artifacts import Refusal, artifact, digest
from .environment import atomic_json
from .inventory import inventory, observe
from .sync import adopt, apply, link_native, placement_targets, plan

LOCK_FIELDS = ("source", "sourceType", "sourceUrl", "commit", "skillPath")
CLEAN = {"identical", "linked-to-source", "linked-to-placement"}


def lock_entries(env):
    """Vercel's own record of where it installed each skill from."""
    if env.scope == "project":
        path = env.project / "skills-lock.json"
    elif os.environ.get("XDG_STATE_HOME"):
        path = Path(os.environ["XDG_STATE_HOME"]) / "skills/.skill-lock.json"
    else:
        path = env.home / ".agents/.skill-lock.json"
    try:
        skills = json.loads(path.read_text()).get("skills")
    except (OSError, ValueError, AttributeError):
        return {}
    return skills if isinstance(skills, dict) else {}


def live_source(env, name):
    """A shared placement that is a link to a source artifact outside harness roots."""
    shared = env.shared / name
    if not shared.is_symlink():
        return None
    try:
        resolved = shared.resolve(strict=True)
        meta = artifact(resolved)
    except (OSError, ValueError, RuntimeError):
        return None
    roots = [env.shared, *env.native.values()]
    if meta["name"] != name or any(resolved.is_relative_to(r) for r in roots):
        return None
    return resolved


def find_source(name, sources, search):
    if name in sources:
        return sources[name]
    for root in search:
        for candidate in (root / name / "public", root / name / name, root / name):
            if (candidate / "SKILL.md").is_file():
                return candidate
    return None


def resolve_targets(env, targets, search):
    """(names, explicit sources by name) from NAME or SOURCE arguments."""
    sources = {}
    names = []
    for target in targets:
        path = Path(target).expanduser()
        if (path / "SKILL.md").is_file():
            meta = artifact(path)
            sources[meta["name"]] = Path(meta["path"])
            names.append(meta["name"])
        else:
            names.append(str(target))
    if not targets:
        names = [
            s["name"]
            for s in inventory(env)["skills"]
            if not s["managed"]
            and any(h["status"] != "absent" for h in s["harnesses"].values())
        ]
    return list(dict.fromkeys(names)), sources


def native_problem(env, name):
    """A harness directory entry that is not a link into a placement (or absent)."""
    accepted = placement_targets(env, name)
    for path in env.links(name).values():
        if not (path.exists() or path.is_symlink()):
            continue
        try:
            ok = path.exists() and str(path.resolve()) in accepted
        except (OSError, RuntimeError):
            ok = False
        if not ok:
            return f"{path} is an independent copy, a broken link, or a link elsewhere; reconcile it first"
    return None


def assess(env, name, source, locks, state):
    record = state["skills"].get(name)
    if record and not (record.get("origin") and source is not None):
        # Managed; an onboarded record may still move to a local source below.
        return {"name": name, "action": "none", "origin": "managed"}
    if source is None and not record:
        source = live_source(env, name)
    if source is not None:
        try:
            current = plan(env, source)
        except (OSError, ValueError, RuntimeError) as exc:
            return {
                "name": name,
                "action": "blocked",
                "source": str(source),
                "error": str(exc),
            }
        writable = {str(p) for p in env.placement(name).values()}
        classes = {
            c["classification"] for c in current["comparisons"] if c["path"] in writable
        }
        item = {"name": name, "source": current["source"]["path"], "origin": "local"}
        if current["source"]["name"] != name:
            return {
                **item,
                "action": "blocked",
                "error": f"{current['source']['path']} is the skill {current['source']['name']!r}",
            }
        if current["conflicts"]:
            return {
                **item,
                "action": "review",
                "conflicts": current["conflicts"],
                "next": f"skill-manager diff {current['source']['path']} --text",
            }
        if classes <= CLEAN:
            return {**item, "action": "adopt"}
        return {**item, "action": "install"}
    entry = locks.get(name)
    remote = isinstance(entry, dict) and entry.get("sourceType") not in (None, "local")
    origin = (
        {"kind": "upstream", **{k: entry.get(k) for k in LOCK_FIELDS if k in entry}}
        if remote
        else {"kind": "installed-only"}
    )
    installed = installed_copy(env, name)
    problem = installed if isinstance(installed, str) else native_problem(env, name)
    if problem:
        return {"name": name, "action": "blocked", "origin": origin["kind"], "error": problem}
    return {
        "name": name,
        "action": "record",
        "origin": origin["kind"],
        "origin_detail": origin,
        "installed": installed["path"],
    }


def installed_copy(env, name):
    """The one installed artifact of a skill, or a reason it cannot be recorded."""
    present = [
        o
        for o in (observe(p) for p in env.placement(name).values())
        if o["status"] != "absent"
    ]
    if not present:
        return "not installed in a Manager placement; install it from a source"
    if any(o["status"] != "present" for o in present):
        return "a placement is broken or unreadable; repair it first"
    if any(o.get("name") != name for o in present):
        return "an installed SKILL.md names a different skill"
    if len({o["hash"] for o in present}) > 1:
        return "placements hold different contents; reconcile them first"
    return {**present[0], "path": present[0]["resolved"]}


def record(env, item):
    """Record an install with no local source as its own baseline."""
    with env.lock():
        name = item["name"]
        installed = installed_copy(env, name)
        if isinstance(installed, str) or installed["path"] != item["installed"]:
            raise Refusal(f"{name}: installation changed; rerun the preview")
        state = env.state()
        if name in state["skills"]:
            raise Refusal(f"{name}: already managed")
        verified = {str(p): observe(p) for p in env.placement(name).values()}
        source = {k: installed[k] for k in ("path", "name", "version", "hash", "files")}
        if observe(env.shared / name)["status"] == "present":
            links = link_native(env, name, placement_targets(env, name))
        else:
            # Only Claude's directory holds it; never link to a missing shared copy.
            links = {
                h: {"path": str(p), "status": "skipped", "error": "no shared copy to link to"}
                for h, p in env.links(name).items()
            }
        failed = [h for h, v in links.items() if v["status"] == "failed"]
        if failed:
            for value in links.values():
                if value["status"] == "created":
                    Path(value["path"]).unlink()
                    value["status"] = "rolled-back"
        receipt = {
            "schema_version": 1,
            "kind": "onboard-receipt",
            "time": datetime.now(timezone.utc).isoformat(),
            "name": name,
            "origin": item["origin_detail"],
            "links": links,
            "status": "partial" if failed else "recorded",
        }
        if not failed:
            state["skills"][name] = {
                "source": source,
                "origin": item["origin_detail"],
                "binding": env.binding(),
                "targets": verified,
                "receipt": digest(receipt),
            }
            env.save(state)
        atomic_json(env.state_dir / "last-operation.json", receipt)
        return receipt


def onboard(env, targets=(), search=(), do_apply=False):
    missing = [str(s) for s in search if not Path(s).expanduser().is_dir()]
    if missing:
        # A mistyped root would quietly record every skill as sourceless.
        raise Refusal("search roots are not directories: " + ", ".join(missing))
    names, sources = resolve_targets(
        env, targets, [Path(s).expanduser() for s in search]
    )
    locks = lock_entries(env)
    state = env.state()
    items = [
        assess(
            env,
            name,
            find_source(name, sources, [Path(s).expanduser() for s in search]),
            locks,
            state,
        )
        for name in names
    ]
    if do_apply:
        for item in items:
            try:
                if item["action"] == "adopt":
                    item["result"] = adopt(env, item["source"])["status"]
                elif item["action"] == "install":
                    item["result"] = apply(env, plan(env, item["source"]))["status"]
                elif item["action"] == "record":
                    item["result"] = record(env, item)["status"]
            except (Refusal, OSError, ValueError) as exc:
                item["result"] = "refused"
                item["error"] = str(exc)
    review = [i["name"] for i in items if i["action"] in ("review", "blocked")]
    failed = [i["name"] for i in items if i.get("result") in ("partial", "refused")]
    attention = review + failed
    return {
        "kind": "onboard-receipt" if do_apply else "onboard-plan",
        "items": items,
        "needs_attention": attention,
        "failed": failed,
        "status": "attention" if attention else ("applied" if do_apply else "planned"),
    }
