"""`smoke-manifest generate|check SKILL`: the hygiene R3 smoke manifest, and the R4 documented-surface check."""

from __future__ import annotations

import json
import re
import shutil
import tempfile
from pathlib import Path

from . import exits, schema
from .cmd_commands import derive
from .cmd_lint import ENVELOPE_KEYS
from .envelope import Result
from .probe import (
    Run,
    TargetError,
    declared_entry_points,
    declared_targets,
    find_artifact,
    parse_json,
    run,
)
from .registry import CommandSpec

DISCOVERY_ONLY = {"--help", "-h", "--version", "explain", "help"}
ILLUSTRATIVE = "<!-- illustrative -->"
_SPAN = re.compile(r"`([^`\n]+)`")
_FENCE = re.compile(r"^\s*(```|~~~)")


class SkillError(LookupError):
    pass


def locate(spec: str, manifest: str | None) -> tuple[Path, Path]:
    """(artifact, manifest path) for a skill folder or its artifact."""
    path = Path(spec).expanduser().resolve()
    if (path / "SKILL.md").is_file():
        artifact, skill_dir = path, path.parent
    else:
        artifact, skill_dir = find_artifact(path), path
    if artifact is None:
        raise SkillError(
            f"{spec}: no SKILL.md in it, its public/ or its {path.name}/ folder"
        )
    return artifact, Path(
        manifest
    ).resolve() if manifest else skill_dir / "dev" / "tests" / "smoke-manifest.json"


def _load(path: Path) -> dict | None:
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _real(case: dict) -> bool:
    argv = case.get("argv") or []
    core = set(argv) - {"--json"}
    return not case.get("draft") and not (core and core <= DISCOVERY_ONLY)


def _coverage(cases: list[dict]) -> set[str]:
    tokens: set[str] = set()
    for case in cases:
        if _real(case):
            tokens.update(case.get("argv", []))
            tokens.update(case.get("covers", []))
    return tokens


def documented_surface(artifact: Path, commands: set[str]) -> list[dict]:
    """Command mentions in SKILL.md, knowledge/ and references/: {file, line, verb, options}."""
    files = [
        artifact / "SKILL.md",
        *sorted((artifact / "knowledge").glob("*.md")),
        *sorted((artifact / "references").glob("*.md")),
    ]
    found = []
    for path in files:
        if not path.is_file():
            continue
        lines = path.read_text(encoding="utf-8").splitlines()
        fenced = False
        for number, line in enumerate(lines, 1):
            if _FENCE.match(line):
                fenced = not fenced
                continue
            marked = ILLUSTRATIVE in line or (
                number > 1 and ILLUSTRATIVE in lines[number - 2]
            )
            snippets = (
                [line.strip().removeprefix("$ ")] if fenced else _SPAN.findall(line)
            )
            for snippet in snippets:
                words = snippet.split()
                at = next(
                    (
                        i
                        for i, w in enumerate(words)
                        if w.strip("\"'").rsplit("/", 1)[-1] in commands
                    ),
                    None,
                )
                # The command itself, or a path ending in it (python3 "<skill-root>/scripts/tool" verb).
                if at is None or (at > 0 and "/" not in words[at]):
                    continue
                command = words[at].strip("\"'").rsplit("/", 1)[-1]
                rest = words[at + 1 :]
                verbs = [w for w in rest[:2] if re.fullmatch(r"[a-z][a-z0-9-]*", w)]
                options = sorted(
                    {
                        w.split("=")[0]
                        for w in rest
                        if re.fullmatch(r"--[a-z0-9][a-z0-9-]*(=.*)?", w)
                    }
                )
                found.append(
                    {
                        "file": str(path.relative_to(artifact)),
                        "line": number,
                        "command": command,
                        "verbs": verbs,
                        "options": options,
                        "illustrative": marked,
                    }
                )
    return found


