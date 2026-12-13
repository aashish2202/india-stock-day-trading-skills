#!/usr/bin/env python3
"""india-alerts: price-level and opening-bell alerts for NSE symbols.

Alert definitions live in trader-in/alerts.json under the current
working directory. Alerts derived from trader-in/plan.json (stop hit,
target hit) are added automatically on every check when that file is
present. Each alert fires at most once per IST calendar day; fired
state is kept in trader-in/state/alerts.json.

Prices come from the Yahoo Finance chart endpoint (unofficial, can
lag). An alert is information, never an order. Most day traders lose
money; headlines and alerts are leads, not facts, and no alert here
places, changes or cancels anything at a broker.

Standard library only, no API keys. Times IST (Asia/Kolkata), INR.
Market hours used here: Monday-Friday 09:15-15:30 IST. Exchange
holidays are NOT modelled - on a holiday this tool will say the
market is open when NSE is shut, so check the NSE holiday list.
"""

import argparse
import hashlib
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, time as dtime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30), name="IST")
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
CHART_URL = "https://query2.finance.yahoo.com/v8/finance/chart/{symbol}"
ALERTS_PATH = os.path.join("trader-in", "alerts.json")
PLAN_PATH = os.path.join("trader-in", "plan.json")
STATE_DIR = os.path.join("trader-in", "state")
STATE_PATH = os.path.join(STATE_DIR, "alerts.json")
MARKET_OPEN = dtime(9, 15)
MARKET_CLOSE = dtime(15, 30)


def yahoo_symbol(raw):
    sym = raw.strip().upper()
    if "." in sym or sym.startswith("^"):
        return sym
    return sym + ".NS"


def plain_symbol(raw):
    return raw.strip().upper().split(".")[0]


def now_ist():
    return datetime.now(IST)


def market_status(moment=None):
    """Return (is_open, human_line). Weekday + 09:15-15:30 IST only."""
    moment = moment or now_ist()
    stamp = moment.strftime("%a %d %b %Y %H:%M IST")
    if moment.weekday() >= 5:
        return False, "Market CLOSED (weekend) - %s. NSE hours Mon-Fri " \
                      "09:15-15:30 IST." % stamp
    if moment.time() < MARKET_OPEN:
        return False, "Market CLOSED (before open) - %s. Opens 09:15 IST " \
                      "today." % stamp
    if moment.time() > MARKET_CLOSE:
        return False, "Market CLOSED (after close) - %s. NSE hours " \
                      "09:15-15:30 IST." % stamp
    return True, "Market OPEN - %s (NSE 09:15-15:30 IST; holidays not " \
                 "modelled)." % stamp


def fetch_last_price(symbol):
    url = CHART_URL.format(symbol=urllib.parse.quote(symbol)) \
        + "?range=1d&interval=1m"
    req = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        payload = json.loads(resp.read().decode("utf-8", "replace"))
    result = (payload.get("chart") or {}).get("result") or []
    if not result:
        raise ValueError("empty chart response")
    meta = result[0].get("meta") or {}
    price = meta.get("regularMarketPrice")
    if price is None:
        raise ValueError("no regularMarketPrice in chart response")
    return float(price), meta.get("regularMarketTime")


def read_json(path, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError) as exc:
        print("warning: could not read %s (%s)" % (path, exc),
              file=sys.stderr)
        return default


def load_alerts():
    """Return (alerts_list, wrapper) where wrapper is 'list' or 'dict'."""
    data = read_json(ALERTS_PATH, [])
    if isinstance(data, dict) and isinstance(data.get("alerts"), list):
        return data["alerts"], "dict"
    if isinstance(data, list):
        return data, "list"
    return [], "list"


def save_alerts(alerts, wrapper):
    os.makedirs(os.path.dirname(ALERTS_PATH), exist_ok=True)
    payload = {"alerts": alerts} if wrapper == "dict" else alerts
    tmp = ALERTS_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, ensure_ascii=False)
    os.replace(tmp, ALERTS_PATH)


def first_number(mapping, keys):
    for key in keys:
        value = mapping.get(key)
        if isinstance(value, (int, float)):
            return float(value)
        if isinstance(value, str):
            try:
                return float(value.replace(",", ""))
            except ValueError:
                continue
    return None


