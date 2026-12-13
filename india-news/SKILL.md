---
name: india-news
description: >-
  India News Monitor for NSE stocks. Yahoo Finance headlines per ticker
  (RELIANCE, TCS, SBIN, BEL style symbols, .NS appended automatically),
  last price vs previous close in INR, headlines newest first in IST,
  tagged results/earnings, order-win, regulatory/SEBI, promoter,
  bulk/block deal, rating, macro, dividend and split/bonus. Shows only
  what is new since the last check and never repeats an item. Use when
  the user says "any news on RELIANCE", "why is SBIN moving", "news on
  my watchlist", "morning briefing", "pre-market news", "did anything
  break", or after the scanner finds setups.
argument-hint: "[tickers]"
---

# india-news

A chart can look perfect and still gap on a results date, a SEBI order
or a big order win. Before a setup becomes a trade, this skill reads
the headline feed for every watchlist name and tells you only what is
new, with the move vs yesterday's close sitting next to it.

Risk, plainly: most day traders lose money, and headlines are leads,
not facts. Open the story, check the source, and never trade on a
headline alone.

Tool in this folder (Python 3.8+ standard library only, no API keys):

```bash
python3 "${CLAUDE_SKILL_DIR}/news.py" --tickers RELIANCE TCS
python3 "${CLAUDE_SKILL_DIR}/news.py" --tickers RELIANCE SBIN --hours 72
python3 "${CLAUDE_SKILL_DIR}/news.py"                    # watchlist default
python3 "${CLAUDE_SKILL_DIR}/news.py" --all --json       # everything, JSON
```

- `--tickers` takes plain NSE symbols; `.NS` is appended for Yahoo.
  A symbol that already has a dot suffix (for example `RELIANCE.BO`)
  passes through unchanged.
- Without `--tickers`, symbols come from `trader-in/watchlist.json`
  in the current working directory (a list of symbols, a list of
  objects with a `symbol` key, or an object with a `symbols` list).
- `--hours N` sets the look-back window (default 24).
- `--all` shows items already shown in earlier runs. Without it, an
  item is shown exactly once, ever, until its state entry ages out
  after 30 days.

## What it reads and writes

| file / feed | what |
| --- | --- |
| `--tickers`, else `trader-in/watchlist.json` | symbols to check |
| Yahoo Finance headline RSS | `https://feeds.finance.yahoo.com/rss/2.0/headline?s=RELIANCE.NS&region=IN&lang=en-IN` |
| Yahoo Finance chart endpoint | `https://query2.finance.yahoo.com/v8/finance/chart/RELIANCE.NS` - last price vs previous close (unofficial, can lag) |
| `trader-in/state/news.json` | hashes of headlines already shown, pruned after 30 days |

State folder `trader-in/` is created on demand in the current working
directory. All times are IST (Asia/Kolkata), all prices INR.

## Tags

Each headline is tagged by keyword, and can carry several tags:
results/earnings, order-win, regulatory/SEBI, promoter, bulk/block
deal, rating, macro, dividend, split/bonus. Tags are a sorting aid,
not a verdict - a "rating" tag only means a brokerage word appeared.

## Rules for the agent using this skill

- Headlines are leads, not facts. Before telling the user something
  happened, open the story and read it. Quote the source, link it.
  Never summarise a story you could not read; say so.
- Say what it touches: ticker, tag, time in IST, and the move vs
  previous close in the same breath.
- A big move with no headline is worth saying out loud too.
- No predictions. Report what was published and how far the price is
  from yesterday's close. Never say what the stock will do next.
- If a results date, regulatory action or corporate action falls
  inside the planned trade, say so before entry - an overnight gap
  can jump straight past any stop.

## Data limits, honestly

- Yahoo's per-symbol RSS is free and keyless but uneven: some large
  names return few or zero items on a given day, and items can be
  days old or only loosely about the company. An empty feed means
  "Yahoo returned nothing", not "nothing happened". For filings and
  announcements, the source of truth is the NSE / BSE announcements
  pages for the company.
- The chart endpoint is unofficial and can lag or break. The broker
  terminal price is the one that fills an order.
- One request per feed per ticker, with a short pause between
  tickers. If the RSS fails for one symbol, that symbol reports an
  error line and the rest of the run continues.

## What it never does

- Never invents or embellishes a story, a quote or a number.
- Never trades on news, and never tells the user to buy or sell
  because of a headline.
- Never repeats an item across runs (that is the state file's job).

## Safety

Education and tooling, not financial advice. This skill only reads
and reports; it places no orders.
