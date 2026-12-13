#!/usr/bin/env python3
"""India Entry Timer: has the entry bar closed yet? NSE, IST, INR.

Standard library only. No API keys. Free Yahoo Finance chart data (unofficial,
can lag). All times are IST (Asia/Kolkata). NSE session: 9:15-15:30 IST,
Monday to Friday. Currency is INR; the NSE tick size is Rs 0.05.

    python3 entry.py check RELIANCE
    python3 entry.py check SBIN --setup level --level 812.50
    python3 entry.py check TCS --or-minutes 15 --min-volume-x 1.5 --write

The symbol is a plain NSE symbol (RELIANCE, TCS). The script appends .NS for
Yahoo. If you include a dot suffix yourself it is passed through unchanged,
so RELIANCE.BO checks the BSE listing instead.

The rule, long side only:

  orb     The opening range is 9:15 to 9:15 + --or-minutes (default 15, so
          9:15-9:30 IST) on 5-minute bars. The entry trigger is the first
          COMPLETED 5-minute bar after the range that CLOSES above the
          range high. A wick above the high is not a trigger, and a bar
          still forming never counts.
  level   The trigger is the first completed 5-minute bar of the session
          that closes above --level PRICE (for example a 20-day high from
          the scanner). The opening range is still reported for context.

--min-volume-x X adds a volume condition: the trigger bar's volume must be
at least X times the average volume of the completed bars before it in the
session. A bar that closes above the level but fails the volume test does
not trigger; later bars are still checked. Note the 9:15 bar carries the
opening auction and is usually heavy, so even 1.0x is a strict filter.

States printed:

  MARKET CLOSED  weekend, holiday, or outside 9:15-15:30 IST; the next open
                 is stated, and the last available session is evaluated and
                 labelled as such so you can see what would have happened
  WAITING        session running, no trigger yet; says how far the last
                 completed close is below the trigger level
  TRIGGERED      trigger time (IST, the bar's close time) and price
  EXPIRED        session over and no bar ever triggered

--write saves trader-in/entry.json in the current working directory (symbol,
setup, status, entry price, trigger time, opening range). --json also prints
the JSON. Exit code 0 for every completed check - triggered, waiting,
expired and market-closed are all normal outcomes; nonzero only for real
errors (bad arguments, or the symbol failing to fetch).

This tool never places orders. Most day traders lose money; a setup is not
a prediction, and a clean signal does not change that.
"""

import argparse
import datetime
import json
import os
import sys
import urllib.parse
import urllib.request

IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30), "IST")
SESSION_OPEN = datetime.time(9, 15)
SESSION_CLOSE = datetime.time(15, 30)
BAR_MINUTES = 5
USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)
CHART_URL = "https://query2.finance.yahoo.com/v8/finance/chart/{symbol}"
STATE_DIR = "trader-in"

# A few well-known 2026 NSE holidays (fixed-date ones only). APPROXIMATE:
# always confirm against the official NSE holiday circular before trading.
NSE_HOLIDAYS_2026 = {
    "2026-01-26": "Republic Day",
    "2026-04-03": "Good Friday",
    "2026-05-01": "Maharashtra Day",
    "2026-10-02": "Mahatma Gandhi Jayanti",
    "2026-12-25": "Christmas Day",
}


# --------------------------------------------------------------------------
# Calendar helpers
# --------------------------------------------------------------------------

def is_trading_day(day):
    if day.weekday() >= 5:
        return False
    return day.isoformat() not in NSE_HOLIDAYS_2026


def market_status(now):
    """Return (is_open, plain-English reason) for an IST datetime."""
    day = now.date()
    if day.weekday() >= 5:
        return False, "weekend"
    holiday = NSE_HOLIDAYS_2026.get(day.isoformat())
    if holiday:
        return False, "NSE holiday (%s, approximate list)" % holiday
    if now.time() < SESSION_OPEN:
        return False, "before the 9:15 IST open"
    if now.time() >= SESSION_CLOSE:
        return False, "after the 15:30 IST close"
    return True, "market open"


