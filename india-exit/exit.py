#!/usr/bin/env python3
"""india-exit: plan the stop, target and square-off time for an NSE intraday long.

Long side only. This tool never places orders; it only writes a plan down
before entry so the exit is decided while things are still calm.

State lives in trader-in/ under the current working directory:
  reads  trader-in/entry.json   (optional, written by an entry step)
  writes trader-in/plan.json    (only with --write)

All times are IST (Asia/Kolkata). NSE cash session: 09:15-15:30 IST.
Prices are INR, tick size Rs 0.05.

Standard library only, Python 3.8+. The only network call is the optional
atr:K stop, which reads recent daily bars from the Yahoo Finance chart API
(free, unofficial, no key).
"""

import argparse
import json
import math
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30), name="IST")  # India has no DST
TICK = 0.05
SESSION_OPEN = "09:15"
SESSION_CLOSE = "15:30"
DEFAULT_FLAT_BY = "15:20"  # square off before the close, not into it
MIN_STOP_PCT = 0.2  # a stop tighter than this is inside spread noise
STATE_DIR = "trader-in"
YAHOO_CHART = "https://query2.finance.yahoo.com/v8/finance/chart/{symbol}"
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)


# --------------------------------------------------------------------------
# Pure helpers (unit-testable, no I/O)
# --------------------------------------------------------------------------

def round_down_tick(price, tick=TICK):
    """Round a price DOWN to the nearest tick. Used for the stop, so the
    planned risk is never quietly shrunk by rounding toward the entry."""
    return round(math.floor(price / tick + 1e-9) * tick, 2)


def round_tick(price, tick=TICK):
    """Round a price to the nearest tick, halves away from zero.
    Used for the target."""
    return round(math.floor(price / tick + 0.5 + 1e-9) * tick, 2)


def rounding_note(label, raw, rounded):
    """'note: entry 31.12 rounded to tick 31.10', or None when tick
    rounding did not change the price at paisa precision."""
    if round(raw, 2) == round(rounded, 2):
        return None
    return "note: %s %.2f rounded to tick %.2f" % (label, raw, rounded)


def yahoo_symbol(symbol):
    """RELIANCE -> RELIANCE.NS. A symbol that already carries a dot suffix
    (RELIANCE.NS, or a BSE name like 500325.BO) passes through unchanged."""
    symbol = symbol.strip().upper()
    return symbol if "." in symbol else symbol + ".NS"


def plain_symbol(symbol):
    """Strip the exchange suffix for display: RELIANCE.NS -> RELIANCE."""
    symbol = symbol.strip().upper()
    return symbol.rsplit(".", 1)[0] if "." in symbol else symbol


def parse_clock(text):
    """'15:20' -> (15, 20). Raises ValueError on anything else."""
    parts = str(text).strip().split(":")
    if len(parts) != 2:
        raise ValueError("expected HH:MM, got %r" % text)
    hour, minute = int(parts[0]), int(parts[1])
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError("not a valid clock time: %r" % text)
    return hour, minute


def clock_minutes(text):
    hour, minute = parse_clock(text)
    return hour * 60 + minute


def fmt_clock(text):
    hour, minute = parse_clock(text)
    return "%02d:%02d" % (hour, minute)


def compute_atr(bars, period=14):
    """Average true range over the last `period` daily bars.
    bars: list of (high, low, close) oldest first. Returns None if there
    is not enough data. With fewer bars than the period, averages what
    there is (the caller says so)."""
    if len(bars) < 2:
        return None
    ranges = []
    for i in range(1, len(bars)):
        high, low, _close = bars[i]
        prev_close = bars[i - 1][2]
        ranges.append(max(high - low, abs(high - prev_close), abs(low - prev_close)))
    window = ranges[-period:]
    return sum(window) / len(window)


# --------------------------------------------------------------------------
# Yahoo (only for the atr:K stop)
# --------------------------------------------------------------------------

