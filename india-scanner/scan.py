#!/usr/bin/env python3
"""India Chart Scanner: scan NSE stocks for simple, documented setups.

Standard library only. No API keys. Free Yahoo Finance chart data (unofficial,
can lag). All times are IST (Asia/Kolkata). NSE session: 9:15-15:30 IST,
Monday to Friday. Currency is INR; the NSE tick size is Rs 0.05.

    python3 scan.py daily
    python3 scan.py daily --symbols RELIANCE,TCS,SBIN,BEL
    python3 scan.py daily --limit 20 --min-price 50 --min-volume 500000
    python3 scan.py orb
    python3 scan.py orb --symbols RELIANCE,SBIN --or-minutes 15

Symbols are plain NSE symbols (RELIANCE, TCS). The script appends .NS for
Yahoo. If you include a dot suffix yourself it is passed through unchanged,
so RELIANCE.BO scans the BSE listing instead.

daily   Fetches about 3 months of daily bars per symbol (Yahoo chart API,
        range=3mo, interval=1d), one symbol at a time with a small polite
        pause. A symbol that fails to fetch is counted and skipped; it never
        crashes the scan. Setups are judged on daily CLOSES:

          breakout_20d     last close is above every one of the 20 closes
                           before it (a 20-day closing-high breakout)
          reclaim_ma20     previous close was below its 20-day average of
                           closes, last close is above its 20-day average
          oversold         RSI(14, Wilder) below 30
          oversold_bounce  RSI was below 30 on the previous session and has
                           either crossed back to 30 or above, or the stock
                           simply closed up today while still oversold
          bull_flag        proxy rule, closes only: for a pullback length of
                           3, 4 or 5 sessions, the 5 closes before the
                           pullback rose at least 8% (the pole), the pullback
                           closes sit inside a band no wider than 4% of their
                           mean (tight), the last close holds at least 94%
                           of the pole-top close, and the last close is above
                           the 20-day average

        Liquidity filter first: last price at least --min-price (default
        Rs 20) and average daily volume over the last 20 sessions at least
        --min-volume (default 100000 shares).

orb     Intraday opening-range breakout scan on 5-minute bars (range=5d,
        interval=5m, so the last session is available when the market is
        shut). The opening range is 9:15 to 9:15 + --or-minutes (default 15,
        so 9:15-9:30 IST). A hit is the first COMPLETED 5-minute bar after
        the range that CLOSES above the range high; the trigger time is that
        bar's close time. On a weekend, a holiday, or outside market hours
        the scan says the market is closed and scans the last available
        session instead, labelled as such.

Both modes print hits grouped by setup and write trader-in/watchlist.json in
the current working directory (use --no-write to skip, --json to also print
the JSON). The daily scan also prints a diagnostics table for non-hit
symbols (price, RSI14, % vs the 20-day average, last volume vs the 20-day
average) and names each liquidity-filtered symbol with its reason. Exit
code 0 for a completed scan, hits or not (no hits / no ORB triggers is a
normal outcome); nonzero only for real errors (bad arguments, or every
symbol failing to fetch).

A scan is a list of charts that match a rule, not a list of stocks to buy.
Most day traders lose money; a setup is not a prediction.
"""

import argparse
import datetime
import json
import os
import sys
import time
import urllib.error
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
PAUSE_SECONDS = 0.15
STATE_DIR = "trader-in"

# Built-in default universe: Nifty 50 constituents as plain NSE symbols.
# Index membership changes a few times a year, so treat this list as
# approximate and override with --symbols when you need an exact universe.
NIFTY_50 = [
    "ADANIENT", "ADANIPORTS", "APOLLOHOSP", "ASIANPAINT", "AXISBANK",
    "BAJAJ-AUTO", "BAJFINANCE", "BAJAJFINSV", "BEL", "BHARTIARTL",
    "BPCL", "CIPLA", "COALINDIA", "DIVISLAB", "DRREDDY",
    "EICHERMOT", "ETERNAL", "GRASIM", "HCLTECH", "HDFCBANK",
    "HDFCLIFE", "HEROMOTOCO", "HINDALCO", "HINDUNILVR", "ICICIBANK",
    "INFY", "ITC", "JIOFIN", "JSWSTEEL",
    "KOTAKBANK", "LT", "M&M", "MARUTI", "NESTLEIND",
    "NTPC", "ONGC", "POWERGRID", "RELIANCE", "SBILIFE",
    "SBIN", "SHRIRAMFIN", "SUNPHARMA", "TATACONSUM", "TATASTEEL",
    "TCS", "TECHM", "TITAN", "TRENT", "ULTRACEMCO",
    "WIPRO",
]

