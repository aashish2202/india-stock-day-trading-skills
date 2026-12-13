---
name: india-budget
description: Size an India (NSE/BSE) intraday equity position from budget and max-loss, with estimated charges (brokerage, STT, NSE transaction, SEBI, stamp duty, GST) and breakeven move. Use when the user asks how many shares to buy, position sizing, charges, breakeven, or to prepare a proposed order for india-risk. Never places orders.
---

# india-budget

Honest risk line: most day traders lose money. Sizing limits the damage of one trade; it does not create an edge.

Nothing here places an order. The user executes manually in his own broker app (5paisa/Zerodha/Groww).

## Usage

```bash
python3 size.py --symbol RELIANCE --budget 25000 --entry 2500 --stop 2475 --target 2550 --max-loss 500
python3 size.py --symbol RELIANCE --budget 25000 --entry 2500 --stop 2475 --target 2550 --max-loss 500 --write
python3 size.py --entry 2500 --stop 2475 --max-loss 500 --brokerage 0   # zero-brokerage plan; budget from config
python3 size.py --symbol NBCC --budget 12500 --entry 73.95 --stop 71.75 --max-loss 500 --delivery --brokerage 0
```

- Qty = whole shares limited by BOTH `budget/entry` and `max-loss/(entry-stop)`.
- Prints qty, position value, risk at stop, reward at target, estimated charges, breakeven move (points and %, rounded to Rs 0.05 tick), max loss incl. charges.
- Charges are ESTIMATES: brokerage flat Rs 20 per executed order (buy+sell Rs 40; `--brokerage` to change, 0 allowed), STT 0.025% sell side (intraday equity), NSE transaction 0.00297% of turnover, SEBI 0.0001% (Rs 10/crore), stamp duty 0.003% buy side, GST 18% on (brokerage + transaction + SEBI). Verify against your broker contract note; rates change.
- `--delivery` switches the charge estimate to delivery (CNC): STT 0.1% on buy AND sell, stamp duty 0.015% buy side, same NSE transaction/SEBI/GST estimate; brokerage assumption unchanged (often Rs 0 for delivery at discount brokers, pass `--brokerage 0`), DP charges on sell not included. Default intraday output is unchanged.
- `estimate_charges(qty, entry, exit_price, brokerage_per_order, delivery=False)` is a pure function, unit-testable.

## Reads / writes

- Reads: `trader-in/config.json` (`budget` or `max_position_value`) if `--budget` omitted.
- Writes (only with `--write`): appends proposed order to `trader-in/orders.json` (symbol, side buy, qty, entry, stop, target, max_loss_incl_charges, estimated charges, IST date). Next step is always india-risk check.

All times IST (Asia/Kolkata), currency INR, tick Rs 0.05. Python 3.8+ stdlib only, no network, no API keys.
