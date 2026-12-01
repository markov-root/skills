"""Contract v1: exit codes and the single stdout envelope (ADR 0010 §5-§6).

Shape B (nested ``data``), matching the portfolio CLI layer (dedup ADR 0009).
Every command writes exactly one JSON object to stdout; progress goes to stderr.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field

CLI_NAME = "writing"
ENVELOPE_VERSION = 1
CONTRACT_VERSION = 1

OK, ERROR, USAGE, UNAVAILABLE, REFUSED, INTEGRITY = 0, 1, 2, 3, 4, 5
FOUND, PARTIAL, INTERRUPTED = 10, 12, 130
SUCCESS_CODES = (OK, FOUND, PARTIAL)
STATUS_BY_CODE = {
    OK: "clean",
    FOUND: "found",
    PARTIAL: "partial",
    ERROR: "error",
    USAGE: "usage",
    UNAVAILABLE: "unavailable",
    REFUSED: "refused",
    INTEGRITY: "integrity",
    INTERRUPTED: "interrupted",
}
EXIT_MEANINGS = {
    OK: "clean: every requested check ran in full and found nothing",
    FOUND: "findings present (success class)",
    PARTIAL: "partial: some checks unavailable, failed, parked, canary-failed or incompletely "
    "covered; the rest are reported (success class)",
    ERROR: "error, or a --fail-on SEVERITY threshold was met",
    USAGE: "usage error",
    UNAVAILABLE: "every requested check is unavailable",
    REFUSED: "refused by policy (private/remote/spend) or a fix precondition",
    INTEGRITY: "a self-verification invariant failed; nothing unsafe was reported or written",
    INTERRUPTED: "interrupted",
}


class CliError(Exception):
    def __init__(self, code: int, message: str, diag: str = "error", candidates=()):
        super().__init__(message)
        self.code = code
        self.diag = diag
        self.candidates = tuple(candidates)


@dataclass
class Diagnostic:
    code: str
    severity: str
    message: str
    candidates: tuple = ()

    def as_dict(self) -> dict:
        d = {"code": self.code, "severity": self.severity, "message": self.message}
        if self.candidates:
            d["candidates"] = list(self.candidates)
        return d


@dataclass
class NextHint:
    argv: tuple
    why: str
    effect: str = "R"

    def as_dict(self) -> dict:
        return {"argv": list(self.argv), "why": self.why, "effect": self.effect}


@dataclass
class Effect:
    effect_class: str = (
        "R"  # R read · S state · W writes user files · N network · $ spend
    )
    reads: list = field(default_factory=list)
    writes: list = field(default_factory=list)
    network: bool = False
    spend: bool = False
    text_leaves_machine: bool = False
    writes_user_files: bool = False

    def as_dict(self) -> dict:
        return {
            "class": self.effect_class,
            "reads": self.reads,
            "writes": self.writes,
            "network": self.network,
            "spend": self.spend,
            "text_leaves_machine": self.text_leaves_machine,
            "writes_user_files": self.writes_user_files,
        }


@dataclass
class Result:
    exit_code: int
    data: dict = field(default_factory=dict)
    diagnostics: list = field(default_factory=list)
    next: list = field(default_factory=list)
    effect: Effect = field(default_factory=Effect)
    text: str | None = None  # pre-rendered human/agent text for --format text
    stream: list | None = None  # jsonl lines for --format jsonl


def envelope(
    command: str, res: Result, version: str, duration_ms: int, run_id: str | None
) -> dict:
    meta = {"version": version, "duration_ms": duration_ms}
    if run_id:
        meta["run_id"] = run_id
    return {
        "cli": CLI_NAME,
        "envelope_version": ENVELOPE_VERSION,
        "contract_version": CONTRACT_VERSION,
        "command": command,
        "ok": res.exit_code in SUCCESS_CODES,
        "exit_code": res.exit_code,
        "status": STATUS_BY_CODE.get(res.exit_code, "error"),
        "data": res.data,
        "diagnostics": [d.as_dict() for d in res.diagnostics],
        "effect": res.effect.as_dict(),
        "next": [n.as_dict() for n in res.next],
        "meta": meta,
    }


def emit(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False, indent=1) + "\n")
    sys.stdout.flush()
