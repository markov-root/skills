"""Reviewable adoption output: missing default ignore entries and a CI workflow (task 0149).

Both are text for a human to review and copy. Nothing here writes an ignore file or a workflow.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..policy.path_matching import matches_any
from .ignore_defaults import IGNORE_DEFAULTS, IgnoreDefault
from .repository_git import default_branch, git_toplevel, remote_host, remote_url

MAX_IGNORE_BYTES = 1_000_000
MAX_EVIDENCE_BYTES = 2_000_000
SKILLS_DIR = '"${RUNNER_TEMP:-/tmp}/skills"'
WORKFLOW_FILE = "engineering.yml"


def suggest_ignores(root: Path, inspection: dict[str, Any]) -> dict[str, Any]:
    """Language-default ignore entries for detected ecosystems that no repository ignore covers."""
    root = root.resolve()
    ecosystems = _ecosystems(root, inspection)
    top = git_toplevel(root)
    patterns_by_file = _ignore_patterns(root, top)
    prefix = _relative(root, top)
    missing: list[dict[str, Any]] = []
    covered: list[dict[str, Any]] = []
    for default in IGNORE_DEFAULTS:
        evidence = _evidence(default, ecosystems, root)
        if evidence is None:
            continue
        reason = default.reason
        if default.entry == ".venv/" and "uv" in ecosystems:
            reason = (
                "`uv sync` creates the project virtualenv in .venv; it is rebuilt from uv.lock."
            )
        covering = [
            source
            for source, (patterns, base) in patterns_by_file.items()
            if matches_any(f"{base}{default.probe}", patterns)
        ]
        row = {
            "entry": default.entry,
            "ecosystem": default.ecosystem,
            "category": default.category,
            "reason": reason,
            "evidence": evidence,
        }
        if covering:
            covered.append({**row, "covered_by": covering})
        else:
            missing.append(row)
    return {
        "target": f"{prefix}.gitignore" if prefix else ".gitignore",
        "ignore_files_read": sorted(patterns_by_file),
        "ecosystems": {name: sources for name, sources in sorted(ecosystems.items())},
        "missing": missing,
        "already_covered": covered,
        "snippet": "\n".join(item["entry"] for item in missing),
        "writes_performed": False,
        "limitations": [
            (
                "Only the project and repository root .gitignore files are read; nested ignore "
                "files, .git/info/exclude and global excludes are not portable evidence."
            ),
        ],
    }


def suggest_workflow(root: Path, inspection: dict[str, Any]) -> dict[str, Any]:
    """A CI workflow for the remote's host that runs adopted checks and document validation."""
    root = root.resolve()
    top = git_toplevel(root)
    if top is None:
        return {
            "status": "unavailable",
            "reason": "the project root is not inside a Git work tree",
            "writes_performed": False,
        }
    url = remote_url(top)
    host = remote_host(url) if url else None
    platform, platform_source = _platform(top, host)
    branch = default_branch(top) or "main"
    checks = list(inspection["manifest"]["declared_checks"])
    working_directory = _relative(root, top).rstrip("/")
    base = {
        "remote_host": host,
        "platform": platform,
        "platform_source": platform_source,
        "default_branch": branch,
        "adopted_checks": checks,
        "working_directory": working_directory or ".",
        "writes_performed": False,
    }
    if platform is None:
        return {
            **base,
            "status": "unavailable",
            "reason": "the origin remote host is neither GitHub nor a recognised Forgejo host, "
            "and no .forgejo/workflows or .github/workflows folder exists",
        }
    path = (".forgejo" if platform == "forgejo" else ".github") + f"/workflows/{WORKFLOW_FILE}"
    limitations = [
        (
            "Set the SKILLS_REPO repository variable to a clone URL whose root holds the "
            "software-engineering and documentation skills (the published layout)."
        ),
        (
            "`engineering document validate` forwards to `documentation validate` (portfolio ADR "
            "0008), so the workflow calls the documentation CLI directly."
        ),
    ]
    if not checks:
        limitations.append(
            "No engineering.yaml checks are adopted; the workflow omits `engineering check` until "
            "`engineering init --apply` adopts them."
        )
    if platform == "forgejo":
        limitations.append("`runs-on: docker` is the Forgejo runner default label; match yours.")
    return {
        **base,
        "status": "review_required",
        "path": path,
        "content": _workflow(platform, branch, checks, working_directory),
        "limitations": limitations,
    }


