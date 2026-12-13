#!/usr/bin/env python3
"""india-bigmoney: where is big money moving in your watchlist names?

India replacement for a US Congress-trade tracker. Sources, in order:

1. NSE public snapshot endpoints (bulk deals, block deals, short deals
   and the daily FII/DII cash-market totals). These are unofficial,
   undocumented endpoints on nseindia.com. They responded from the
   build machine on 13 Dec 2026, but NSE can block or change them at
   any time (its quote endpoint already answers 403 to this client),
   so every failure falls back to source 2 with a plain note.
2. Yahoo Finance headline RSS per ticker, keyword-scanned for bulk /
   block deals, promoter buying, selling and pledge, stake changes,
   FII/DII activity, QIP / preferential issues and similar.

There is no free official bulk-deal feed wired in beyond that NSE
snapshot, and the snapshot only carries the latest trading day - no
history. Headlines are leads to verify on the NSE / BSE websites,
never facts. Most day traders lose money; following big money late,
on a headline, is a common way to join them.

Standard library only, no API keys. State in trader-in/ under the
current working directory. Times IST (Asia/Kolkata), money in INR.
"""

import argparse
import hashlib
import http.cookiejar
import json
import os
import sys
import time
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
NSE_LARGE_DEAL_URL = \
    "https://www.nseindia.com/api/snapshot-capital-market-largedeal"
NSE_FII_DII_URL = "https://www.nseindia.com/api/fiidiiTradeReact"
STATE_DIR = os.path.join("trader-in", "state")
STATE_PATH = os.path.join(STATE_DIR, "bigmoney.json")
WATCHLIST_PATH = os.path.join("trader-in", "watchlist.json")

# Headline keyword tags for big-money movement.
TAG_KEYWORDS = [
    ("bulk deal", ["bulk deal", "bulk deals"]),
    ("block deal", ["block deal", "block deals"]),
    ("promoter buying", [
        "promoter buys", "promoter buying", "promoter purchased",
        "promoter acquires", "promoter increased stake",
        "promoter hikes stake", "promoter raises stake",
    ]),
    ("promoter selling", [
        "promoter sells", "promoter selling", "promoter sold",
        "promoter offloads", "promoter cuts stake",
        "promoter reduces stake", "promoter stake sale",
    ]),
    ("promoter pledge", [
        "pledge", "pledged", "pledging",
    ]),
    ("promoter", ["promoter"]),
    ("stake change", [
        "stake sale", "stake buy", "buys stake", "sells stake",
        "acquires stake", "stake purchase", "offloads stake",
        "open offer", "sast",
    ]),
    ("FII/DII", [
        "fii", "fpi", "dii", "foreign institutional",
        "domestic institutional", "institutional investors",
        "mutual fund buys", "mutual funds bought",
    ]),
    ("QIP/preferential", [
        "qip", "qualified institutional placement", "preferential issue",
        "preferential allotment", "fundraise", "fund raising",
    ]),
    ("buyback", ["buyback", "share buyback"]),
    ("insider", ["insider trading", "insider buys", "insider sells"]),
]


def yahoo_symbol(raw):
    sym = raw.strip().upper()
    if "." in sym or sym.startswith("^"):
        return sym
    return sym + ".NS"


def plain_symbol(raw):
    return raw.strip().upper().split(".")[0]


def load_watchlist():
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


