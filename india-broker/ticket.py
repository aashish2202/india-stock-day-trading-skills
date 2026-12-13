#!/usr/bin/env python3
"""India order-ticket renderer and trade log. NEVER places orders.

No broker connection, no network. You place every order yourself in
5paisa / Zerodha / Groww. Most day traders lose money.
Safety gates: risk PASS today + explicit user yes per order + manual placement.
No yes, no trade.
"""
import argparse, json, os, re, sys
from datetime import datetime
try:
    from zoneinfo import ZoneInfo
    IST = ZoneInfo("Asia/Kolkata")
except Exception:
    IST = None

STATE = "trader-in"
FLAT_BY = "15:20 IST"

def now_ist():
    return datetime.now(IST) if IST else datetime.now()

def load_json(path, default):
    if os.path.exists(path):
        try:
            with open(path) as f:
                return json.load(f)
        except Exception:
            return default
    return default

def save_json(path, data):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w") as f:
        json.dump(data, f, indent=2)

def orders():
    data = load_json(os.path.join(STATE, "orders.json"), {"orders": []})
    return data.get("orders", []) if isinstance(data, dict) else data

def risk_verdicts():
    data = load_json(os.path.join(STATE, "state", "risk.json"), {})
    return {v.get("index"): v for v in data.get("verdicts", [])} if isinstance(data, dict) else {}

def broker_log():
    data = load_json(os.path.join(STATE, "state", "broker.json"), {"log": []})
    if not isinstance(data, dict) or "log" not in data:
        data = {"log": []}
    return data

def append_log(entry):
    data = broker_log()
    entry.setdefault("timestamp_ist", now_ist().isoformat())
    entry.setdefault("date_ist", now_ist().strftime("%Y-%m-%d"))
    data["log"].append(entry)
    save_json(os.path.join(STATE, "state", "broker.json"), data)
    return entry

def is_ready(i):
    v = risk_verdicts().get(i)
    return bool(v and v.get("verdict") == "PASS" and v.get("date_ist") == now_ist().strftime("%Y-%m-%d"))

def render(i, o):
    ready = is_ready(i)
    print("=" * 56)
    print("TICKET #%d  %s" % (i, "READY (risk PASS today)" if ready else "NOT READY (no risk PASS today - run india-risk check --write)"))
    print("  %s %s  qty %s" % (str(o.get("side", "buy")).upper(), o.get("symbol"), o.get("qty")))
    print("  Entry Rs %s   Stop Rs %s   Target Rs %s" % (o.get("entry"), o.get("stop"), o.get("target")))
    print("  Max loss incl. estimated charges: Rs %s" % o.get("max_loss_incl_charges"))
    print("  Flat by: %s (square off intraday, do not carry)" % FLAT_BY)
    print("  MANUAL: place it yourself in 5paisa/Zerodha/Groww.")
    print("  Use intraday/MIS product and place a stop-loss order right after entry.")
    print("  This tool never places orders.")
    return ready

def cmd_show(a):
    os_ = orders()
    if not os_:
        print("No orders in trader-in/orders.json"); return 1
    for i, o in enumerate(os_):
        render(i, o)
    return 0

EXPLICIT_YES = re.compile(r"^\s*(yes|y|haan|ha)\b[.! ]*$", re.I)
EXPLICIT_NO = re.compile(r"^\s*(no|n|nahi|nahin)\b[.! ]*$", re.I)

def cmd_approve(a):
    os_ = orders()
    if a.index < 0 or a.index >= len(os_):
        print("ERROR: index %d out of range" % a.index); return 2
    if not EXPLICIT_YES.match(a.reply or ""):
        print('REJECTED: reply %r is not an explicit yes. No yes, no trade. '
              'Reply exactly "yes" to approve order #%d.' % (a.reply, a.index))
        return 1
    if not is_ready(a.index):
        print("REJECTED: order #%d has no risk PASS today. Run india-risk check --write first." % a.index)
        return 1
    o = os_[a.index]
    append_log({"index": a.index, "symbol": o.get("symbol"), "side": o.get("side", "buy"),
                "qty": o.get("qty"), "entry": o.get("entry"), "stop": o.get("stop"),
                "target": o.get("target"), "max_loss_incl_charges": o.get("max_loss_incl_charges"),
                "status": "approved", "reply_verbatim": a.reply})
    print('Approved order #%d %s - recorded your reply %r word-for-word with IST timestamp.' % (a.index, o.get("symbol"), a.reply))
    print("Now place it yourself in your broker app (intraday/MIS + stop-loss order). Flat by %s." % FLAT_BY)
    return 0

def cmd_reject(a):
    os_ = orders()
    if a.index < 0 or a.index >= len(os_):
        print("ERROR: index %d out of range" % a.index); return 2
    if a.reply and not EXPLICIT_NO.match(a.reply):
        print('REJECTED: reply %r is not an explicit no.' % a.reply); return 1
    o = os_[a.index]
    append_log({"index": a.index, "symbol": o.get("symbol"), "status": "rejected",
                "reply_verbatim": a.reply})
    print("Rejected order #%d %s - recorded. No trade." % (a.index, o.get("symbol")))
    return 0

