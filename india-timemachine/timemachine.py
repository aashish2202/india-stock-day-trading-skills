#!/usr/bin/env python3
"""india-timemachine: replay an NSE intraday plan against the stock's own past.

Two honest questions, answered from the stock's own 5-minute bars over the
last ~60 sessions (Yahoo Finance chart API, free, unofficial, no key):

1. Monte Carlo - from the entry time to square-off, stitch together 10,000
   possible rest-of-session paths. Each 5-minute step is drawn from the
   stock's real bars at a similar time of day (within 2 bars) across past
   sessions, applied as returns to the entry price. How often does the
   target print before the stop?
2. History - run the same rule (15-minute opening-range breakout entry,
   same stop percent, same target multiple) on every past session and
   count what actually happened.

This is a simulation built from past bars, not a prediction. It cannot
know about today's news, results, or a gap. Long side only; never places
orders.

State lives in trader-in/ under the current working directory:
  reads trader-in/plan.json (written by india-exit), flags override it.

All times IST (Asia/Kolkata). NSE cash session: 09:15-15:30 IST.
Standard library only, Python 3.8+.
"""

import argparse
import json
import math
import os
import random
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30), name="IST")  # India has no DST
SESSION_OPEN_MIN = 9 * 60 + 15    # 09:15 IST
SESSION_CLOSE_MIN = 15 * 60 + 30  # 15:30 IST
DEFAULT_FLAT_BY = "15:20"
STATE_DIR = "trader-in"
YAHOO_CHART = "https://query2.finance.yahoo.com/v8/finance/chart/{symbol}"
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)
MIN_SESSIONS = 10


# --------------------------------------------------------------------------
# Pure helpers (unit-testable, no I/O)
# --------------------------------------------------------------------------

def yahoo_symbol(symbol):
    """RELIANCE -> RELIANCE.NS. A dot suffix passes through unchanged."""
    symbol = symbol.strip().upper()
    return symbol if "." in symbol else symbol + ".NS"


def plain_symbol(symbol):
    symbol = symbol.strip().upper()
    return symbol.rsplit(".", 1)[0] if "." in symbol else symbol


def parse_clock(text):
    """Accept '10:15', '10:15 IST' or an ISO timestamp; return minutes
    since midnight IST."""
    text = str(text).strip()
    if "T" in text or (" " in text and "-" in text):
        # ISO-like timestamp: take the clock part after the date.
        text = text.replace("T", " ").split(" ")[1]
    text = text.replace("IST", "").strip()
    parts = text.split(":")
    if len(parts) < 2:
        raise ValueError("expected HH:MM, got %r" % text)
    hour, minute = int(parts[0]), int(parts[1])
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError("not a valid clock time: %r" % text)
    return hour * 60 + minute


