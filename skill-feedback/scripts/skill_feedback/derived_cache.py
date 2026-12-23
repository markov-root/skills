"""Invalidation-safe caches of pure derived results (task 0073).

Every cache lives under ``<feedback home>/cache/``, is private (0700 directory, 0600
files), fails open (an unreadable or malformed cache is empty; an unwritable one is
skipped) and is never consulted when ``SKILL_FEEDBACK_CACHE=0``. A cache only lets a
command skip work whose result it already knows, so command output is identical with
and without it.

* :class:`KeySet` holds SHA-256 digests of inputs that already passed a pure check: a
  ledger line that validates, or a note text with no privacy findings. The file is bound
  to a fingerprint of the source of the code that defines the check, so a release that
  changes the check starts from an empty set. A hit skips the check; anything else runs
  it, and only a pass is remembered.
* :func:`read_json` / :func:`write_json` back small keyed records, such as the derived
  feature lists ``features`` stores against a fingerprint of the capability's artifact.
* :data:`LEDGER_PROJECTION_FILE` is doctor's append-verified ledger projection
  (``ledger_projection``); :func:`discard_ledger_projection` deletes it when the ledger
  is rewritten.

Imports nothing from the package: callers pass the feedback home.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

CACHE_ENV = "SKILL_FEEDBACK_CACHE"
CACHE_DIRNAME = "cache"
_OFF = frozenset({"0", "false", "no", "off"})
_KEYSET_FORMAT = b"skill-feedback-keyset/v1"
_DIGEST_SIZE = 32
_PACKAGE = Path(__file__).resolve().parent
LEDGER_PROJECTION_FILE = "ledger-projection.json"


def enabled() -> bool:
    """False when ``SKILL_FEEDBACK_CACHE`` is 0/false/no/off."""
    return os.environ.get(CACHE_ENV, "").strip().lower() not in _OFF


def cache_dir(home: Path) -> Path:
    return Path(home) / CACHE_DIRNAME


def code_fingerprint(*modules: str) -> str | None:
    """SHA-256 over the Python version and the source bytes of package *modules*.

    None when a module cannot be read, which disables the cache that needed it.
    """
    digest = hashlib.sha256(_KEYSET_FORMAT)
    digest.update(f"\0{sys.version_info[0]}.{sys.version_info[1]}".encode())
    for module in modules:
        try:
            source = (_PACKAGE / f"{module}.py").read_bytes()
        except OSError:
            return None
        digest.update(b"\0" + module.encode() + b"\0")
        digest.update(hashlib.sha256(source).digest())
    return digest.hexdigest()


def _write_private(path: Path, data: bytes) -> bool:
    """Atomically replace *path* with *data* (0600, in a 0700 directory).

    Not fsynced: a cache lost on power loss is only rebuilt. False on any failure.
    """
    try:
        path.parent.mkdir(mode=0o700, exist_ok=True)
        if path.parent.stat().st_mode & 0o077:
            path.parent.chmod(0o700)
        fd, raw = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    except OSError:
        return False
    temp = Path(raw)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        temp.chmod(0o600)
        os.replace(temp, path)
        return True
    except OSError:
        return False
    finally:
        try:
            temp.unlink()
        except OSError:
            pass


write_private = _write_private


def discard_ledger_projection(home: Path) -> None:
    """Delete the ledger projection and any temporary copy of it, even with caching off.

    Called by every ledger rewrite (delete, retention, migration), under the exclusive
    event lock, so events removed from the ledger do not survive in the cache."""
    directory = cache_dir(home)
    for path in (
        directory / LEDGER_PROJECTION_FILE,
        *directory.glob(f".{LEDGER_PROJECTION_FILE}.*"),
    ):
        try:
            path.unlink()
        except OSError:
            pass


class KeySet:
    """Digests of inputs a pure check passed, bound to the check's code fingerprint.

    ``keep(key)`` marks an input as passing in this run; ``save()`` replaces the file
    with exactly the kept keys (so stale entries drop out) when they differ from what
    was loaded.
    """

    def __init__(self, path: Path, fingerprint: str) -> None:
        self.path = Path(path)
        self.fingerprint = fingerprint
        self._known: set[bytes] = set()
        self._kept: set[bytes] = set()
        self._load()

    @classmethod
    def open(cls, home: Path, name: str, *modules: str) -> "KeySet | None":
        """The named key set under *home*, or None when caching is off or impossible.

        An absent store is never created: a cache is only used inside an existing one.
        """
        if not enabled() or not Path(home).is_dir():
            return None
        fingerprint = code_fingerprint(*modules)
        if fingerprint is None:
            return None
        return cls(cache_dir(home) / f"{name}.keys", fingerprint)

    @staticmethod
    def key(text: str) -> bytes:
        return hashlib.sha256(text.encode("utf-8", "surrogatepass")).digest()

    def _load(self) -> None:
        try:
            data = self.path.read_bytes()
        except OSError:
            return
        header = _KEYSET_FORMAT + b"\n" + self.fingerprint.encode() + b"\n"
        if not data.startswith(header):
            return
        body = memoryview(data)[len(header) :]
        if len(body) % _DIGEST_SIZE:
            return
        self._known = {
            bytes(body[start : start + _DIGEST_SIZE])
            for start in range(0, len(body), _DIGEST_SIZE)
        }

    def __contains__(self, key: bytes) -> bool:
        return key in self._known

    def keep(self, key: bytes) -> None:
        self._kept.add(key)

    def save(self) -> bool:
        """Persist the kept keys; True when the file was (re)written."""
        if self._kept == self._known:
            return False
        header = _KEYSET_FORMAT + b"\n" + self.fingerprint.encode() + b"\n"
        written = _write_private(self.path, header + b"".join(sorted(self._kept)))
        if written:
            self._known = set(self._kept)
        return written


def read_json(home: Path, name: str) -> dict:
    """A cached JSON object, or ``{}`` when caching is off, absent or unreadable."""
    if not enabled():
        return {}
    try:
        value = json.loads((cache_dir(home) / name).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def write_json(home: Path, name: str, value: dict) -> bool:
    """Persist *value* when caching is on and the store exists; False otherwise."""
    if not enabled() or not Path(home).is_dir():
        return False
    # Insertion order is kept: a cached value must serialize exactly as computed.
    data = json.dumps(value, separators=(",", ":")).encode()
    return _write_private(cache_dir(home) / name, data + b"\n")


def tree_fingerprint(root: Path) -> str | None:
    """SHA-256 over (relative path, size, mtime_ns) of every file under *root*.

    ``__pycache__`` directories are skipped. Any change to a file in the tree (an
    edit, an added or removed file, a new release copied over it) changes the
    fingerprint. None when the tree cannot be walked.
    """
    digest = hashlib.sha256(b"skill-feedback-tree/v1")
    root = Path(root)
    entries = []
    try:
        for directory, dirnames, filenames in os.walk(root, onerror=_raise):
            dirnames[:] = sorted(d for d in dirnames if d != "__pycache__")
            for filename in filenames:
                path = os.path.join(directory, filename)
                stat = os.stat(path)
                entries.append(
                    (os.path.relpath(path, root), stat.st_size, stat.st_mtime_ns)
                )
    except OSError:
        return None
    for relative, size, mtime in sorted(entries):
        digest.update(f"{relative}\0{size}\0{mtime}\n".encode("utf-8", "surrogatepass"))
    return digest.hexdigest()


def _raise(error: OSError) -> None:
    raise error