def nse_get_json(url, opener):
    # One retry: NSE intermittently answers 403 to a request and 200
    # to the identical request seconds later (seen 13 Dec 2026).
    last_exc = None
    for attempt in range(2):
        if attempt:
            time.sleep(2)
        req = urllib.request.Request(url, headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json,text/plain,*/*",
            "Accept-Language": "en-IN,en;q=0.9",
            "Referer": "https://www.nseindia.com/",
        })
        try:
            with opener.open(req, timeout=15) as resp:
                return json.loads(resp.read().decode("utf-8", "replace"))
        except Exception as exc:
            last_exc = exc
    raise last_exc


def fetch_nse():
    """Return (deals, fii_dii, notes). Deals are normalised dicts.

    A cookie warm-up request to the home page is attempted first and
    its failure ignored: on the build machine the home page answered
    403 while the two JSON endpoints below answered 200.
    """
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(jar))
    try:
        req = urllib.request.Request(
            "https://www.nseindia.com/",
            headers={"User-Agent": USER_AGENT})
        opener.open(req, timeout=10).read(1024)
    except Exception:
        pass  # warm-up is best effort only

    deals, fii_dii, notes = [], [], []
    try:
        snap = nse_get_json(NSE_LARGE_DEAL_URL, opener)
        as_on = snap.get("as_on_date", "latest trading day")
        for kind, field in (("bulk deal", "BULK_DEALS_DATA"),
                            ("block deal", "BLOCK_DEALS_DATA"),
                            ("short deal", "SHORT_DEALS_DATA")):
            for row in snap.get(field) or []:
                deals.append({
                    "kind": kind,
                    "symbol": plain_symbol(str(row.get("symbol") or "")),
                    "name": row.get("name") or "",
                    "client": row.get("clientName") or "",
                    "buy_sell": (row.get("buySell") or "").upper(),
                    "qty": row.get("qty"),
                    "price": row.get("watp"),  # weighted average price
                    "date": row.get("date") or as_on,
                })
        notes.append(
            "NSE large-deal snapshot OK (as on %s, %d deal row(s) "
            "market-wide). Snapshot covers the latest trading day only."
            % (as_on, len(deals)))
    except Exception as exc:
        notes.append(
            "NSE large-deal snapshot unavailable (%s). Falling back to "
            "headline scanning only - verify deals on nseindia.com / "
            "bseindia.com." % exc)

    try:
        rows = nse_get_json(NSE_FII_DII_URL, opener)
        if isinstance(rows, list):
            fii_dii = rows
            notes.append("NSE FII/DII daily totals OK.")
    except Exception as exc:
        notes.append("NSE FII/DII totals unavailable (%s)." % exc)

    return deals, fii_dii, notes


def fetch_headlines(symbol):
    url = RSS_URL.format(symbol=urllib.parse.quote(symbol))
    req = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        root = ET.fromstring(resp.read())
    items = []
    for node in root.findall("./channel/item"):
        title = (node.findtext("title") or "").strip()
        if not title:
            continue
        published = None
        raw_date = (node.findtext("pubDate") or "").strip()
        if raw_date:
            try:
                published = parsedate_to_datetime(raw_date)
                if published.tzinfo is None:
                    published = published.replace(tzinfo=timezone.utc)
            except (TypeError, ValueError):
                published = None
        items.append({
            "title": title,
            "link": (node.findtext("link") or "").strip(),
            "description": (node.findtext("description") or "").strip(),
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
    return [tag for tag, kws in TAG_KEYWORDS
            if any(kw in text for kw in kws)]


def parse_deal_date(value):
    try:
        return datetime.strptime(value.strip(), "%d-%b-%Y").date()
    except (AttributeError, ValueError):
        return None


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
    cutoff = datetime.now(timezone.utc) - timedelta(days=30)
    seen = {}
    for key, meta in state.get("seen", {}).items():
        try:
            when = datetime.fromisoformat((meta or {}).get("first_seen", ""))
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


def seen_key(basis):
    return hashlib.sha1(basis.encode("utf-8")).hexdigest()


def fmt_number(value):
    try:
        return "{:,.0f}".format(float(str(value).replace(",", "")))
    except (TypeError, ValueError):
        return str(value)


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Bulk/block deals, promoter and FII/DII movement "
                    "in watchlist names (IST, INR).")
    parser.add_argument("--tickers", nargs="*", default=None,
                        help="symbols, e.g. RELIANCE TCS "
                             "(default: trader-in/watchlist.json)")
    parser.add_argument("--hours", type=float, default=24,
                        help="look-back window in hours (default 24). "
                             "The NSE snapshot is latest-day only, so "
                             "a wider window mainly widens headlines.")
    parser.add_argument("--all", action="store_true",
                        help="show items already shown in earlier runs")
    parser.add_argument("--no-nse", action="store_true",
                        help="skip NSE endpoints, headline scan only")
    parser.add_argument("--json", action="store_true",
                        help="machine-readable output")
    args = parser.parse_args(argv)

    raw_tickers = args.tickers if args.tickers else load_watchlist()
    tickers = []
    for raw in raw_tickers:
        sym = plain_symbol(raw)
        if sym and sym not in tickers:
            tickers.append(sym)
    if not tickers:
        print("No tickers given and no symbols in %s." % WATCHLIST_PATH)
        print("Try: python3 deals.py --tickers RELIANCE TCS SBIN BEL")
        return 2

    now_utc = datetime.now(timezone.utc)
    cutoff = now_utc - timedelta(hours=args.hours)
    cutoff_date = cutoff.astimezone(IST).date()
    state = load_state()
    seen = state["seen"]
    total_new = 0

    notes = []
    nse_deals, fii_dii = [], []
    if args.no_nse:
        notes.append("NSE endpoints skipped (--no-nse). Headline scan "
                     "only; there is no free official bulk-deal feed "
                     "wired in - verify on nseindia.com / bseindia.com.")
    else:
        nse_deals, fii_dii, notes = fetch_nse()

    # --- NSE deals in watchlist names -------------------------------------
    matched_deals = []
    for deal in nse_deals:
        if deal["symbol"] not in tickers:
            continue
        deal_date = parse_deal_date(deal["date"])
        if deal_date is not None and deal_date < cutoff_date:
            continue
        basis = "nse|%(kind)s|%(symbol)s|%(date)s|%(client)s|%(buy_sell)s" \
                "|%(qty)s|%(price)s" % deal
        key = seen_key(basis)
        is_new = key not in seen
        if is_new:
            total_new += 1
            seen[key] = {"kind": deal["kind"], "symbol": deal["symbol"],
                         "first_seen": now_utc.isoformat()}
        if is_new or args.all:
            matched_deals.append(dict(deal, new=is_new))

    # --- Headline scan ------------------------------------------------------
    headline_hits = []  # dicts with ticker, tags, title, link, when
    errors = []
    for index, ticker in enumerate(tickers):
        if index:
            time.sleep(0.4)
        symbol = yahoo_symbol(ticker)
        try:
            items = fetch_headlines(symbol)
        except Exception as exc:
            errors.append("%s headlines unavailable: %s" % (ticker, exc))
            continue
        for item in items:
            published = item["published"]
            if published is not None and published < cutoff:
                continue
            tags = tag_headline(item)
            if not tags:
                continue
            key = seen_key("rss|%s|%s" % (symbol,
                                           item["link"] or item["title"]))
            is_new = key not in seen
            if is_new:
                total_new += 1
                seen[key] = {"kind": "headline", "symbol": ticker,
                             "title": item["title"],
                             "first_seen": now_utc.isoformat()}
            if is_new or args.all:
                headline_hits.append({
                    "ticker": ticker,
                    "tags": tags,
                    "title": item["title"],
                    "link": item["link"],
                    "published_ist": (
                        published.astimezone(IST).strftime(
                            "%d %b %Y %H:%M IST")
                        if published else "time unknown"),
                    "new": is_new,
                })

    save_state(state)

    # --- Summary ------------------------------------------------------------
    by_ticker = {}
    for deal in matched_deals:
        by_ticker.setdefault(deal["symbol"], []).append(
            "%s %s" % (deal["kind"], deal["buy_sell"] or "?"))
    for hit in headline_hits:
        by_ticker.setdefault(hit["ticker"], []).extend(hit["tags"])

    if args.json:
        print(json.dumps({
            "as_of_ist": now_utc.astimezone(IST).isoformat(),
            "hours": args.hours,
            "new_items": total_new,
            "notes": notes,
            "errors": errors,
            "nse_deals": matched_deals,
            "fii_dii": fii_dii,
            "headline_hits": headline_hits,
        }, indent=2, ensure_ascii=False))
        return 0

    print("India big-money check - %s - last %g hour(s)%s"
          % (now_utc.astimezone(IST).strftime("%d %b %Y %H:%M IST"),
             args.hours, " - showing all" if args.all else " - new only"))
    print("Watching: %s" % ", ".join(tickers))
    for note in notes:
        print("  note: %s" % note)
    for err in errors:
        print("  ! %s" % err)
    print("Headlines are leads, not facts. Verify on NSE/BSE before acting.")

    print("\nNSE bulk/block/short deals in your names:")
    if matched_deals:
        for deal in matched_deals:
            value = ""
            try:
                value = "  value Rs %.2f crore" % (
                    float(str(deal["qty"]).replace(",", ""))
                    * float(str(deal["price"]).replace(",", ""))
                    / 1e7)
            except (TypeError, ValueError):
                pass
            print("  - %s %s %s %s qty %s @ Rs %s%s  client: %s"
                  % (deal["date"], deal["symbol"], deal["kind"],
                     deal["buy_sell"] or "?", fmt_number(deal["qty"]),
                     deal["price"] if deal["price"] is not None else "n/a",
                     value, deal["client"] or "not disclosed"))
    else:
        print("  none %sin the window (snapshot is latest trading day "
              "only)." % ("" if args.all else "new "))

    if fii_dii:
        print("\nFII/DII cash-market activity (NSE, Rs crore):")
        for row in fii_dii:
            print("  - %s %s: buy %s, sell %s, net %s"
                  % (row.get("date", ""), row.get("category", ""),
                     fmt_number(row.get("buyValue")),
                     fmt_number(row.get("sellValue")),
                     fmt_number(row.get("netValue"))))

    print("\nHeadline mentions (promoter / stake / FII-DII / deals):")
    if headline_hits:
        for hit in headline_hits:
            print("  - %s %s [%s] %s"
                  % (hit["published_ist"], hit["ticker"],
                     ", ".join(hit["tags"]), hit["title"]))
            if hit["link"]:
                print("    %s" % hit["link"])
    else:
        print("  none %sin the window." % ("" if args.all else "new "))

    if by_ticker:
        print("\nSummary by ticker:")
        for ticker in tickers:
            if ticker in by_ticker:
                counts = {}
                for label in by_ticker[ticker]:
                    counts[label] = counts.get(label, 0) + 1
                print("  %s: %s" % (ticker, ", ".join(
                    "%s x%d" % (k, v) for k, v in sorted(counts.items()))))

    print("\n%d new item(s). Seen items are stored in %s and will not "
          "repeat." % (total_new, STATE_PATH))
    return 0


if __name__ == "__main__":
    sys.exit(main())
