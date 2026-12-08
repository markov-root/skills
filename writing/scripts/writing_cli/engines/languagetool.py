"""`grammar` and `spelling` on a LanguageTool server (ADR 0010 §1, §10).

An optional, local, deterministic layer independent of the model: research 0004
found it catches typography and consistency defects the copyedit prompt skips.
One HTTP call per selection serves both checks (cached per process). Offsets
come back in UTF-16 units of the AnnotatedText; they are mapped to code points
of the original document, so markup never shifts a location.
"""

from __future__ import annotations

import fcntl
import json
import os
import shutil
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from .base import Availability, Engine, finding

PINNED_IMAGE = (
    "erikvl87/languagetool@sha256:"
    "4010609d184061db012accb65526349cddc7c15166c150b8b6bf69e465ffd731"
)  # LT 6.8, 2026-11-25
MAX_REQUEST_CHARS = 20000
CANARY = "This are a canary sentence for the checker."

# LanguageTool category id -> (our category, severity); issueType "misspelling" -> spelling check
CATEGORY = {
    "GRAMMAR": ("grammar", "error"),
    "CONFUSED_WORDS": ("wrong-word", "error"),
    "CASING": ("capitalization", "error"),
    "PUNCTUATION": ("punctuation", "warning"),
    "TYPOGRAPHY": ("typography", "warning"),
    "COMPOUNDING": ("compounding", "warning"),
    "SEMANTICS": ("semantics", "warning"),
    "COLLOCATIONS": ("grammar", "warning"),
    "NONSTANDARD_PHRASES": ("usage", "warning"),
    "REDUNDANCY": ("redundancy", "info"),
    "STYLE": ("style", "info"),
    "PLAIN_ENGLISH": ("style", "info"),
    "TYPOS": ("typo", "error"),
    "MISC": ("misc", "warning"),
}
RULE_OVERRIDE = {
    "ENGLISH_WORD_REPEAT_RULE": ("repeated-word", "error"),
    "EN_A_VS_AN": ("article", "error"),
    "EN_WORD_COHERENCY": ("consistency", "warning"),
    "CONSECUTIVE_SPACES": ("typography", "warning"),
}

_cache: dict = {}
_cache_lock = threading.Lock()
_inflight: dict = {}
_start_lock = threading.Lock()


def _cfg(ctx) -> dict:
    return ctx["cfg"].get("engines", "languagetool", default={}) or {}


def base_url(ctx_or_cfg) -> str:
    c = (
        _cfg(ctx_or_cfg)
        if isinstance(ctx_or_cfg, dict) and "cfg" in ctx_or_cfg
        else ctx_or_cfg.get("engines", "languagetool", default={})
    )
    return (c.get("url") or f"http://127.0.0.1:{c.get('port', 8081)}").rstrip("/")


def _get(url: str, timeout: float = 3.0):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.load(r)


def _healthy(url: str) -> bool:
    try:
        langs = _get(url + "/v2/languages")
        return isinstance(langs, list) and any(
            l.get("longCode", "").startswith("en") for l in langs
        )
    except (OSError, ValueError, urllib.error.URLError):
        return False


def _server_version(url: str) -> str:
    try:
        req = urllib.request.Request(
            url + "/v2/check",
            data=urllib.parse.urlencode({"language": "en-US", "text": "ok"}).encode(),
        )
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.load(r).get("software", {}).get("version", "")
    except (OSError, ValueError, urllib.error.URLError):
        return ""


def _docker(*args, timeout=60):
    return subprocess.run(
        ["docker", *args], capture_output=True, text=True, timeout=timeout
    )


def lifecycle(action: str, cfg, persistent: bool = False) -> dict:
    c = cfg.get("engines", "languagetool", default={})
    url = base_url(cfg)
    name = c.get("container", "writing-languagetool")
    if c.get("url"):
        return {
            "ok": _healthy(url),
            "url": url,
            "managed": False,
            "note": "using a configured server; start/stop are not managed here",
        }
    if not shutil.which("docker"):
        return {
            "ok": False,
            "url": url,
            "error": "docker not found",
            "hint": [
                'install Docker, or set [engines.languagetool] url = "http://host:port"'
            ],
        }
    state = _docker(
        "ps", "-a", "--filter", f"name=^/{name}$", "--format", "{{.State}}"
    ).stdout.strip()
    if action == "status":
        return {
            "ok": _healthy(url),
            "url": url,
            "container": name,
            "state": state or "absent",
            "image": c.get("image") or PINNED_IMAGE,
        }
    if action == "stop":
        if state:
            _docker("rm", "-f", name)
        return {
            "ok": True,
            "container": name,
            "state": "removed" if state else "absent",
        }
    # start
    if _healthy(url):
        return {"ok": True, "url": url, "container": name, "state": "running"}
    if state and state != "running":
        _docker("start", name)
    elif not state:
        image = (
            c.get("image")
            if c.get("image") not in (None, "", "erikvl87/languagetool:latest")
            else PINNED_IMAGE
        )
        r = _docker(
            "run",
            "-d",
            "--name",
            name,
            "--restart",
            "unless-stopped" if persistent else "no",
            "-p",
            f"127.0.0.1:{c.get('port', 8081)}:8010",
            "-e",
            "Java_Xms=256m",
            "-e",
            f"Java_Xmx={c.get('java_xmx', '1g')}",
            image,
            timeout=600,
        )
        if r.returncode != 0:
            return {"ok": False, "url": url, "error": r.stderr.strip()[-400:]}
    for _ in range(90):
        if _healthy(url):
            return {"ok": True, "url": url, "container": name, "state": "running"}
        time.sleep(1)
    return {
        "ok": False,
        "url": url,
        "error": "server did not become healthy within 90 s",
    }