# A few well-known 2026 NSE holidays (fixed-date ones only). APPROXIMATE:
# always confirm against the official NSE holiday circular before trading.
NSE_HOLIDAYS_2026 = {
    "2026-01-26": "Republic Day",
    "2026-04-03": "Good Friday",
    "2026-05-01": "Maharashtra Day",
    "2026-10-02": "Mahatma Gandhi Jayanti",
    "2026-12-25": "Christmas Day",
}

SETUP_ORDER = [
    "breakout_20d", "bull_flag", "reclaim_ma20",
    "oversold_bounce", "oversold", "orb_breakout",
]
SETUP_TITLES = {
    "breakout_20d": "20-day closing-high breakout",
    "bull_flag": "Bull-flag proxy (strong rise, tight pullback)",
    "reclaim_ma20": "Reclaimed the 20-day average",
    "oversold_bounce": "Oversold bounce (RSI back over 30, or up day)",
    "oversold": "Oversold (RSI14 below 30)",
    "orb_breakout": "Opening-range breakout (5-min close above range high)",
}


# --------------------------------------------------------------------------
# Small pure helpers (unit-testable, no network)
# --------------------------------------------------------------------------

def yahoo_symbol(symbol):
    """RELIANCE -> RELIANCE.NS; a dotted symbol (RELIANCE.BO) passes through."""
    symbol = symbol.strip().upper()
    if "." in symbol:
        return symbol
    return symbol + ".NS"


def plain_symbol(symbol):
    """Display form: what the user typed, uppercased, suffix kept if given."""
    return symbol.strip().upper()


def rsi_series(closes, period=14):
    """Wilder RSI for every index; None until enough closes exist.

    Pure function of the close list. The first value appears at index
    `period` (it needs `period` price changes).
    """
    result = [None] * len(closes)
    if len(closes) <= period:
        return result
    gains = 0.0
    losses = 0.0
    for i in range(1, period + 1):
        change = closes[i] - closes[i - 1]
        if change > 0:
            gains += change
        else:
            losses -= change
    avg_gain = gains / period
    avg_loss = losses / period
    result[period] = _rsi_from_averages(avg_gain, avg_loss)
    for i in range(period + 1, len(closes)):
        change = closes[i] - closes[i - 1]
        gain = change if change > 0 else 0.0
        loss = -change if change < 0 else 0.0
        avg_gain = (avg_gain * (period - 1) + gain) / period
        avg_loss = (avg_loss * (period - 1) + loss) / period
        result[i] = _rsi_from_averages(avg_gain, avg_loss)
    return result


def _rsi_from_averages(avg_gain, avg_loss):
    if avg_loss == 0:
        return 100.0 if avg_gain > 0 else 50.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


def rsi14(closes):
    """Latest RSI(14, Wilder) for a close list, or None if too short."""
    if not closes:
        return None
    return rsi_series(closes, 14)[-1]


def mean(values):
    return sum(values) / float(len(values)) if values else None


def is_trading_day(day):
    """Monday-Friday and not in the small built-in holiday list."""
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
    """Next session open (IST datetime) at or after `now`."""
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

def fetch_chart(symbol, range_, interval, timeout=20):
    """Fetch one Yahoo chart; return a list of bar dicts (IST datetimes).

    Raises on network or payload problems; callers count and skip failures.
    Bars with a null close are dropped.
    """
    url = CHART_URL.format(symbol=urllib.parse.quote(yahoo_symbol(symbol), safe="."))
    url += "?range=%s&interval=%s" % (range_, interval)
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


