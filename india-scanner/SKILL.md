---
name: india-scanner
description: >-
  India Chart Scanner. Scans NSE stocks for simple setups on free Yahoo data:
  a daily scan of closes (20-day closing-high breakout, reclaim of the 20-day
  average, oversold RSI, oversold bounce, bull-flag proxy) over the built-in
  Nifty 50 or your own symbol list, and an intraday opening-range breakout
  scan on 5-minute bars (9:15-9:30 IST range). Writes trader-in/watchlist.json
  for the rest of the pack. All times IST, prices in Rs. Use when the user
  says "scan the market", "scan Nifty", "find me setups", "what is breaking
  out", "opening range breakouts", "oversold stocks", "build my watchlist",
  "what should I look at today", or at the start of an NSE trading day.
argument-hint: "[daily | orb] [--symbols RELIANCE,TCS] [--limit N]"
---

# india-scanner

The scanner reads charts and lists the ones that match a rule. That is all it
does. A scan is a list of charts that match a rule, not a list of stocks to
buy. Most day traders lose money, and a setup is not a prediction; the
scanner does not change that. It only saves you from flipping through charts
by hand before the NSE open.

`${CLAUDE_SKILL_DIR}` below is this skill's folder (where this SKILL.md lives).
Python 3.8+ standard library only, no API keys. Data is the free Yahoo
Finance chart API (unofficial, can lag). Symbols are plain NSE symbols like
RELIANCE or SBIN; the script appends `.NS` for Yahoo. A symbol with a dot
suffix passes through unchanged, so `RELIANCE.BO` scans the BSE listing.

```bash
python3 "${CLAUDE_SKILL_DIR}/scan.py" daily                              # Nifty 50, before the open
python3 "${CLAUDE_SKILL_DIR}/scan.py" daily --symbols RELIANCE,TCS,SBIN,BEL
python3 "${CLAUDE_SKILL_DIR}/scan.py" daily --limit 20 --min-price 50 --min-volume 500000
python3 "${CLAUDE_SKILL_DIR}/scan.py" orb                                # after 9:30 IST
python3 "${CLAUDE_SKILL_DIR}/scan.py" orb --symbols RELIANCE,SBIN --or-minutes 15
```

Flags: `--symbols A,B,C`, `--limit N`, `--min-price` (Rs, default 20),
`--min-volume` (default 100000), `--or-minutes` (orb only, default 15),
`--no-write`, `--json`. Exit code 0 for a completed scan, hits or not
(no hits / no ORB triggers is normal); nonzero only for real errors (bad
arguments, or every symbol failing to fetch).

## What it reads and writes

| file | what |
| --- | --- |
| Yahoo chart API | `range=3mo&interval=1d` for daily, `range=5d&interval=5m` for orb |
| `trader-in/watchlist.json` | written by both modes in the current working directory: `mode`, `as_of_ist`, `scanned`, `failed`, `hits[]` with `symbol`, `setup`, `price`, `date` plus setup stats |

## The daily scan (before the open, or after the close)

About 3 months of daily bars per symbol, fetched one at a time with a small
polite pause. A symbol that fails is counted, named, and skipped; it never
crashes the scan. Liquidity filter first: last price at least `--min-price`
and 20-day average volume at least `--min-volume`. Setups are judged on
daily closes:

| setup | the rule on closes |
| --- | --- |
| `breakout_20d` | last close above every one of the 20 closes before it |
| `reclaim_ma20` | previous close below its 20-day average, last close above its 20-day average |
| `oversold` | RSI(14, Wilder) below 30 |
| `oversold_bounce` | RSI was below 30 yesterday and is back at 30 or above, or the stock closed up today while still oversold |
| `bull_flag` | proxy: a 5-close rise of at least 8% (the pole), then a tight 3-5 close pullback inside a 4% band, last close holding at least 94% of the pole top and above the 20-day average |

Hits print grouped by setup with price, date, RSI, 20-day average and average
volume. Non-hit symbols get a diagnostics table (price, RSI14, % vs the
20-day average, last volume vs the 20-day average), and liquidity-filtered
symbols are named with their reason, e.g. `filtered: MASFIN 20d avg volume
75,209 below floor 100,000`. The default universe is a built-in Nifty 50
list; index membership changes a few times a year, so treat it as approximate and pass `--symbols`
when you need an exact list.

## The opening-range scan (during the session)

NSE hours are 9:15-15:30 IST, Monday to Friday. The opening range is the
first `--or-minutes` (default 15, so 9:15-9:30). A hit is the first completed
5-minute bar after the range that CLOSES above the range high; the report
gives the trigger time (that bar's close time, IST) and price. A bar still
forming never counts, and a wick above the high is not a hit.

On a weekend, a holiday, or outside market hours, the scan says the market
is closed, states the next open, and scans the last available session
instead, with every hit labelled "last session" so it cannot be mistaken
for a live signal. The holiday list built in is a few well-known 2026
fixed-date holidays only and is approximate; confirm against the official
NSE holiday circular.

## Steps

1. Before the open (or the evening before): `scan.py daily`. Tell the user
   the counts (scanned, failed, filtered, hits) and the top few by setup.
2. After 9:30 IST: `scan.py orb` on the full list or on the morning
   watchlist symbols. Say which session the hits belong to.
3. The user picks a chart. Hand it on to the news check and then
   india-entry. Never pick for them.

## Rules

- Say what was scanned: how many symbols, how many charts came back, how
  many failed, and the date of the data.
- Say "matched a rule", never "a buy", "a winner" or "a good trade".
- Prices are in Rs; the NSE tick size is Rs 0.05. Times are IST.
- A hit goes stale as price moves. Re-run before acting on it.
- Yahoo data is free and unofficial and can lag. Never call it real time.

## What it never does

It never places, sizes or checks an order, never says which stock to buy,
and never promises that a setup works. Education and tooling, not financial
advice.
