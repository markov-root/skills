"""Run store under ${XDG_STATE_HOME:-~/.local/state}/writing/runs/<run_id>/.

Holds what `findings`, `diff`, `rerun`, `--baseline` and `fix` need: the run's
request, per-input hashes, and findings (with short contexts, never whole
texts). `fix` backups live beside the run that produced them. Retention: the
newest 200 runs or 30 days, whichever keeps more; `writing runs prune` applies it.
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import time

from . import config
from .contract import USAGE, CliError

KEEP_RUNS, KEEP_DAYS = 200, 30


def runs_dir() -> str:
    return os.path.join(config.state_dir(), "runs")


def new_run_id() -> str:
    return time.strftime("%Y%m%dT%H%M%S", time.gmtime()) + "-" + secrets.token_hex(3)


def run_path(run_id: str) -> str:
    if not run_id or "/" in run_id or run_id.startswith("."):
        raise CliError(USAGE, f"bad run id {run_id!r}", "bad-run-id")
    return os.path.join(runs_dir(), run_id)


def save(run_id: str, record: dict, findings: list[dict]) -> str:
    d = run_path(run_id)
    os.makedirs(d, exist_ok=True)
    tmp = os.path.join(d, "run.json.tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(record, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, os.path.join(d, "run.json"))
    with open(os.path.join(d, "findings.jsonl"), "w", encoding="utf-8") as fh:
        for f in findings:
            fh.write(json.dumps(f, ensure_ascii=False) + "\n")
    return d


def load(run_id: str) -> tuple[dict, list[dict]]:
    if run_id == "last":
        run_id = latest()
    d = run_path(run_id)
    try:
        with open(os.path.join(d, "run.json"), encoding="utf-8") as fh:
            record = json.load(fh)
        with open(os.path.join(d, "findings.jsonl"), encoding="utf-8") as fh:
            findings = [json.loads(line) for line in fh if line.strip()]
    except FileNotFoundError as exc:
        raise CliError(
            USAGE, f"no stored run {run_id!r}", "no-such-run", ["writing runs list"]
        ) from exc
    return record, findings


def list_runs() -> list[str]:
    try:
        return sorted(n for n in os.listdir(runs_dir()) if not n.startswith("."))
    except FileNotFoundError:
        return []


def latest() -> str:
    runs = [
        r
        for r in list_runs()
        if os.path.isfile(os.path.join(runs_dir(), r, "run.json"))
    ]
    if not runs:
        raise CliError(
            USAGE, "no stored runs yet", "no-such-run", ["writing check FILE"]
        )
    return runs[-1]


def prune(apply: bool) -> dict:
    runs = list_runs()
    cutoff = time.time() - KEEP_DAYS * 86400
    doomed = []
    for i, r in enumerate(runs):
        newest_enough = i >= len(runs) - KEEP_RUNS
        recent = os.path.getmtime(os.path.join(runs_dir(), r)) >= cutoff
        if not newest_enough and not recent:
            doomed.append(r)
    if apply:
        for r in doomed:
            shutil.rmtree(os.path.join(runs_dir(), r), ignore_errors=True)
    return {"runs": len(runs), "prunable": doomed, "applied": apply}


def _write_private(path, content: bytes):
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "wb") as file:
        file.write(content)
        file.flush()
        os.fsync(file.fileno())


def _sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def save_capture(run_id, record, envelope, include_text, model_cache=None):
    """Publish a whole private capture only once its manifest is durable."""
    from hashlib import sha256
    from tempfile import TemporaryDirectory

    from . import emissions

    destination = run_path(run_id)
    os.makedirs(runs_dir(), mode=0o700, exist_ok=True)
    with TemporaryDirectory(prefix=".capture-", dir=runs_dir()) as parent:
        stage = os.path.join(parent, run_id)
        os.mkdir(stage, 0o700)
        files = {
            "run.json": (emissions.compact(record) + "\n").encode(),
            "findings.jsonl": "".join(
                emissions.compact(finding) + "\n" for finding in envelope["data"]["findings"]
            ).encode(),
            "emissions.json": (emissions.compact(envelope) + "\n").encode(),
        }
        if model_cache:
            files["model-cache.json"] = (emissions.compact(model_cache) + "\n").encode()
        for name, content in files.items():
            _write_private(os.path.join(stage, name), content)
        manifest = {
            "version": 1,
            "run_id": run_id,
            "include_text": include_text,
            "files": {name: sha256(content).hexdigest() for name, content in files.items()},
        }
        _write_private(os.path.join(stage, "emissions.manifest.json"),
                       (emissions.compact(manifest) + "\n").encode())
        _sync_directory(stage)
        os.rename(stage, destination)
        _sync_directory(runs_dir())
    return destination


def load_capture(run_id, *, include_text=False, with_model_cache=False):
    """Read the sealed revision without consulting the input files or engines."""
    from hashlib import sha256
    from pathlib import Path

    from . import emissions
    from .contract import INTEGRITY, UNAVAILABLE

    if run_id == "last":
        run_id = latest()
    path = Path(run_path(run_id))
    manifest_path = path / "emissions.manifest.json"
    if not manifest_path.is_file():
        if (path / "emissions.json").exists():
            raise CliError(INTEGRITY, f"capture {run_id} has no commit manifest", "emissions-integrity")
        legacy, _ = load(run_id)  # Distinguish a legacy run from a bad run ID.
        if legacy.get("request", {}).get("emit"):
            raise CliError(INTEGRITY, f"capture {run_id} has no commit manifest", "emissions-integrity")
        raise CliError(UNAVAILABLE, f"run {run_id} has no emissions capture", "no-capture")
    try:
        manifest = json.loads(manifest_path.read_bytes())
        required = {"run.json", "findings.jsonl", "emissions.json"}
        manifest_files = set(manifest["files"])
        if (manifest["version"] != 1 or manifest["run_id"] != run_id
                or type(manifest["include_text"]) is not bool
                or not required <= manifest_files <= required | {"model-cache.json"}):
            raise ValueError("invalid capture manifest")
        if path.is_symlink() or path.stat().st_mode & 0o077:
            raise ValueError("capture directory is not owner-only")
        if manifest_path.is_symlink() or manifest_path.stat().st_mode & 0o077:
            raise ValueError("capture manifest is not owner-only")
        stored = {}
        for name, expected in manifest["files"].items():
            file = path / name
            if file.is_symlink() or file.stat().st_mode & 0o077:
                raise ValueError(f"{name} is not owner-only")
            payload = file.read_bytes()
            if sha256(payload).hexdigest() != expected:
                raise ValueError(f"{name} hash mismatch")
            stored[name] = payload
        captured = json.loads(stored["emissions.json"])
        record = json.loads(stored["run.json"])
        if captured["data"]["run_id"] != run_id or record["run_id"] != run_id:
            raise ValueError("capture run ID differs from manifest")
        if (record["checks"] != captured["data"]["checks"]
                or record["language"] != captured["data"]["language"]):
            raise ValueError("capture check receipts or language differ from run record")
        # Split on LF only: JSON permits Unicode line separators inside strings.
        findings = [json.loads(line) for line in stored["findings.jsonl"].split(b"\n") if line]
        if findings != captured["data"]["findings"]:
            raise ValueError("capture finding list differs from run record")
        cache = json.loads(stored["model-cache.json"]) if with_model_cache and "model-cache.json" in stored else {}
        if not isinstance(cache, dict):
            raise ValueError("invalid model cache index")
        if cache:
            from .model_cache import CACHE_VERSION
            from .signal_gate import served_model_group

            receipts = {item["id"]: item for item in captured["data"]["emissions"]["provenance"]["producers"]}
            for key, entry in cache.items():
                producer = receipts[entry["receipt_id"]]
                if (producer["cache_key"] != key
                        or producer["state"] != "ran" or entry["unit_ids"] != producer["cache_unit_ids"]
                        or entry["served_family"] != served_model_group(producer)
                        or entry["served_model"] != producer["served_model"]
                        or not isinstance(entry["payload"], (dict, list))):
                    raise ValueError("model cache entry does not match its producer receipt")
            cache = {key: entry for key, entry in cache.items() if entry["policy"] == CACHE_VERSION}
    except (AttributeError, KeyError, OSError, TypeError, ValueError) as exc:
        raise CliError(INTEGRITY, f"unusable capture {run_id}: {exc}", "emissions-integrity") from exc
    emissions.validate(captured, include_text=manifest["include_text"])
    if include_text and not manifest["include_text"]:
        raise CliError(UNAVAILABLE, f"run {run_id} did not capture display text", "no-display-snapshot")
    return (captured, cache) if with_model_cache else captured


def baseline_path(name):
    import re
    from pathlib import Path

    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}", name):
        raise CliError(USAGE, f"invalid baseline name {name!r}", "bad-reference-name")
    return Path(config.state_dir()) / "baselines" / (name + ".json")


def save_baseline(reference):
    from tempfile import TemporaryDirectory

    from .emissions import compact

    destination = baseline_path(reference["id"])
    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".baseline-", dir=destination.parent) as stage:
        temporary = os.path.join(stage, "baseline.json")
        _write_private(temporary, (compact(reference) + "\n").encode())
        os.replace(temporary, destination)
        _sync_directory(destination.parent)
    return destination
