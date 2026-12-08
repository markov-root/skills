"""Configuration, dictionaries and suppression (ADR 0010 §9).

Discovery: --config, else the nearest .writing.toml above the first input,
else ~/.config/writing/config.toml (user values are the base; project values
override). Words and ignores live in plain sidecar files written by
`writing words add` / `writing ignore` (stdlib has no TOML writer):

  <project>/.writing-words.txt      one word per line
  <project>/.writing-ignores.jsonl  {"id"|"rule"+"match", "reason", "date"}
  ~/.config/writing/words.txt, ~/.config/writing/ignores.jsonl  (user scope)

Suppressed findings are counted by mechanism, never dropped silently.
"""

from __future__ import annotations

import datetime as _dt
import json
import os
import re
import subprocess
import tomllib
from dataclasses import dataclass, field

from .contract import USAGE, CliError

DEFAULTS: dict = {
    "language": "auto",  # auto: detect en-US/en-GB from the text (variant.py)
    "private": False,
    "allow_remote": True,
    "max_cost_usd": 1.0,
    "checks": {
        "copyedit": {
            "models": ["codex-default", "glm"],
            "chunk_words": 600,
            "parallel": 6,
            "runs": 1,
            "timeout_s": 300,
        },
        "grammar": {
            "disable_rules": [
                "ENGLISH_WORD_REPEAT_BEGINNING_RULE",
                "EN_UNPAIRED_QUOTES",
                "EN_UNPAIRED_BRACKETS",
                "WHITESPACE_RULE",
            ]
        },
        "spelling": {"disable_rules": []},
        "markdown": {
            "engine": "rumdl",
            "disable_rules": ["MD013", "MD041", "MD033", "MD034", "MD057"],
        },
        "links": {"offline": False, "timeout_s": 15, "exclude": []},
        "ai": {"enabled": False},
    },
    "engines": {
        "languagetool": {
            "url": "",
            "auto_start": True,
            "port": 8081,
            "image": "erikvl87/languagetool:latest",
            "container": "writing-languagetool",
            "java_xmx": "1g",
            "lifecycle": "per-run",  # per-run: start for a run, stop after | persistent
        },
    },
    "mask_warn_ratio": 0.35,
    "comments": "hide",  # hide | check: reviewer comments and tracked deletions
}

LANGUAGES = ("auto", "en-US", "en-GB")


def _merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        out[k] = (
            _merge(out[k], v)
            if isinstance(v, dict) and isinstance(out.get(k), dict)
            else v
        )
    return out


def user_dir() -> str:
    return os.path.join(
        os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")), "writing"
    )


def state_dir() -> str:
    return os.path.join(
        os.environ.get("XDG_STATE_HOME", os.path.expanduser("~/.local/state")),
        "writing",
    )


def _find_up(start: str, name: str) -> str | None:
    d = os.path.abspath(
        start if os.path.isdir(start) else os.path.dirname(start) or "."
    )
    home = os.path.expanduser("~")
    while True:
        cand = os.path.join(d, name)
        if os.path.isfile(cand):
            return cand
        parent = os.path.dirname(d)
        if parent == d or d == home:
            return None
        d = parent


