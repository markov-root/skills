"""Explicit scope, observed roots, and Manager-owned state."""

from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import tempfile

from .artifacts import Refusal

HARNESSES = ("claude-code", "codex", "opencode", "pi")
# Vercel places these; pi gets a link instead because Vercel copies into its directory.
VERCEL_AGENTS = ("claude-code", "codex", "opencode")
# Harnesses that read only their own directory get a link to the shared placement.
LINKED = ("codex", "opencode", "pi")


# Vercel skills 1.5.23 "universal" agents (project directory .agents/skills) and
# their global directory; None means Vercel falls back to the shared directory.
# Re-derive from the pinned adapter's agent table whenever the pin changes.
UNIVERSAL_AGENTS = {
    "amp": "{config}/agents/skills",
    "antigravity": "{home}/.gemini/antigravity/skills",
    "antigravity-cli": "{home}/.gemini/antigravity-cli/skills",
    "cline": "{home}/.agents/skills",
    "codex": "{codex}/skills",
    "cursor": "{home}/.cursor/skills",
    "deepagents": "{home}/.deepagents/agent/skills",
    "dexto": "{home}/.agents/skills",
    "firebender": "{home}/.firebender/skills",
    "gemini-cli": "{home}/.gemini/skills",
    "github-copilot": "{home}/.copilot/skills",
    "kimi-code-cli": "{home}/.agents/skills",
    "loaf": "{home}/.agents/skills",
    "opencode": "{config}/opencode/skills",
    "replit": "{config}/agents/skills",
    "warp": "{home}/.agents/skills",
    "zed": "{home}/.agents/skills",
    "promptscript": None,
    "universal": "{config}/agents/skills",
}


class Environment:
    def __init__(self, scope="global", project=None, state_dir=None, command=None):
        self.scope = scope
        self.project = Path(project or Path.cwd()).resolve()
        self.home = Path.home()
        self.command = command or ["npx", "--yes", "skills@1.5.23"]
        if (
            not isinstance(self.command, list)
            or not self.command
            or not all(isinstance(x, str) and x for x in self.command)
        ):
            raise Refusal("skills command must be a nonempty JSON argv array")
        if scope == "project":
            self.shared = self.project / ".agents/skills"
            self.native = {
                "claude-code": self.project / ".claude/skills",
                "codex": self.project / ".codex/skills",
                "opencode": self.project / ".opencode/skills",
                "pi": self.project / ".pi/skills",
            }
            default = self.project / ".skill-manager/v1"
        else:
            self.shared = self.home / ".agents/skills"
            self.native = {
                "claude-code": Path(
                    os.environ.get("CLAUDE_CONFIG_DIR") or self.home / ".claude"
                )
                / "skills",
                "codex": Path(os.environ.get("CODEX_HOME") or self.home / ".codex")
                / "skills",
                "opencode": Path(
                    os.environ.get("XDG_CONFIG_HOME") or self.home / ".config"
                )
                / "opencode/skills",
                "pi": Path(
                    os.environ.get("PI_CODING_AGENT_DIR") or self.home / ".pi/agent"
                )
                / "skills",
            }
            default = (
                Path(os.environ.get("XDG_STATE_HOME") or self.home / ".local/state")
                / "skill-manager/v1"
            )
        self.state_dir = (
            Path(state_dir).expanduser().resolve() if state_dir else default
        )

    def roots(self):
        return {
            h: list(dict.fromkeys([self.shared, self.native[h]])) for h in HARNESSES
        }

    def placement(self, name):
        # Vercel universal agents write shared; Claude writes a harness symlink.
        return {
            "claude-code": self.native["claude-code"] / name,
            "codex": self.shared / name,
            "opencode": self.shared / name,
        }

    def links(self, name):
        """Native paths that should resolve to the shared placement after a sync."""
        return {
            h: self.native[h] / name
            for h in LINKED
            if self.native[h] != self.shared
        }

    def universal_dirs(self):
        """Each universal agent's directory as the pinned adapter computes it."""
        if self.scope == "project":
            return {agent: self.shared for agent in UNIVERSAL_AGENTS}
        values = {
            "home": str(self.home),
            "config": os.environ.get("XDG_CONFIG_HOME") or str(self.home / ".config"),
            "codex": (os.environ.get("CODEX_HOME") or "").strip()
            or str(self.home / ".codex"),
        }
        return {
            agent: Path(template.format(**values)) if template else self.shared
            for agent, template in UNIVERSAL_AGENTS.items()
        }

    def harness_present(self, harness):
        # A harness counts as installed when its configuration directory exists.
        return self.native[harness].parent.exists()

    def binding(self):
        return {
            "scope": self.scope,
            "shared": str(self.shared),
            "native": {k: str(v) for k, v in self.native.items()},
            "state_dir": str(self.state_dir),
            "command": self.command,
        }

    def state(self):
        path = self.state_dir / "state.json"
        if not path.exists():
            return {"schema_version": 1, "skills": {}, "launchers": {}}
        data = json.loads(path.read_text())
        if (
            data.get("schema_version") != 1
            or not isinstance(data.get("skills"), dict)
            or not isinstance(data.get("launchers"), dict)
        ):
            raise Refusal(
                "unsupported Manager state; preserve it and inspect before migration"
            )
        return data

    def save(self, state):
        atomic_json(self.state_dir / "state.json", state)

    @contextmanager
    def lock(self):
        self.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        with (self.state_dir / "operation.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise Refusal(
                    "another Manager operation holds this state lock"
                ) from exc
            yield


def compatible_binding(stored, current):
    """Whether a receipt's binding still describes this installation.

    Harnesses added in a later release (pi in 0.2.0) are absent from older
    receipts; every harness the receipt does name must still match.
    """
    if not isinstance(stored, dict):
        return False
    stored, current = dict(stored), dict(current)
    old_native, new_native = stored.pop("native", {}), current.pop("native", {})
    return stored == current and all(
        new_native.get(k) == v for k, v in old_native.items()
    )


def atomic_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=".manager-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(data, stream, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)
