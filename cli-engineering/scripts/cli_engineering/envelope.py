"""Envelope v1 results (knowledge/json-envelope.md) and their human rendering."""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field

from . import CLI_NAME
from .exits import OK


@dataclass
class Result:
    command: str
    exit_code: int = OK
    diagnostics: list[dict] = field(default_factory=list)
    next: list[str] = field(default_factory=list)
    payload: dict = field(default_factory=dict)
    human: list[str] = field(default_factory=list)

    def diag(self, code: str, severity: str, message: str, **extra) -> None:
        item = {"code": code, "severity": severity, "message": message}
        item.update({k: v for k, v in extra.items() if v is not None})
        self.diagnostics.append(item)

    def envelope(self) -> dict:
        body = {
            "cli": CLI_NAME,
            "envelope_version": 1,
            "ok": self.exit_code == OK,
            "command": self.command,
            "exit_code": self.exit_code,
            "diagnostics": self.diagnostics,
            "next": self.next,
        }
        for key, value in self.payload.items():
            body.setdefault(key, value)
        return body

    def emit(self, as_json: bool) -> int:
        if as_json:
            sys.stdout.write(
                json.dumps(self.envelope(), indent=2, sort_keys=False) + "\n"
            )
            return self.exit_code
        for line in self.human:
            sys.stdout.write(line + "\n")
        sys.stdout.flush()
        for item in self.diagnostics:
            where = f" [{item['where']}]" if item.get("where") else ""
            sys.stderr.write(
                f"{item['severity']}: {item['code']}{where}: {item['message']}\n"
            )
        for command in self.next:
            sys.stderr.write(f"next: {command}\n")
        return self.exit_code
