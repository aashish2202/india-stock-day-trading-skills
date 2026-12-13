---
name: india-bigmoney
description: >-
  India Big Money tracker, the NSE replacement for a US Congress-trade
  tracker. Watches watchlist names for bulk deals, block deals and
  short deals from the NSE large-deal snapshot, daily FII/DII
  cash-market totals, and headline mentions of promoter buying,
  promoter selling, promoter pledge, stake changes, QIP/preferential
  issues and buybacks. Shows only what is new since the last check.
  Use when the user says "where is big money going", "any bulk deals
  in my stocks", "promoter buying or selling", "FII DII today",
  "who bought RELIANCE", or before entering a name that just moved on
  heavy volume.
argument-hint: "[tickers]"
---

# india-bigmoney

In the US version of this pack, the tell was politicians' disclosed
trades. In India the equivalent public tells are exchange-disclosed
bulk and block deals, promoter buying/selling/pledge disclosures, and
the daily FII/DII cash-market totals. This skill watches those for
your watchlist names and reports only what is new.

Risk, plainly: most day traders lose money, and headlines are leads,
not facts. A bulk deal print is yesterday's information by the time
you read it; chasing it late is a common way to provide exit liquidity
to the very big money you are tracking.

Tool in this folder (Python 3.8+ standard library only, no API keys):

```bash
python3 "${CLAUDE_SKILL_DIR}/deals.py" --tickers RELIANCE TCS
python3 "${CLAUDE_SKILL_DIR}/deals.py" --tickers RELIANCE TCS --hours 168
python3 "${CLAUDE_SKILL_DIR}/deals.py"                   # watchlist default
python3 "${CLAUDE_SKILL_DIR}/deals.py" --all --json
python3 "${CLAUDE_SKILL_DIR}/deals.py" --no-nse          # headline scan only
```

- `--tickers` takes plain NSE symbols (RELIANCE, TCS, SBIN, BEL).
  Without it, symbols come from `trader-in/watchlist.json` in the
  current working directory.
- `--hours N` sets the look-back window (default 24). The NSE
  snapshot is latest-trading-day only, so a wider window mainly
  widens the headline scan.
- `--all` shows items already shown in earlier runs. Without it, an
  item is shown once; state entries age out after 30 days.

## What it reads and writes

| file / feed | what |
| --- | --- |
| `--tickers`, else `trader-in/watchlist.json` | symbols to watch |
| NSE large-deal snapshot | `https://www.nseindia.com/api/snapshot-capital-market-largedeal` - bulk, block and short deals, latest trading day, with client name, quantity and weighted average price |
| NSE FII/DII totals | `https://www.nseindia.com/api/fiidiiTradeReact` - daily FII/FPI and DII buy, sell and net, Rs crore |
| Yahoo Finance headline RSS | per ticker, keyword-scanned for promoter, pledge, stake, FII/DII, QIP and deal mentions |
| `trader-in/state/bigmoney.json` | hashes of items already shown, pruned after 30 days |

State folder `trader-in/` is created on demand in the current working
directory. All times IST (Asia/Kolkata), all money INR (deal value is
shown in Rs crore).

## Data limits, honestly

Read this before quoting any output:

- The NSE endpoints are public but unofficial and undocumented. They
  were tested from the build machine on 13 Dec 2026: the large-deal
  snapshot and the FII/DII endpoint returned real data (latest
  trading day 11 Dec 2026), while the NSE home page and quote
  endpoint answered 403 to the same client. NSE can block, throttle
  or reshape these endpoints at any time, and from some networks or
  geographies they may never answer. When they fail, the tool says so
  in its output and falls back to headline scanning only.
- There is no free official bulk-deal feed wired in beyond that
  snapshot, and the snapshot carries only the latest trading day -
  no history, no date-range query. A deal from three days ago will
  not appear. For history, use the bulk/block deal archives on
  nseindia.com and bseindia.com directly.
- Promoter buying/selling/pledge and stake changes are NOT in the
  snapshot. They reach this tool only as headline mentions, which
  are leads to verify against the company's NSE/BSE disclosures
  (SAST / PIT filings), never facts.
- Headline scanning has false positives (a story mentioning "FII"
  in passing) and false negatives (Yahoo's per-symbol feed is
  uneven and sometimes empty). No hit means "nothing found in these
  feeds", not "big money did nothing".
- Bulk/block deal client names are as disclosed to the exchange.
  A known fund name on the buy side is information, not a signal;
  the same fund may be hedging, rebalancing or exiting elsewhere.

## Rules for the agent using this skill

- Report the deal as printed: date, symbol, buy/sell, quantity,
  weighted average price, value in Rs crore, client name. Do not
  infer intent beyond what is printed.
- Separate exchange-printed deals from headline mentions, and label
  headline items as unverified leads with their link.
- FII/DII net figures are market-wide cash totals for one day.
  One day's net selling is weather, not climate; do not turn it
  into a market call.
- No predictions, no "smart money is buying so price will rise".

## What it never does

- Never invents a deal, a client name or a number.
- Never presents a headline mention as a confirmed disclosure.
- Never repeats an item across runs.

## Safety

Education and tooling, not financial advice. This skill only reads
and reports; it places no orders.