# --------------------------------------------------------------------------
# Daily setups
# --------------------------------------------------------------------------

def evaluate_daily(symbol, bars, min_price, min_volume):
    """Return (hits, skip_reason, diagnostics).

    Hits are dicts ready for JSON output. Diagnostics (price, RSI14, % vs
    the 20-day average, last volume vs the 20-day average) are computed
    from the same fetched bars before the liquidity filter, so non-hit
    and filtered symbols can still be reported; None if too few bars.
    """
    if len(bars) < 35:
        return [], "only %d daily bars" % len(bars), None
    closes = [b["close"] for b in bars]
    volumes = [b["volume"] for b in bars]
    price = closes[-1]
    avg_volume = mean(volumes[-20:])
    ma20 = mean(closes[-20:])
    rsi_values = rsi_series(closes, 14)
    rsi_now = rsi_values[-1]
    diagnostics = {
        "symbol": plain_symbol(symbol),
        "price": round(price, 2),
        "rsi14": round(rsi_now, 1) if rsi_now is not None else None,
        "vs_ma20_pct": round((price / ma20 - 1) * 100, 2) if ma20 else None,
        "volume_x_20d": (round(volumes[-1] / avg_volume, 2)
                         if avg_volume else None),
    }
    if price < min_price:
        return [], "price Rs %.2f below floor Rs %.2f" % (
            price, min_price), diagnostics
    if avg_volume is None or avg_volume < min_volume:
        return [], "20d avg volume %s below floor %s" % (
            format(avg_volume or 0, ",.0f"), format(min_volume, ",d")), diagnostics

    date = bars[-1]["time"].date().isoformat()
    prev_ma20 = mean(closes[-21:-1])
    rsi_prev = rsi_values[-2] if len(rsi_values) > 1 else None
    base = {
        "symbol": plain_symbol(symbol),
        "price": round(price, 2),
        "date": date,
        "ma20": round(ma20, 2),
        "rsi14": round(rsi_now, 1) if rsi_now is not None else None,
        "avg_volume_20d": int(avg_volume),
    }
    hits = []

    prior_high = max(closes[-21:-1])
    if price > prior_high:
        hit = dict(base, setup="breakout_20d",
                   prior_20d_closing_high=round(prior_high, 2),
                   pct_above=round((price / prior_high - 1) * 100, 2))
        hits.append(hit)

    if closes[-2] < prev_ma20 and price > ma20:
        hit = dict(base, setup="reclaim_ma20",
                   prev_close=round(closes[-2], 2))
        hits.append(hit)

    if rsi_now is not None and rsi_now < 30:
        hits.append(dict(base, setup="oversold"))

    if rsi_prev is not None and rsi_prev < 30 and rsi_now is not None:
        if rsi_now >= 30 or price > closes[-2]:
            hit = dict(base, setup="oversold_bounce",
                       rsi14_prev=round(rsi_prev, 1))
            hits.append(hit)

    flag = _bull_flag(closes, ma20)
    if flag:
        hits.append(dict(base, setup="bull_flag", **flag))

    return hits, None, diagnostics


def _bull_flag(closes, ma20):
    """Bull-flag proxy on closes. Returns stats dict or None.

    For a pullback of p closes (p = 3, 4, 5): the 5 closes before the
    pullback must have risen at least 8% from first to last (the pole), the
    pullback closes must fit in a band at most 4% of their mean (tight),
    the last close must hold at least 94% of the pole-top close, and the
    last close must be above the 20-day average.
    """
    if closes[-1] <= ma20:
        return None
    for p in (3, 4, 5):
        if len(closes) < p + 5:
            continue
        pole = closes[-(p + 5):-p]
        pullback = closes[-p:]
        if pole[0] <= 0:
            continue
        pole_gain = pole[-1] / pole[0] - 1
        if pole_gain < 0.08:
            continue
        band = (max(pullback) - min(pullback)) / mean(pullback)
        if band > 0.04:
            continue
        if closes[-1] < 0.94 * pole[-1]:
            continue
        return {
            "pole_gain_pct": round(pole_gain * 100, 1),
            "pullback_days": p,
            "pullback_band_pct": round(band * 100, 1),
        }
    return None


