#!/usr/bin/env python3
"""India position sizer with estimated charges (intraday, or delivery
with --delivery). Local logic only.

Nothing here places an order. You execute manually in your own broker app.
Most day traders lose money.
"""
import argparse, json, math, os, sys
from datetime import datetime
try:
    from zoneinfo import ZoneInfo
    IST = ZoneInfo("Asia/Kolkata")
except Exception:
    IST = None

STATE = "trader-in"

def now_ist():
    return datetime.now(IST) if IST else datetime.now()

def estimate_charges(qty, entry, exit_price=None, brokerage_per_order=20.0,
                     delivery=False):
    """Pure function: estimated equity charges in INR, round trip.

    Rates (estimates only, verify with your broker contract note):
    brokerage flat per executed order (buy+sell; delivery is often
    Rs 0 at discount brokers - pass brokerage_per_order=0 then),
    NSE txn 0.00297% of turnover, SEBI 0.0001%, GST 18% on
    (brokerage + txn + SEBI). Intraday: STT 0.025% sell side only,
    stamp duty 0.003% buy side. Delivery: STT 0.1% on BOTH buy and
    sell value, stamp duty 0.015% buy side. DP charges on a delivery
    sell are not included. exit_price defaults to entry for a
    neutral estimate.
    """
    if exit_price is None:
        exit_price = entry
    buy_value = qty * entry
    sell_value = qty * exit_price
    turnover = buy_value + sell_value
    brokerage = 2 * float(brokerage_per_order)
    if delivery:
        stt_buy = 0.001 * buy_value    # 0.1%
        stt_sell = 0.001 * sell_value  # 0.1%
        stamp = 0.00015 * buy_value    # 0.015%
    else:
        stt_buy = 0.0
        stt_sell = 0.00025 * sell_value  # 0.025%
        stamp = 0.00003 * buy_value      # 0.003%
    txn = 0.0000297 * turnover
    sebi = 0.000001 * turnover  # 0.0001%
    gst = 0.18 * (brokerage + txn + sebi)
    total = brokerage + stt_buy + stt_sell + txn + sebi + stamp + gst
    return {
        "brokerage": round(brokerage, 2), "stt_buy": round(stt_buy, 2),
        "stt_sell": round(stt_sell, 2),
        "nse_transaction": round(txn, 2), "sebi": round(sebi, 2),
        "stamp_duty_buy": round(stamp, 2), "gst": round(gst, 2),
        "total": round(total, 2),
    }

def load_config():
    p = os.path.join(STATE, "config.json")
    if os.path.exists(p):
        try:
            with open(p) as f:
                return json.load(f)
        except Exception:
            return {}
    return {}