def fetch_daily_bars(symbol, range_="3mo"):
    """Recent daily (high, low, close) bars from the Yahoo chart API."""
    url = "%s?range=%s&interval=1d" % (YAHOO_CHART.format(symbol=yahoo_symbol(symbol)), range_)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=20) as response:
        payload = json.loads(response.read().decode("utf-8"))
    result = (payload.get("chart") or {}).get("result") or []
    if not result:
        raise ValueError("Yahoo returned no data for %s" % yahoo_symbol(symbol))
    quote = result[0]["indicators"]["quote"][0]
    bars = []
    for high, low, close in zip(quote.get("high") or [], quote.get("low") or [],
                                quote.get("close") or []):
        if high is not None and low is not None and close is not None:
            bars.append((float(high), float(low), float(close)))
    return bars


# --------------------------------------------------------------------------
# Input: trader-in/entry.json, flags override it
# --------------------------------------------------------------------------

def _first(data, keys):
    for key in keys:
        if data.get(key) is not None:
            return data[key]
    return None


def load_entry_file():
    path = os.path.join(STATE_DIR, "entry.json")
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError) as exc:
        raise SystemExit("Could not read %s: %s" % (path, exc))
    if not isinstance(data, dict):
        raise SystemExit("%s does not contain a JSON object." % path)
    # An opening range may be nested: {"opening_range": {"high": .., "low": ..}}
    opening = data.get("opening_range") or data.get("or") or {}
    if isinstance(opening, dict):
        data.setdefault("or_high", opening.get("high"))
        data.setdefault("or_low", opening.get("low"))
    return data


def resolve_inputs(args):
    """Merge entry.json with flags (flags win). Returns a dict."""
    saved = load_entry_file()
    symbol = args.symbol or _first(saved, ["symbol", "ticker"])
    entry = args.entry if args.entry is not None else _first(
        saved, ["entry", "entry_price", "trigger_price", "price"])
    or_high = args.or_high if args.or_high is not None else _first(
        saved, ["or_high", "opening_range_high", "range_high"])
    or_low = args.or_low if args.or_low is not None else _first(
        saved, ["or_low", "opening_range_low", "range_low"])
    entry_time = args.entry_time or _first(saved, ["entry_time", "time", "trigger_time"])
    # Only call it an opening-range breakout when opening-range data
    # (flags or entry.json) is actually part of the plan; a plain
    # hand-made plan is a manual plan, not a breakout by default.
    has_or = or_high is not None or or_low is not None
    setup = args.setup or _first(saved, ["setup"]) or (
        "opening-range-breakout" if has_or else "manual-plan")
    return {
        "symbol": symbol,
        "entry": float(entry) if entry is not None else None,
        "or_high": float(or_high) if or_high is not None else None,
        "or_low": float(or_low) if or_low is not None else None,
        "entry_time": entry_time,
        "setup": setup,
        "from_file": bool(saved),
    }


# --------------------------------------------------------------------------
# Stop and target rules
# --------------------------------------------------------------------------

def stop_price(spec, entry, or_high, or_low, symbol):
    """Return (raw_stop, human description). Raises ValueError with a
    plain reason when the rule cannot be applied."""
    spec = spec.strip().lower()
    if spec == "or-mid":
        if or_high is None or or_low is None:
            raise ValueError(
                "stop rule or-mid needs the opening range. Pass --or-high and "
                "--or-low, or pick another stop such as --stop pct:1")
        return (or_high + or_low) / 2.0, "opening-range midpoint"
    if spec == "or-low":
        if or_low is None:
            raise ValueError(
                "stop rule or-low needs the opening-range low. Pass --or-low, "
                "or pick another stop such as --stop pct:1")
        return or_low, "opening-range low"
    if spec.startswith("price:"):
        return float(spec.split(":", 1)[1]), "your price"
    if spec.startswith("pct:"):
        pct = float(spec.split(":", 1)[1])
        if pct <= 0:
            raise ValueError("pct stop must be positive, got %s" % spec)
        return entry * (1.0 - pct / 100.0), "%g%% below entry" % pct
    if spec.startswith("atr:"):
        multiple = float(spec.split(":", 1)[1])
        if multiple <= 0:
            raise ValueError("atr multiple must be positive, got %s" % spec)
        try:
            bars = fetch_daily_bars(symbol)
        except (urllib.error.URLError, ValueError, KeyError, IndexError) as exc:
            raise ValueError("could not fetch daily bars for the ATR stop: %s" % exc)
        atr = compute_atr(bars, period=14)
        if atr is None:
            raise ValueError("not enough daily bars to compute ATR for %s" % symbol)
        note = "" if len(bars) >= 15 else " (only %d daily bars available)" % len(bars)
        return entry - multiple * atr, "%g x ATR(14) of Rs %.2f%s" % (multiple, atr, note)
    raise ValueError(
        "unknown stop rule %r. Use or-mid, or-low, price:X, pct:X or atr:K" % spec)