def render_adoption(ignores: dict[str, Any] | None, workflow: dict[str, Any] | None) -> str:
    lines: list[str] = []
    if ignores is not None:
        lines.extend(("", "## Ignore entries", ""))
        if ignores["missing"]:
            lines.append(f"Missing from `{ignores['target']}` (review, then add):")
            lines.append("")
            for item in ignores["missing"]:
                lines.append(
                    f"- `{item['entry']}` ({item['ecosystem']} {item['category']}; "
                    f"evidence: {', '.join(item['evidence'])}): {item['reason']}"
                )
        else:
            lines.append("- no missing language-default entries for the detected ecosystems")
        for item in ignores["already_covered"]:
            lines.append(f"- already covered: `{item['entry']}` by {', '.join(item['covered_by'])}")
    if workflow is not None:
        lines.extend(("", "## CI workflow", ""))
        if workflow["status"] != "review_required":
            lines.append(f"- unavailable: {workflow['reason']}")
        else:
            lines.extend(
                (
                    (
                        f"Suggested `{workflow['path']}` for {workflow['platform']} "
                        f"(from {workflow['platform_source']}); not written:"
                    ),
                    "",
                    "```yaml",
                    workflow["content"].rstrip(),
                    "```",
                    "",
                )
            )
            lines.extend(f"- {item}" for item in workflow["limitations"])
    return "\n".join(lines)


def _ecosystems(root: Path, inspection: dict[str, Any]) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for language in inspection.get("languages", []):
        name = language["name"]
        if name in {"python", "rust"}:
            found.setdefault(name, []).extend(language["evidence"][:3])
        if name in {"javascript", "typescript"}:
            found.setdefault("node", []).extend(language["evidence"][:3])
    for manager in inspection.get("package_managers", []):
        name = manager["name"]
        if name in {"uv", "python-project", "pip", "poetry"}:
            found.setdefault("python", []).extend(manager["sources"])
        if name == "uv":
            found.setdefault("uv", []).extend(manager["sources"])
        if name in {"npm", "pnpm", "yarn", "node"}:
            found.setdefault("node", []).extend(manager["sources"])
        if name == "cargo":
            found.setdefault("rust", []).extend(manager["sources"])
    if (root / "package.json").is_file():
        found.setdefault("node", []).append("package.json")
    if (root / "Cargo.toml").is_file():
        found.setdefault("rust", []).append("Cargo.toml")
    return {name: sorted(set(sources)) for name, sources in found.items()}


def _evidence(
    default: IgnoreDefault, ecosystems: dict[str, list[str]], root: Path
) -> list[str] | None:
    if default.ecosystem == "general":
        return ["always: operating-system metadata"]
    sources = ecosystems.get(default.ecosystem)
    if not sources:
        return None
    tool = {
        ".mypy_cache/": "mypy",
        ".ruff_cache/": "ruff",
        ".hypothesis/": "hypothesis",
    }.get(default.entry)
    if tool is None:
        return [f"{default.ecosystem}: {', '.join(sources[:3])}"]
    mentions = _tool_mentions(root, tool)
    return [f"{tool}: {', '.join(mentions)}"] if mentions else None


def _tool_mentions(root: Path, tool: str) -> list[str]:
    """Project files that configure or lock a tool (bounded reads)."""
    files = {
        "ruff": ("ruff.toml", ".ruff.toml", "pyproject.toml", "uv.lock"),
        "mypy": ("mypy.ini", ".mypy.ini", "setup.cfg", "pyproject.toml", "uv.lock"),
        "hypothesis": ("pyproject.toml", "uv.lock"),
    }[tool]
    found = []
    for name in files:
        path = root / name
        if not path.is_file():
            continue
        if name in {"ruff.toml", ".ruff.toml", "mypy.ini", ".mypy.ini"}:
            found.append(name)
            continue
        try:
            with path.open("rb") as handle:
                text = handle.read(MAX_EVIDENCE_BYTES).decode("utf-8", "replace")
        except OSError:
            continue
        if f"[tool.{tool}" in text or f'name = "{tool}"' in text or f"[{tool}" in text:
            found.append(name)
    return found


