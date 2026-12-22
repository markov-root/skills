"""Exit codes (knowledge/exit-codes.md). This CLI declares no control states."""

from __future__ import annotations

OK = 0
FAILURE = 1
USAGE = 2
UNAVAILABLE = 3
MISSING_RUNTIME = 127

MEANING = {
    OK: "ok",
    FAILURE: "invalid input or a blocking finding",
    USAGE: "usage error",
    UNAVAILABLE: "target, file or prerequisite not found, or nothing to check (no coverage)",
    MISSING_RUNTIME: "Python 3.11+ not available to the launcher",
}
SUCCESS_CLASS = frozenset({OK})