def fmt_clock(minutes):
    return "%02d:%02d" % (minutes // 60, minutes % 60)


def slot_of(minutes):
    """5-minute bar slot index counted from the 09:15 open (0-based)."""
    return (minutes - SESSION_OPEN_MIN) // 5


def percentile(sorted_values, pct):
    if not sorted_values:
        return None
    index = min(len(sorted_values) - 1, max(0, int(round(pct / 100.0 * (len(sorted_values) - 1)))))
    return sorted_values[index]


def verdict_text(target_pct, stop_pct, neither_pct, r_multiple=None):
    """One honest verdict line from the three outcome percentages.

    Pure helper (no I/O) so it is unit-testable. Always carries the
    full math: target-first %, stop-first %, neither %, and the
    conditional odds among resolved replays only (target vs stop
    share of the replays that reached either level).

    When neither dominates (>70% of replays), the verdict leads with
    that fact - most replays resolve neither way by close and the
    target/stop odds are small - instead of calling the plan
    "strongly toward stop" (or target) from the small resolved
    minority alone. The resolved-only comparison against the
    breakeven share for the R multiple is still shown, labelled as
    conditional, when r_multiple is given.
    """
    resolved_pct = target_pct + stop_pct
    math_bits = ("target first %.1f%%, stop first %.1f%%, neither %.1f%% "
                 "of all replays" % (target_pct, stop_pct, neither_pct))
    if resolved_pct <= 0:
        return ("unresolved - no replay reached either level by close "
                "(%s), so there is nothing to judge" % math_bits)
    target_share = target_pct / resolved_pct * 100.0
    stop_share = stop_pct / resolved_pct * 100.0
    conditional = ("among the %.1f%% of replays that resolved, target "
                   "printed first %.1f%% of the time vs stop %.1f%%"
                   % (resolved_pct, target_share, stop_share))
    breakeven_bit = ""
    label = None
    if r_multiple:
        breakeven = 100.0 / (1.0 + r_multiple)
        breakeven_bit = ("; breakeven for %.2fR is %.1f%% of resolved "
                         "replays" % (r_multiple, breakeven))
        diff = target_share - breakeven
        if diff >= 15:
            label = "strongly toward target"
        elif diff >= 5:
            label = "toward target"
        elif diff > -5:
            label = "roughly fair"
        elif diff > -15:
            label = "toward stop"
        else:
            label = "strongly toward stop"
    if neither_pct > 70.0:
        return ("most replays resolve neither way by close - neither "
                "%.1f%%, so the target/stop odds are small either way "
                "(%s); %s%s. Judge the plan mainly on the neither "
                "outcome and average R, not on the resolved minority "
                "alone" % (neither_pct, math_bits, conditional,
                           breakeven_bit))
    if label is None:
        return "%s; %s" % (math_bits, conditional)
    return ("%s - %s; %s%s" % (label, math_bits, conditional,
                                breakeven_bit))


def verdict(target_first, stop_first, r_multiple):
    """Backwards-compatible wrapper taking resolved counts. Prefer
    verdict_text with all three percentages: counts alone cannot see
    a dominant neither outcome."""
    resolved = target_first + stop_first
    if resolved == 0:
        return verdict_text(0.0, 0.0, 100.0, r_multiple)
    return verdict_text(target_first / resolved * 100.0,
                        stop_first / resolved * 100.0, 0.0, r_multiple)


# --------------------------------------------------------------------------
# Yahoo data
# --------------------------------------------------------------------------

def fetch_sessions(symbol):
    """Return {date_str: [bar, ...]} of 5-minute bars, last ~60 sessions.
    Each bar: dict with minutes (bar start, IST), open, high, low, close."""
    url = "%s?range=60d&interval=5m" % YAHOO_CHART.format(
        symbol=urllib.parse.quote(yahoo_symbol(symbol)))
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=30) as response:
        payload = json.loads(response.read().decode("utf-8"))
    result = (payload.get("chart") or {}).get("result") or []
    if not result:
        raise ValueError("Yahoo returned no data for %s" % yahoo_symbol(symbol))
    node = result[0]
    timestamps = node.get("timestamp") or []
    quote = node["indicators"]["quote"][0]
    sessions = defaultdict(list)
    for i, stamp in enumerate(timestamps):
        values = [quote[key][i] if i < len(quote.get(key) or []) else None
                  for key in ("open", "high", "low", "close")]
        if any(v is None for v in values):
            continue
        moment = datetime.fromtimestamp(stamp, tz=IST)
        minutes = moment.hour * 60 + moment.minute
        if not (SESSION_OPEN_MIN <= minutes < SESSION_CLOSE_MIN):
            continue  # pre/post market prints are not session bars
        sessions[moment.strftime("%Y-%m-%d")].append({
            "minutes": minutes,
            "open": float(values[0]), "high": float(values[1]),
            "low": float(values[2]), "close": float(values[3]),
        })
    for bars in sessions.values():
        bars.sort(key=lambda bar: bar["minutes"])
    return dict(sorted(sessions.items()))


# --------------------------------------------------------------------------
# Monte Carlo replay
# --------------------------------------------------------------------------

def build_pools(sessions):
    """slot -> list of (high/open, low/open, close/open) from every bar in
    every session. Drawing ratios keeps the path scaled to the entry."""
    pools = defaultdict(list)
    for bars in sessions.values():
        for bar in bars:
            if bar["open"] <= 0:
                continue
            pools[slot_of(bar["minutes"])].append((
                bar["high"] / bar["open"],
                bar["low"] / bar["open"],
                bar["close"] / bar["open"],
            ))
    return pools


