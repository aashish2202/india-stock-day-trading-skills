---
name: india-timemachine
description: >-
  Time Machine for NSE intraday longs (India, INR, IST). Replays a plan
  (entry, stop, target, entry time, flat-by) against the stock's own
  5-minute bars from the last ~60 sessions via the Yahoo Finance chart
  API. Monte Carlo: 10,000 rest-of-session paths stitched from real bars
  at a similar time of day, reporting target-first, stop-first and
  neither percentages, green percentage, median end price, 90% range and
  average R. History: re-runs the same rule (15-minute opening-range
  breakout, same stop percent and target multiple) on each past session.
  Ends with one honest verdict line against the breakeven hit rate for
  the R multiple. Reads trader-in/plan.json from india-exit, or direct
  flags. Long side only, never places orders. Use when the user says
  "replay this trade", "what are the odds", "backtest this plan", "will
  the target hit before the stop", "time machine", or after india-exit
  writes a plan, before risking money.
argument-hint: "[--symbol RELIANCE --entry X --stop Y --target Z --entry-time 10:15] [--date YYYY-MM-DD] [--seed 19]"
---

# india-timemachine

Before money goes in, ask the stock's own recent past two questions.
First, if the rest of today behaved like random slices of the last ~60
sessions at the same time of day, how often would the target print
before the stop? Second, when this exact rule fired on past sessions,
what actually happened?

Honest risk line: most day traders lose money, and a good replay does
not change that. A stop is a plan, not a guarantee - a gap or a fast
market can fill past it. This is a simulation built from past bars, not
a prediction: it knows nothing about today's news, results or gaps.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md
lives). All times are IST (Asia/Kolkata). NSE cash session is
09:15-15:30 IST, flat-by defaults to 15:20 IST.

```bash
# From trader-in/plan.json (written by india-exit plan --write)
python3 "${CLAUDE_SKILL_DIR}/timemachine.py" run

# Straight from flags
python3 "${CLAUDE_SKILL_DIR}/timemachine.py" run --symbol RELIANCE --entry 1285 --stop 1272.10 --target 1310.80 --entry-time 10:15

# Replay as of a past date (only earlier sessions count as past)
python3 "${CLAUDE_SKILL_DIR}/timemachine.py" run --date 2026-12-10

# Different seed, more replays, JSON out
python3 "${CLAUDE_SKILL_DIR}/timemachine.py" run --seed 7 --sims 20000 --json
```

## What it reads and writes

State lives in `trader-in/` in the current working directory.

- Reads `trader-in/plan.json` if present: symbol, entry, stop, target,
  entry time, flat-by. Flags override file values. Entry time defaults
  to 09:30 IST (just after the opening range) if neither gives one.
- Reads the Yahoo Finance chart API: 5-minute bars, `range=60d`, for
  `{SYMBOL}.NS` (a plain symbol like RELIANCE gets `.NS` appended; a dot
  suffix passes through). Free and unofficial, no key, browser
  User-Agent. Bars are grouped into IST session dates.
- Writes nothing. The report goes to stdout (or JSON with `--json`).

## How the replay works

Monte Carlo, 10,000 replays by default, seed 19 by default so runs are
reproducible:

- The path runs from the entry time to flat-by in 5-minute steps.
- Each step draws one real bar from the stock's own bars within 2 bars
  of that time of day, across all past sessions, and applies it as
  ratios (high/open, low/open, close/open) to the running price. So the
  path keeps the stock's own intraday rhythm - the open is jumpier than
  lunch - without inventing volatility.
- A replay ends at the target, at the stop, or still open at square-off.
  If one drawn bar touches both levels, the stop counts first: inside a
  5-minute bar the order is unknowable, so the count stays conservative.
- Reported: target-first %, stop-first %, neither %, green % (target
  first, or above entry at square-off), median end price, 90% range
  (5th to 95th percentile), average R before brokerage, taxes and
  slippage. Real costs pull every number down.

History check:

- On each past session, the 15-minute opening range is 09:15-09:30 IST.
  The rule fires when a later bar trades above the range high before
  flat-by; entry is taken at the range high, with the same stop percent
  and target multiple as the plan. Levels are checked from the next bar
  onward, so the breakout bar cannot both enter and exit.
- Reported: sessions checked, fires, target/stop/neither counts, and
  average R. A rule that rarely fires, or fires and mostly stops out,
  is telling you something.

Verdict: one line with the full math - target-first %, stop-first %,
neither %, and the conditional target-vs-stop share among resolved
replays only, against the breakeven hit rate for the reward:risk (for
2R, breakeven is 33.3%). When neither dominates (>70% of replays), the
verdict leads with that - most replays resolve neither way by close
and the target/stop odds are small - instead of calling the plan
strongly toward stop from the resolved minority alone; judge it then
mainly on the neither outcome and average R. Otherwise it reads
strongly toward stop, toward stop, roughly fair, toward target, or
strongly toward target. Treat "roughly fair" as what it is: after
costs, fair is losing.

## When it cannot run

It says so plainly and stops, instead of guessing: no plan and no flags,
stop at or above entry, target at or below entry, times outside the
session, Yahoo unreachable or symbol unknown, or fewer than 10 usable
sessions of bars (long market closure, new listing, wrong symbol).
Market closed today is fine - the replay uses past sessions, which is
the point of planning the night before.

## Steps

1. Get a plan first: india-exit `plan --write`, or pass all four flags.
2. Run `timemachine.py run` and read back target-first, stop-first,
   green, average R, the history line and the verdict, exactly as
   printed. Do not soften bad numbers.
3. If the verdict is toward stop, the honest options are a wider target
   multiple, a different stop, a different setup, or no trade. Re-running
   with tweaked levels until it looks good is curve-fitting, not edge.

This tool never places orders and never talks to a broker.
