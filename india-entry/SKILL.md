---
name: india-entry
description: >-
  India Entry Timer. Checks one NSE stock bar by bar and says whether the
  entry has triggered: the first completed 5-minute bar that CLOSES above
  the opening-range high (9:15-9:30 IST by default), or above a level you
  give it, with an optional volume confirmation. Says market closed (with
  the next open), waiting and how far below the trigger, triggered with the
  time and price, or expired. Long side only, prices in Rs, times IST. It
  never places an order. Use when the user says "tell me when to get in",
  "watch RELIANCE", "has it broken out", "did it break the opening range",
  "entry signal", "time my entry", or after india-scanner, before planning
  the exit.
argument-hint: "check SYMBOL [--setup orb|level] [--level PRICE]"
---

# india-entry

The Entry Timer turns a setup into one moment: the bar that confirms it. A
price that pokes above the high in the middle of a bar is not an entry. A
5-minute bar that CLOSES above it is. Then it says the time and the price
and stops. It never buys anything. Most day traders lose money, and a setup
is not a prediction; a clean signal does not change that.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).
Python 3.8+ standard library only, no API keys. Data is the free Yahoo
Finance chart API (unofficial, can lag). The symbol is a plain NSE symbol
like RELIANCE or SBIN; the script appends `.NS` for Yahoo. A symbol with a
dot suffix passes through unchanged, so `RELIANCE.BO` checks the BSE listing.

```bash
python3 "${CLAUDE_SKILL_DIR}/entry.py" check RELIANCE
python3 "${CLAUDE_SKILL_DIR}/entry.py" check RELIANCE --write
python3 "${CLAUDE_SKILL_DIR}/entry.py" check SBIN --setup level --level 812.50
python3 "${CLAUDE_SKILL_DIR}/entry.py" check TCS --or-minutes 15 --min-volume-x 1.5
```

Flags: `--setup orb|level` (default orb), `--level PRICE` (Rs, required for
the level setup), `--or-minutes N` (default 15), `--min-volume-x X`,
`--write`, `--json`. Exit code 0 for every completed check - triggered,
waiting, expired and market-closed are all normal outcomes; nonzero only
for real errors (bad arguments, or the symbol failing to fetch).

## What it reads and writes

| file | what |
| --- | --- |
| Yahoo chart API | `range=5d&interval=5m`, so the last session is there when the market is shut |
| `trader-in/entry.json` | only with `--write`, in the current working directory: `symbol`, `setup`, `status`, `session_status`, `session_date`, `entry_price`, `trigger_time_ist`, `or_high`, `or_low`, `level` |

## The rule

- **Opening range (orb).** The high and low of 9:15 to 9:15 + `--or-minutes`
  (default 9:15-9:30 IST) on 5-minute bars. The level to beat is the range
  high, and only bars after the range can trigger.
- **Level.** A price you give, like a 20-day high from india-scanner. Any
  completed bar of the session can trigger; the opening range is still
  reported for context.
- **The trigger** is the first completed bar that CLOSES above the level.
  A wick above is not a trigger. A close exactly at the level is not above
  it. A bar still forming never counts.
- **The time** is that bar's close time in IST (the 9:45 bar closes at
  9:50). The price is its close, in Rs (NSE tick size Rs 0.05).
- **Volume, if you want it.** `--min-volume-x 1.5` also needs the trigger
  bar's volume at 1.5 times the average of the completed bars before it in
  the session. The 9:15 bar carries the opening auction and is usually
  heavy, so even 1.0x is strict. A bar that closes above but fails volume
  does not trigger; later bars are still checked.
- **States.** MARKET CLOSED on weekends, holidays and outside 9:15-15:30
  IST, with the next open stated and the last session evaluated and
  labelled as such. WAITING during the session, with how far the last
  completed close is below the trigger. TRIGGERED with time and price.
  EXPIRED when the session ends with no trigger.
- **Holidays.** Weekends always; plus a few well-known 2026 fixed-date NSE
  holidays built in. That list is approximate; confirm against the official
  NSE holiday circular.

## Steps

1. Get the symbol from the user or from `trader-in/watchlist.json` after
   india-scanner. Check the news on it first.
2. Run `entry.py check SYMBOL`. Tell the user the state in one line:
   waiting and how far, triggered at what time and price, expired, or
   market closed with the next open.
3. To keep watching, re-run `check` every few minutes during the session.
   If the trigger is more than a bar old when you see it, say so: a late
   entry is a different trade.
4. When it triggers, say the time and the price, and that nothing was
   placed. Hand off to the exit planner to set the stop and target BEFORE
   anything is bought, and use `--write` so the entry is on file.

## Rules

- Bar by bar on free 5-minute bars. They are unofficial and can lag; say
  so when a minute matters. Never call the data real time.
- A signal is information, not an order and not a promise.
- Long side only. If the user wants a short, say this pack plans longs.
- One trigger per setup per session: the first close above. Later closes
  do not reset it.
- Never call an entry early because a bar looks like it will close above.

## What it never does

It never places an order, never sizes a position, never sets the stop, and
never moves the level after the fact. Education and tooling, not financial
advice.