def _git_root(start: str) -> str | None:
    d = (
        start
        if os.path.isdir(start)
        else os.path.dirname(os.path.abspath(start)) or "."
    )
    try:
        out = subprocess.run(
            ["git", "-C", d, "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None if out.returncode == 0 else None


@dataclass
class Config:
    values: dict
    sources: dict  # key -> file it came from
    project_root: str
    project_file: str | None
    user_file: str | None
    words: set = field(default_factory=set)
    ignores: list = field(default_factory=list)

    def get(self, *keys, default=None):
        cur = self.values
        for k in keys:
            if not isinstance(cur, dict) or k not in cur:
                return default
            cur = cur[k]
        return cur

    def with_language(self, language: str) -> "Config":
        """Pin the resolved language without mutating the shared DEFAULTS dict."""
        self.values = {**self.values, "language": language}
        return self

    def explain(self) -> dict:
        return {
            "values": self.values,
            "project_root": self.project_root,
            "project_file": self.project_file,
            "user_file": self.user_file,
            "words": len(self.words),
            "ignores": len(self.ignores),
        }


def _load_toml(path: str) -> dict:
    try:
        with open(path, "rb") as fh:
            return tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise CliError(USAGE, f"{path}: {exc}", "bad-config") from exc


def _read_words(path: str) -> set:
    try:
        with open(path, encoding="utf-8") as fh:
            return {w.strip() for w in fh if w.strip() and not w.startswith("#")}
    except FileNotFoundError:
        return set()


def _read_ignores(path: str) -> list:
    out = []
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    out.append(json.loads(line))
    except FileNotFoundError:
        pass
    except json.JSONDecodeError as exc:
        raise CliError(USAGE, f"{path}: bad JSON line ({exc})", "bad-config") from exc
    return out


def load(explicit: str | None, first_input: str | None) -> Config:
    values = DEFAULTS
    user_file = os.path.join(user_dir(), "config.toml")
    user_file = user_file if os.path.isfile(user_file) else None
    sources: dict = {}
    if user_file:
        values = _merge(values, _load_toml(user_file))
    project_file = explicit
    if explicit and not os.path.isfile(explicit):
        raise CliError(USAGE, f"--config {explicit}: no such file", "bad-config")
    if not project_file and first_input and os.path.exists(first_input):
        project_file = _find_up(first_input, ".writing.toml")
    if project_file:
        values = _merge(values, _load_toml(project_file))
    if project_file:
        root = os.path.dirname(os.path.abspath(project_file))
    elif first_input and os.path.exists(first_input):
        own = (os.path.abspath(first_input) if os.path.isdir(first_input)
               else os.path.dirname(os.path.abspath(first_input)))
        root = _git_root(first_input) or own
    else:
        root = os.getcwd()
    if values.get("language") not in LANGUAGES:
        raise CliError(
            USAGE,
            f"language must be one of {LANGUAGES} (English only, ADR 0010)",
            "bad-config",
        )
    cfg = Config(values, sources, root, project_file, user_file)
    cfg.words = (
        _read_words(os.path.join(user_dir(), "words.txt"))
        | _read_words(os.path.join(root, ".writing-words.txt"))
        | set(cfg.get("dictionary", "words", default=[]) or [])
    )
    for f in cfg.get("dictionary", "files", default=[]) or []:
        cfg.words |= _read_words(os.path.join(root, f))
    cfg.ignores = (
        _read_ignores(os.path.join(user_dir(), "ignores.jsonl"))
        + _read_ignores(os.path.join(root, ".writing-ignores.jsonl"))
        + list(cfg.get("ignore", default=[]) or [])
    )
    return cfg


def add_words(cfg: Config, words: list[str], scope: str) -> str:
    path = os.path.join(
        user_dir() if scope == "user" else cfg.project_root,
        "words.txt" if scope == "user" else ".writing-words.txt",
    )
    os.makedirs(os.path.dirname(path), exist_ok=True)
    have = _read_words(path)
    new = [w for w in dict.fromkeys(words) if w not in have]
    with open(path, "a", encoding="utf-8") as fh:
        for w in new:
            fh.write(w + "\n")
    return path


def add_ignores(cfg: Config, entries: list[dict], scope: str) -> str:
    path = os.path.join(
        user_dir() if scope == "user" else cfg.project_root,
        "ignores.jsonl" if scope == "user" else ".writing-ignores.jsonl",
    )
    os.makedirs(os.path.dirname(path), exist_ok=True)
    today = _dt.date.today().isoformat()
    with open(path, "a", encoding="utf-8") as fh:
        for e in entries:
            fh.write(json.dumps({**e, "date": today}) + "\n")
    return path


# ----------------------------------------------------------------- suppression
_INLINE = re.compile(r"<!--\s*writing-(ignore|disable|enable)\b([^>]*?)-->")


def inline_directives(text: str):
    """[(kind, checks:set|None, rule|None, line_index)] for each directive comment."""
    out = []
    for m in _INLINE.finditer(text):
        arg = m.group(2).strip()
        checks, rule = None, None
        if arg:
            parts = arg.split("/", 1)
            checks = {c.strip() for c in parts[0].split(",") if c.strip()}
            rule = parts[1].strip() if len(parts) > 1 else None
        out.append((m.group(1), checks, rule, text.count("\n", 0, m.start()), m.end()))
    return out


def suppress(
    findings: list, docs: list, cfg: Config, disabled_by_check: dict
) -> tuple[list, dict]:
    """Apply dictionary, rule disables, ignore entries and inline comments; count each."""
    counts = {"dictionary": 0, "rule": 0, "ignore": 0, "inline": 0}
    words_lower = {w.lower() for w in cfg.words}
    ids = {e["id"] for e in cfg.ignores if "id" in e}
    pairs = {(e.get("rule"), e.get("match")) for e in cfg.ignores if "rule" in e}
    inline_by_path = {}
    for d in docs:
        inline_by_path[d.path] = (inline_directives(d.text), d)
    kept = []
    for f in findings:
        if f.rule in set(disabled_by_check.get(f.check, ())):
            counts["rule"] += 1
            continue
        if (
            f.check in ("spelling", "copyedit")
            and f.category in ("spelling", "TYPOS")
            and (f.match in cfg.words or f.match.lower() in words_lower)
        ):
            counts["dictionary"] += 1
            continue
        if f.id in ids or (f.rule, f.match) in pairs or (f.rule, None) in pairs:
            counts["ignore"] += 1
            continue
        directives, doc = inline_by_path.get(f.path, ([], None))
        if directives and doc is not None and _inline_suppressed(f, directives, doc):
            counts["inline"] += 1
            continue
        kept.append(f)
    return kept, counts


def _inline_suppressed(f, directives, doc) -> bool:
    line_idx = doc.text.count("\n", 0, f.offset)
    disabled = None  # None = not inside a disable block; else set of checks or {"*"}
    for kind, checks, rule, dline, end in directives:
        if end > f.offset and kind != "ignore":
            break
        applies = checks is None or f.check in checks
        rule_ok = rule is None or rule == f.rule
        if kind == "ignore" and applies and rule_ok and dline + 1 == line_idx:
            return True
        if (
            kind == "ignore"
            and applies
            and rule_ok
            and dline == line_idx
            and end <= f.offset
        ):
            return True
        if kind == "disable" and end <= f.offset and applies and rule_ok:
            disabled = True
        if kind == "enable" and end <= f.offset and applies:
            disabled = None
    return bool(disabled)
