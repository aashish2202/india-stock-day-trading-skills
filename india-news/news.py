#!/usr/bin/env python3
"""india-news: Yahoo Finance headlines for NSE symbols, only what is new.

Standard library only, no API keys. State lives in trader-in/ under the
current working directory. All times shown in IST (Asia/Kolkata), prices
in INR.

Headlines are leads, not facts. Most day traders lose money; a headline
is never by itself a reason to trade.
"""

import argparse
import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

IST = timezone(timedelta(hours=5, minutes=30), name="IST")
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
RSS_URL = (
    "https://feeds.finance.yahoo.com/rss/2.0/headline"
    "?s={symbol}&region=IN&lang=en-IN"
)
CHART_URL = "https://query2.finance.yahoo.com/v8/finance/chart/{symbol}"
STATE_DIR = os.path.join("trader-in", "state")
STATE_PATH = os.path.join(STATE_DIR, "news.json")
WATCHLIST_PATH = os.path.join("trader-in", "watchlist.json")

# Keyword tags. Order matters only for display; a headline can carry
# several tags. Matching is plain substring on the lowercased title and
# description, so keep phrases specific enough to avoid noise.
TAG_KEYWORDS = [
    ("results/earnings", [
        "q1 results", "q2 results", "q3 results", "q4 results",
        "quarterly results", "earnings", "net profit", "net loss",
        "profit rises", "profit falls", "profit jumps", "profit drops",
        "revenue rises", "revenue falls", "results today", "board meeting",
    ]),
    ("order-win", [
        "order win", "wins order", "bagged", "bags order", "new order",
        "order worth", "contract win", "wins contract", "letter of award",
        "work order", "order book",
    ]),
    ("regulatory/SEBI", [
        "sebi", "regulatory", "regulator", "penalty", "fine imposed",
        "show cause", "probe", "investigation", "compliance", "rbi",
        "trai", "cci ", "competition commission", "tax notice",
        "income tax", "gst notice", "ed summons", "enforcement directorate",
    ]),
    ("promoter", [
        "promoter", "pledge", "pledged", "stake sale", "stake buy",
        "stake purchase", "insider trading", "sast",
    ]),
    ("bulk/block deal", [
        "bulk deal", "block deal", "bulk deals", "block deals",
    ]),
    ("rating", [
        "rating upgrade", "rating downgrade", "upgrades", "downgrades",
        "credit rating", "target price", "brokerage", "buy rating",
        "sell rating", "overweight", "underweight",
    ]),
    ("macro", [
        "rbi policy", "repo rate", "inflation", "gdp", "sensex", "nifty",
        "fii", "fpi", "dii", "budget", "crude oil", "rupee", "fed ",
        "federal reserve", "interest rate",
    ]),
    ("dividend", [
        "dividend", "record date", "ex-dividend",
    ]),
    ("split/bonus", [
        "stock split", "share split", "bonus shares", "bonus issue",
        "rights issue", "buyback", "share buyback",
    ]),
]


def yahoo_symbol(raw):
    """RELIANCE -> RELIANCE.NS; anything with a dot suffix passes through."""
    sym = raw.strip().upper()
    if "." in sym or sym.startswith("^"):
        return sym
    return sym + ".NS"


def plain_symbol(raw):
    return raw.strip().upper().split(".")[0]


