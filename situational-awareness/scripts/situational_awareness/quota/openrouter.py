"""OpenRouter credits quota (task 0060) — the credits API as a quota source.

Reads the key endpoint (`GET /api/v1/key`). Field semantics (verified live, nire
2026-11-24): `limit` caps the CURRENT period (`limit_reset`: daily | weekly | monthly,
or null for a lifetime cap); `usage` is LIFETIME spend; `usage_daily/weekly/monthly` are
per-period; `limit_remaining` is the live remaining credit. So remaining comes from
`limit_remaining` when present (reported as-is, negative only if OpenRouter says so);
otherwise `usage_<period>` matching `limit_reset`; lifetime `usage` only for a null
period. `used = limit − remaining`. The budget maps onto the house action vocabulary as
a long-horizon constraint: it uses the (conservative, 7-day) threshold pair, and a
period cap carries a real `resets_at` — the start of the next period in UTC (monthly:
1st 00:00Z; weekly: next Monday 00:00Z per OpenRouter's documented reset schedule;
daily: next 00:00Z). A lifetime cap or exhausted no-reset budget reports
`wait_for_reset` with `resets_at: null` — top-up is the only reset.

Key resolution follows debate's approach (ADR 0022): an exported `OPENROUTER_API_KEY`
always wins; otherwise a fixed, cwd-independent source is consulted — pi's `auth.json`
(`openrouter.key`) when pi is installed, then this skill's own
`$XDG_CONFIG_HOME/situational-awareness/openrouter.env` (must be 0600). No shared house
key, no cwd search — per-route spend stays attributable. The key is resolved and used
in-memory only and is never printed, logged, or embedded in any return value.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

KEY_ENDPOINT = "https://openrouter.ai/api/v1/key"

# Human-readable status detail for the degraded stderr line (cli.py). The key is
# never in any of these strings.
DETAILS = {
    "no_cache": "no OPENROUTER_API_KEY (export it, or add it to ~/.config/"
    "situational-awareness/openrouter.env, 0600)",
    "no_limit": "key has no credit limit (pay-as-you-go): remaining credit unknown",
    "unreachable": "credits endpoint unreachable (network or HTTP error)",
}
ENV_FILE = Path(
    os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
) / "situational-awareness" / "openrouter.env"
PI_AUTH = Path.home() / ".pi" / "agent" / "auth.json"


def _pi_auth_key(path: Path | None = None) -> str | None:
    """The key pi stores for the OpenRouter provider, if pi is installed."""
    path = path or PI_AUTH
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    entry = data.get("openrouter")
    if isinstance(entry, dict) and isinstance(entry.get("key"), str) and entry["key"]:
        return entry["key"]
    return None


def _env_file_key(path: Path | None = None) -> str | None:
    """`OPENROUTER_API_KEY=...` in the skill's fixed-path env file (0600 required)."""
    path = path or ENV_FILE
    try:
        if os.name != "nt" and path.stat().st_mode & 0o077:
            raise RuntimeError(f"{path} must not be accessible by group or others (use 0600)")
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("OPENROUTER_API_KEY="):
                value = line.split("=", 1)[1].strip().strip("'\"")
                return value or None
    except OSError:
        return None
    return None


def api_key() -> str | None:
    """Resolve the OpenRouter key; exported env wins (debate's rule), then fixed paths."""
    if os.environ.get("OPENROUTER_API_KEY"):
        return os.environ["OPENROUTER_API_KEY"]
    return _pi_auth_key() or _env_file_key()


def _fetch_json(api_key: str, timeout: float) -> dict:
    request = urllib.request.Request(
        KEY_ENDPOINT, headers={"Authorization": f"Bearer {api_key}"}, method="GET"
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _next_period_reset(period: str | None, now: float) -> int | None:
    """Start of the next reset period in UTC epoch seconds (nire's verified spec:
    monthly = 1st of next month 00:00Z; weekly = next Monday 00:00Z; daily = next
    00:00Z). Unknown/absent period → None."""
    if not period:
        return None
    dt = datetime.fromtimestamp(now, tz=UTC)
    midnight = dt.replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "daily":
        return int((midnight + timedelta(days=1)).timestamp())
    if period == "weekly":
        days_ahead = (7 - midnight.weekday()) % 7 or 7  # Monday=0: next Monday
        return int((midnight + timedelta(days=days_ahead)).timestamp())
    if period == "monthly":
        if dt.month == 12:
            nxt = dt.replace(year=dt.year + 1, month=1, day=1)
        else:
            nxt = dt.replace(month=dt.month + 1, day=1)
        return int(nxt.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
    return None


_PERIOD_USAGE_KEY = {"monthly": "usage_monthly", "weekly": "usage_weekly", "daily": "usage_daily"}


def load(now: float | None = None) -> tuple[dict | None, int | None, str]:
    """Return (rate_limits | None, age_seconds, status) in reader.load_latest's shape.

    status ∈ 'ok' | 'no_cache' (no key) | 'unreachable' (network/HTTP error)
    | 'no_limit' (no cap: usage known, remaining unknown). A live fetch is age 0.
| A zero-dollar cap is NOT 'no_limit': it is a cap, exhausted, reported as 'ok'.
| (OCR round 2.)
    """
    now = time.time() if now is None else now
    key = api_key()
    if not key:
        return None, None, "no_cache"
    try:
        data = _fetch_json(key, timeout=5.0).get("data") or {}
    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError, ValueError):
        return None, None, "unreachable"
    limit = data.get("limit")
    if not isinstance(limit, (int, float)) or isinstance(limit, bool):
        # null/absent cap: pay-as-you-go, remaining credit unknown -> 'no_limit'.
        return None, 0, "no_limit"
    if limit <= 0:
        # A zero(-or-negative) cap IS a cap: exhausted from the start (exit 10 path),
        # not 'no_limit' — and never a division by zero (OCR round 2).
        period = data.get("limit_reset") if isinstance(data.get("limit_reset"), str) else None
        rate_limits = {
            "five_hour": {"available": False},
            "seven_day": {"available": False},
            "credits": {
                "available": True,
                "limit_usd": float(limit),
                "limit_reset": period,
                "used_usd": 0.0,
                "remaining_usd": 0.0,
                "used_pct": 100.0,
                "remaining_pct": 0.0,
                "resets_at": _next_period_reset(period, now),
            },
        }
        return rate_limits, 0, "ok"
    limit = float(limit)
    period = data.get("limit_reset") if isinstance(data.get("limit_reset"), str) else None
    remaining = data.get("limit_remaining")
    if isinstance(remaining, (int, float)):
        remaining_usd = float(remaining)
        used = limit - remaining_usd
    else:
        usage_key = _PERIOD_USAGE_KEY.get(period)
        used = data.get(usage_key) if usage_key else data.get("usage")  # lifetime only when no period
        used = float(used) if isinstance(used, (int, float)) else 0.0
        remaining_usd = limit - used
    used_pct = round(min(100.0, max(0.0, used / limit * 100.0)), 1)
    rate_limits = {
        "five_hour": {"available": False},
        "seven_day": {"available": False},
        "credits": {
            "available": True,
            "limit_usd": limit,
            "limit_reset": period,
            "used_usd": round(used, 6),
            "remaining_usd": round(remaining_usd, 6),  # as-is: negative only if the API says so
            "used_pct": used_pct,
            "remaining_pct": round(100.0 - used_pct, 1),
            "resets_at": _next_period_reset(period, now),
        },
    }
    return rate_limits, 0, "ok"