def _utf16_to_cp(s: str) -> list[int]:
    m = []
    for i, ch in enumerate(s):
        m.append(i)
        if ord(ch) > 0xFFFF:
            m.append(i)
    m.append(len(s))
    return m


def _check(url: str, annotation: list[dict], language: str) -> dict:
    form = {
        "language": language,
        "data": json.dumps({"annotation": annotation}),
        "level": "default",
    }
    req = urllib.request.Request(
        url + "/v2/check", data=urllib.parse.urlencode(form).encode()
    )
    with urllib.request.urlopen(req, timeout=300) as r:
        return json.load(r)


def _windows(doc) -> list[tuple[int, int]]:
    """Split the selection at paragraph boundaries into requests ≤ MAX_REQUEST_CHARS."""
    paras = doc.tm.paragraphs(doc.sel_start, doc.sel_end)
    if not paras:
        return []
    out, a, last = [], doc.sel_start, doc.sel_start
    for s, e in paras:
        if e - a > MAX_REQUEST_CHARS and last > a:
            out.append((a, last))
            a = last
        last = e
    out.append((a, max(last, a)))
    return out


def matches_for(doc, ctx) -> tuple[list[dict], int]:
    """All LanguageTool matches for doc's selection, cached; returns (matches, checked_chars)."""
    url = base_url(ctx)
    lang = ctx["cfg"].get("language", default="en-US")
    lang = "en-US" if lang == "auto" else lang  # unresolved outside `check`
    key = (url, doc.sha256, doc.sel_start, doc.sel_end, lang, doc.tm.comments_hidden)
    with _cache_lock:
        if key in _cache:
            return _cache[key]
        ev = _inflight.get(key)
        owner = ev is None
        if owner:
            ev = _inflight[key] = threading.Event()
    if not owner:
        ev.wait()
        with _cache_lock:
            if key in _cache:
                return _cache[key]
        raise RuntimeError("LanguageTool request failed in a sibling check")
    try:
        out, checked = [], 0
        for a, b in _windows(doc):
            resp = _check(url, doc.tm.annotation(a, b), lang)
            # AnnotatedText offsets count markup+text in UTF-16 units of text[a:b]
            cp = _utf16_to_cp(doc.text[a:b])
            for m in resp.get("matches", []):
                s16, l16 = m["offset"], m["length"]
                if s16 + l16 >= len(cp):
                    continue
                s, e = a + cp[s16], a + cp[s16 + l16]
                out.append({**m, "_start": s, "_end": e})
            checked += doc.tm.prose_chars(a, b)
        with _cache_lock:
            _cache[key] = (out, checked)
        return out, checked
    finally:
        with _cache_lock:
            _inflight.pop(key, None)
        ev.set()


# ---------------------------------------------------------------- per-run lifecycle
# Default `lifecycle = "per-run"`: a run that needs LanguageTool takes a lease,
# starting the container if necessary; at the end of the run the lease is
# dropped and, when no other live run holds one and the server is not pinned
# (`writing engine start`), the container is removed to free its memory.
# A file lock serialises "start + lease" against "release + stop" across processes.
_lease_held = False
_lease_info: dict = {}


def _state_paths():
    from .. import config as _config

    base = _config.state_dir()
    return (os.path.join(base, "languagetool-leases"), os.path.join(base, "languagetool.pinned"),
            os.path.join(base, "languagetool.lock"))


