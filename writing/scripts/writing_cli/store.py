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
            findings = [json.loads(l) for l in fh if l.strip()]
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