def plan_alerts():
    """Stop/target alerts auto-derived from trader-in/plan.json.

    Accepts a single plan object or a list of plans, with common key
    spellings (symbol/ticker, stop/stop_loss/stopLoss/sl,
    target/target_price/tgt).
    """
    data = read_json(PLAN_PATH, None)
    if data is None:
        return []
    plans = data if isinstance(data, list) else [data]
    derived = []
    for plan in plans:
        if not isinstance(plan, dict):
            continue
        symbol = plan.get("symbol") or plan.get("ticker")
        if not symbol:
            continue
        symbol = plain_symbol(str(symbol))
        stop = first_number(
            plan, ("stop", "stop_loss", "stopLoss", "sl", "stoploss"))
        target = first_number(
            plan, ("target", "target_price", "targetPrice", "tgt"))
        if stop:
            derived.append({
                "symbol": symbol, "type": "below", "price": stop,
                "note": "plan stop hit", "source": "plan",
            })
        if target:
            derived.append({
                "symbol": symbol, "type": "above", "price": target,
                "note": "plan target hit", "source": "plan",
            })
    return derived


def normalise(alert):
    """Return a clean alert dict or None if the entry is unusable."""
    if not isinstance(alert, dict):
        return None
    kind = str(alert.get("type") or "").strip().lower()
    note = str(alert.get("note") or "").strip()
    if kind in ("opening_bell", "opening-bell", "bell"):
        return {"symbol": None, "type": "opening_bell", "price": None,
                "note": note or "opening bell",
                "source": alert.get("source", "alerts.json"),
                "id": alert.get("id")}
    if kind not in ("above", "below"):
        return None
    symbol = alert.get("symbol") or alert.get("ticker")
    price = first_number(alert, ("price", "level"))
    if not symbol or price is None or price <= 0:
        return None
    return {"symbol": plain_symbol(str(symbol)), "type": kind,
            "price": price, "note": note,
            "source": alert.get("source", "alerts.json"),
            "id": alert.get("id")}


def alert_id(alert):
    if alert.get("id"):
        return str(alert["id"])
    basis = "%s|%s|%s|%s" % (alert.get("symbol"), alert["type"],
                              alert.get("price"), alert.get("note", ""))
    return hashlib.sha1(basis.encode("utf-8")).hexdigest()[:12]


def all_alerts():
    stored, _wrapper = load_alerts()
    combined = []
    for raw in stored:
        clean = normalise(raw)
        if clean:
            combined.append(clean)
        else:
            print("warning: skipping unusable alert entry: %r" % (raw,),
                  file=sys.stderr)
    combined.extend(plan_alerts())
    return combined


def describe(alert):
    if alert["type"] == "opening_bell":
        text = "opening bell (09:15 IST)"
    else:
        text = "%s %s Rs %.2f" % (alert["symbol"], alert["type"],
                                  alert["price"])
    if alert.get("note"):
        text += " - " + alert["note"]
    if alert.get("source") == "plan":
        text += " [from plan.json]"
    return text


def load_state():
    data = read_json(STATE_PATH, {"fired": {}})
    if isinstance(data, dict) and isinstance(data.get("fired"), dict):
        return data
    return {"fired": {}}


def save_state(state):
    os.makedirs(STATE_DIR, exist_ok=True)
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(state, fh, indent=2, ensure_ascii=False)
    os.replace(tmp, STATE_PATH)


def cmd_list(_args):
    alerts = all_alerts()
    is_open, line = market_status()
    print(line)
    if not alerts:
        print("No alerts defined. Add one:")
        print("  python3 alerts.py add --symbol RELIANCE --above 1300")
        print("  python3 alerts.py add --symbol RELIANCE --below 1200 "
              "--note \"support break\"")
        print("  python3 alerts.py add --opening-bell")
        print("Plan stop/target alerts appear here automatically when "
              "%s exists." % PLAN_PATH)
        return 0
    print("%d alert(s):" % len(alerts))
    for alert in alerts:
        print("  - [%s] %s" % (alert_id(alert), describe(alert)))
    return 0


def cmd_add(args):
    stored, wrapper = load_alerts()
    if args.opening_bell:
        new = {"type": "opening_bell",
               "note": args.note or "opening bell - market open"}
    else:
        if not args.symbol:
            print("add needs --symbol (or --opening-bell).")
            return 2
        if (args.above is None) == (args.below is None):
            print("add needs exactly one of --above PRICE / --below PRICE.")
            return 2
        price = args.above if args.above is not None else args.below
        if price <= 0:
            print("Price must be positive (INR).")
            return 2
        new = {"symbol": plain_symbol(args.symbol),
               "type": "above" if args.above is not None else "below",
               "price": price,
               "note": args.note or ""}
    clean_new = normalise(new)
    for raw in stored:
        existing = normalise(raw)
        if existing and alert_id(existing) == alert_id(clean_new):
            print("Already exists: %s" % describe(clean_new))
            return 0
    stored.append(new)
    save_alerts(stored, wrapper)
    print("Added alert [%s]: %s" % (alert_id(clean_new),
                                    describe(clean_new)))
    print("Saved to %s. Run `alerts.py check` to evaluate it." % ALERTS_PATH)
    return 0