def update_portfolio(symbol, side, qty, price):
    path = os.path.join(STATE, "portfolio.json")
    pf = load_json(path, {"positions": {}})
    pos = pf.setdefault("positions", {})
    cur = pos.get(symbol, {"qty": 0, "avg_price": 0})
    if side == "buy":
        total_qty = cur["qty"] + qty
        cur["avg_price"] = round((cur["qty"] * cur["avg_price"] + qty * price) / total_qty, 2) if total_qty else 0
        cur["qty"] = total_qty
    else:
        cur["qty"] -= qty
        if cur["qty"] <= 0:
            cur = {"qty": 0, "avg_price": 0}
    pos[symbol] = cur
    pf["updated_ist"] = now_ist().isoformat()
    save_json(path, pf)
    return cur

def cmd_result(a):
    os_ = orders()
    if a.index < 0 or a.index >= len(os_):
        print("ERROR: index %d out of range" % a.index); return 2
    o = os_[a.index]
    entry = {"index": a.index, "symbol": o.get("symbol"), "side": o.get("side", "buy"),
             "qty": a.filled_qty, "entry": o.get("entry"), "stop": o.get("stop"),
             "target": o.get("target"), "max_loss_incl_charges": o.get("max_loss_incl_charges"),
             "status": a.status, "filled_qty": a.filled_qty, "filled_price": a.filled_price}
    append_log(entry)
    if a.status == "placed" and a.filled_qty and a.filled_price:
        cur = update_portfolio(o.get("symbol"), o.get("side", "buy"), a.filled_qty, a.filled_price)
        print("Recorded placed #%d %s filled %s @ Rs %s. Portfolio: %s" % (a.index, o.get("symbol"), a.filled_qty, a.filled_price, cur))
    else:
        print("Recorded result #%d status %s" % (a.index, a.status))
    return 0

def cmd_fill(a):
    append_log({"symbol": a.symbol.upper(), "side": a.side, "qty": a.qty,
                "price": a.price, "status": "filled"})
    cur = update_portfolio(a.symbol.upper(), a.side, a.qty, a.price)
    print("Recorded fill %s %s qty %s @ Rs %s. Portfolio position: %s" % (a.side, a.symbol.upper(), a.qty, a.price, cur))
    return 0

def cmd_flatten(a):
    print("=" * 56)
    print("FLATTEN TICKET - close position by %s" % FLAT_BY)
    print("  SELL %s  qty %s  (market/limit as you judge in the app)" % (a.symbol.upper(), a.qty))
    print("  MANUAL: place it yourself in 5paisa/Zerodha/Groww, intraday/MIS product.")
    print("  Cancel any open stop-loss/target orders for %s after squaring off." % a.symbol.upper())
    print("  This tool never places orders.")
    append_log({"symbol": a.symbol.upper(), "side": "sell", "qty": a.qty, "status": "flatten_ticket"})
    return 0

def cmd_log(a):
    data = broker_log()
    if not data["log"]:
        print("Trade log empty."); return 0
    for e in data["log"]:
        print("%s | %s %s qty %s entry %s status %s max_loss_incl_charges %s reply %r" % (
            e.get("timestamp_ist"), e.get("side"), e.get("symbol"), e.get("qty"),
            e.get("entry", e.get("price")), e.get("status"),
            e.get("max_loss_incl_charges"), e.get("reply_verbatim")))
    return 0

def main(argv=None):
    ap = argparse.ArgumentParser(description="India order tickets + trade log (never places orders)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("show")
    p = sub.add_parser("approve"); p.add_argument("--index", type=int, required=True); p.add_argument("--reply", required=True)
    p = sub.add_parser("reject"); p.add_argument("--index", type=int, required=True); p.add_argument("--reply", default="no")
    p = sub.add_parser("result"); p.add_argument("--index", type=int, required=True)
    p.add_argument("--status", required=True); p.add_argument("--filled-qty", type=int, default=None)
    p.add_argument("--filled-price", type=float, default=None)
    p = sub.add_parser("fill"); p.add_argument("--symbol", required=True)
    p.add_argument("--side", choices=["buy", "sell"], required=True)
    p.add_argument("--qty", type=int, required=True); p.add_argument("--price", type=float, required=True)
    p = sub.add_parser("flatten"); p.add_argument("--symbol", required=True); p.add_argument("--qty", type=int, required=True)
    sub.add_parser("log")
    a = ap.parse_args(argv)
    return {"show": cmd_show, "approve": cmd_approve, "reject": cmd_reject,
            "result": cmd_result, "fill": cmd_fill, "flatten": cmd_flatten,
            "log": cmd_log}[a.cmd](a)

if __name__ == "__main__":
    sys.exit(main())
