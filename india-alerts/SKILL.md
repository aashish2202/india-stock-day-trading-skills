---
name: india-alerts
description: >-
  India Price Alerts for NSE stocks. Above/below price levels in INR,
  stop-hit and target-hit alerts auto-derived from trader-in/plan.json,
  and an opening-bell reminder for the 09:15 IST NSE open. Each alert
  fires at most once per IST day, knows market hours (Mon-Fri
  09:15-15:30 IST), and on weekends or after close still shows the
  last price against every level. Use when the user says "alert me
  when RELIANCE crosses", "tell me if SBIN hits", "watch my stop",
  "watch my target", "remind me at the opening bell", "is the market
  open", or right after a trade plan is written.
argument-hint: "[check|list|add]"
---

# india-alerts

Alerts watch the numbers so the user does not have to stare at a
chart. An alert is information, never an order: when a stop alert
fires, nothing is sold by this skill. The broker's stop-loss order,
if one is placed, does that work; the alert tells the user it
happened.

Risk, plainly: most day traders lose money, and headlines and alerts
are leads, not facts. Prices here come from an unofficial free
endpoint and can lag; a price can pass a level between two checks.

Tool in this folder (Python 3.8+ standard library only, no API keys):

```bash
python3 "${CLAUDE_SKILL_DIR}/alerts.py" check
python3 "${CLAUDE_SKILL_DIR}/alerts.py" list
python3 "${CLAUDE_SKILL_DIR}/alerts.py" add --symbol RELIANCE --above 1300
python3 "${CLAUDE_SKILL_DIR}/alerts.py" add --symbol SBIN --below 750 --note "support break"
python3 "${CLAUDE_SKILL_DIR}/alerts.py" add --opening-bell
python3 "${CLAUDE_SKILL_DIR}/alerts.py" check --json
```

Bare `alerts.py` with no subcommand runs `check`.

## Alert definitions: trader-in/alerts.json

In the current working directory. A plain list is the documented
shape (an object with an `alerts` list is also accepted):

```json
[
  {"symbol": "RELIANCE", "type": "above", "price": 1300, "note": "breakout watch"},
  {"symbol": "SBIN", "type": "below", "price": 750, "note": "support break"},
  {"symbol": "BEL", "type": "above", "price": 420, "note": "52-week high zone"},
  {"type": "opening_bell", "note": "market open - check plan before trading"}
]
```

- `type: "above"` fires when the last price is at or above `price`.
- `type: "below"` fires when the last price is at or below `price`.
- `type: "opening_bell"` fires once per day, on the first check run
  while the market is open (Mon-Fri 09:15-15:30 IST).
- `note` is free text shown when the alert fires. An optional `id`
  field names the alert; otherwise an id is derived from its fields.
- Plain symbols (RELIANCE, TCS, SBIN, BEL) get `.NS` appended for
  Yahoo; a dot suffix passes through unchanged.

## Plan-based alerts

If `trader-in/plan.json` exists, its stop and target become alerts
automatically on every `check` and `list` - no copying needed. A
single plan object or a list of plans both work, with common key
spellings (`symbol`/`ticker`, `stop`/`stop_loss`/`stopLoss`/`sl`,
`target`/`target_price`/`targetPrice`/`tgt`):

```json
{"symbol": "RELIANCE", "entry": 1285, "stop": 1260, "target": 1340}
```

That derives "RELIANCE below Rs 1260 - plan stop hit" and
"RELIANCE above Rs 1340 - plan target hit", marked `[from plan.json]`.

## What it reads and writes

| file / feed | what |
| --- | --- |
| `trader-in/alerts.json` | alert definitions (above) |
| `trader-in/plan.json` | trade plan; stop/target auto-derived |
| Yahoo Finance chart endpoint | `https://query2.finance.yahoo.com/v8/finance/chart/RELIANCE.NS` - last price (unofficial, can lag) |
| `trader-in/state/alerts.json` | which alerts fired on which IST date |

State folder `trader-in/` is created on demand in the current working
directory. All times IST (Asia/Kolkata), all prices INR.

## Firing rules and market hours

- Each alert fires at most once per IST calendar day. A second check
  the same day lists it under "Already fired today" instead of
  firing again. Tomorrow it can fire again.
- Market hours used here: Monday-Friday 09:15-15:30 IST. Exchange
  holidays are NOT modelled - on an NSE holiday this tool will say
  the market is open when it is shut. Check the NSE holiday list.
- Market closed (weekend, before 09:15, after 15:30): `check` says
  so, still fetches the last available price, and shows it against
  every level with the distance in percent. A level already crossed
  by the last price still fires once that day, labelled
  "(market closed, last price)" - because firing is once per day, a
  Sunday fire never blocks the Monday open check.
- The opening-bell alert never fires while the market is closed.

## Rules for the agent using this skill

- Confirm every new alert back to the user: symbol, type, level,
  note.
- Report a fired alert as a fact about a price: symbol, level, last
  price, time in IST. A stop or target alert means the broker order
  has probably filled - say "check your broker", never assume.
- Never present the Yahoo price as live. It is delayed and
  unofficial; the broker terminal is the price that fills.
- Run `check` on a loop or schedule during the session if the user
  wants watching; each run is one price request per symbol.

## What it never does

- Never places, cancels or changes an order.
- Never claims a quote is live, and never predicts direction.
- Never fires the same alert twice in one IST day.

## Safety

Education and tooling, not financial advice. This skill only reads
prices and reports; it places no orders.