def generate(args, result: Result) -> None:
    artifact, manifest_path = locate(args.skill, args.manifest)
    hooks = declared_entry_points(artifact)
    targets = declared_targets(artifact) + hooks
    existing = _load(manifest_path) or {
        "schema_version": 1,
        "skill": artifact.parent.name if artifact.name == "public" else artifact.name,
        "cases": [],
    }
    cases = list(existing.get("cases", []))
    covered = _coverage(cases) | {t for c in cases for t in c.get("covers", [])}
    ids = {c.get("id") for c in cases}
    added = []
    for target in targets:
        subs: list[str] = []
        if not args.no_probe and target not in hooks:  # entry points are never probed
            tree = derive(target, "auto", args.timeout, 1)
            subs = [e["path"].split()[-1] for e in tree["commands"] if e["path"]]
        own = [c for c in cases if c.get("command") == target.name]
        wanted = (
            [s for s in subs if s not in DISCOVERY_ONLY and s not in covered]
            if subs
            else ([] if own else [""])
        )
        for sub in wanted:
            case_id = f"{target.name}-{sub}" if sub else f"{target.name}-run"
            if case_id in ids:
                continue
            ids.add(case_id)
            added.append(
                {
                    "id": case_id,
                    "command": target.name,
                    "argv": [sub] if sub else [],
                    "timeout_seconds": 30,
                    "network": False,
                    "draft": True,
                    "covers": [sub] if sub else [],
                    "expect": {"exit_code": 0},
                }
            )
    merged = dict(existing)
    merged["cases"] = cases + added
    result.payload = {
        "manifest": str(manifest_path),
        "exists": manifest_path.is_file(),
        "added": added,
        "written": False,
        "document": merged,
    }
    for case in added:
        result.human.append(f"+ draft {case['id']}: {target_label(case)}")
    if not added:
        result.human.append(
            f"{manifest_path}: every declared command already has a case"
        )
    if args.apply and added:
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = manifest_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(merged, indent=2) + "\n", encoding="utf-8")
        tmp.replace(manifest_path)
        result.payload["written"] = True
        result.human.append(
            f"wrote {manifest_path} (+{len(added)} draft case(s); existing cases unchanged)"
        )
        result.next.append(f"cli-engineering smoke-manifest check {args.skill}")
    elif added:
        result.next.append(
            f"cli-engineering smoke-manifest generate {args.skill} --apply"
        )


def target_label(case: dict) -> str:
    return " ".join([case["command"], *case["argv"]])


