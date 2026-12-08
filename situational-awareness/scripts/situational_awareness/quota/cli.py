"""Quota CLI — usage-check parity (ADR-0005). Exit codes mirror usage-check:
0 continue · 11 wind_down (with --fail-on-warn) · 10 wait_for_reset · 3 no data · 2 error.

Deltas from the .sh (docs/lessons/0003 + audit 0001): fixed the flagged bugs; `--wait`
polls in short increments instead of one 6h sleep; `--refresh` runs one minimal
interactive turn when the reading is stale and waits for its rate limits.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import shlex
import shutil
import subprocess
import sys
import time

from situational_awareness import registry
from situational_awareness.quota import analysis, capture, openrouter, reader
from situational_awareness.quota.models import (
    DEFAULT_RELAX,
    DEFAULT_THRESHOLDS,
    EXIT_ERROR,
    EXIT_NO_DATA,
)

_LABELS = {"five_hour": "5-hour", "seven_day": "weekly"}


def _fmt_dur(s: int | None) -> str:
    """Match the .sh: hours never roll into days (e.g. 90000s -> '25h00m')."""
    if s is None:
        return "n/a"
    s = int(s)
    if s < 60:
        return f"{s}s"
    m, _sec = divmod(s, 60)
    h, m = divmod(m, 60)
    return f"{h}h{m:02d}m" if h else f"{m}m"


def _clock(epoch) -> str:
    """Local wall-clock reset time (parity: the .sh shows 'resets HH:MM ...')."""
    if not epoch:
        return "unknown"
    try:
        return datetime.datetime.fromtimestamp(int(epoch)).strftime("%H:%M")
    except (OverflowError, OSError, ValueError):
        return "unknown"


def _human(r) -> str:
    def win(w, burn_dp, max_thr):
        if not w.available:
            return f"  {_LABELS[w.name]:7}: unavailable from this provider"
        burn = (
            f"{w.burn_pct_per_min:.{burn_dp}f}%/min"
            if w.burn_pct_per_min is not None
            else "burn n/a"
        )
        eta = f"ETA→{int(max_thr)}% {_fmt_dur(int(w.eta_min_to_max * 60)) if w.eta_min_to_max else 'n/a'}"
        return (
            f"  {_LABELS[w.name]:7}: {w.remaining_pct:.0f}% left (used {w.used_pct:.0f}%) · "
            f"resets {_clock(w.resets_at)} in {_fmt_dur(w.resets_in_s)} · {burn} · {eta}"
        )

    stale = ""
    if r.stale:
        stale = (
            f"  (STALE {r.age_seconds}s)" if r.age_seconds is not None else "  (STALE)"
        )
    # ETA targets the effective (near-reset-relaxed) max so the "when do I stop" line
    # agrees with the action; falls back to the configured max when relaxation is off.
    eff = (r.relaxation or {}).get("effective", {})
    max5 = eff.get("max_5h", r.thresholds["max_5h"])
    max7 = eff.get("max_7d", r.thresholds["max_7d"])
    lines = [
        f"{r.provider} quota{stale} ({r.source})",
        win(r.five_hour, 2, max5),
        win(r.seven_day, 3, max7),
        f"  binding: {r.binding}",
    ]
    if r.relaxation and r.relaxation.get("active"):
        lines.append(
            f"  relax  : near-reset ceiling {r.relaxation['ceiling']:.1f}% → "
            f"eff max 5h {max5:.1f}% · wk {max7:.1f}%"
        )
    it = r.forecast["iteration"]
    if it["cost_pct_per_iter"] and it["iters_left"] is not None:
        lines.append(
            f"  iters  : ~{it['cost_pct_per_iter']}%/cycle (label {it['label']!r}, "
            f"n={it['samples']}) → ~{it['iters_left']} cycles left"
        )
    act = r.action
    if act == "wait_for_reset":
        if r.binding == "credits" and r.credits is not None and r.credits.resets_at is None:
            act += " — stop; credit budget exhausted (no reset: top up the key to continue)"
        else:
            act += f" — stop; {r.binding} resets in {_fmt_dur(r.seconds_until_ok)}"
    elif act == "wind_down":
        act += " — finish current item, checkpoint (soft threshold hit)"
    lines.append(f"  ACTION : {act}")
    return "\n".join(lines)


def _validate_thresholds(th: dict) -> str | None:  # fix #9
    for k, v in th.items():
        if not (0 <= v <= 100):
            return f"{k}={v} out of range [0,100]"
    if th["warn_5h"] >= th["max_5h"] or th["warn_7d"] >= th["max_7d"]:
        return "warn threshold must be < max threshold"
    return None


REFRESH_TIMEOUT_S = 40
_REFRESH_SOCKET = "usage-check-refresh"
_REFRESH_PROMPT = "Reply with exactly: OK"


def _note(quiet: bool, msg: str) -> None:
    if not quiet:
        print(f"usage-check: {msg}", file=sys.stderr)


def _fresh_rate_limits(path, since: float) -> dict | None:
    """rate_limits from the probe's capture file once written after `since`."""
    try:
        if path.stat().st_mtime < since:
            return None
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    rl = data.get("rate_limits") if isinstance(data, dict) else None
    return data if isinstance(rl, dict) and rl else None


