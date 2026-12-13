# The India Day Trader skill

11 Claude skills for day trading Indian stocks (NSE/BSE): scan charts for
setups, track news and big-money deals, time every entry and exit, and
replay every outcome before you risk a rupee.

Free, MIT, no signup, no API key. The tools are plain Python (3.8+,
standard library only, nothing to pip install) that read free public data:
Yahoo Finance charts and headlines, and NSE's public large-deal and
FII/DII snapshots where they respond.

One scans Nifty 50 charts for setups. Another tracks breaking news on
every stock you watch. One watches a setup bar by bar and tells you the
moment to get in, and another sets your stop and your target before you
do. And the craziest one is the Time Machine: before you risk a rupee, it
replays the rest of the session 10,000 times from the stock's own recent
5-minute bars, plus every past day the same setup fired, and tells you the
honest odds.

And no trade goes through until you say yes. Nothing in this pack can
place an order. The broker skill only renders a ticket; you place the
order yourself in your own broker app (5paisa, Zerodha, Groww, anyone).

> **Credit where it is due:** this is an India-market adaptation inspired
> by [Jake Schincariol's day-trader-skill](https://github.com/Jakeschincariol/day-trader-skill)
> (MIT). The method and the eleven-skill shape are his; the code here is
> written fresh for NSE/BSE, IST hours, rupee charges and Indian data
> sources. If you trade US stocks, use his original.

## Install

Copy the skill folders into your skills directory:

```bash
git clone https://github.com/aashish2202/india-stock-day-trading-skills.git
mkdir -p ~/.claude/skills
cp -r india-stock-day-trading-skills/india-* ~/.claude/skills/
```

Project-local instead of global: copy the same folders into your repo's
`.claude/skills/`. No Claude Code at all? Paste any single `SKILL.md` at
the top of a chat and it runs as a mode. You lose the Python tools, but
the method works.

The tools need Python 3.8 or newer. Nothing to pip install, no API keys.

## The eleven

| command | job | what it does |
| --- | --- | --- |
| `/india-scanner` | Chart Scanner | Scans Nifty 50 (or your list) for setups: 20-day breakouts, reclaiming the 20-day average, oversold bounces, bull flags, opening-range breakouts. |
| `/india-news` | News Monitor | Tracks headlines on every stock you watch, tags what moves it, shows only what is new. |
| `/india-entry` | Entry Timer | Watches a setup bar by bar and tells you the moment to get in. |
| `/india-exit` | Exit Planner | Sets your stop and your target before you enter, so you know when to get out. |
| `/india-timemachine` | Time Machine | Replays every possible outcome of a trade before you risk a rupee: 10,000 simulated sessions plus every past time the setup fired. |
| `/india-risk` | Risk Manager | Checks every trade against your limits and stops anything over them. |
| `/india-budget` | Budget Manager | Sizes every position to your budget and max loss, with estimated Indian charges (intraday, or delivery with `--delivery`) and the breakeven move. |
| `/india-broker` | Order Ticket | Renders the order as a plain ticket and records your yes word for word. Never talks to a broker; you place the order yourself. |
| `/india-alerts` | Price Alerts | Rings when a price, a stop, a target or the opening bell hits. |
| `/india-analyst` | Results Analyst | Reads quarterly results and key stats and sums up what changed. |
| `/india-bigmoney` | Big Money Tracker | Bulk and block deals, promoter moves, FII/DII flows in the names you watch. |

## How a day flows

Everything lands in a `trader-in/` folder in your working directory, and
each skill reads what the last one wrote:

1. Before the open: `/india-scanner daily` writes `trader-in/watchlist.json`.
2. `/india-news` and `/india-bigmoney` check those names for headlines,
   results, deals and flows.
3. After 9:30 AM IST: `/india-scanner orb` or `/india-entry check RELIANCE`
   watches for the opening-range breakout.
4. On a trigger: `/india-exit` sets stop and target, writes
   `trader-in/plan.json`.
5. `/india-timemachine` replays the plan 10,000 times. Bad odds, no trade.
6. `/india-budget` sizes it, `/india-risk` checks it against your limits.
7. `/india-broker` shows the ticket. You say yes or no, then place the
   order yourself in your broker app, intraday product, with a stop-loss
   order attached.
8. `/india-alerts` watches the stop, the target and the 15:20 IST
   square-off line.

## India specifics

- **Hours:** NSE/BSE 9:15-15:30 IST, Monday to Friday. Opening range is
  9:15-9:30 IST by default. Intraday positions square off in the
  afternoon, so the default flat-by time is **15:20 IST**.
- **Symbols:** plain NSE symbols (`RELIANCE`, `SBIN`, `BEL`); the tools
  add Yahoo's `.NS` suffix. Add `.BO` yourself for BSE.
- **Tick size:** Rs 0.05. Stops round down to the tick.
- **Charges are real money:** the budget skill estimates brokerage, STT
  (0.025% sell side intraday; 0.1% both sides with `--delivery`), NSE
  transaction charge, SEBI fee, stamp duty and GST, and tells you the
  breakeven move before you enter. Estimates only; your contract note
  is the truth.
- **Circuit limits:** Indian stocks have price bands. A stop beyond the
  band may never fill; the risk skill warns when a stop looks unrealistic.
- **Data honesty:** Yahoo data is free and can lag. NSE's public deal and
  FII/DII endpoints are unofficial and sometimes refuse; the tools say so
  and fall back to headline scanning instead of inventing numbers. The
  built-in Nifty 50 list and holiday list are approximate and need a
  periodic refresh against NSE sources.

## Safety

- Nothing here places, modifies or cancels an order. There is no broker
  connection and no credential handling anywhere in this pack.
- Every trade needs three gates: the risk check passes today, you say an
  explicit yes to that one order, and you place it yourself in your
  broker app.
- Most day traders lose money. A scanner hit is a chart matching a rule,
  not a prediction. A stop is a plan, not a guarantee; gaps and circuit
  limits can fill past it. The Time Machine is a simulation from recent
  bars, not a forecast.

This is not financial advice and not a SEBI-registered research service.
It is a set of calculators and checklists. Your money, your decision.

## Tests

```bash
python3 -m unittest discover tests
```

Unit tests cover the pure functions (RSI, charge estimates, tick
rounding, staleness warnings, verdict wording). The live tools were
each run against real NSE symbols (RELIANCE, TCS, SBIN, BEL) during
development, including weekend market-closed handling.

## Changelog

- **v1.1 (13 Dec 2026)** - fixes from a live dry run on NBCC/IOB:
  analyst warns loudly when Yahoo quarterly data is stale, gappy, or
  missing net income; timemachine verdict leads with the neither
  outcome when most replays resolve neither way, with full odds;
  scanner prints a non-hit diagnostics table and names
  liquidity-filtered symbols; exit planner notes tick rounding and
  defaults manual plans to `manual-plan` setup; budget gains
  `--delivery` charges; scanner/entry exit 0 on no-hit and
  market-closed (normal outcomes).

## License

MIT. Original day-trader-skill copyright Jake Schincariol; India
adaptation copyright Ansh. See
[LICENSE](LICENSE).