def check(args, result: Result) -> None:
    artifact, manifest_path = locate(args.skill, args.manifest)
    declaration = artifact / "assets" / "cli.json"
    # A missing declaration can mean guidance-only. A present but invalid
    # declaration (including a broken symlink) must still fail resolution.
    no_cli = not declaration.exists() and not declaration.is_symlink()
    targets = {} if no_cli else {t.name: t for t in declared_targets(artifact)}
    hooks = {} if no_cli else {t.name: t for t in declared_entry_points(artifact)}
    runnable = {**hooks, **targets}
    try:
        document = _load(manifest_path)
    except ValueError as exc:
        result.diag("manifest_unreadable", "error", f"{manifest_path}: {exc}")
        result.exit_code = exits.FAILURE
        return
    if document is None:
        result.diag(
            "manifest_missing", "error", f"{manifest_path} does not exist (hygiene R3)"
        )
        result.next.append(f"cli-engineering smoke-manifest generate {args.skill}")
        result.exit_code = exits.UNAVAILABLE
        return
    for err in schema.validate(document, schema.load("smoke-manifest.schema.json")):
        result.diag(
            "schema", "error", err["message"], where=f"{manifest_path}#{err['path']}"
        )
    cases = document.get("cases", []) if isinstance(document, dict) else []
    cases = [c for c in cases if isinstance(c, dict)]
    seen: set[str] = set()
    for case in cases:
        cid = str(case.get("id"))
        if cid in seen:
            result.diag(
                "duplicate_id", "error", f"case id {cid!r} is used twice", where=cid
            )
        seen.add(cid)
        if case.get("command") not in runnable:
            result.diag(
                "undeclared_command",
                "error",
                f"case {cid}: {case.get('command')!r} is not declared in assets/cli.json",
                where=cid,
            )
        if case.get("draft"):
            result.diag(
                "draft_case",
                "error",
                f"case {cid} is a generated draft; fill in argv and expect, then drop 'draft'",
                where=cid,
            )
        elif not _real(case):
            result.diag(
                "discovery_only_case",
                "warning",
                f"case {cid} runs only --help/--version/explain; it does not count as coverage (R3)",
                where=cid,
            )
    for name in runnable:
        if not any(_real(c) and c.get("command") == name for c in cases):
            kind = "entry point" if name in hooks else "command"
            result.diag(
                "command_uncovered",
                "error",
                f"declared {kind} {name!r} has no real smoke case (R3)",
                where=name,
            )
    report: dict = {
        "manifest": str(manifest_path),
        "cases": len(cases),
        "commands": sorted(targets),
        "entry_points": sorted(hooks),
    }
    if args.documented:
        coverage = _coverage(cases)
        mentions = documented_surface(artifact, set(targets))
        uncovered = []
        for item in mentions:
            missing = [v for v in item["verbs"][:1] if v not in coverage] + [
                o for o in item["options"] if o not in coverage
            ]
            if missing and not item["illustrative"]:
                uncovered.append({**item, "missing": missing})
                result.diag(
                    "documented_uncovered",
                    "warning",
                    f"{item['file']}:{item['line']}: {' '.join(missing)} shown but not in the smoke manifest; cover it or mark it {ILLUSTRATIVE} (R4)",
                    where=f"{item['file']}:{item['line']}",
                )
        report["documented"] = {"mentions": len(mentions), "uncovered": uncovered}
        if not args.no_probe:
            report["documented"]["unknown"] = _parser_mismatches(
                targets, mentions, args.timeout, result
            )
    if args.run:
        report["runs"] = [
            _run_case(artifact, runnable, case, result, args.envelope)
            for case in cases
            if _real(case) and case.get("command") in runnable
        ]
    result.payload = report
    result.human.append(
        f"{manifest_path}: {len(cases)} case(s) for {len(targets)} declared command(s)"
        + (f" and {len(hooks)} entry point(s)" if hooks else "")
    )
    errors = any(d["severity"] == "error" for d in result.diagnostics)
    warned = any(d["severity"] == "warning" for d in result.diagnostics)
    result.exit_code = exits.FAILURE if errors or (args.strict and warned) else exits.OK
    if no_cli and result.exit_code == exits.OK:
        report["guidance_only"] = True
        result.human.append("Guidance-only skill: no assets/cli.json; empty manifest is valid (no CLI coverage).")


_SAME_AS = re.compile(r"same as:?\s+([a-z][a-z0-9-]*)")


def bare_verb(target, timeout: float) -> str | None:
    """The verb a CLI's bare form stands for, from `explain --json`'s `bare_form`; None without one.

    `bare_form` may be a string such as "tool SKILL NOTE  (same as: record SKILL NOTE)" or an
    object with a `verb` key. A bare form whose verb cannot be read returns "" (root options only).
    """
    done = run((*target.argv, "explain", "--json"), timeout)
    value, _ = parse_json(done.stdout) if done.exit_code == 0 else (None, "")
    if not isinstance(value, dict):
        return None
    form = value.get("bare_form")
    if form is None and isinstance(value.get("data"), dict):
        form = value["data"].get("bare_form")
    if isinstance(form, dict):
        verb = form.get("verb")
        return verb if isinstance(verb, str) else ""
    if isinstance(form, str) and form.strip():
        found = _SAME_AS.search(form)
        return found.group(1) if found else ""
    return None


def _parser_mismatches(
    targets: dict, mentions: list[dict], timeout: float, result: Result
) -> list[dict]:
    """R4's second half: documented verbs and options the CLI's own parser does not accept."""
    accepted: dict[str, dict[str, set[str]]] = {}
    bare: dict[str, str | None] = {}
    for name in {m["command"] for m in mentions}:
        tree = derive(targets[name], "auto", timeout, 1)
        accepted[name] = {
            e["path"]: set(e.get("options", [])) for e in tree["commands"]
        }
        bare[name] = bare_verb(targets[name], timeout)
    unknown = []
    for item in mentions:
        table = accepted.get(item["command"], {})
        root = table.get("", set())
        verb = item["verbs"][0] if item["verbs"] else ""
        has_verbs = len(table) > 1
        problems = []
        default = bare.get(item["command"])
        if has_verbs and verb and verb not in table and default is not None:
            # Bare form: the first word is the default verb's positional, not a verb.
            verb = default
        elif has_verbs and verb and verb not in table:
            problems.append(f"verb {verb!r}")
        allowed = root | table.get(verb, set()) | {"--help", "-h"}
        if has_verbs and verb in table or not has_verbs:
            problems += [f"option {o}" for o in item["options"] if o not in allowed]
        if problems and not item["illustrative"]:
            unknown.append({**item, "problems": problems})
            result.diag(
                "documented_not_in_parser",
                "warning",
                f"{item['file']}:{item['line']}: {', '.join(problems)} not accepted by `{item['command']}`'s parser (R4)",
                where=f"{item['file']}:{item['line']}",
            )
    return unknown