def _maybe_refresh(quiet: bool, max_age: int, timeout: float = REFRESH_TIMEOUT_S) -> None:
    """Best-effort live refresh for Claude Code, usable with no interactive session.

    Rate limits reach the statusline only in an interactive session after an API
    response; headless `claude -p` never runs the statusline, so the old
    `claude -p /usage` nudge could not freshen a stale cache (Anki decks task 0070).
    When the cached reading is already fresh this does nothing. Otherwise it starts
    one minimal interactive turn (haiku, no tools, no user/project settings, hooks or
    MCP servers) on a private tmux socket in the current directory, whose statusline
    writes to a private capture file, waits for rate_limits, stores them as the
    cache and kills the session. The turn costs a little quota. The current
    directory must be one Claude Code already trusts; otherwise the trust prompt
    blocks the turn and the refresh times out, leaving the reading stale.
    """
    _rl, age, status = reader.load_latest()
    if status == "ok" and age is not None and age <= max_age:
        return
    claude, tmux = shutil.which("claude"), shutil.which("tmux")
    if claude is None or tmux is None:
        missing = "claude" if claude is None else "tmux"
        _note(quiet, f"--refresh unavailable (no {missing} binary); using cache")
        return
    probe = reader.DIR / "refresh"
    try:
        probe.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        _note(quiet, f"--refresh cannot create {probe}: {e}; using cache")
        return
    capture_file = probe / f"statusline-{os.getpid()}.json"
    part = capture_file.with_name(capture_file.name + ".tmp")
    statusline = f"cat > {shlex.quote(str(part))} && mv -f {shlex.quote(str(part))} {shlex.quote(str(capture_file))}"
    settings = json.dumps({"statusLine": {"type": "command", "command": statusline}})
    session = f"refresh-{os.getpid()}"
    sock = [tmux, "-L", _REFRESH_SOCKET]
    started = time.time()
    try:
        subprocess.run(
            sock + ["new-session", "-d", "-s", session, "-x", "200", "-y", "50", "-c", os.getcwd(), "--",
                    claude, "--model", "haiku", "--setting-sources", "", "--settings", settings,
                    "--tools", "", "--strict-mcp-config", _REFRESH_PROMPT],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15,
        )  # fmt: skip
    except (OSError, subprocess.SubprocessError):
        _note(quiet, "--refresh failed to start a claude session; using cache")
        return
    try:
        deadline = started + timeout
        while time.time() < deadline:
            time.sleep(0.5)
            data = _fresh_rate_limits(capture_file, started)
            if data is not None:
                try:
                    capture.store(data)
                except OSError as e:
                    _note(quiet, f"--refresh could not write the cache: {e}; using cache")
                return
        _note(quiet, f"--refresh saw no rate limits within {timeout:g}s (untrusted directory or claude not logged in?); using cache")
    finally:
        subprocess.run(sock + ["kill-session", "-t", session],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15, check=False)  # fmt: skip
        for f in (capture_file, part):
            try:
                f.unlink()
            except OSError:
                pass


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="usage-check",
        description="Report provider subscription quota (5h + weekly).",
    )
    ap.add_argument("--provider", choices=("claude-code", "codex", "opencode", "openrouter"))
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--quiet", action="store_true", help="exit code only")
    ap.add_argument(
        "--forecast", action="store_true", help="note when history is insufficient"
    )
    ap.add_argument(
        "--fail-on-warn", action="store_true", help="exit 11 in the soft zone"
    )
    ap.add_argument("--warn-5h", type=float, default=DEFAULT_THRESHOLDS["warn_5h"])
    ap.add_argument("--max-5h", type=float, default=DEFAULT_THRESHOLDS["max_5h"])
    ap.add_argument("--warn-7d", type=float, default=DEFAULT_THRESHOLDS["warn_7d"])
    ap.add_argument("--max-7d", type=float, default=DEFAULT_THRESHOLDS["max_7d"])
    ap.add_argument("--window", type=int, default=1800, help="burn-rate lookback (s)")
    ap.add_argument("--max-age", type=int, default=900, help="staleness cutoff (s)")
    ap.add_argument(
        "--mark", metavar="LABEL", help="record a calibration mark and exit"
    )
    ap.add_argument("--label", help="which mark label to calibrate from")
    ap.add_argument(
        "--refresh",
        action="store_true",
        help="if the reading is stale, run one minimal claude turn to freshen it (costs a little quota)",
    )
    ap.add_argument(
        "--wait", action="store_true", help="if wait_for_reset, poll until reset"
    )
    ap.add_argument("--max-wait", type=int, default=21600)
    ap.add_argument(
        "--no-reset-relax",
        dest="reset_relax",
        action="store_false",
        help="disable near-reset relaxation (hold the max threshold flat)",
    )
    ap.set_defaults(reset_relax=DEFAULT_RELAX["enabled"])
    ap.add_argument(
        "--relax-ceiling",
        type=float,
        default=DEFAULT_RELAX["ceiling"],
        help="used%% the effective max ramps toward at reset (default 99.9)",
    )
    ap.add_argument(
        "--relax-fraction",
        type=float,
        default=DEFAULT_RELAX["fraction"],
        help="ramp over the final FRACTION of each window (default 3/7 ≈ 72h weekly)",
    )
    args = ap.parse_args(argv)
    provider_name = args.provider or (
        "codex" if os.environ.get("CODEX_THREAD_ID") else "claude-code"
    )
    if provider_name == "openrouter":
        # Quota-only provider: the credits API is the source; no transcript exists,
        # so there is no context provider to locate (task 0060).
        provider, session_path = None, None
    else:
        provider = registry.get(provider_name)
        session_path = (
            provider.locate("current") if provider_name != "claude-code" else None
        )

    th = {
        "warn_5h": args.warn_5h,
        "max_5h": args.max_5h,
        "warn_7d": args.warn_7d,
        "max_7d": args.max_7d,
    }
    err = _validate_thresholds(th)
    if err:
        print(f"usage-check: {err}", file=sys.stderr)
        return EXIT_ERROR
    if not (0 <= args.relax_ceiling <= 100):
        print(
            f"usage-check: --relax-ceiling={args.relax_ceiling} out of range [0,100]",
            file=sys.stderr,
        )
        return EXIT_ERROR
    if not (0 <= args.relax_fraction <= 1):
        print(
            f"usage-check: --relax-fraction={args.relax_fraction} out of range [0,1]",
            file=sys.stderr,
        )
        return EXIT_ERROR

    if args.mark:
        return _do_mark(args.mark, args.quiet, provider_name, session_path)

    if args.refresh and provider_name == "claude-code":
        _maybe_refresh(args.quiet, args.max_age)

    kw = {
        "thresholds": th,
        "window_s": args.window,
        "max_age": args.max_age,
        "fail_on_warn": args.fail_on_warn,
        "label": args.label,
        "relax": args.reset_relax,
        "relax_ceiling": args.relax_ceiling,
        "relax_fraction": args.relax_fraction,
    }
    try:
        r = analysis.read_quota(provider=provider_name, session_path=session_path, **kw)
    except Exception as e:  # noqa: BLE001
        if not args.quiet:
            print(f"usage-check: error: {e}", file=sys.stderr)
        return EXIT_ERROR
    if isinstance(r, dict):  # degraded (no_cache / no_rate_limits / no_limit / unreachable)
        if not args.quiet:
            if r.get("detail"):
                parenthetical = f"({r['detail']})"
            elif provider_name == "claude-code":
                parenthetical = "(Pro/Max only, after first API response)"
            elif provider_name == "openrouter":
                parenthetical = f"({openrouter.DETAILS.get(r['status'], '')})".replace(" ()", "")
            else:
                parenthetical = ""
            (
                print(json.dumps(r))
                if args.json
                else print(f"usage-check: {r['status']} {parenthetical}".rstrip(), file=sys.stderr)
            )
        return EXIT_NO_DATA

    if args.wait and r.action == "wait_for_reset":
        if r.binding == "credits" and r.credits is not None and r.credits.resets_at is None:
            # A lifetime-exhausted credit budget can never reset: sleeping and returning
            # success would claim a window elapsed and authorize a spend. Keep exit 10
            # with the honest diagnostic (OCR round 2).
            if not args.quiet:
                print(
                    "usage-check: credit budget exhausted, no reset exists "
                    "(top up the key to continue); not waiting",
                    file=sys.stderr,
                )
            return r.exit_code
        return _do_wait(r, args)

    if not args.quiet:
        if args.json:
            print(json.dumps(r.to_dict(), indent=2))
        else:
            print(_human(r))
            if (
                args.forecast
                and r.five_hour.burn_pct_per_min is None
                and r.seven_day.burn_pct_per_min is None
            ):
                print(
                    f"  burn   : insufficient history ({r.forecast['samples']} samples "
                    f"in {r.forecast['window_s']}s window; need ≥2)"
                )
    return r.exit_code