def fetch(url, timeout=15):
    req = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"}
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def load_watchlist():
    """Symbols from trader-in/watchlist.json, tolerant of common shapes."""
    if not os.path.exists(WATCHLIST_PATH):
        return []
    try:
        with open(WATCHLIST_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        print("warning: could not read %s (%s)" % (WATCHLIST_PATH, exc),
              file=sys.stderr)
        return []
    if isinstance(data, dict):
        for key in ("symbols", "watchlist", "tickers", "stocks"):
            if isinstance(data.get(key), list):
                data = data[key]
                break
        else:
            data = []
    symbols = []
    for item in data if isinstance(data, list) else []:
        if isinstance(item, str):
            symbols.append(item)
        elif isinstance(item, dict):
            for key in ("symbol", "ticker", "name"):
                if item.get(key):
                    symbols.append(str(item[key]))
                    break
    return symbols


def last_price_vs_prev_close(symbol):
    """Return (last, prev_close, market_time) or raise on failure.

    The chart meta field chartPreviousClose is the close before the
    requested range starts, not yesterday's close, so the previous
    close is taken from the daily closes series instead.
    """
    url = CHART_URL.format(symbol=urllib.parse.quote(symbol)) \
        + "?range=5d&interval=1d"
    payload = json.loads(fetch(url).decode("utf-8", "replace"))
    result = (payload.get("chart") or {}).get("result") or []
    if not result:
        raise ValueError("empty chart response")
    node = result[0]
    meta = node.get("meta") or {}
    last = meta.get("regularMarketPrice")
    market_ts = meta.get("regularMarketTime")
    stamps = node.get("timestamp") or []
    closes = []
    try:
        closes = node["indicators"]["quote"][0].get("close") or []
    except (KeyError, IndexError, TypeError):
        closes = []
    pairs = [(t, c) for t, c in zip(stamps, closes) if c is not None]
    prev_close = None
    if pairs:
        last_day = datetime.fromtimestamp(pairs[-1][0], IST).date()
        market_day = None
        if market_ts:
            market_day = datetime.fromtimestamp(market_ts, IST).date()
        if market_day is not None and last_day == market_day \
                and len(pairs) >= 2:
            prev_close = pairs[-2][1]
        elif last is not None and abs(pairs[-1][1] - last) < 0.01 \
                and len(pairs) >= 2:
            prev_close = pairs[-2][1]
        else:
            prev_close = pairs[-1][1]
    if last is None and pairs:
        last = pairs[-1][1]
    return last, prev_close, market_ts


def fetch_headlines(symbol):
    """List of dicts: title, link, description, published (aware datetime)."""
    url = RSS_URL.format(symbol=urllib.parse.quote(symbol))
    root = ET.fromstring(fetch(url))
    items = []
    for node in root.findall("./channel/item"):
        title = (node.findtext("title") or "").strip()
        link = (node.findtext("link") or "").strip()
        desc = (node.findtext("description") or "").strip()
        published = None
        raw_date = (node.findtext("pubDate") or "").strip()
        if raw_date:
            try:
                published = parsedate_to_datetime(raw_date)
                if published.tzinfo is None:
                    published = published.replace(tzinfo=timezone.utc)
            except (TypeError, ValueError):
                published = None
        if title:
            items.append({
                "title": title,
                "link": link,
                "description": desc,
                "published": published,
            })
    items.sort(
        key=lambda it: it["published"] or datetime.min.replace(
            tzinfo=timezone.utc),
        reverse=True,
    )
    return items


def tag_headline(item):
    text = (item["title"] + " " + item.get("description", "")).lower()
    tags = []
    for tag, keywords in TAG_KEYWORDS:
        if any(kw in text for kw in keywords):
            tags.append(tag)
    return tags


def item_key(symbol, item):
    basis = symbol + "|" + (item["link"] or item["title"])
    return hashlib.sha1(basis.encode("utf-8")).hexdigest()


def load_state():
    if os.path.exists(STATE_PATH):
        try:
            with open(STATE_PATH, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict) and isinstance(data.get("seen"), dict):
                return data
        except (OSError, ValueError):
            pass
    return {"seen": {}}


def save_state(state):
    # Prune entries older than 30 days so the file stays small.
    cutoff = datetime.now(timezone.utc) - timedelta(days=30)
    seen = {}
    for key, meta in state.get("seen", {}).items():
        stamp = (meta or {}).get("first_seen", "")
        try:
            when = datetime.fromisoformat(stamp)
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
        except ValueError:
            when = None
        if when is None or when >= cutoff:
            seen[key] = meta
    state["seen"] = seen
    os.makedirs(STATE_DIR, exist_ok=True)
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=2, ensure_ascii=False)
    os.replace(tmp, STATE_PATH)