def monte_carlo(sessions, entry, stop, target, entry_minutes, flat_minutes,
                sims=10000, seed=19):
    """Replay the rest of the session `sims` times. Each step draws a real
    bar from within 2 slots of that time of day. If a drawn bar touches
    both levels, the stop counts first (conservative: inside one 5-minute
    bar you cannot know the order)."""
    pools = build_pools(sessions)
    start_slot = slot_of(entry_minutes)
    # Bar starts strictly before flat-by; the last bar ends at flat-by.
    slots = [s for s in range(start_slot, slot_of(flat_minutes))]
    if not slots:
        raise ValueError("entry time %s leaves no bars before flat-by %s IST"
                         % (fmt_clock(entry_minutes), fmt_clock(flat_minutes)))
    step_pools = []
    for slot in slots:
        pool = []
        for near in range(slot - 2, slot + 3):
            pool.extend(pools.get(near, []))
        if not pool:
            raise ValueError("no historical bars near %s IST to draw from"
                             % fmt_clock(SESSION_OPEN_MIN + slot * 5))
        step_pools.append(pool)

    risk = entry - stop
    rng = random.Random(seed)
    counts = {"target": 0, "stop": 0, "neither": 0, "green": 0}
    end_prices = []
    r_values = []
    for _ in range(sims):
        price = entry
        outcome = "neither"
        for pool in step_pools:
            high_ratio, low_ratio, close_ratio = pool[rng.randrange(len(pool))]
            bar_high = price * high_ratio
            bar_low = price * low_ratio
            if bar_low <= stop:
                outcome = "stop"
                price = stop
                break
            if bar_high >= target:
                outcome = "target"
                price = target
                break
            price = price * close_ratio
        counts[outcome] += 1
        if outcome == "target" or (outcome == "neither" and price > entry):
            counts["green"] += 1
        end_prices.append(price)
        r_values.append((price - entry) / risk)
    end_prices.sort()
    return {
        "sims": sims,
        "seed": seed,
        "steps": len(slots),
        "target_first_pct": counts["target"] / sims * 100.0,
        "stop_first_pct": counts["stop"] / sims * 100.0,
        "neither_pct": counts["neither"] / sims * 100.0,
        "green_pct": counts["green"] / sims * 100.0,
        "median_end": percentile(end_prices, 50),
        "range_90_low": percentile(end_prices, 5),
        "range_90_high": percentile(end_prices, 95),
        "average_r": sum(r_values) / len(r_values),
        "_target_count": counts["target"],
        "_stop_count": counts["stop"],
    }


# --------------------------------------------------------------------------
# History: same rule on each past session
# --------------------------------------------------------------------------

def history(sessions, stop_pct, r_multiple, flat_minutes):
    """15-minute opening range (09:15-09:30). The rule fires when a later
    bar trades above the range high before flat-by; entry is taken at the
    range high, stop is stop_pct below it, target is r_multiple times the
    risk above it. Levels are checked from the next bar onward, so the
    breakout bar itself cannot both enter and exit the trade."""
    fires = 0
    counts = {"target": 0, "stop": 0, "neither": 0}
    r_values = []
    for _date, bars in sessions.items():
        opening = [b for b in bars if b["minutes"] < SESSION_OPEN_MIN + 15]
        rest = [b for b in bars if SESSION_OPEN_MIN + 15 <= b["minutes"] < flat_minutes]
        if len(opening) < 3 or not rest:
            continue
        range_high = max(b["high"] for b in opening)
        entry_index = None
        for i, bar in enumerate(rest):
            if bar["high"] > range_high:
                entry_index = i
                break
        if entry_index is None:
            continue
        fires += 1
        entry = range_high
        stop = entry * (1.0 - stop_pct / 100.0)
        risk = entry - stop
        target = entry + r_multiple * risk
        outcome = "neither"
        end_price = rest[-1]["close"]
        for bar in rest[entry_index + 1:]:
            if bar["low"] <= stop:  # both touched in one bar: stop first
                outcome, end_price = "stop", stop
                break
            if bar["high"] >= target:
                outcome, end_price = "target", target
                break
        counts[outcome] += 1
        r_values.append((end_price - entry) / risk)
    return {
        "sessions_checked": len(sessions),
        "fires": fires,
        "target": counts["target"],
        "stop": counts["stop"],
        "neither": counts["neither"],
        "average_r": (sum(r_values) / len(r_values)) if r_values else None,
    }


