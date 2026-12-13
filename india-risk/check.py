#!/usr/bin/env python3
"""India intraday risk gate. Reads trader-in/orders.json, prints PASS/FAIL.

Nothing here places an order. Most day traders lose money.
Exit 0 if all pass, 1 if any fail.
"""
import argparse, hashlib, json, os, sys
from datetime import datetime
try:
    from zoneinfo import ZoneInfo
    IST = ZoneInfo("Asia/Kolkata")
except Exception:
    IST = None

STATE = "trader-in"
DEFAULTS = {"max_loss_per_trade": 500, "daily_loss_limit": 1500,
            "max_trades_per_day": 3, "max_position_value": 25000}

def today_ist():
    return (datetime.now(IST) if IST else datetime.now()).strftime("%Y-%m-%d")

def load_json(path, default):
    if os.path.exists(path):
        try:
            with open(path) as f:
                return json.load(f)
        except Exception as e:
            print("WARNING: could not parse %s (%s), using defaults" % (path, e))
    return default

def fingerprint(order):
    keys = ["symbol", "side", "qty", "entry", "stop", "target"]
    raw = "|".join(str(order.get(k)) for k in keys)
    return hashlib.sha256(raw.encode()).hexdigest()[:16]

def todays_log():
    data = load_json(os.path.join(STATE, "state", "broker.json"), {})
    entries = data.get("log", []) if isinstance(data, dict) else []
    return [e for e in entries if str(e.get("date_ist", e.get("timestamp_ist", "")))[:10] == today_ist()]

def realised_loss_today(entries):
    loss = 0.0
    for e in entries:
        pnl = e.get("pnl")
        if isinstance(pnl, (int, float)) and pnl < 0:
            loss += -pnl
        # also count recorded max loss of approved/placed trades conservatively
        # only if no pnl yet? No: that would double count. Keep pnl-based.
    return loss

def check_order(order, cfg, entries, cumulative_risk_so_far):
    reasons, warnings = [], []
    qty = order.get("qty") or 0
    entry = order.get("entry") or 0
    stop = order.get("stop")
    symbol = str(order.get("symbol", "UNKNOWN")).upper()
    max_loss = order.get("max_loss_incl_charges")
    if max_loss is None:
        if stop is not None and qty and entry:
            max_loss = abs(entry - stop) * qty
        else:
            max_loss = order.get("max_loss")
    if not qty or not entry:
        reasons.append("missing qty or entry")
    if stop is None:
        reasons.append("no stop-loss set")
    if max_loss is None:
        reasons.append("max loss unknown")
    elif max_loss > cfg["max_loss_per_trade"]:
        reasons.append("max loss incl charges Rs %.2f > max_loss_per_trade Rs %.2f" % (max_loss, cfg["max_loss_per_trade"]))

    position_value = order.get("position_value") or (qty * entry if qty and entry else 0)
    if position_value > cfg["max_position_value"]:
        reasons.append("position value Rs %.2f > max_position_value Rs %.2f" % (position_value, cfg["max_position_value"]))

    # daily loss: realised today + this order's risk + earlier proposed risk
    daily = realised_loss_today(entries)
    projected = daily + cumulative_risk_so_far + (max_loss or 0)
    if projected > cfg["daily_loss_limit"]:
        reasons.append("projected daily loss Rs %.2f (realised Rs %.2f + open/proposed) > daily_loss_limit Rs %.2f" % (
            projected, daily, cfg["daily_loss_limit"]))

    placed_today = [e for e in entries if e.get("status") in ("placed", "approved", "filled")]
    # count distinct approved/placed orders today
    if len(placed_today) >= cfg["max_trades_per_day"]:
        reasons.append("already %d trades taken today, max_trades_per_day is %d" % (len(placed_today), cfg["max_trades_per_day"]))

    # averaging down: same symbol in today's log at higher entry (long)
    for e in entries:
        if str(e.get("symbol", "")).upper() == symbol and e.get("entry") and entry:
            if e["entry"] > entry and e.get("status") in ("placed", "approved", "filled"):
                reasons.append("averaging down: %s already traded today at higher entry Rs %.2f" % (symbol, e["entry"]))
                break

    # circuit / distance warnings
    if stop is not None and entry:
        dist_pct = abs(entry - stop) / entry * 100
        if dist_pct > 5:
            warnings.append("circuit caution: stop is %.2f%% from entry (>5%% typical band); a circuit freeze can make the stop unfillable" % dist_pct)
        if dist_pct < 0.1:
            warnings.append("stop only %.3f%% from entry - unrealistically tight, normal noise/charges will trigger it" % dist_pct)
        if dist_pct > 10:
            reasons.append("entry-to-stop distance %.2f%% is unrealistic for intraday risk limits" % dist_pct)
    return ("FAIL" if reasons else "PASS"), reasons, warnings, max_loss

def main(argv=None):
    ap = argparse.ArgumentParser(description="Risk-check proposed India intraday orders (no orders placed)")
    ap.add_argument("--write", action="store_true", help="save verdicts to trader-in/state/risk.json")
    a = ap.parse_args(argv)

    cfg = dict(DEFAULTS)
    cfg.update(load_json(os.path.join(STATE, "config.json"), {}))
    data = load_json(os.path.join(STATE, "orders.json"), {"orders": []})
    orders = data.get("orders", []) if isinstance(data, dict) else data
    if not orders:
        print("No orders in trader-in/orders.json - nothing to check."); return 1
    entries = todays_log()
    print("Risk check %s IST | limits: per-trade Rs %s, daily Rs %s, max trades %s, max position Rs %s" % (
        today_ist(), cfg["max_loss_per_trade"], cfg["daily_loss_limit"], cfg["max_trades_per_day"], cfg["max_position_value"]))
    print("Trades in today's log: %d | realised loss today: Rs %.2f" % (len(entries), realised_loss_today(entries)))

    verdicts, cumulative, all_pass = [], 0.0, True
    for i, order in enumerate(orders):
        verdict, reasons, warnings, max_loss = check_order(order, cfg, entries, cumulative)
        if verdict == "PASS":
            cumulative += max_loss or 0
        else:
            all_pass = False
        print("\n[%d] %s %s qty %s @ Rs %s stop Rs %s target Rs %s -> %s" % (
            i, order.get("side", "buy"), order.get("symbol"), order.get("qty"),
            order.get("entry"), order.get("stop"), order.get("target"), verdict))
        for r in reasons:
            print("  FAIL: %s" % r)
        for w in warnings:
            print("  WARN: %s" % w)
        if verdict == "PASS":
            print("  max loss incl charges Rs %.2f within limits" % (max_loss or 0))
        verdicts.append({"index": i, "symbol": order.get("symbol"), "verdict": verdict,
                         "reasons": reasons, "warnings": warnings,
                         "max_loss_incl_charges": max_loss,
                         "fingerprint": fingerprint(order), "date_ist": today_ist()})
    if a.write:
        os.makedirs(os.path.join(STATE, "state"), exist_ok=True)
        path = os.path.join(STATE, "state", "risk.json")
        with open(path, "w") as f:
            json.dump({"date_ist": today_ist(), "config_used": cfg, "verdicts": verdicts}, f, indent=2)
        print("\nWrote %s" % path)
    print("\nOverall: %s" % ("PASS - still needs your explicit yes per order, and you place it yourself" if all_pass else "FAIL - do not trade the failed order(s)"))
    return 0 if all_pass else 1

if __name__ == "__main__":
    sys.exit(main())