def _run_case(
    artifact: Path, targets: dict, case: dict, result: Result, envelope: bool = False
) -> dict:
    cid = case["id"]
    missing = [p for p in case.get("prerequisites", []) if shutil.which(p) is None]
    if missing:
        result.diag(
            "prerequisite_unavailable",
            "info",
            f"case {cid}: {', '.join(missing)} not on PATH; not run",
            where=cid,
        )
        return {"id": cid, "status": "unavailable", "missing": missing}
    # One scratch directory per case: the cwd of every step, '{scratch}' in env/argv/setup/files,
    # removed afterwards whatever the outcome.
    with tempfile.TemporaryDirectory(prefix="cli-engineering-case-") as scratch:
        failures, done = _execute(artifact, targets, case, Path(scratch))
    for failure in failures:
        result.diag("case_failed", "error", f"case {cid}: {failure}", where=cid)
    outcome = {
        "id": cid,
        "status": "fail" if failures else "pass",
        "exit_code": done.exit_code if done else None,
        "failures": failures,
    }
    if envelope and done is not None and "--json" in case.get("argv", []):
        missing = envelope_gaps(done.stdout)
        if missing:
            outcome["envelope_missing"] = missing
            result.diag(
                "envelope_keys_missing",
                "warning",
                f"case {cid}: --json stdout lacks envelope v1 key(s) {', '.join(missing)} (json-envelope)",
                where=cid,
            )
    return outcome


def envelope_gaps(stdout: str) -> list[str]:
    """Envelope v1 keys a --json stdout lacks; every key when stdout is not one JSON object."""
    value, _ = parse_json(stdout)
    if not isinstance(value, dict):
        return list(ENVELOPE_KEYS)
    return [k for k in ENVELOPE_KEYS if k not in value]


def _execute(
    artifact: Path, targets: dict, case: dict, scratch: Path
) -> tuple[list[str], Run | None]:
    """Seed files, run setup steps, run the case and assert its outcome inside SCRATCH."""

    def expand(text: str) -> str:
        return text.replace("{artifact}", str(artifact)).replace(
            "{scratch}", str(scratch)
        )

    base = targets[case["command"]].argv
    timeout = float(case.get("timeout_seconds", 30))
    env = {
        key: None if value is None else expand(value)
        for key, value in (case.get("env") or {}).items()
    }
    for relative, content in (case.get("files") or {}).items():
        path = _inside(scratch, relative)
        if path is None:
            return [f"files: {relative!r} is not inside the scratch directory"], None
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    for index, step in enumerate(case.get("setup") or [], 1):
        done = run([*base, *map(expand, step)], timeout, cwd=str(scratch), env=env)
        if done.exit_code != 0:
            reason = done.error or f"exit {done.exit_code}"
            tail = (
                done.stderr.strip().splitlines()[-1:]
                or done.stdout.strip().splitlines()[-1:]
            )
            detail = f" ({tail[0][:200]})" if tail else ""
            return [f"setup step {index} failed: {reason}{detail}"], done
    stdin = case.get("stdin")
    done = run(
        [*base, *map(expand, case.get("argv", []))],
        timeout,
        cwd=str(scratch),
        env=env,
        stdin=None if stdin is None else expand(stdin),
    )
    expect = case.get("expect", {})
    failures = []
    if done.timed_out or done.error:
        failures.append(done.error or "did not finish")
    elif done.exit_code != expect.get("exit_code"):
        failures.append(f"exit {done.exit_code}, expected {expect.get('exit_code')}")
    failures += [
        f"stdout lacks {s!r}"
        for s in expect.get("stdout_contains", [])
        if s not in done.stdout
    ]
    failures += [
        f"stderr lacks {s!r}"
        for s in expect.get("stderr_contains", [])
        if s not in done.stderr
    ]
    if expect.get("json"):
        value, problem = parse_json(done.stdout)
        if not isinstance(value, dict):
            failures.append(problem or "stdout is not a JSON object")
        else:
            failures += [
                f"json {k}={value.get(k)!r}, expected {v!r}"
                for k, v in expect["json"].items()
                if value.get(k) != v
            ]
    failures += [
        f"no path under the scratch directory matches {p!r}"
        for p in expect.get("files_exist", [])
        if not _matches(scratch, p)
    ]
    failures += [
        f"unexpected path(s) under the scratch directory match {p!r}: {', '.join(found[:3])}"
        for p in expect.get("files_absent", [])
        if (found := _matches(scratch, p))
    ]
    return failures, done


