"""Quota data shapes + constants. JSON schema mirrors usage-check's --json output
(feature parity), with the bug-fixes from docs/lessons/0003 baked in."""

from __future__ import annotations

from dataclasses import dataclass

# thresholds (used%); defaults match usage-check
DEFAULT_THRESHOLDS = {"warn_5h": 80.0, "max_5h": 90.0, "warn_7d": 80.0, "max_7d": 90.0}
DEFAULT_WINDOW_S = 1800  # burn-rate lookback
DEFAULT_MAX_AGE_S = 900  # staleness cutoff

# nominal window durations (s) — fixed by the window's semantics, used to scale the
# near-reset relaxation horizon per window.
WINDOW_SECONDS = {"five_hour": 5 * 3600, "seven_day": 7 * 86400}

# Near-reset relaxation: unused quota is wasted at reset, so the effective max used%
# that still says "continue" ramps linearly from the configured max up to `ceiling`
# as reset nears, starting once time-to-reset drops below `fraction` of the window.
# fraction 3/7 ⇒ the final 72h weekly / ~2.1h five-hour. Default-on; conservative
# only when reset time is unknown (no relaxation then).
DEFAULT_RELAX = {"enabled": True, "ceiling": 99.9, "fraction": 3 / 7}

# exit codes (mirror usage-check exactly — load-bearing for gates)
EXIT_CONTINUE = 0
EXIT_WIND_DOWN = 11
EXIT_WAIT = 10
EXIT_NO_DATA = 3
EXIT_ERROR = 2


@dataclass
class Window:
    """One rate-limit window (five_hour / seven_day)."""

    name: str
    used_pct: float
    remaining_pct: float
    resets_at: int | None
    resets_in_s: int | None  # None when unknown (fix #1 — never -1)
    burn_pct_per_min: float | None
    eta_min_to_max: float | None
    available: bool = True

    def to_dict(self) -> dict:
        return {
            "used_pct": self.used_pct,
            "remaining_pct": self.remaining_pct,
            "resets_at": self.resets_at,
            "resets_in_s": self.resets_in_s,
            "burn_pct_per_min": self.burn_pct_per_min,
            "eta_min_to_max": self.eta_min_to_max,
            "available": self.available,
        }


@dataclass
class Credits:
    """A credit budget (task 0060): dollars, not a time window. A period-capped key
    (limit_reset daily/weekly/monthly) carries a real `resets_at`; a lifetime cap or
    pay-as-you-go budget has none — top-up is the only reset."""

    limit_usd: float
    used_usd: float | None
    remaining_usd: float
    used_pct: float
    remaining_pct: float
    limit_reset: str | None = None  # daily | weekly | monthly | None (lifetime cap)
    resets_at: int | None = None  # next period start (UTC) when a period is set
    available: bool = True

    def to_dict(self) -> dict:
        return {
            "available": self.available,
            "limit_usd": self.limit_usd,
            "limit_reset": self.limit_reset,
            "used_usd": self.used_usd,
            "remaining_usd": self.remaining_usd,
            "used_pct": self.used_pct,
            "remaining_pct": self.remaining_pct,
            "resets_at": self.resets_at,
        }


@dataclass
class QuotaReading:
    status: str  # ok | no_cache | no_rate_limits
    action: str  # continue | wind_down | wait_for_reset
    binding: str  # five_hour | seven_day
    seconds_until_ok: int
    stale: bool
    age_seconds: int | None  # None when unknown (fix #2 ⇒ stale)
    five_hour: Window
    seven_day: Window
    thresholds: dict
    forecast: dict
    exit_code: int = EXIT_CONTINUE
    provider: str = "claude-code"
    source: str = "statusline"
    relaxation: dict | None = None  # near-reset relaxation state (None ⇒ disabled)
    credits: Credits | None = None  # credit-budget window (task 0060; None ⇒ none)

    def to_dict(self) -> dict:
        return {
            "status": self.status,
            "action": self.action,
            "binding": self.binding,
            "seconds_until_ok": self.seconds_until_ok,
            "stale": self.stale,
            "age_seconds": self.age_seconds,
            "five_hour": self.five_hour.to_dict(),
            "seven_day": self.seven_day.to_dict(),
            "thresholds": self.thresholds,
            "relaxation": self.relaxation,
            "forecast": self.forecast,
            "provider": self.provider,
            "source": self.source,
            "credits": self.credits.to_dict() if self.credits else None,
        }