def cmd_check(args):
    alerts = all_alerts()
    moment = now_ist()
    today = moment.strftime("%Y-%m-%d")
    is_open, line = market_status(moment)
    print(line)
    if not is_open:
        print("Showing last available price vs levels. A crossed level "
              "still fires once today; it can fire again on the next "
              "day, so a weekend fire never blocks the Monday open.")
    if not alerts:
        print("No alerts defined (see `alerts.py list`). Nothing to check.")
        return 0

    symbols = []
    for alert in alerts:
        if alert["symbol"] and alert["symbol"] not in symbols:
            symbols.append(alert["symbol"])

    prices, errors = {}, {}
    for index, symbol in enumerate(symbols):
        if index:
            time.sleep(0.4)
        try:
            price, _ts = fetch_last_price(yahoo_symbol(symbol))
            prices[symbol] = price
        except Exception as exc:
            errors[symbol] = str(exc)

    state = load_state()
    fired = state["fired"]
    fired_now, watching, already = [], [], []

    for alert in alerts:
        aid = alert_id(alert)
        if alert["type"] == "opening_bell":
            if is_open and fired.get(aid) != today:
                fired_now.append("ALERT %s: market is open (%s)."
                                 % (describe(alert),
                                    moment.strftime("%H:%M IST")))
                fired[aid] = today
            elif fired.get(aid) == today:
                already.append(describe(alert))
            else:
                watching.append("%s (not yet - market closed)"
                                % describe(alert))
            continue

        symbol = alert["symbol"]
        if symbol in errors:
            watching.append("%s (price unavailable: %s)"
                            % (describe(alert), errors[symbol]))
            continue
        price = prices[symbol]
        crossed = (price >= alert["price"] if alert["type"] == "above"
                   else price <= alert["price"])
        distance = (alert["price"] - price) / price * 100 if price else 0
        detail = "%s - last Rs %.2f, level %+.2f%% away" % (
            describe(alert), price, distance)
        if crossed and fired.get(aid) != today:
            fired_now.append(
                "ALERT %s: %s last Rs %.2f is %s Rs %.2f%s."
                % (describe(alert), symbol, price, alert["type"],
                   alert["price"],
                   "" if is_open else " (market closed, last price)"))
            fired[aid] = today
        elif crossed:
            already.append(detail + " (crossed, already fired today)")
        else:
            watching.append(detail)

    save_state(state)

    if args.json:
        print(json.dumps({
            "as_of_ist": moment.isoformat(),
            "market_open": is_open,
            "prices": prices,
            "errors": errors,
            "fired": fired_now,
            "watching": watching,
            "already_fired_today": already,
        }, indent=2, ensure_ascii=False))
        return 0

    for symbol in symbols:
        if symbol in prices:
            print("  %s last Rs %.2f" % (symbol, prices[symbol]))
        else:
            print("  %s price unavailable: %s" % (symbol, errors[symbol]))
    if fired_now:
        for line_out in fired_now:
            print(line_out)
    else:
        print("No new alerts fired.")
    if watching:
        print("Watching:")
        for item in watching:
            print("  - %s" % item)
    if already:
        print("Already fired today (once-per-day rule):")
        for item in already:
            print("  - %s" % item)
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Price and opening-bell alerts for NSE symbols "
                    "(IST, INR).")
    sub = parser.add_subparsers(dest="command")

    p_check = sub.add_parser("check", help="fetch prices, fire alerts")
    p_check.add_argument("--json", action="store_true",
                         help="machine-readable output")
    p_check.set_defaults(func=cmd_check)

    p_list = sub.add_parser("list", help="list defined + plan alerts")
    p_list.set_defaults(func=cmd_list)

    p_add = sub.add_parser("add", help="add an alert to trader-in/alerts.json")
    p_add.add_argument("--symbol", help="e.g. RELIANCE, TCS, SBIN, BEL")
    p_add.add_argument("--above", type=float, default=None,
                       help="fire when last price is at or above PRICE")
    p_add.add_argument("--below", type=float, default=None,
                       help="fire when last price is at or below PRICE")
    p_add.add_argument("--opening-bell", action="store_true",
                       help="fire once a day when the market is open")
    p_add.add_argument("--note", default="",
                       help="free-text note shown when it fires")
    p_add.set_defaults(func=cmd_add)

    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        # Bare invocation = check, the common case during the session.
        args.json = False
        return cmd_check(args)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