def _inside(scratch: Path, relative: str) -> Path | None:
    """SCRATCH/RELATIVE, or None when it would leave SCRATCH (absolute, '~' or '..')."""
    if relative.startswith(("/", "~")) or ".." in Path(relative).parts:
        return None
    path = (scratch / relative).resolve()
    return path if path.is_relative_to(scratch.resolve()) else None


def _matches(scratch: Path, pattern: str) -> list[str]:
    if _inside(scratch, pattern) is None:
        return []
    return sorted(str(p.relative_to(scratch)) for p in scratch.glob(pattern))


def handle(args) -> Result:
    result = Result(f"smoke-manifest {args.action}")
    try:
        (generate if args.action == "generate" else check)(args, result)
    except (SkillError, TargetError) as exc:
        result.diag("skill_not_found", "error", str(exc))
        result.exit_code = exits.UNAVAILABLE
    return result


def _arguments(parser) -> None:
    parser.add_argument(
        "action",
        choices=["generate", "check"],
        help="generate: draft cases for uncovered commands; check: verify coverage (guidance-only skills without assets/cli.json need an empty manifest)",
    )
    parser.add_argument(
        "skill",
        metavar="SKILL",
        help="skill folder (<name>/, holding public/ and dev/) or its artifact",
    )
    parser.add_argument(
        "--manifest",
        help="manifest path (default: SKILL/dev/tests/smoke-manifest.json)",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="generate: write the merged manifest (existing cases are never changed)",
    )
    parser.add_argument(
        "--no-probe",
        action="store_true",
        help="do not run the CLI: generate drafts one case per command; check --documented skips the parser comparison",
    )
    parser.add_argument(
        "--documented",
        action="store_true",
        help="check: compare commands shown in SKILL.md, knowledge/ and references/ with the manifest (R4)",
    )
    parser.add_argument(
        "--run",
        action="store_true",
        help="check: execute every real case against the artifact and assert its outcome",
    )
    parser.add_argument(
        "--envelope",
        action="store_true",
        help="check --run: warn (envelope_keys_missing) when a case passing --json prints no envelope v1 keys",
    )
    parser.add_argument(
        "--strict", action="store_true", help="check: warnings fail too"
    )
    parser.add_argument(
        "--timeout", type=float, default=30.0, help="generate: seconds per probe call"
    )


SPEC = CommandSpec(
    name="smoke-manifest",
    summary="Draft (generate) or verify (check) a skill's dev/tests/smoke-manifest.json (hygiene R3, R4)",
    use_when="giving a skill installed-artifact smoke coverage, or checking that coverage before release; check accepts an empty manifest for a guidance-only skill without assets/cli.json",
    effects={
        "reads": "assets/cli.json, the manifest, and with --documented SKILL.md, knowledge/ and references/",
        "writes": "generate --apply only: the manifest, adding draft cases; existing cases are never changed",
        "executes": "generate: the CLI's --help (unless --no-probe); check --run: every real case and its setup steps, each case in its own scratch directory (its cwd and '{scratch}'), removed afterwards",
    },
    add_arguments=_arguments,
    handler=handle,
    next=("cli-engineering smoke-manifest check SKILL --documented --run",),
)
