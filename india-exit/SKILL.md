---
name: india-exit
description: >-
  Exit Planner for NSE intraday longs (India, INR, IST). Sets the stop and
  target before entry: reads trader-in/entry.json if present, else flags.
  Stop defaults to the opening-range midpoint, or opening-range low, a
  percent below entry, a multiple of ATR(14) from recent daily bars, or
  your price. Target defaults to 2R, or 1R, or your price. Stop rounds
  down to the Rs 0.05 tick. Refuses a stop at or above entry, a target at
  or below entry, or a stop tighter than 0.2% of entry, and says why.
  Flat-by square-off defaults to 15:20 IST. Writes trader-in/plan.json
  with --write for india-timemachine and sizing tools. Long side only,
  never places orders. Use when the user says "where is my stop", "set my
  stop loss and target", "plan the exit", "when do I square off", "what
  is my R", "risk reward", or right after an entry trigger, before
  india-timemachine.
argument-hint: "[--symbol RELIANCE --entry PRICE] [--stop or-mid|or-low|pct:X|atr:K|price:X] [--target 2R|1R|price:X] [--write]"
---

# india-exit

The exit is decided before the entry, while things are still calm. The
stop is where the setup has failed. The target is where you take what you
came for. The flat-by time is when you square off either way, because an
intraday trade held overnight is a different trade than the one planned.

Honest risk line: most day traders lose money, and a neat plan does not
change that. A stop is a plan, not a guarantee - a gap or a fast market
can fill past it, so the real loss can be bigger than the planned risk.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md
lives). All times are IST (Asia/Kolkata). NSE cash session is
09:15-15:30 IST. Prices are INR with a Rs 0.05 tick.

```bash
# From trader-in/entry.json (symbol, entry, opening range), midpoint stop, 2R target
python3 "${CLAUDE_SKILL_DIR}/exit.py" plan --write

# Straight from flags: 1% stop, 2R target, saved for india-timemachine
python3 "${CLAUDE_SKILL_DIR}/exit.py" plan --symbol RELIANCE --entry 1285 --stop pct:1 --target 2R --write

# Opening-range stops need the range
python3 "${CLAUDE_SKILL_DIR}/exit.py" plan --symbol RELIANCE --entry 1290 --or-high 1288 --or-low 1272 --stop or-mid
python3 "${CLAUDE_SKILL_DIR}/exit.py" plan --symbol RELIANCE --entry 1290 --or-high 1288 --or-low 1272 --stop or-low --target 1R

# ATR stop (reads recent daily bars from Yahoo, no key needed)
python3 "${CLAUDE_SKILL_DIR}/exit.py" plan --symbol RELIANCE --entry 1285 --stop atr:1

# Your own levels, earlier square-off, JSON out
python3 "${CLAUDE_SKILL_DIR}/exit.py" plan --symbol RELIANCE --entry 1285 --stop price:1270 --target price:1315 --flat-by 15:10 --json

# See the saved plan
python3 "${CLAUDE_SKILL_DIR}/exit.py" show
```

## What it reads and writes

State lives in `trader-in/` in the current working directory, created on
demand when writing.

- Reads `trader-in/entry.json` if present: symbol, entry price, opening
  range high/low, entry time, setup. Flags override file values.
- Reads Yahoo Finance chart API only for an `atr:K` stop: recent daily
  bars for `{SYMBOL}.NS` (a plain symbol like RELIANCE gets `.NS`
  appended; a dot suffix such as `.NS` or `.BO` passes through).
- Writes `trader-in/plan.json` only with `--write`: symbol, entry, stop,
  target, stop and target rules, risk per share, risk percent, reward
  per share, reward:risk, flat-by, setup, and entry time if known.
  india-timemachine reads this file.

## Stop and target rules

- `or-mid` (default): midpoint of the opening range. Needs `--or-high`
  and `--or-low` or an entry.json that carries them.
- `or-low`: the opening-range low. Wider stop, so fewer shares for the
  same max loss.
- `pct:X`: X percent below the entry, e.g. `pct:1`.
- `atr:K`: K times the 14-day ATR below the entry, from recent daily
  bars. With fewer bars available it averages what there is and says so.
- `price:X`: your price, e.g. `price:1270`.
- Target `2R` (default) or `1R`: entry plus that multiple of the risk
  per share. Other multiples like `1.5R` also work. Or `price:X`.

Rounding: the stop rounds DOWN to the Rs 0.05 tick, so rounding never
shrinks the planned risk. The target rounds to the nearest tick. When
tick rounding changes the entry, stop or target, a note line says so
(e.g. `note: entry 31.12 rounded to tick 31.10`), also saved as
`rounding_notes` in plan.json. `--setup NAME` labels the plan; the
default is `opening-range-breakout` only when opening-range data is
given, otherwise `manual-plan`.

Refused, with the reason printed and no plan written:

- Stop at or above the entry (this tool plans longs only).
- Target at or below the entry.
- Stop tighter than 0.2% of the entry: that is inside spread noise and
  a normal wiggle will stop you out. `--force` overrides if you mean it.
- Flat-by outside the 09:15-15:30 IST session.

## Steps

1. Run it right after an entry trigger, or ahead of time with `--entry`
   at the level you expect to buy.
2. Use the default midpoint stop for an opening-range breakout unless
   the user names another rule. A setup with no opening range needs a
   stop the user names, such as `pct:1`.
3. Run with `--write`, then read back entry, stop, target, risk per
   share, reward:risk and flat-by.
4. Hand the saved plan to india-timemachine to replay it before risking
   money, and to a sizing step to turn risk per share into a quantity.

This tool never places orders and never talks to a broker. Placing the
trade, and actually honouring the stop, stays with the user.