def next_open(now):
    """Next session open (IST datetime) strictly after `now` if shut now."""
    day = now.date()
    candidate = datetime.datetime.combine(day, SESSION_OPEN, tzinfo=IST)
    if candidate <= now or not is_trading_day(day):
        day += datetime.timedelta(days=1)
        while not is_trading_day(day):
            day += datetime.timedelta(days=1)
        candidate = datetime.datetime.combine(day, SESSION_OPEN, tzinfo=IST)
    return candidate


# --------------------------------------------------------------------------
# Yahoo fetch and bar parsing
# --------------------------------------------------------------------------

def yahoo_symbol(symbol):
    """RELIANCE -> RELIANCE.NS; a dotted symbol (RELIANCE.BO) passes through."""
    symbol = symbol.strip().upper()
    if "." in symbol:
        return symbol
    return symbol + ".NS"


def fetch_bars(symbol, timeout=20):
    """5-minute bars for the last 5 days, as dicts with IST datetimes."""
    url = CHART_URL.format(
        symbol=urllib.parse.quote(yahoo_symbol(symbol), safe="."))
    url += "?range=5d&interval=5m"
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
    chart = payload.get("chart") or {}
    if chart.get("error"):
        raise ValueError("Yahoo error for %s: %s" % (symbol, chart["error"]))
    results = chart.get("result") or []
    if not results:
        raise ValueError("no chart data for %s" % symbol)
    result = results[0]
    timestamps = result.get("timestamp") or []
    quote = ((result.get("indicators") or {}).get("quote") or [{}])[0]
    bars = []
    for i, ts in enumerate(timestamps):
        close = _at(quote.get("close"), i)
        if close is None:
            continue
        bars.append({
            "time": datetime.datetime.fromtimestamp(ts, tz=IST),
            "open": _at(quote.get("open"), i),
            "high": _at(quote.get("high"), i),
            "low": _at(quote.get("low"), i),
            "close": float(close),
            "volume": _at(quote.get("volume"), i) or 0,
        })
    bars.sort(key=lambda b: b["time"])
    return bars


def _at(values, index):
    if not values or index >= len(values):
        return None
    return values[index]


def session_bars(bars, day):
    return [b for b in bars
            if b["time"].date() == day
            and SESSION_OPEN <= b["time"].time() < SESSION_CLOSE]


def pick_session(bars, now):
    """Today's bars if any exist, else the last session's. (date, bars, is_today)"""
    today = now.date()
    todays = session_bars(bars, today)
    if todays:
        return today, todays, True
    dates = sorted({b["time"].date() for b in bars
                    if SESSION_OPEN <= b["time"].time() < SESSION_CLOSE})
    if not dates:
        return None, [], False
    last = dates[-1]
    return last, session_bars(bars, last), False


# --------------------------------------------------------------------------
# The entry rule
# --------------------------------------------------------------------------