def _do_mark(label: str, quiet: bool, provider: str, session_path) -> int:
    rate_limits, _, status = reader.load_latest(
        provider=provider, session_path=session_path
    )
    if status != "ok":
        print(f"usage-check: cannot mark — {status}", file=sys.stderr)
        return EXIT_NO_DATA
    fh = rate_limits.get("five_hour") or {}
    sd = rate_limits.get("seven_day") or {}
    if fh.get("available", True) is False or fh.get("used_percentage") is None:
        if not quiet:
            print(
                f"usage-check: cannot mark — {provider} exposes no five-hour window",
                file=sys.stderr,
            )
        return EXIT_NO_DATA
    rec = {
        "ts": int(time.time()),
        "label": label,
        "provider": provider,
        "h5u": fh.get("used_percentage"),
        "h5r": fh.get("resets_at"),
        "d7u": sd.get("used_percentage"),
        "d7r": sd.get("resets_at"),
    }
    reader.append_mark(rec)
    if not quiet:
        print(f"marked {label!r} @ 5h={rec['h5u']}% 7d={rec['d7u']}%")
    return 0


def _do_wait(r, args) -> int:
    # fix #4 — poll in short increments instead of one long blocking sleep
    if r.seconds_until_ok > args.max_wait:
        if not args.quiet:
            print(
                f"usage-check: reset {_fmt_dur(r.seconds_until_ok)} away (> --max-wait); not waiting",
                file=sys.stderr,
            )
        return r.exit_code
    deadline = time.time() + r.seconds_until_ok + 30
    while time.time() < deadline:
        time.sleep(min(30, max(1, deadline - time.time())))
    if not args.quiet:
        print("usage-check: window elapsed — re-run to confirm", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