def target_price(spec, entry, risk):
    """Return (raw_target, human description, r_multiple or None)."""
    spec = spec.strip().lower()
    if spec.startswith("price:"):
        return float(spec.split(":", 1)[1]), "your price", None
    if spec.endswith("r"):
        multiple = float(spec[:-1])
        if multiple <= 0:
            raise ValueError("target multiple must be positive, got %s" % spec)
        return entry + multiple * risk, "%gR" % multiple, multiple
    raise ValueError("unknown target rule %r. Use 2R, 1R or price:X" % spec)


# --------------------------------------------------------------------------
# The plan command
# --------------------------------------------------------------------------

def refuse(reason):
    print("REFUSED: %s" % reason)
    print("No plan written. Fix the input and run again.")
    return 2


def cmd_plan(args):
    inputs = resolve_inputs(args)
    symbol = inputs["symbol"]
    entry = inputs["entry"]

    if not symbol:
        return refuse("no symbol. Pass --symbol RELIANCE, or write "
                      "trader-in/entry.json first.")
    if entry is None or entry <= 0:
        return refuse("no entry price for %s. Pass --entry PRICE, or write "
                      "trader-in/entry.json first." % plain_symbol(symbol))
    symbol = plain_symbol(symbol)
    notes = []
    note = rounding_note("entry", entry, round_tick(entry))
    if note:
        notes.append(note)
    entry = round_tick(entry)

    # Flat-by must sit inside the NSE session.
    try:
        flat_by = fmt_clock(args.flat_by)
    except ValueError as exc:
        return refuse("bad --flat-by value: %s" % exc)
    if not (clock_minutes(SESSION_OPEN) < clock_minutes(flat_by)
            <= clock_minutes(SESSION_CLOSE)):
        return refuse("flat-by %s IST is outside the NSE session %s-%s IST."
                      % (flat_by, SESSION_OPEN, SESSION_CLOSE))

    try:
        raw_stop, stop_desc = stop_price(
            args.stop, entry, inputs["or_high"], inputs["or_low"], symbol)
    except ValueError as exc:
        return refuse(str(exc))
    stop = round_down_tick(raw_stop)
    note = rounding_note("stop", raw_stop, stop)
    if note:
        notes.append(note)

    if stop >= entry:
        return refuse(
            "stop Rs %.2f (%s) is at or above the entry Rs %.2f. A long stop "
            "must sit below the entry, or the trade is wrong before it starts."
            % (stop, stop_desc, entry))
    risk = round(entry - stop, 2)
    risk_pct = risk / entry * 100.0
    if risk_pct < MIN_STOP_PCT and not args.force:
        return refuse(
            "stop Rs %.2f is only %.3f%% below the entry Rs %.2f, tighter than "
            "the %.1f%% minimum. That is inside normal spread noise and will "
            "likely stop you out on a wiggle. Widen the stop, or pass --force "
            "if you really mean it." % (stop, risk_pct, entry, MIN_STOP_PCT))

    try:
        raw_target, target_desc, _multiple = target_price(args.target, entry, risk)
    except ValueError as exc:
        return refuse(str(exc))
    target = round_tick(raw_target)
    note = rounding_note("target", raw_target, target)
    if note:
        notes.append(note)
    if target <= entry:
        return refuse(
            "target Rs %.2f (%s) is at or below the entry Rs %.2f. A long "
            "target must sit above the entry." % (target, target_desc, entry))

    reward = round(target - entry, 2)
    reward_risk = reward / risk if risk else 0.0

    plan = {
        "symbol": symbol,
        "yahoo_symbol": yahoo_symbol(symbol),
        "side": "long",
        "currency": "INR",
        "entry": entry,
        "stop": stop,
        "stop_rule": args.stop,
        "target": target,
        "target_rule": args.target,
        "risk_per_share": risk,
        "risk_pct": round(risk_pct, 3),
        "reward_per_share": reward,
        "reward_risk": round(reward_risk, 2),
        "flat_by": flat_by,
        "timezone": "Asia/Kolkata",
        "setup": inputs["setup"],
        "created_at": datetime.now(IST).isoformat(timespec="seconds"),
    }
    if inputs["or_high"] is not None:
        plan["or_high"] = round_tick(inputs["or_high"])
    if inputs["or_low"] is not None:
        plan["or_low"] = round_tick(inputs["or_low"])
    if inputs["entry_time"]:
        plan["entry_time"] = inputs["entry_time"]
    if notes:
        plan["rounding_notes"] = notes

    if args.json:
        print(json.dumps(plan, indent=2))
    else:
        source = "trader-in/entry.json" if inputs["from_file"] and not args.entry else "flags"
        print("Exit plan for %s (long, NSE, INR) - inputs from %s" % (symbol, source))
        print("  Entry        Rs %10.2f%s" % (
            entry, "  at %s IST" % inputs["entry_time"] if inputs["entry_time"] else ""))
        print("  Stop         Rs %10.2f  (%s, rounded down to the Rs 0.05 tick)"
              % (stop, stop_desc))
        print("  Target       Rs %10.2f  (%s)" % (target, target_desc))
        print("  Risk/share   Rs %10.2f  (%.2f%% of entry)" % (risk, risk_pct))
        print("  Reward:risk  %.2f : 1" % reward_risk)
        print("  Flat by      %s IST (square off, win or lose; NSE closes %s IST)"
              % (flat_by, SESSION_CLOSE))
        print("  Setup        %s" % inputs["setup"])
        for note in notes:
            print("  " + note)
        print("Reminder: a stop is a plan, not a guarantee. A gap or a fast "
              "market can fill past it.")

    if args.write:
        os.makedirs(STATE_DIR, exist_ok=True)
        path = os.path.join(STATE_DIR, "plan.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(plan, handle, indent=2)
            handle.write("\n")
        print("Wrote %s" % path)
    return 0


def cmd_show(_args):
    path = os.path.join(STATE_DIR, "plan.json")
    if not os.path.exists(path):
        print("No %s yet. Run: exit.py plan --write" % path)
        return 2
    with open(path, "r", encoding="utf-8") as handle:
        print(handle.read().rstrip())
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        prog="exit.py",
        description="Plan the stop, target and square-off time for an NSE "
                    "intraday long. Long side only; never places orders.")
    sub = parser.add_subparsers(dest="command")

    plan = sub.add_parser("plan", help="build an exit plan")
    plan.add_argument("--symbol", help="NSE symbol, e.g. RELIANCE (dot suffix passes through)")
    plan.add_argument("--entry", type=float, help="entry price in INR")
    plan.add_argument("--or-high", type=float, help="opening-range high")
    plan.add_argument("--or-low", type=float, help="opening-range low")
    plan.add_argument("--stop", default="or-mid",
                      help="or-mid (default), or-low, pct:X, atr:K or price:X")
    plan.add_argument("--target", default="2R", help="2R (default), 1R or price:X")
    plan.add_argument("--flat-by", default=DEFAULT_FLAT_BY,
                      help="square-off time IST, HH:MM (default 15:20)")
    plan.add_argument("--entry-time", help="entry time IST, e.g. 10:15, stored in the plan")
    plan.add_argument("--setup",
                      help="setup name stored in the plan (default: "
                           "opening-range-breakout when opening-range data "
                           "is given, else manual-plan)")
    plan.add_argument("--force", action="store_true",
                      help="allow a stop tighter than 0.2%% of entry")
    plan.add_argument("--write", action="store_true",
                      help="save the plan to trader-in/plan.json")
    plan.add_argument("--json", action="store_true", help="print the plan as JSON")
    plan.set_defaults(func=cmd_plan)

    show = sub.add_parser("show", help="print trader-in/plan.json")
    show.set_defaults(func=cmd_show)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 2
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