# --------------------------------------------------------------------------
# Opening-range breakout (intraday)
# --------------------------------------------------------------------------

def session_bars(bars, day):
    """Bars belonging to one IST session date, inside 9:15-15:30."""
    return [b for b in bars
            if b["time"].date() == day
            and SESSION_OPEN <= b["time"].time() < SESSION_CLOSE]


def pick_session(bars, now):
    """Choose the session to scan: today if it has bars, else the last one.

    Returns (date, bars, is_today).
    """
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


def evaluate_orb(symbol, bars, now, or_minutes, min_price, min_volume):
    """Return (hit_or_None, note). Note explains a non-hit in plain words."""
    day, day_bars, is_today = pick_session(bars, now)
    if not day_bars:
        return None, "no intraday bars"
    or_end = (datetime.datetime.combine(day, SESSION_OPEN, tzinfo=IST)
              + datetime.timedelta(minutes=or_minutes))
    range_bars = [b for b in day_bars if b["time"] < or_end]
    if not range_bars:
        return None, "no opening-range bars on %s" % day.isoformat()
    highs = [b["high"] for b in range_bars if b["high"] is not None]
    lows = [b["low"] for b in range_bars if b["low"] is not None]
    if not highs or not lows:
        return None, "opening range missing highs/lows on %s" % day.isoformat()
    or_high, or_low = max(highs), min(lows)

    last_price = day_bars[-1]["close"]
    if last_price < min_price:
        return None, "price Rs %.2f below Rs %.2f floor" % (last_price, min_price)
    session_volume = sum(b["volume"] for b in day_bars)
    if session_volume < min_volume:
        return None, "session volume %d below %d floor" % (session_volume, min_volume)

    for bar in day_bars:
        if bar["time"] < or_end:
            continue
        bar_close_time = bar["time"] + datetime.timedelta(minutes=BAR_MINUTES)
        if is_today and bar_close_time > now:
            break  # bar still forming; it does not count yet
        if bar["close"] > or_high:
            return {
                "symbol": plain_symbol(symbol),
                "setup": "orb_breakout",
                "price": round(bar["close"], 2),
                "date": day.isoformat(),
                "session": "today" if is_today else "last session",
                "trigger_time_ist": bar_close_time.strftime("%H:%M"),
                "or_high": round(or_high, 2),
                "or_low": round(or_low, 2),
                "or_minutes": or_minutes,
                "pct_above_or_high": round((bar["close"] / or_high - 1) * 100, 2),
                "last_price": round(last_price, 2),
            }, None
    return None, "no completed 5-min close above Rs %.2f on %s" % (
        or_high, day.isoformat())


# --------------------------------------------------------------------------
# Scan drivers
# --------------------------------------------------------------------------

def resolve_symbols(args):
    if args.symbols:
        symbols = [s for s in args.symbols.split(",") if s.strip()]
    else:
        symbols = list(NIFTY_50)
    if args.limit:
        symbols = symbols[:args.limit]
    return symbols