def _ignore_patterns(root: Path, top: Path | None) -> dict[str, tuple[tuple[str, ...], str]]:
    """Patterns per ignore file, with the prefix that makes a project path relative to it."""
    files: dict[str, tuple[tuple[str, ...], str]] = {}
    prefix = _relative(root, top)
    for directory, base in ((top, prefix), (root, "")):
        if directory is None:
            continue
        path = directory / ".gitignore"
        label = f"{_relative(directory, top)}.gitignore" if top else ".gitignore"
        if label in files:
            continue
        try:
            raw = path.read_bytes()[:MAX_IGNORE_BYTES]
        except OSError:
            continue
        files[label] = (tuple(raw.decode("utf-8", "replace").splitlines()), base)
    return files


def _relative(path: Path, top: Path | None) -> str:
    """`path` relative to the Git toplevel as a prefix ending in '/', or '' at the top."""
    if top is None:
        return ""
    try:
        relative = path.resolve().relative_to(top).as_posix()
    except ValueError:
        return ""
    return "" if relative in {"", "."} else f"{relative}/"


def _platform(top: Path, host: str | None) -> tuple[str | None, str]:
    if host == "github.com":
        return "github", f"origin remote host {host}"
    if host and ("forgejo" in host or host == "codeberg.org"):
        return "forgejo", f"origin remote host {host}"
    if (top / ".forgejo" / "workflows").is_dir():
        return "forgejo", "existing .forgejo/workflows folder"
    if (top / ".github" / "workflows").is_dir():
        return "github", "existing .github/workflows folder"
    return None, f"origin remote host {host or 'absent'}"


def _workflow(platform: str, branch: str, checks: list[str], working_directory: str) -> str:
    forgejo = platform == "forgejo"
    checkout = "https://code.forgejo.org/actions/checkout@v4" if forgejo else "actions/checkout@v4"
    setup_uv = "https://github.com/astral-sh/setup-uv@v6" if forgejo else "astral-sh/setup-uv@v6"
    runs_on = "docker" if forgejo else "ubuntu-latest"
    lines = [
        "# Suggested by `engineering suggest-manifest --workflow`; review before committing.",
        f"# Runs the adopted engineering checks and documentation validation against {branch}.",
        "name: engineering",
        "on:",
        "  push:",
        f"    branches: [{branch}]",
        "  pull_request:",
        "jobs:",
        "  engineering:",
        f"    runs-on: {runs_on}",
    ]
    if working_directory:
        lines.extend(
            (
                "    defaults:",
                "      run:",
                f"        working-directory: {working_directory}",
            )
        )
    lines.extend(
        (
            "    steps:",
            f"      - uses: {checkout}",
            "        with:",
            "          fetch-depth: 0  # validate --base needs the default branch history",
            f"      - uses: {setup_uv}",
            "      - name: Fetch the engineering and documentation skills",
            "        env:",
            "          SKILLS_REPO: ${{ vars.SKILLS_REPO }}",
            f'        run: git clone --depth 1 "$SKILLS_REPO" {SKILLS_DIR}',
        )
    )
    if checks:
        lines.extend(
            (
                f"      - name: Adopted engineering checks ({', '.join(checks)})",
                "        run: |",
                f"          {SKILLS_DIR}/software-engineering/scripts/engineering check full",
            )
        )
    lines.extend(
        (
            f"      - name: Documentation validation against origin/{branch}",
            "        run: |",
            (
                f"          {SKILLS_DIR}/documentation/scripts/documentation validate "
                f"--base origin/{branch}"
            ),
        )
    )
    return "\n".join(lines) + "\n"