def fmt_price(value):
    if value is None:
        return "n/a"
    return "Rs %.2f" % value


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="New Yahoo Finance headlines for NSE symbols (IST, INR)."
    )
    parser.add_argument("--tickers", nargs="*", default=None,
                        help="symbols, e.g. RELIANCE TCS SBIN BEL "
                             "(default: trader-in/watchlist.json)")
    parser.add_argument("--hours", type=float, default=24,
                        help="only headlines from the last N hours "
                             "(default 24)")
    parser.add_argument("--all", action="store_true",
                        help="show everything in the window, even items "
                             "already shown in earlier runs")
    parser.add_argument("--json", action="store_true",
                        help="machine-readable output")
    args = parser.parse_args(argv)

    raw_tickers = args.tickers if args.tickers else load_watchlist()
    # De-duplicate, keep order.
    tickers = []
    for raw in raw_tickers:
        sym = plain_symbol(raw)
        if sym and sym not in tickers:
            tickers.append(sym)
    if not tickers:
        print("No tickers given and no symbols in %s." % WATCHLIST_PATH)
        print("Try: python3 news.py --tickers RELIANCE TCS SBIN BEL")
        return 2

    now_utc = datetime.now(timezone.utc)
    cutoff = now_utc - timedelta(hours=args.hours)
    state = load_state()
    seen = state["seen"]

    report = []
    total_new = 0
    for index, ticker in enumerate(tickers):
        if index:
            time.sleep(0.4)  # be polite; one request per feed per ticker
        symbol = yahoo_symbol(ticker)
        entry = {"ticker": ticker, "symbol": symbol, "price": None,
                 "prev_close": None, "change_pct": None,
                 "headlines": [], "errors": []}

        try:
            last, prev_close, _ts = last_price_vs_prev_close(symbol)
            entry["price"] = last
            entry["prev_close"] = prev_close
            if last is not None and prev_close:
                entry["change_pct"] = (last - prev_close) / prev_close * 100
        except Exception as exc:  # price failure must not kill the run
            entry["errors"].append("price: %s" % exc)

        try:
            headlines = fetch_headlines(symbol)
        except Exception as exc:  # RSS failure for one symbol is local
            entry["errors"].append("headlines: %s" % exc)
            headlines = []

        for item in headlines:
            published = item["published"]
            if published is not None and published < cutoff:
                continue
            key = item_key(symbol, item)
            is_new = key not in seen
            if is_new or args.all:
                entry["headlines"].append({
                    "title": item["title"],
                    "link": item["link"],
                    "published_ist": (
                        published.astimezone(IST).strftime("%d %b %Y %H:%M IST")
                        if published else "time unknown"
                    ),
                    "tags": tag_headline(item),
                    "new": is_new,
                })
            if is_new:
                total_new += 1
                seen[key] = {
                    "symbol": symbol,
                    "title": item["title"],
                    "link": item["link"],
                    "first_seen": now_utc.isoformat(),
                }
        report.append(entry)

    save_state(state)

    if args.json:
        print(json.dumps({
            "as_of_ist": now_utc.astimezone(IST).isoformat(),
            "hours": args.hours,
            "new_items": total_new,
            "tickers": report,
        }, indent=2, ensure_ascii=False))
        return 0

    print("India news check - %s - last %g hour(s)%s"
          % (now_utc.astimezone(IST).strftime("%d %b %Y %H:%M IST"),
             args.hours, " - showing all" if args.all else " - new only"))
    print("Headlines are leads, not facts. Open the story before acting.")
    for entry in report:
        line = "\n%s (%s)" % (entry["ticker"], entry["symbol"])
        if entry["price"] is not None:
            line += "  %s" % fmt_price(entry["price"])
            if entry["prev_close"] is not None:
                line += "  prev close %s" % fmt_price(entry["prev_close"])
            if entry["change_pct"] is not None:
                line += "  (%+.2f%%)" % entry["change_pct"]
        print(line)
        for err in entry["errors"]:
            print("  ! %s unavailable: %s" % (entry["ticker"], err))
        if not entry["headlines"]:
            print("  no %sheadlines in window"
                  % ("" if args.all else "new "))
        for item in entry["headlines"]:
            tags = (" [" + ", ".join(item["tags"]) + "]") if item["tags"] \
                else ""
            print("  - %s%s %s" % (item["published_ist"], tags,
                                   item["title"]))
            if item["link"]:
                print("    %s" % item["link"])
    print("\n%d new item(s). Seen items are stored in %s and will not "
          "repeat." % (total_new, STATE_PATH))
    return 0


if __name__ == "__main__":
    sys.exit(main())