def run_daily(args, now):
    symbols = resolve_symbols(args)
    if not symbols:
        print("error: no symbols to scan (check --symbols/--limit)",
              file=sys.stderr)
        return 2
    print("Daily scan (closes, ~3 months) - %d symbols - %s IST"
          % (len(symbols), now.strftime("%a %Y-%m-%d %H:%M")))
    print("Floors: price >= Rs %.2f, 20-day avg volume >= %d"
          % (args.min_price, args.min_volume))
    hits, failed, filtered, non_hits = [], [], [], []
    for i, symbol in enumerate(symbols):
        if i:
            time.sleep(PAUSE_SECONDS)
        try:
            bars = fetch_chart(symbol, "3mo", "1d")
        except Exception as exc:  # one bad symbol must not kill the scan
            failed.append("%s (%s)" % (plain_symbol(symbol), exc))
            continue
        found, reason, diagnostics = evaluate_daily(
            symbol, bars, args.min_price, args.min_volume)
        if reason:
            filtered.append("filtered: %s %s" % (plain_symbol(symbol), reason))
        elif not found and diagnostics:
            non_hits.append(diagnostics)
        hits.extend(found)
    print("Fetched %d of %d charts; %d failed, %d filtered out by liquidity."
          % (len(symbols) - len(failed), len(symbols), len(failed),
             len(filtered)))
    if failed:
        print("Failed: " + "; ".join(failed))
    if len(failed) == len(symbols):
        print("error: every symbol failed to fetch; scan could not run.")
    else:
        print_hits(hits)
    print_diagnostics(non_hits, filtered)
    payload = {
        "mode": "daily",
        "as_of_ist": now.strftime("%Y-%m-%d %H:%M IST"),
        "universe": "symbols flag" if args.symbols else "built-in Nifty 50 (approximate)",
        "scanned": len(symbols),
        "failed": len(failed),
        "filtered": filtered,
        "diagnostics": non_hits,
        "hits": hits,
    }
    finish(args, payload, hits)
    # No hits is a normal outcome (exit 0); every fetch failing is not.
    return 1 if len(failed) == len(symbols) else 0


def run_orb(args, now):
    symbols = resolve_symbols(args)
    if not symbols:
        print("error: no symbols to scan (check --symbols/--limit)",
              file=sys.stderr)
        return 2
    is_open, reason = market_status(now)
    print("Opening-range breakout scan (5-min bars, %d-min range) - %d symbols - %s IST"
          % (args.or_minutes, len(symbols), now.strftime("%a %Y-%m-%d %H:%M")))
    if is_open:
        print("Market is open (9:15-15:30 IST). Scanning today's session so far; "
              "only completed bars count.")
    else:
        print("Market is closed (%s). Next open: %s IST. Scanning the last "
              "available session instead, labelled as such."
              % (reason, next_open(now).strftime("%a %Y-%m-%d %H:%M")))
    hits, failed, notes = [], [], []
    for i, symbol in enumerate(symbols):
        if i:
            time.sleep(PAUSE_SECONDS)
        try:
            bars = fetch_chart(symbol, "5d", "5m")
        except Exception as exc:
            failed.append("%s (%s)" % (plain_symbol(symbol), exc))
            continue
        hit, note = evaluate_orb(symbol, bars, now, args.or_minutes,
                                 args.min_price, args.min_volume)
        if hit:
            hits.append(hit)
        elif note:
            notes.append("%s: %s" % (plain_symbol(symbol), note))
    print("Fetched %d of %d charts; %d failed."
          % (len(symbols) - len(failed), len(symbols), len(failed)))
    if failed:
        print("Failed: " + "; ".join(failed))
    if len(failed) == len(symbols):
        print("error: every symbol failed to fetch; scan could not run.")
    else:
        print_hits(hits)
    if not hits and notes:
        for note in notes:
            print("  no hit - " + note)
    payload = {
        "mode": "orb",
        "as_of_ist": now.strftime("%Y-%m-%d %H:%M IST"),
        "market_open": is_open,
        "or_minutes": args.or_minutes,
        "universe": "symbols flag" if args.symbols else "built-in Nifty 50 (approximate)",
        "scanned": len(symbols),
        "failed": len(failed),
        "hits": hits,
    }
    finish(args, payload, hits)
    # No triggers is a normal outcome (exit 0); every fetch failing is not.
    return 1 if len(failed) == len(symbols) else 0


def print_diagnostics(non_hits, filtered):
    """Non-hit table plus named liquidity-filtered symbols (daily mode)."""
    for line in filtered:
        print(line)
    if not non_hits:
        return
    print("\nNon-hit diagnostics (last close):")
    print("  %-12s %10s %6s %9s %11s"
          % ("Symbol", "Price Rs", "RSI14", "vs 20DMA", "Vol vs 20d"))
    for d in non_hits:
        rsi = "%.1f" % d["rsi14"] if d["rsi14"] is not None else "n/a"
        vs = ("%+.2f%%" % d["vs_ma20_pct"]
              if d["vs_ma20_pct"] is not None else "n/a")
        vol = ("%.2fx" % d["volume_x_20d"]
               if d["volume_x_20d"] is not None else "n/a")
        print("  %-12s %10.2f %6s %9s %11s"
              % (d["symbol"], d["price"], rsi, vs, vol))