def evaluate(day, day_bars, is_today, now, setup, level, or_minutes,
             min_volume_x):
    """Evaluate one session. Returns a result dict (no printing here).

    Status inside the session: "triggered", "waiting" or "expired".
    A past session is always fully decided: triggered or expired.
    """
    or_end = (datetime.datetime.combine(day, SESSION_OPEN, tzinfo=IST)
              + datetime.timedelta(minutes=or_minutes))
    range_bars = [b for b in day_bars if b["time"] < or_end]
    highs = [b["high"] for b in range_bars if b["high"] is not None]
    lows = [b["low"] for b in range_bars if b["low"] is not None]
    or_high = max(highs) if highs else None
    or_low = min(lows) if lows else None

    trigger_level = level if setup == "level" else or_high
    result = {
        "session_date": day.isoformat(),
        "session": "today" if is_today else "last session",
        "or_high": round(or_high, 2) if or_high is not None else None,
        "or_low": round(or_low, 2) if or_low is not None else None,
        "or_minutes": or_minutes,
        "level": round(trigger_level, 2) if trigger_level is not None else None,
        "status": None,
        "entry_price": None,
        "trigger_time_ist": None,
        "last_close": None,
        "last_bar_close_time_ist": None,
        "distance_rs": None,
        "distance_pct": None,
        "note": None,
    }
    if trigger_level is None:
        result["status"] = "waiting" if is_today else "expired"
        result["note"] = "opening range has no bars yet"
        return result

    completed = []
    for bar in day_bars:
        bar_close_time = bar["time"] + datetime.timedelta(minutes=BAR_MINUTES)
        if is_today and bar_close_time > now:
            break  # still forming; never counts
        completed.append((bar, bar_close_time))

    if completed:
        last_bar, last_close_time = completed[-1]
        result["last_close"] = round(last_bar["close"], 2)
        result["last_bar_close_time_ist"] = last_close_time.strftime("%H:%M")
        result["distance_rs"] = round(trigger_level - last_bar["close"], 2)
        result["distance_pct"] = round(
            (trigger_level / last_bar["close"] - 1) * 100, 2)

    for index, (bar, bar_close_time) in enumerate(completed):
        if setup == "orb" and bar["time"] < or_end:
            continue
        if bar["close"] <= trigger_level:
            continue
        if min_volume_x:
            prior = [b["volume"] for b, _ in completed[:index]]
            avg_volume = sum(prior) / float(len(prior)) if prior else 0
            if avg_volume <= 0 or bar["volume"] < min_volume_x * avg_volume:
                continue  # closed above, but volume did not confirm
        result["status"] = "triggered"
        result["entry_price"] = round(bar["close"], 2)
        result["trigger_time_ist"] = bar_close_time.strftime("%H:%M")
        result["trigger_bar_start_ist"] = bar["time"].strftime("%H:%M")
        if min_volume_x:
            prior = [b["volume"] for b, _ in completed[:index]]
            avg_volume = sum(prior) / float(len(prior)) if prior else 0
            result["volume_x"] = (round(bar["volume"] / avg_volume, 2)
                                  if avg_volume else None)
        return result

    session_over = (not is_today) or now.time() >= SESSION_CLOSE
    result["status"] = "expired" if session_over else "waiting"
    if is_today and now.time() < or_end.time() and setup == "orb":
        result["note"] = "opening range still forming until %s IST" % (
            or_end.strftime("%H:%M"))
    return result


# --------------------------------------------------------------------------
# Reporting
# --------------------------------------------------------------------------

def describe(symbol, setup, result, min_volume_x):
    lines = []
    label = "last session %s" % result["session_date"] \
        if result["session"] == "last session" else "today %s" % result["session_date"]
    if result["or_high"] is not None:
        lines.append("Opening range (%d min, %s): high Rs %.2f, low Rs %.2f."
                     % (result["or_minutes"], label,
                        result["or_high"], result["or_low"]))
    level_word = "level" if setup == "level" else "range high"
    if result["status"] == "triggered":
        line = ("TRIGGERED %s IST at Rs %.2f: the %s bar closed above the "
                "%s Rs %.2f."
                % (result["trigger_time_ist"], result["entry_price"],
                   result["trigger_bar_start_ist"], level_word, result["level"]))
        if min_volume_x and result.get("volume_x") is not None:
            line += " Volume %.2fx the average bar before it." % result["volume_x"]
        lines.append(line)
        lines.append("That was the entry moment for this setup. "
                     "Nothing was placed; this tool never places orders.")
    elif result["status"] == "waiting":
        if result["last_close"] is not None:
            lines.append(
                "WAITING: last completed close Rs %.2f (%s IST bar), "
                "Rs %.2f below the %s Rs %.2f (%+.2f%% to reach it)."
                % (result["last_close"], result["last_bar_close_time_ist"],
                   result["distance_rs"], level_word, result["level"],
                   result["distance_pct"]))
        else:
            lines.append("WAITING: no completed 5-minute bar yet.")
        if result["note"]:
            lines.append("Note: " + result["note"] + ".")
    else:  # expired
        lines.append(
            "EXPIRED: no completed 5-minute bar closed above the %s Rs %.2f "
            "in that session." % (level_word, result["level"]))
        if result["last_close"] is not None:
            lines.append("Last close Rs %.2f (%s IST bar)."
                         % (result["last_close"],
                            result["last_bar_close_time_ist"]))
    return lines