# --------------------------------------------------------------------------
# The run command
# --------------------------------------------------------------------------

def load_plan_file():
    path = os.path.join(STATE_DIR, "plan.json")
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError) as exc:
        raise SystemExit("Could not read %s: %s" % (path, exc))
    return data if isinstance(data, dict) else {}


def fail(message):
    print("Cannot run: %s" % message)
    return 2


def cmd_run(args):
    plan = load_plan_file()
    symbol = args.symbol or plan.get("symbol")
    entry = args.entry if args.entry is not None else plan.get("entry")
    stop = args.stop if args.stop is not None else plan.get("stop")
    target = args.target if args.target is not None else plan.get("target")
    entry_time = args.entry_time or plan.get("entry_time") or "09:30"
    flat_by = args.flat_by or plan.get("flat_by") or DEFAULT_FLAT_BY

    if not symbol:
        return fail("no symbol. Pass --symbol RELIANCE, or write trader-in/plan.json "
                    "first (india-exit plan --write).")
    if entry is None or stop is None or target is None:
        return fail("need entry, stop and target. Pass --entry X --stop Y --target Z, "
                    "or write trader-in/plan.json first (india-exit plan --write).")
    entry, stop, target = float(entry), float(stop), float(target)
    if stop >= entry:
        return fail("stop Rs %.2f is at or above entry Rs %.2f; this is a long-only tool."
                    % (stop, entry))
    if target <= entry:
        return fail("target Rs %.2f is at or below entry Rs %.2f." % (target, entry))
    try:
        entry_minutes = parse_clock(entry_time)
        flat_minutes = parse_clock(flat_by)
    except ValueError as exc:
        return fail(str(exc))
    if not (SESSION_OPEN_MIN <= entry_minutes < flat_minutes <= SESSION_CLOSE_MIN):
        return fail("entry %s IST and flat-by %s IST must sit inside the NSE session "
                    "09:15-15:30 IST, entry first."
                    % (fmt_clock(entry_minutes), fmt_clock(flat_minutes)))
    if args.date:
        try:
            datetime.strptime(args.date, "%Y-%m-%d")
        except ValueError:
            return fail("--date must be YYYY-MM-DD, got %r" % args.date)

    symbol = plain_symbol(symbol)
    risk = entry - stop
    r_multiple = (target - entry) / risk
    stop_pct = risk / entry * 100.0

    try:
        sessions = fetch_sessions(symbol)
    except (urllib.error.URLError, ValueError, KeyError, IndexError) as exc:
        return fail("could not fetch 5-minute bars for %s from Yahoo: %s. "
                    "Check the symbol and your connection, then retry."
                    % (yahoo_symbol(symbol), exc))
    if args.date:
        # Replay as of that date: only sessions before it are "past".
        sessions = {d: b for d, b in sessions.items() if d < args.date}
    # Drop stub sessions (half days and data holes still count if usable).
    sessions = {d: b for d, b in sessions.items() if len(b) >= 20}
    if len(sessions) < MIN_SESSIONS:
        return fail("only %d usable sessions of 5-minute bars for %s; need at least "
                    "%d to say anything honest. The market may be closed for a "
                    "stretch, or the symbol may be wrong."
                    % (len(sessions), yahoo_symbol(symbol), MIN_SESSIONS))

    dates = sorted(sessions)
    try:
        mc = monte_carlo(sessions, entry, stop, target, entry_minutes,
                         flat_minutes, sims=args.sims, seed=args.seed)
    except ValueError as exc:
        return fail(str(exc))
    hist = history(sessions, stop_pct, r_multiple, flat_minutes)
    line = verdict_text(mc["target_first_pct"], mc["stop_first_pct"],
                        mc["neither_pct"], r_multiple)

    if args.json:
        report = {
            "symbol": symbol, "entry": entry, "stop": stop, "target": target,
            "entry_time": fmt_clock(entry_minutes), "flat_by": fmt_clock(flat_minutes),
            "timezone": "Asia/Kolkata", "r_multiple": round(r_multiple, 2),
            "sessions_used": len(sessions),
            "sessions_from": dates[0], "sessions_to": dates[-1],
            "monte_carlo": {k: (round(v, 2) if isinstance(v, float) else v)
                            for k, v in mc.items() if not k.startswith("_")},
            "history": hist, "verdict": line,
        }
        print(json.dumps(report, indent=2))
        return 0

    print("Time machine for %s (long, NSE, INR)" % symbol)
    print("  Plan         entry Rs %.2f at %s IST, stop Rs %.2f (%.2f%% risk), "
          "target Rs %.2f (%.2fR), flat by %s IST"
          % (entry, fmt_clock(entry_minutes), stop, stop_pct, target,
             r_multiple, fmt_clock(flat_minutes)))
    print("  Data         %d sessions of 5-minute bars, %s to %s (Yahoo, %s)"
          % (len(sessions), dates[0], dates[-1], yahoo_symbol(symbol)))
    print("")
    print("Monte Carlo: %d replays of %s-%s IST (seed %d), each 5-minute step "
          "drawn from this stock's own bars within 2 bars of that time of day"
          % (mc["sims"], fmt_clock(entry_minutes), fmt_clock(flat_minutes), mc["seed"]))
    print("  Target first   %5.1f%%" % mc["target_first_pct"])
    print("  Stop first     %5.1f%%" % mc["stop_first_pct"])
    print("  Neither        %5.1f%%  (still open at square-off)" % mc["neither_pct"])
    print("  Green          %5.1f%%  (target first, or above entry at square-off)"
          % mc["green_pct"])
    print("  Median end     Rs %.2f" % mc["median_end"])
    print("  90%% range      Rs %.2f to Rs %.2f" % (mc["range_90_low"], mc["range_90_high"]))
    print("  Average        %+.2fR per replay (before brokerage, taxes and slippage)"
          % mc["average_r"])
    print("")
    print("History: 15-minute opening-range breakout, same %.2f%% stop and %.2fR "
          "target, checked on each past session" % (stop_pct, r_multiple))
    if hist["fires"]:
        print("  Fired %d of %d sessions: target %d, stop %d, neither %d, "
              "average %+.2fR" % (hist["fires"], hist["sessions_checked"],
                                   hist["target"], hist["stop"], hist["neither"],
                                   hist["average_r"]))
    else:
        print("  Never fired in %d sessions (no break above the opening range "
              "before %s IST)." % (hist["sessions_checked"], fmt_clock(flat_minutes)))
    print("")
    print("Verdict: %s." % line)
    print("Simulation, not prediction: these paths are stitched from past bars "
          "and know nothing about today's news or gaps. A stop is a plan, not "
          "a guarantee; a fast market can fill past it.")
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        prog="timemachine.py",
        description="Replay an NSE intraday long plan against the stock's own "
                    "past 5-minute bars. Long side only; never places orders.")
    sub = parser.add_subparsers(dest="command")
    run = sub.add_parser("run", help="run the Monte Carlo replay and history check")
    run.add_argument("--symbol", help="NSE symbol, e.g. RELIANCE (dot suffix passes through)")
    run.add_argument("--entry", type=float, help="entry price in INR")
    run.add_argument("--stop", type=float, help="stop price in INR")
    run.add_argument("--target", type=float, help="target price in INR")
    run.add_argument("--entry-time", help="entry time IST, e.g. 10:15 (default: plan, else 09:30)")
    run.add_argument("--flat-by", help="square-off time IST, HH:MM (default: plan, else 15:20)")
    run.add_argument("--date", help="replay as of YYYY-MM-DD; only earlier sessions count as past")
    run.add_argument("--sims", type=int, default=10000, help="Monte Carlo replays (default 10000)")
    run.add_argument("--seed", type=int, default=19, help="random seed (default 19)")
    run.add_argument("--json", action="store_true", help="print the report as JSON")
    run.set_defaults(func=cmd_run)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 2
    if getattr(args, "sims", 1) <= 0:
        print("Cannot run: --sims must be positive.")
        return 2
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