def print_hits(hits):
    if not hits:
        print("No hits. Nothing matched a rule; that is a normal result.")
        return
    for setup in SETUP_ORDER:
        group = [h for h in hits if h["setup"] == setup]
        if not group:
            continue
        print("\n%s (%d):" % (SETUP_TITLES[setup], len(group)))
        for hit in group:
            print("  " + format_hit(hit))


def format_hit(hit):
    parts = ["%-12s Rs %8.2f" % (hit["symbol"], hit["price"])]
    if hit["setup"] == "orb_breakout":
        parts.append("%s %s IST (%s), range Rs %.2f-%.2f, +%.2f%% over"
                      % (hit["date"], hit["trigger_time_ist"], hit["session"],
                         hit["or_low"], hit["or_high"], hit["pct_above_or_high"]))
    else:
        parts.append("close %s" % hit["date"])
        if "prior_20d_closing_high" in hit:
            parts.append("prior 20d high Rs %.2f (+%.2f%%)"
                         % (hit["prior_20d_closing_high"], hit["pct_above"]))
        if "pole_gain_pct" in hit:
            parts.append("pole +%.1f%%, %d-day pullback in a %.1f%% band"
                         % (hit["pole_gain_pct"], hit["pullback_days"],
                            hit["pullback_band_pct"]))
        if hit.get("rsi14") is not None:
            parts.append("RSI14 %.1f" % hit["rsi14"])
        parts.append("20d avg Rs %.2f" % hit["ma20"])
        parts.append("avg vol %d" % hit["avg_volume_20d"])
    return "  ".join(parts)


def finish(args, payload, hits):
    print("\nA scan is a list of charts that match a rule, not a list of "
          "stocks to buy. Most day traders lose money; a setup is not a "
          "prediction.")
    if args.json:
        print(json.dumps(payload, indent=2))
    if not args.no_write:
        os.makedirs(STATE_DIR, exist_ok=True)
        path = os.path.join(STATE_DIR, "watchlist.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2)
            handle.write("\n")
        print("Wrote %s (%d hits)." % (path, len(hits)))


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Scan NSE stocks for setups (Yahoo data, IST, INR).")
    sub = parser.add_subparsers(dest="mode", required=True)
    for mode, help_text in (("daily", "daily-close setups, ~3 months of bars"),
                            ("orb", "intraday opening-range breakout, 5-min bars")):
        p = sub.add_parser(mode, help=help_text)
        p.add_argument("--symbols", help="comma list, e.g. RELIANCE,TCS,SBIN "
                                         "(default: built-in Nifty 50)")
        p.add_argument("--limit", type=int, help="scan only the first N symbols")
        p.add_argument("--min-price", type=float, default=20.0,
                       help="minimum price in Rs (default 20)")
        p.add_argument("--min-volume", type=int, default=100000,
                       help="daily: 20-day avg volume floor; orb: session "
                            "volume floor (default 100000)")
        p.add_argument("--no-write", action="store_true",
                       help="do not write trader-in/watchlist.json")
        p.add_argument("--json", action="store_true", help="also print JSON")
        if mode == "orb":
            p.add_argument("--or-minutes", type=int, default=15,
                           help="opening range length in minutes (default 15)")
    args = parser.parse_args(argv)
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be at least 1")
    if args.min_price < 0 or args.min_volume < 0:
        parser.error("--min-price and --min-volume must not be negative")
    if args.mode == "orb" and args.or_minutes < 1:
        parser.error("--or-minutes must be at least 1")
    now = datetime.datetime.now(IST)
    if args.mode == "daily":
        return run_daily(args, now)
    return run_orb(args, now)


if __name__ == "__main__":
    sys.exit(main())
