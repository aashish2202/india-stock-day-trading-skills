---
name: india-risk
description: Risk gate for proposed India intraday orders - per-trade max loss incl charges, daily loss limit, max trades per day, max position value, averaging-down flag, circuit-band caution. Use before approving or placing any intraday trade, when the user asks is this trade within limits, or after india-budget writes an order. Never places orders.
---

# india-risk

Honest risk line: most day traders lose money. This gate only stops trades that break your own limits; a PASS is not a prediction.

Nothing here places an order. The user executes manually in his own broker app (5paisa/Zerodha/Groww), and only after an explicit yes per order (india-broker).

## Config

`trader-in/config.json` (example; defaults shown if missing):

```json
{
  "budget": 25000,
  "max_loss_per_trade": 500,
  "daily_loss_limit": 1500,
  "max_trades_per_day": 3,
  "max_position_value": 25000
}
```

## Usage

```bash
python3 check.py            # print PASS/FAIL per order with reasons
python3 check.py --write    # also save trader-in/state/risk.json
echo $?                     # 0 = all pass, 1 = any fail
```

Checks per order: max loss per trade incl. charges estimate; cumulative daily loss (realised from `trader-in/state/broker.json` today + proposed risk) vs daily limit; trades already taken today vs max; position value vs max; averaging-down (same symbol already in today's log at a higher entry); circuit warning if stop is more than 5% from entry (typical band - a freeze can make a stop unfillable), unrealistically tight (<0.1%) or wide (>10%, fails) stop distance.

## Reads / writes

- Reads: `trader-in/orders.json`, `trader-in/config.json`, `trader-in/state/broker.json` (today's log, if present).
- Writes (only with `--write`): `trader-in/state/risk.json` with verdicts, reasons, warnings, a fingerprint (hash of order fields) and IST date. india-broker only shows READY for a PASS dated today.

All times IST (Asia/Kolkata), currency INR. Python 3.8+ stdlib only, no network, no API keys.