def run_check(args, now):
    symbol = args.symbol.strip().upper()
    if args.setup == "level" and not args.level:
        print("--setup level needs --level PRICE, e.g. --level 812.50")
        return 1
    is_open, reason = market_status(now)
    print("%s - %s setup - %s IST (Yahoo 5-min bars, free, can lag)"
          % (symbol, args.setup, now.strftime("%a %Y-%m-%d %H:%M")))
    try:
        bars = fetch_bars(symbol)
    except Exception as exc:
        print("Could not fetch %s: %s" % (symbol, exc))
        return 1
    day, day_bars, is_today = pick_session(bars, now)
    if not day_bars:
        print("No intraday bars found for %s." % symbol)
        return 1

    result = evaluate(day, day_bars, is_today, now, args.setup, args.level,
                      args.or_minutes, args.min_volume_x)

    if is_open and is_today:
        status = result["status"]
    elif not is_open:
        status = "market_closed"
        print("MARKET CLOSED (%s). Next open: %s IST."
              % (reason, next_open(now).strftime("%a %Y-%m-%d %H:%M")))
        print("Showing the %s session (%s) for reference:"
              % ("last" if not is_today else "earlier today",
                 result["session_date"]))
    else:
        # Market open by the clock but Yahoo has no bars for today yet.
        status = "waiting"
        print("Market hours, but no bars for today yet (data can lag). "
              "Showing the last session (%s):" % result["session_date"])

    for line in describe(symbol, args.setup, result, args.min_volume_x):
        print(line)
    print("Most day traders lose money; a setup is not a prediction.")

    payload = {
        "symbol": symbol,
        "setup": args.setup,
        "status": status,
        "session_status": result["status"],
        "session_date": result["session_date"],
        "entry_price": result["entry_price"],
        "trigger_time_ist": result["trigger_time_ist"],
        "or_high": result["or_high"],
        "or_low": result["or_low"],
        "or_minutes": result["or_minutes"],
        "level": result["level"],
        "min_volume_x": args.min_volume_x,
        "checked_at_ist": now.strftime("%Y-%m-%d %H:%M IST"),
    }
    if args.json:
        print(json.dumps(payload, indent=2))
    if args.write:
        os.makedirs(STATE_DIR, exist_ok=True)
        path = os.path.join(STATE_DIR, "entry.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2)
            handle.write("\n")
        print("Wrote %s." % path)
    # Triggered, waiting, expired and market-closed are all normal
    # outcomes of a completed check; only real errors exit nonzero.
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Check an NSE entry trigger on 5-minute bars (IST, INR).")
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="check one symbol now")
    check.add_argument("symbol", help="plain NSE symbol, e.g. RELIANCE "
                                      "(a .BO suffix passes through)")
    check.add_argument("--setup", choices=("orb", "level"), default="orb",
                       help="orb: opening-range breakout (default); "
                            "level: close above --level")
    check.add_argument("--level", type=float,
                       help="trigger price in Rs for --setup level")
    check.add_argument("--or-minutes", type=int, default=15,
                       help="opening range length in minutes (default 15)")
    check.add_argument("--min-volume-x", type=float, default=None,
                       help="trigger bar volume must be at least X times "
                            "the average completed bar before it")
    check.add_argument("--write", action="store_true",
                       help="save trader-in/entry.json")
    check.add_argument("--json", action="store_true", help="also print JSON")
    args = parser.parse_args(argv)
    if args.or_minutes < 1:
        parser.error("--or-minutes must be at least 1")
    if args.level is not None and args.level <= 0:
        parser.error("--level must be a positive price")
    if args.min_volume_x is not None and args.min_volume_x <= 0:
        parser.error("--min-volume-x must be positive")
    now = datetime.datetime.now(IST)
    return run_check(args, now)


if __name__ == "__main__":
    sys.exit(main())