def _mode(cfg) -> str:
    return cfg.get("engines", "languagetool", "lifecycle", default="per-run")


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class _FileLock:
    def __init__(self, path):
        self.path = path

    def __enter__(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self.fh = open(self.path, "a")
        fcntl.flock(self.fh, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        fcntl.flock(self.fh, fcntl.LOCK_UN)
        self.fh.close()


def pinned() -> bool:
    return os.path.exists(_state_paths()[1])


def set_pinned(on: bool) -> None:
    leases, pin, _lock = _state_paths()
    os.makedirs(os.path.dirname(pin), exist_ok=True)
    if on:
        open(pin, "w").close()
    elif os.path.exists(pin):
        os.unlink(pin)


def acquire(cfg) -> dict:
    """Make the managed server available for this run and hold a lease on it."""
    global _lease_held
    url = base_url(cfg)
    c = cfg.get("engines", "languagetool", default={})
    if c.get("url"):
        return {"ok": _healthy(url), "managed": False}
    leases, _pin, lock = _state_paths()
    with _start_lock, _FileLock(lock):
        if not _lease_held:
            os.makedirs(leases, exist_ok=True)
            open(os.path.join(leases, str(os.getpid())), "w").close()
            _lease_held = True
        if _healthy(url):
            _lease_info.setdefault("container", "already-running")
            return {"ok": True}
        if not (c.get("auto_start", True) and shutil.which("docker")):
            return {"ok": False, "error": "no server at " + url}
        res = lifecycle("start", cfg, persistent=_mode(cfg) == "persistent")
        if res.get("ok"):
            _lease_info["container"] = "started-for-this-run" if _mode(cfg) == "per-run" else "started-persistent"
        return res


def release(cfg) -> dict | None:
    """Drop this run's lease; stop the container when nothing else needs it."""
    global _lease_held
    if not _lease_held:
        return None
    leases, _pin, lock = _state_paths()
    with _FileLock(lock):
        try:
            os.unlink(os.path.join(leases, str(os.getpid())))
        except FileNotFoundError:
            pass
        _lease_held = False
        others = []
        for name in os.listdir(leases) if os.path.isdir(leases) else []:
            if name.isdigit() and _alive(int(name)):
                others.append(int(name))
            else:
                try:
                    os.unlink(os.path.join(leases, name))  # stale lease from a crashed run
                except FileNotFoundError:
                    pass
        if others or pinned() or _mode(cfg) != "per-run":
            return {"stopped": False, "other_runs": len(others), "pinned": pinned()}
        lifecycle("stop", cfg)
        return {"stopped": True}


class LanguageTool(Engine):
    engine = "languagetool"

    def __init__(self, check: str):
        self.check = check
        self.summary = (
            "rule-based grammar, punctuation, typography and consistency (LanguageTool)"
            if check == "grammar"
            else "unknown words, grouped by word (LanguageTool)"
        )
        self.details = (
            "Local server, 127.0.0.1 only. Starts on demand when [engines.languagetool] "
            "auto_start (default). Noisy rules disabled by default: see `writing explain config`."
        )

    def availability(self, ctx) -> Availability:
        url = base_url(ctx)
        c = _cfg(ctx)
        if c.get("url"):
            if not _healthy(url):
                return Availability(False, reason="no server at " + url, hint=["writing doctor"])
            return Availability(True, version=_server_version(url) or "?")
        if not shutil.which("docker") and not _healthy(url):
            return Availability(False, reason="no server at " + url,
                                hint=["install Docker, or set [engines.languagetool] url"])
        res = acquire(ctx["cfg"])
        if not res.get("ok"):
            return Availability(False, reason=f"LanguageTool could not start: {res.get('error')}",
                                hint=["writing engine start languagetool", "writing doctor"])
        return Availability(True, version=_server_version(url) or "?")

    def canary(self, ctx):
        try:
            resp = _check(base_url(ctx), [{"text": CANARY}], "en-US")
        except (OSError, ValueError, urllib.error.URLError) as exc:
            return False, f"request failed: {exc}"
        n = sum(
            1
            for m in resp.get("matches", [])
            if m["rule"].get("issueType") != "misspelling"
        )
        return n >= 1, f"expected a grammar match in {CANARY!r}, got {n}"

    def run(self, docs, ctx, out) -> None:
        out.meta["container"] = _lease_info.get("container", "configured-server")
        out.meta["lifecycle"] = "pinned" if pinned() else _mode(ctx["cfg"])
        for d in docs:
            matches, checked = matches_for(d, ctx)
            out.checked_chars += checked
            for m in matches:
                rule = m["rule"]
                spelling = rule["id"].startswith(("MORFOLOGIK_RULE", "HUNSPELL_RULE", "SPELLING_RULE"))
                if spelling != (self.check == "spelling"):
                    continue
                if spelling:
                    cat, sev = "spelling", "warning"
                else:
                    cat, sev = RULE_OVERRIDE.get(rule["id"]) or CATEGORY.get(
                        rule.get("category", {}).get("id", "MISC"), ("misc", "warning")
                    )
                sugg = [r["value"] for r in m.get("replacements", [])[:5]]
                cx = m.get("context") or {}
                extra = {}
                if d.tm.is_prose_span(m["_start"], m["_end"]) and "text" in cx:
                    co = cx.get("offset", 0)
                    extra["expect"] = cx["text"][co : co + cx.get("length", 0)]
                out.findings.append(
                    finding(
                        self,
                        d,
                        m["_start"],
                        m["_end"] - m["_start"],
                        rule["id"],
                        cat,
                        sev,
                        m.get("message", ""),
                        sugg,
                        lt_category=rule.get("category", {}).get("id"),
                        **extra,
                    )
                )