def main(argv=None):
    ap = argparse.ArgumentParser(description="Size an India intraday position, or a delivery position with --delivery (estimates only, no orders placed)")
    ap.add_argument("--budget", type=float, default=None, help="INR budget (default: trader-in/config.json budget)")
    ap.add_argument("--entry", type=float, required=True)
    ap.add_argument("--stop", type=float, required=True)
    ap.add_argument("--target", type=float, default=None)
    ap.add_argument("--max-loss", type=float, required=True, help="max loss per trade in INR (before charges)")
    ap.add_argument("--symbol", default="UNKNOWN")
    ap.add_argument("--brokerage", type=float, default=20.0, help="flat brokerage per executed order, 0 allowed (delivery is often 0 at discount brokers)")
    ap.add_argument("--delivery", action="store_true", help="delivery (CNC) charges estimate instead of intraday: STT 0.1%% on buy and sell, stamp duty 0.015%% on buy")
    ap.add_argument("--write", action="store_true", help="save proposed order to trader-in/orders.json")
    a = ap.parse_args(argv)

    cfg = load_config()
    budget = a.budget if a.budget is not None else cfg.get("budget", cfg.get("max_position_value"))
    if budget is None:
        print("ERROR: --budget required (no budget in trader-in/config.json)"); return 2
    if a.entry <= 0 or a.stop <= 0 or budget <= 0 or a.max_loss <= 0:
        print("ERROR: entry, stop, budget and max-loss must be positive"); return 2
    risk_per_share = a.entry - a.stop
    if risk_per_share <= 0:
        print("ERROR: for a long trade, stop must be below entry"); return 2
    if a.target is not None and a.target <= a.entry:
        print("ERROR: for a long trade, target must be above entry"); return 2

    qty_by_budget = math.floor(budget / a.entry)
    qty_by_risk = math.floor(a.max_loss / risk_per_share)
    qty = min(qty_by_budget, qty_by_risk)
    limiting = "budget" if qty_by_budget <= qty_by_risk else "max-loss"
    print("Symbol: %s" % a.symbol.upper())
    print("Entry Rs %.2f  Stop Rs %.2f  Risk/share Rs %.2f" % (a.entry, a.stop, risk_per_share))
    if qty <= 0:
        print("Qty: 0 - budget or max-loss too small for even 1 share. No trade.")
        return 1
    position_value = qty * a.entry
    risk_at_stop = qty * risk_per_share
    print("Qty: %d shares (limited by %s; budget allows %d, max-loss allows %d)" % (qty, limiting, qty_by_budget, qty_by_risk))
    print("Position value: Rs %.2f of Rs %.2f budget" % (position_value, budget))
    print("Risk at stop: Rs %.2f (max-loss Rs %.2f)" % (risk_at_stop, a.max_loss))
    reward = None
    if a.target is not None:
        reward = qty * (a.target - a.entry)
        print("Target Rs %.2f  Reward at target: Rs %.2f  Reward:risk %.2f" % (a.target, reward, reward / risk_at_stop if risk_at_stop else 0))

    ch = estimate_charges(qty, a.entry, a.target if a.target else a.entry,
                          a.brokerage, delivery=a.delivery)
    if a.delivery:
        print("\nESTIMATED delivery charges (estimate only; verify with your broker, rates change):")
        print("  Brokerage estimate (2 orders x Rs %.2f; often Rs 0 for delivery at discount brokers, pass --brokerage 0): Rs %.2f" % (a.brokerage, ch["brokerage"]))
        print("  STT estimate 0.1%% buy side: Rs %.2f" % ch["stt_buy"])
        print("  STT estimate 0.1%% sell side: Rs %.2f" % ch["stt_sell"])
        print("  NSE transaction estimate 0.00297%%: Rs %.2f" % ch["nse_transaction"])
        print("  SEBI estimate 0.0001%%: Rs %.2f" % ch["sebi"])
        print("  Stamp duty estimate 0.015%% buy side: Rs %.2f" % ch["stamp_duty_buy"])
        print("  GST estimate 18%% on brokerage+txn+SEBI: Rs %.2f" % ch["gst"])
        print("  TOTAL estimated charges: Rs %.2f (DP charges on sell not included)" % ch["total"])
    else:
        print("\nESTIMATED intraday charges (verify with your broker; rates change):")
        print("  Brokerage (2 orders x Rs %.2f): Rs %.2f" % (a.brokerage, ch["brokerage"]))
        print("  STT 0.025%% sell side: Rs %.2f" % ch["stt_sell"])
        print("  NSE transaction 0.00297%%: Rs %.2f" % ch["nse_transaction"])
        print("  SEBI 0.0001%%: Rs %.2f" % ch["sebi"])
        print("  Stamp duty 0.003%% buy side: Rs %.2f" % ch["stamp_duty_buy"])
        print("  GST 18%% on brokerage+txn+SEBI: Rs %.2f" % ch["gst"])
        print("  TOTAL estimated charges: Rs %.2f" % ch["total"])
    be_points = ch["total"] / qty
    # round up to tick 0.05
    be_points_tick = math.ceil(be_points / 0.05) * 0.05
    print("Breakeven move to cover charges: %.2f points (%.3f%%), i.e. at least Rs %.2f/share on Rs 0.05 tick" % (
        be_points, be_points / a.entry * 100, be_points_tick))
    max_loss_incl = round(risk_at_stop + ch["total"], 2)
    print("Max loss incl. estimated charges: Rs %.2f" % max_loss_incl)

    if a.write:
        os.makedirs(STATE, exist_ok=True)
        order = {
            "symbol": a.symbol.upper(), "side": "buy", "qty": qty,
            "entry": a.entry, "stop": a.stop, "target": a.target,
            "max_loss": round(risk_at_stop, 2),
            "max_loss_incl_charges": max_loss_incl,
            "estimated_charges": ch,
            "position_value": round(position_value, 2),
            "budget": budget, "created_ist": now_ist().isoformat(),
            "date_ist": now_ist().strftime("%Y-%m-%d"),
        }
        if a.delivery:
            order["product"] = "delivery"
        path = os.path.join(STATE, "orders.json")
        orders = []
        if os.path.exists(path):
            try:
                with open(path) as f:
                    data = json.load(f)
                orders = data.get("orders", data) if isinstance(data, dict) else data
                if not isinstance(orders, list):
                    orders = []
            except Exception:
                orders = []
        orders.append(order)
        with open(path, "w") as f:
            json.dump({"orders": orders}, f, indent=2)
        print("\nWrote proposed order #%d to %s (NOT placed - run india-risk check next)" % (len(orders) - 1, path))
    return 0

if __name__ == "__main__":
    sys.exit(main())
