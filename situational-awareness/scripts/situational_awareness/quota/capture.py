"""Statusline capture: cache Claude Code's statusline JSON for usage-check.

Every Claude Code session on the machine pipes its statusline JSON here, and each carries the
rate limits from that session's own last API response. A plain last-writer-wins cache therefore
flips between sessions' snapshots (77, 75, 77 within a minute) and is blanked by a new session's
first render, which has no `rate_limits` yet; both made quota-gated jobs see false deltas or an
unknown reading (Anki decks task 0071). Within one window usage only rises, so the cache keeps the
highest figure seen per window and ignores payloads without rate limits.

Run as `python -m situational_awareness.quota.capture` with the JSON on stdin; never fails loudly.
"""

from __future__ import annotations

import fcntl
import json
import os
import sys
import time

from situational_awareness.quota import reader

HISTORY_MAX = 2000  # snapshots kept (~180 KB)
HISTORY_MIN_INTERVAL_S = 15


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _merge_window(old, new):
    if not isinstance(new, dict):
        return old if isinstance(old, dict) else new
    if not isinstance(old, dict):
        return new
    o_reset, n_reset = old.get("resets_at"), new.get("resets_at")
    if _num(o_reset) and _num(n_reset) and o_reset > n_reset:
        return old  # the payload predates a reset the cache already saw
    if o_reset == n_reset:
        o_used, n_used = old.get("used_percentage"), new.get("used_percentage")
        if _num(o_used) and (not _num(n_used) or o_used > n_used):
            return {**new, "used_percentage": o_used}
    return new


def merge_rate_limits(current: dict | None, incoming: dict) -> dict:
    """Per window: never lower within one reset window; never step back to an earlier window."""
    current = current if isinstance(current, dict) else {}
    return {
        name: _merge_window(current.get(name), incoming.get(name))
        for name in dict.fromkeys([*incoming, *current])
    }


def _current_rate_limits() -> dict | None:
    try:
        with open(reader.LATEST, encoding="utf-8") as fh:
            rl = json.load(fh).get("rate_limits")
    except (OSError, ValueError, AttributeError):
        return None
    return rl if isinstance(rl, dict) else None


def _append_history(rl: dict, now: float) -> None:
    rows = reader.load_history()
    if (
        rows
        and _num(rows[-1].get("ts"))
        and now - rows[-1]["ts"] < HISTORY_MIN_INTERVAL_S
    ):
        return
    five, week = rl.get("five_hour") or {}, rl.get("seven_day") or {}
    sample = {
        "ts": int(now),
        "h5u": five.get("used_percentage"),
        "h5r": five.get("resets_at"),
        "d7u": week.get("used_percentage"),
        "d7r": week.get("resets_at"),
    }
    lines = [json.dumps(r, separators=(",", ":")) for r in rows[-(HISTORY_MAX - 1):]]  # fmt: skip
    lines.append(json.dumps(sample, separators=(",", ":")))
    if len(rows) >= HISTORY_MAX:
        tmp = reader.HISTORY.with_name(reader.HISTORY.name + ".tmp")
        tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        os.replace(tmp, reader.HISTORY)
    else:
        with open(reader.HISTORY, "a", encoding="utf-8") as fh:
            fh.write(lines[-1] + "\n")


def store(payload: dict, now: float | None = None) -> bool:
    """Merge one statusline payload into the cache; False (nothing written) without rate limits."""
    rl = payload.get("rate_limits") if isinstance(payload, dict) else None
    if not isinstance(rl, dict) or not rl:
        return False
    now = time.time() if now is None else now
    reader.DIR.mkdir(parents=True, exist_ok=True)
    with open(reader.DIR / ".latest.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        merged = merge_rate_limits(_current_rate_limits(), rl)
        tmp = reader.LATEST.with_name(f"{reader.LATEST.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps({**payload, "rate_limits": merged}), encoding="utf-8")
        os.replace(tmp, reader.LATEST)
        _append_history(merged, now)
    return True


def main() -> int:
    try:
        store(json.loads(sys.stdin.read()))
    except Exception:  # noqa: BLE001, S110 - a statusline helper must never break the status line
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
