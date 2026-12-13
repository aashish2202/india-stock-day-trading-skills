---
name: india-broker
description: Render India intraday order tickets and keep the trade log - show tickets with risk verdicts, record explicit yes/no approval per order, record fills, build flatten (square-off) tickets. Use when the user wants to see the ticket, approve or reject a proposed trade, log a fill, or square off. Never talks to a broker, never places orders.
---

# india-broker

Honest risk line: most day traders lose money. A clean ticket does not make a trade good.

Order ticket renderer ONLY. Never talks to any broker, never places orders, no network. The user places every order himself in 5paisa/Zerodha/Groww, using intraday/MIS product and a stop-loss order, flat by 15:20 IST.

## Safety gates (all three, every trade)

1. Risk PASS today from india-risk (`trader-in/state/risk.json`, dated today IST).
2. Explicit user yes per order, recorded word-for-word. Ambiguous replies ("maybe", "ok proceed if good") are rejected. No yes, no trade.
3. User places the order himself in his broker app.

## Usage

```bash
python3 ticket.py show
python3 ticket.py approve --index 0 --reply "yes"
python3 ticket.py reject --index 0 --reply "no"
python3 ticket.py result --index 0 --status placed --filled-qty 10 --filled-price 2501.50
python3 ticket.py fill --symbol RELIANCE --side sell --qty 10 --price 2550
python3 ticket.py flatten --symbol RELIANCE --qty 10
python3 ticket.py log
```

`show` renders tickets from `trader-in/orders.json` joined with risk verdicts; READY only if risk PASS today. Each ticket shows symbol, qty, entry, stop, target, max loss incl. charges, flat-by 15:20 IST, and the manual-execution note.

## Reads / writes

- Reads: `trader-in/orders.json`, `trader-in/state/risk.json`.
- Writes: `trader-in/state/broker.json` (approvals with verbatim reply + IST timestamp, results, fills, flatten tickets) and `trader-in/portfolio.json` (positions updated on placed/fill).

All times IST (Asia/Kolkata), currency INR, tick Rs 0.05. Python 3.8+ stdlib only, no network, no API keys.
