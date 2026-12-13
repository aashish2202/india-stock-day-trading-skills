#!/usr/bin/env python3
"""Quarterly results summary for NSE/BSE stocks, India style (no SEC).

Primary source: Yahoo Finance quoteSummary (incomeStatementHistoryQuarterly
and friends). Yahoo gates that endpoint behind a cookie + crumb, so this
tool first warms up a cookie from https://fc.yahoo.com (a 404 there is
normal; it still sets the cookie), fetches a crumb, then calls
quoteSummary on query2, falling back to query1.

If fundamentals are unreachable for a symbol, it falls back to the Yahoo
chart API (which needs no crumb) and prints price-derived stats only,
with a clear note that results must be checked on NSE/BSE filings.
It never invents a financial number: fields Yahoo leaves empty (or fills
with a zero placeholder) are shown as n/a.

Standard library only, no API keys. All times IST, currency INR,
large money values in Rs crore (1 crore = 1e7 rupees).

Usage:
    python3 facts.py RELIANCE
    python3 facts.py TCS SBIN BEL
    python3 facts.py --json BEL
    python3 facts.py RELIANCE.NS TCS.BO   # dot suffix passes through
    python3 facts.py --save RELIANCE      # also writes trader-in/facts.json
"""

import argparse
import http.cookiejar
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo

    IST = ZoneInfo("Asia/Kolkata")
except Exception:  # pragma: no cover - very old / stripped Python
    IST = timezone(timedelta(hours=5, minutes=30), "IST")

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)
MODULES = (
    "incomeStatementHistoryQuarterly,incomeStatementHistory,earnings,"
    "defaultKeyStatistics,financialData,price,summaryDetail,"
    "calendarEvents,assetProfile"
)
CRORE = 1e7


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------

def normalize_symbol(raw):
    """Plain symbols are NSE: RELIANCE -> RELIANCE.NS.

    Anything already carrying a dot suffix (RELIANCE.NS, TCS.BO) or an
    index caret (^NSEI) passes through unchanged.
    """
    sym = raw.strip().upper()
    if not sym or "." in sym or sym.startswith("^"):
        return sym
    return sym + ".NS"


def raw_value(node, zero_is_missing=False):
    """Pull .raw out of a Yahoo {raw, fmt} node; None when absent.

    Yahoo pads some income-statement fields with raw=0 and fmt=None
    (e.g. grossProfit, ebit for Indian listings). That is a placeholder,
    not a real zero, so callers can ask to treat it as missing.
    """
    if not isinstance(node, dict) or "raw" not in node:
        return None
    value = node["raw"]
    if value is None:
        return None
    if zero_is_missing and value == 0 and node.get("fmt") is None:
        return None
    return value


def indian_group(number):
    """Format an integer with Indian digit grouping: 330601 -> 3,30,601."""
    sign = "-" if number < 0 else ""
    digits = str(abs(int(round(number))))
    if len(digits) <= 3:
        return sign + digits
    head, tail = digits[:-3], digits[-3:]
    parts = []
    while len(head) > 2:
        parts.insert(0, head[-2:])
        head = head[:-2]
    if head:
        parts.insert(0, head)
    return sign + ",".join(parts + [tail])


def fmt_crore(rupees):
    if rupees is None:
        return "n/a"
    return "Rs %s cr" % indian_group(rupees / CRORE)


def fmt_pct(fraction, signed=True):
    if fraction is None:
        return "n/a"
    return ("%+.1f%%" if signed else "%.1f%%") % (fraction * 100.0)


def fmt_num(value, digits=2):
    if value is None:
        return "n/a"
    return "%.*f" % (digits, value)


def pct_change(new, old):
    if new is None or old in (None, 0):
        return None
    return (new - old) / abs(old)


def fiscal_label(end_date_str):
    """Quarter-end date -> Indian fiscal label, e.g. 2026-09-30 -> Q2 FY27.

    Indian FY runs April-March: Jun=Q1, Sep=Q2, Dec=Q3, Mar=Q4.
    Non-standard quarter ends get no label rather than a wrong one.
    """
    try:
        year, month, _day = (int(p) for p in end_date_str.split("-"))
    except Exception:
        return ""
    mapping = {6: (1, year + 1), 9: (2, year + 1), 12: (3, year + 1), 3: (4, year)}
    if month not in mapping:
        return ""
    quarter, fy_end_year = mapping[month]
    return "Q%d FY%02d" % (quarter, fy_end_year % 100)


def _as_date(value):
    """Coerce a date/datetime/'YYYY-MM-DD' string to a date, or None."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if hasattr(value, "year") and hasattr(value, "month"):
        return value  # already a date
    try:
        return datetime.strptime(str(value).strip(), "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return None


def staleness_warnings(quarters, today):
    """Loud warnings when Yahoo's quarterly table cannot be trusted as
    current. Pure helper (no I/O) so it is unit-testable.

    quarters: list of dicts as built by parse_quarters (newest first,
    each with 'period_end' as 'YYYY-MM-DD' or None and
    'net_income_inr' as a number or None).
    today: a date, datetime, or 'YYYY-MM-DD' string.

    Returns a list of strings, each starting with 'WARNING:'; empty when
    the table looks fresh and complete. Fires when:
      - the latest quarter ended more than ~9 months before today
        (Yahoo sometimes serves years-old quarters for a listing while
        key stats stay current - the table must not be read as the
        company's current results);
      - consecutive quarters are more than ~4 months apart (a quarter
        is missing from the sequence, so QoQ/TTM maths is broken);
      - net income is n/a for the latest quarter.
    """
    warnings = []
    today = _as_date(today)
    if not quarters:
        return ["WARNING: no quarterly results in the Yahoo payload at "
                "all - check the NSE/BSE results filing for current "
                "results."]
    dated = []
    for entry in quarters:
        end = _as_date(entry.get("period_end"))
        if end is not None:
            dated.append((end, entry))
    dated.sort(key=lambda pair: pair[0], reverse=True)  # newest first

    if not dated:
        warnings.append(
            "WARNING: quarterly rows carry no readable period-end dates, "
            "so their age cannot be checked - do not treat this table "
            "as current results; verify on the NSE/BSE filing.")
    elif today is not None:
        latest_end, _latest = dated[0]
        age_days = (today - latest_end).days
        if age_days > 270:  # ~9 months
            warnings.append(
                "WARNING: quarterly data is STALE - the latest quarter "
                "in this table ended %s, about %.1f months ago. This is "
                "likely a Yahoo data gap for this listing, not the "
                "company's current results: do NOT use this table (or "
                "the TTM totals derived from it) for current results. "
                "Key stats below may still be current, but check the "
                "latest results on the NSE/BSE filing."
                % (latest_end.isoformat(), age_days / 30.44))

    for (newer_end, _newer), (older_end, _older) in zip(dated, dated[1:]):
        gap_days = (newer_end - older_end).days
        if gap_days > 122:  # ~4 months; a normal quarter step is ~90
            warnings.append(
                "WARNING: a quarter appears to be MISSING between %s "
                "and %s (gap of %d days, about %.1f months, where one "
                "quarter step should be about 3 months). QoQ changes "
                "and TTM totals across that gap are not what they "
                "look like - verify the sequence on the NSE/BSE filing."
                % (older_end.isoformat(), newer_end.isoformat(),
                   gap_days, gap_days / 30.44))

    latest_entry = dated[0][1] if dated else quarters[0]
    if latest_entry.get("net_income_inr") is None:
        warnings.append(
            "WARNING: net income is n/a for the latest quarter (%s) - "
            "Yahoo left it empty for this listing, so the latest "
            "profit, net margin and TTM net income cannot be read "
            "from this table; check the NSE/BSE results filing."
            % (latest_entry.get("period_end") or "period end unknown"))
    return warnings


def ist_now():
    return datetime.now(IST).strftime("%Y-%m-%d %H:%M IST")


def ist_from_epoch(epoch):
    if not epoch:
        return None
    return datetime.fromtimestamp(epoch, IST).strftime("%Y-%m-%d %H:%M IST")


# --------------------------------------------------------------------------
# Yahoo session (cookie + crumb), shared across symbols in one run
# --------------------------------------------------------------------------

class YahooSession:
    def __init__(self, timeout=20):
        self.timeout = timeout
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar)
        )
        self.crumb = None
        self.crumb_host = None
        self.last_status = {}  # url-ish label -> HTTP status / error text

    def _get(self, url, label):
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "application/json,text/plain,*/*",
                "Accept-Language": "en-IN,en;q=0.9",
            },
        )
        try:
            with self.opener.open(req, timeout=self.timeout) as resp:
                body = resp.read()
                self.last_status[label] = resp.status
                return resp.status, body
        except urllib.error.HTTPError as exc:
            body = exc.read()
            self.last_status[label] = exc.code
            return exc.code, body
        except Exception as exc:  # DNS, TLS, timeout, reset, ...
            self.last_status[label] = "error: %s" % exc
            return None, b""

    def ensure_crumb(self, force=False):
        if self.crumb and not force:
            return True
        # fc.yahoo.com answers 404 but sets the A3 cookie the crumb
        # endpoint wants. finance.yahoo.com itself often just drops
        # non-browser connections, so do not rely on it.
        self._get("https://fc.yahoo.com", "cookie warm-up (fc.yahoo.com)")
        for host in ("query2", "query1"):
            status, body = self._get(
                "https://%s.finance.yahoo.com/v1/test/getcrumb" % host,
                "getcrumb (%s)" % host,
            )
            if status == 200 and body.strip():
                self.crumb = body.decode("utf-8", "ignore").strip()
                self.crumb_host = host
                return True
        self.crumb = None
        return False

    def quote_summary(self, symbol):
        """Return (result_dict_or_None, error_message_or_None)."""
        if not self.ensure_crumb():
            return None, "could not obtain Yahoo cookie/crumb (%s)" % self.last_status
        hosts = [self.crumb_host] + [h for h in ("query2", "query1")
                                     if h != self.crumb_host]
        last_error = None
        for attempt in range(2):  # second pass refreshes a stale crumb
            for host in hosts:
                url = (
                    "https://%s.finance.yahoo.com/v10/finance/quoteSummary/%s"
                    "?modules=%s&crumb=%s"
                    % (host, urllib.parse.quote(symbol), MODULES,
                       urllib.parse.quote(self.crumb))
                )
                status, body = self._get(url, "quoteSummary (%s)" % host)
                if status == 200:
                    try:
                        payload = json.loads(body.decode("utf-8", "ignore"))
                        result = payload["quoteSummary"]["result"]
                        if result:
                            return result[0], None
                        last_error = "quoteSummary returned no result"
                    except Exception as exc:
                        last_error = "unreadable quoteSummary reply: %s" % exc
                else:
                    last_error = "quoteSummary HTTP %s on %s" % (status, host)
                    if status == 401:
                        break  # stale crumb; refresh and retry
            if attempt == 0 and not self.ensure_crumb(force=True):
                break
        return None, last_error or "quoteSummary unavailable"

    def chart(self, symbol, range_="2y", interval="1d"):
        """Chart API: no crumb needed. Returns (result_or_None, error)."""
        last_error = None
        for host in ("query1", "query2"):
            url = (
                "https://%s.finance.yahoo.com/v8/finance/chart/%s"
                "?range=%s&interval=%s"
                % (host, urllib.parse.quote(symbol), range_, interval)
            )
            status, body = self._get(url, "chart (%s)" % host)
            if status == 200:
                try:
                    payload = json.loads(body.decode("utf-8", "ignore"))
                    result = payload["chart"]["result"]
                    if result:
                        return result[0], None
                    err = payload["chart"].get("error") or {}
                    last_error = err.get("description") or "chart returned no data"
                except Exception as exc:
                    last_error = "unreadable chart reply: %s" % exc
            else:
                last_error = "chart HTTP %s on %s" % (status, host)
        return None, last_error or "chart unavailable"


# --------------------------------------------------------------------------
# Fundamentals parsing
# --------------------------------------------------------------------------

def parse_quarters(result, limit):
    history = (
        (result.get("incomeStatementHistoryQuarterly") or {})
        .get("incomeStatementHistory") or []
    )
    # EPS actuals live in the earnings module, keyed by period end.
    eps_by_period = {}
    earnings = result.get("earnings") or {}
    for row in (earnings.get("earningsChart") or {}).get("quarterly") or []:
        period = (row.get("periodEndDate") or {}).get("fmt")
        if period:
            eps_by_period[period] = {
                "eps_actual": raw_value(row.get("actual")),
                "eps_estimate": raw_value(row.get("estimate")),
                "reported_date": (row.get("reportedDate") or {}).get("fmt"),
            }

    quarters = []
    for row in history:  # Yahoo sends newest first; keep that order
        end = (row.get("endDate") or {}).get("fmt")
        revenue = raw_value(row.get("totalRevenue"), zero_is_missing=True)
        operating = raw_value(row.get("operatingIncome"), zero_is_missing=True)
        if operating is None:
            operating = raw_value(row.get("ebit"), zero_is_missing=True)
        net = raw_value(row.get("netIncome"), zero_is_missing=True)
        entry = {
            "period_end": end,
            "fiscal_label": fiscal_label(end) if end else "",
            "revenue_inr": revenue,
            "operating_income_inr": operating,
            "net_income_inr": net,
            "net_margin": (net / revenue) if (net is not None and revenue) else None,
            "operating_margin": (
                operating / revenue if (operating is not None and revenue) else None
            ),
        }
        entry.update(eps_by_period.get(end, {
            "eps_actual": None, "eps_estimate": None, "reported_date": None,
        }))
        quarters.append(entry)

    # YoY needs the same quarter a year earlier, i.e. 4 rows further back.
    # Yahoo usually returns only 4 quarters for Indian listings, in which
    # case YoY is honestly n/a here (see Yahoo's own growth fields below).
    for idx, entry in enumerate(quarters):
        prior = quarters[idx + 4] if idx + 4 < len(quarters) else None
        entry["revenue_yoy"] = (
            pct_change(entry["revenue_inr"], prior["revenue_inr"]) if prior else None
        )
        entry["net_income_yoy"] = (
            pct_change(entry["net_income_inr"], prior["net_income_inr"])
            if prior else None
        )
        older = quarters[idx + 1] if idx + 1 < len(quarters) else None
        entry["revenue_qoq"] = (
            pct_change(entry["revenue_inr"], older["revenue_inr"]) if older else None
        )
        entry["net_income_qoq"] = (
            pct_change(entry["net_income_inr"], older["net_income_inr"])
            if older else None
        )
    return quarters[:limit] if limit else quarters, len(quarters)


def parse_annual(result):
    history = (
        (result.get("incomeStatementHistory") or {})
        .get("incomeStatementHistory") or []
    )
    years = []
    for row in history:
        years.append({
            "period_end": (row.get("endDate") or {}).get("fmt"),
            "revenue_inr": raw_value(row.get("totalRevenue"), zero_is_missing=True),
            "net_income_inr": raw_value(row.get("netIncome"), zero_is_missing=True),
        })
    return years


def ttm(quarters_all_count, quarters):
    """Trailing-twelve-month totals from the newest 4 quarters shown."""
    if len(quarters) < 4:
        return None
    last4 = quarters[:4]
    out = {"quarters": [q["period_end"] for q in last4]}
    for key in ("revenue_inr", "operating_income_inr", "net_income_inr"):
        values = [q[key] for q in last4]
        out[key] = sum(values) if all(v is not None for v in values) else None
    out["net_margin"] = (
        out["net_income_inr"] / out["revenue_inr"]
        if out["net_income_inr"] is not None and out["revenue_inr"] else None
    )
    return out


def parse_fundamentals(result, quarter_limit):
    price = result.get("price") or {}
    summary = result.get("summaryDetail") or {}
    stats = result.get("defaultKeyStatistics") or {}
    fin = result.get("financialData") or {}
    profile = result.get("assetProfile") or {}
    calendar = (result.get("calendarEvents") or {}).get("earnings") or {}

    quarters, quarters_available = parse_quarters(result, quarter_limit)
    annual = parse_annual(result)

    market_cap = raw_value(summary.get("marketCap"))
    if market_cap is None:
        market_cap = raw_value(price.get("marketCap"))

    next_dates = calendar.get("earningsDate") or []
    next_results = None
    if next_dates:
        next_results = {
            "date": next_dates[0].get("fmt"),
            "is_estimate": bool(calendar.get("isEarningsDateEstimate")),
            "source": "Yahoo calendarEvents",
        }

    return {
        "name": price.get("longName") or price.get("shortName"),
        "sector": profile.get("sector"),
        "industry": profile.get("industry"),
        "exchange": price.get("exchangeName"),
        "currency": price.get("currency") or summary.get("currency"),
        "last_price_inr": raw_value(price.get("regularMarketPrice")),
        "price_time_ist": ist_from_epoch(price.get("regularMarketTime")),
        "quarters": quarters,
        "warnings": staleness_warnings(quarters, datetime.now(IST).date()),
        "quarters_available_from_yahoo": quarters_available,
        "ttm": ttm(quarters_available, quarters),
        "annual": annual,
        "key_stats": {
            "market_cap_inr": market_cap,
            "enterprise_value_inr": raw_value(stats.get("enterpriseValue")),
            "trailing_pe": raw_value(summary.get("trailingPE")),
            "forward_pe": raw_value(summary.get("forwardPE"))
                          or raw_value(stats.get("forwardPE")),
            "price_to_book": raw_value(stats.get("priceToBook")),
            "dividend_yield": raw_value(summary.get("dividendYield")),
            "trailing_eps_inr": raw_value(stats.get("trailingEps")),
            "beta": raw_value(summary.get("beta")) or raw_value(stats.get("beta")),
            "fifty_two_week_high_inr": raw_value(summary.get("fiftyTwoWeekHigh")),
            "fifty_two_week_low_inr": raw_value(summary.get("fiftyTwoWeekLow")),
        },
        # Yahoo does not state the exact period for these in the payload;
        # they are Yahoo's reported growth/margin figures, labelled as such.
        "yahoo_reported": {
            "revenue_growth": raw_value(fin.get("revenueGrowth")),
            "earnings_growth": raw_value(fin.get("earningsGrowth")),
            "operating_margin": raw_value(fin.get("operatingMargins")),
            "profit_margin": raw_value(fin.get("profitMargins")),
            "return_on_equity": raw_value(fin.get("returnOnEquity")),
            "debt_to_equity_pct": raw_value(fin.get("debtToEquity")),
            "note": "financialData module; Yahoo does not state the period "
                    "in the payload (conventionally latest quarter YoY / TTM)",
        },
        "next_results": next_results,
    }


# --------------------------------------------------------------------------
# Chart fallback stats
# --------------------------------------------------------------------------

def sma(values, period):
    if len(values) < period:
        return None
    return sum(values[-period:]) / period


def rsi14(closes):
    if len(closes) < 15:
        return None
    gains, losses = [], []
    for i in range(1, len(closes)):
        change = closes[i] - closes[i - 1]
        gains.append(max(change, 0.0))
        losses.append(max(-change, 0.0))
    avg_gain = sum(gains[:14]) / 14.0
    avg_loss = sum(losses[:14]) / 14.0
    for i in range(14, len(gains)):  # Wilder smoothing
        avg_gain = (avg_gain * 13 + gains[i]) / 14.0
        avg_loss = (avg_loss * 13 + losses[i]) / 14.0
    if avg_loss == 0:
        return 100.0 if avg_gain > 0 else 50.0
    return 100.0 - 100.0 / (1.0 + avg_gain / avg_loss)


def atr14(highs, lows, closes):
    if len(closes) < 15:
        return None
    ranges = []
    for i in range(1, len(closes)):
        ranges.append(max(
            highs[i] - lows[i],
            abs(highs[i] - closes[i - 1]),
            abs(lows[i] - closes[i - 1]),
        ))
    atr = sum(ranges[:14]) / 14.0
    for value in ranges[14:]:  # Wilder smoothing
        atr = (atr * 13 + value) / 14.0
    return atr


def chart_stats(session, symbol):
    result, error = session.chart(symbol)
    if result is None:
        return None, error
    meta = result.get("meta") or {}
    quote = ((result.get("indicators") or {}).get("quote") or [{}])[0]
    stamps = result.get("timestamp") or []

    rows = []
    for i, stamp in enumerate(stamps):
        try:
            close = quote["close"][i]
            if close is None:
                continue
            rows.append({
                "date": datetime.fromtimestamp(stamp, IST).strftime("%Y-%m-%d"),
                "open": quote["open"][i],
                "high": quote["high"][i],
                "low": quote["low"][i],
                "close": close,
                "volume": quote["volume"][i],
            })
        except Exception:
            continue
    if not rows:
        return None, "chart reply had no usable bars"

    closes = [r["close"] for r in rows]
    highs = [r["high"] for r in rows if r["high"] is not None]
    lows = [r["low"] for r in rows if r["low"] is not None]
    volumes = [r["volume"] for r in rows if r["volume"] is not None]
    last = closes[-1]
    year_rows = rows[-252:]
    high_52w = meta.get("fiftyTwoWeekHigh") or max(r["high"] for r in year_rows
                                                    if r["high"] is not None)
    low_52w = meta.get("fiftyTwoWeekLow") or min(r["low"] for r in year_rows
                                                  if r["low"] is not None)
    vol_20 = sma(volumes, 20)
    vol_prior = (sum(volumes[-50:-20]) / 30.0) if len(volumes) >= 50 else None

    return {
        "name": meta.get("longName") or meta.get("shortName"),
        "exchange": meta.get("fullExchangeName") or meta.get("exchangeName"),
        "currency": meta.get("currency"),
        "last_close_inr": last,
        "last_bar_date": rows[-1]["date"],
        "bars_used": len(rows),
        "fifty_two_week_high_inr": high_52w,
        "fifty_two_week_low_inr": low_52w,
        "distance_from_52w_high": pct_change(last, high_52w),
        "distance_from_52w_low": pct_change(last, low_52w),
        "sma20_inr": sma(closes, 20),
        "sma50_inr": sma(closes, 50),
        "sma200_inr": sma(closes, 200),
        "rsi14": rsi14(closes),
        "atr14_inr": atr14(
            [r["high"] if r["high"] is not None else r["close"] for r in rows],
            [r["low"] if r["low"] is not None else r["close"] for r in rows],
            closes,
        ),
        "avg_volume_20d": vol_20,
        "avg_volume_prior_30d": vol_prior,
        "volume_trend_ratio": (vol_20 / vol_prior)
                              if vol_20 and vol_prior else None,
        "next_results": None,
    }, None


# --------------------------------------------------------------------------
# Per-symbol assembly
# --------------------------------------------------------------------------

def analyse(session, raw_symbol, quarter_limit, chart_only=False):
    symbol = normalize_symbol(raw_symbol)
    entry = {"input": raw_symbol, "symbol": symbol}

    if not chart_only:
        result, error = session.quote_summary(symbol)
        if result is not None:
            fundamentals = parse_fundamentals(result, quarter_limit)
            if fundamentals["quarters"]:
                entry.update({
                    "status": "ok",
                    "source": "Yahoo quoteSummary "
                              "(incomeStatementHistoryQuarterly etc.)",
                    "fundamentals": fundamentals,
                })
                return entry
            error = "quoteSummary replied but carried no quarterly results"
        entry["fundamentals_error"] = error
    else:
        entry["fundamentals_error"] = "skipped (--chart-only)"

    stats, chart_error = chart_stats(session, symbol)
    if stats is not None:
        entry.update({
            "status": "chart_fallback",
            "source": "Yahoo chart API (price data only)",
            "chart": stats,
        })
    else:
        entry.update({
            "status": "error",
            "error": "fundamentals: %s; chart: %s"
                     % (entry.get("fundamentals_error"), chart_error),
        })
    return entry


# --------------------------------------------------------------------------
# Text rendering
# --------------------------------------------------------------------------

def render_fundamentals(entry):
    f = entry["fundamentals"]
    lines = []
    title = entry["symbol"]
    if f.get("name"):
        title += " - " + f["name"]
    lines.append(title)
    meta_bits = [b for b in (f.get("exchange"), f.get("sector"),
                             f.get("industry")) if b]
    if meta_bits:
        lines.append("  " + " | ".join(meta_bits))
    if f.get("last_price_inr") is not None:
        lines.append("  Last price: Rs %s (%s, Yahoo price module)"
                     % (fmt_num(f["last_price_inr"]), f.get("price_time_ist") or "?"))
    nxt = f.get("next_results")
    if nxt:
        lines.append("  Next results: %s%s (Yahoo calendarEvents; confirm on "
                     "NSE/BSE board-meeting intimation)"
                     % (nxt["date"], " (estimate)" if nxt["is_estimate"] else ""))
    else:
        lines.append("  Next results: unknown (Yahoo calendarEvents gave no date)")

    warnings = f.get("warnings")
    if warnings is None:  # payload built before warnings existed
        warnings = staleness_warnings(f["quarters"],
                                      datetime.now(IST).date())
    for warning in warnings:
        lines.append(warning)

    lines.append("")
    lines.append("  Quarterly results (Yahoo incomeStatementHistoryQuarterly; "
                 "money in Rs crore):")
    header = ("  %-11s %-7s %16s %16s %16s %9s %10s %10s %9s"
              % ("Period end", "FY qtr", "Revenue", "Operating inc",
                 "Net income", "Net mgn", "Rev YoY", "Net YoY", "EPS Rs"))
    lines.append(header)
    lines.append("  " + "-" * (len(header) - 2))
    for q in f["quarters"]:
        lines.append(
            "  %-11s %-7s %16s %16s %16s %9s %10s %10s %9s"
            % (q["period_end"] or "?", q["fiscal_label"] or "-",
               indian_group(q["revenue_inr"] / CRORE)
               if q["revenue_inr"] is not None else "n/a",
               indian_group(q["operating_income_inr"] / CRORE)
               if q["operating_income_inr"] is not None else "n/a",
               indian_group(q["net_income_inr"] / CRORE)
               if q["net_income_inr"] is not None else "n/a",
               fmt_pct(q["net_margin"], signed=False),
               fmt_pct(q["revenue_yoy"]), fmt_pct(q["net_income_yoy"]),
               fmt_num(q["eps_actual"])))
    if any(q["revenue_yoy"] is None for q in f["quarters"]):
        lines.append("  YoY is n/a where Yahoo returned only %d quarter(s): "
                     "the same quarter a year earlier is not in the payload."
                     % f["quarters_available_from_yahoo"])
    if all(q["operating_income_inr"] is None for q in f["quarters"]):
        lines.append("  Operating income: n/a - Yahoo leaves this field empty "
                     "for this listing; do not read it as zero.")
    qoq = f["quarters"][0] if f["quarters"] else None
    if qoq and qoq["revenue_qoq"] is not None:
        lines.append("  Latest quarter vs previous quarter (seasonality "
                     "warning - QoQ is not YoY): revenue %s, net income %s."
                     % (fmt_pct(qoq["revenue_qoq"]),
                        fmt_pct(qoq["net_income_qoq"])))
        if abs(qoq["revenue_qoq"]) > 0.5:
            lines.append("  WARNING: that revenue swing is unusually large "
                         "for one quarter. Yahoo's aggregation for this "
                         "listing may mix bases or periods - check the "
                         "NSE/BSE filing before using these quarters.")

    t = f.get("ttm")
    if t:
        lines.append("")
        lines.append("  TTM (sum of quarters ending %s to %s): revenue %s, "
                     "net income %s, net margin %s."
                     % (t["quarters"][-1], t["quarters"][0],
                        fmt_crore(t["revenue_inr"]),
                        fmt_crore(t["net_income_inr"]),
                        fmt_pct(t["net_margin"], signed=False)))

    annual = f.get("annual") or []
    if len(annual) >= 2:
        cur, prev = annual[0], annual[1]
        lines.append("  Last full year (ended %s) vs year before (%s): "
                     "revenue %s (%s YoY), net income %s (%s YoY). "
                     "[Yahoo incomeStatementHistory]"
                     % (cur["period_end"], prev["period_end"],
                        fmt_crore(cur["revenue_inr"]),
                        fmt_pct(pct_change(cur["revenue_inr"],
                                           prev["revenue_inr"])),
                        fmt_crore(cur["net_income_inr"]),
                        fmt_pct(pct_change(cur["net_income_inr"],
                                           prev["net_income_inr"]))))

    yr = f["yahoo_reported"]
    lines.append("  Yahoo-reported (financialData; period not stated in "
                 "payload): revenue growth %s, earnings growth %s, "
                 "operating margin %s, profit margin %s, ROE %s."
                 % (fmt_pct(yr["revenue_growth"]), fmt_pct(yr["earnings_growth"]),
                    fmt_pct(yr["operating_margin"], signed=False),
                    fmt_pct(yr["profit_margin"], signed=False),
                    fmt_pct(yr["return_on_equity"], signed=False)))

    k = f["key_stats"]
    lines.append("  Key stats (Yahoo summaryDetail/defaultKeyStatistics): "
                 "market cap %s, trailing P/E %s, forward P/E %s, "
                 "price/book %s, dividend yield %s, trailing EPS Rs %s, "
                 "beta %s."
                 % (fmt_crore(k["market_cap_inr"]), fmt_num(k["trailing_pe"]),
                    fmt_num(k["forward_pe"]), fmt_num(k["price_to_book"]),
                    fmt_pct(k["dividend_yield"], signed=False),
                    fmt_num(k["trailing_eps_inr"]), fmt_num(k["beta"])))
    if k["fifty_two_week_high_inr"] is not None:
        lines.append("  52-week range: Rs %s - Rs %s."
                     % (fmt_num(k["fifty_two_week_low_inr"]),
                        fmt_num(k["fifty_two_week_high_inr"])))
    lines.append("  Note: Yahoo aggregates these numbers and does not say "
                 "standalone vs consolidated here. For banks/NBFCs "
                 "'revenue' is not comparable with non-financials. Verify "
                 "against the NSE/BSE results filing before trading on it.")
    return "\n".join(lines)


def render_chart_fallback(entry):
    c = entry["chart"]
    lines = []
    title = entry["symbol"]
    if c.get("name"):
        title += " - " + c["name"]
    lines.append(title)
    reason = entry.get("fundamentals_error") or ""
    if reason.startswith("skipped"):
        lines.append("  Fundamentals skipped (--chart-only), so NO results "
                     "numbers are shown - nothing here is revenue, profit "
                     "or EPS.")
    else:
        lines.append("  Yahoo fundamentals were unreachable for this symbol "
                     "(%s), so NO results numbers are shown - nothing here "
                     "is revenue, profit or EPS." % reason)
    lines.append("  Check quarterly results on the NSE/BSE filings "
                 "(company announcements / results) instead.")
    lines.append("  Next results: unknown (no calendar data in chart reply).")
    lines.append("")
    lines.append("  Price stats only (Yahoo chart API, daily bars, IST):")
    lines.append("    Last close: Rs %s on %s (%d bars used)"
                 % (fmt_num(c["last_close_inr"]), c["last_bar_date"],
                    c["bars_used"]))
    lines.append("    52-week high/low: Rs %s / Rs %s (last close %s from "
                 "the high, %s above the low)"
                 % (fmt_num(c["fifty_two_week_high_inr"]),
                    fmt_num(c["fifty_two_week_low_inr"]),
                    fmt_pct(c["distance_from_52w_high"]),
                    fmt_pct(c["distance_from_52w_low"])))
    lines.append("    Moving averages: 20-day Rs %s, 50-day Rs %s, "
                 "200-day Rs %s"
                 % (fmt_num(c["sma20_inr"]), fmt_num(c["sma50_inr"]),
                    fmt_num(c["sma200_inr"])))
    lines.append("    RSI14: %s | ATR14: Rs %s"
                 % (fmt_num(c["rsi14"], 1), fmt_num(c["atr14_inr"])))
    if c["avg_volume_20d"] is not None:
        trend = ("%.2fx the prior 30-day average" % c["volume_trend_ratio"]
                 if c["volume_trend_ratio"] else "prior average n/a")
        lines.append("    Volume: 20-day average %s shares (%s)"
                     % (indian_group(c["avg_volume_20d"]), trend))
    return "\n".join(lines)


def render(entry):
    if entry["status"] == "ok":
        return render_fundamentals(entry)
    if entry["status"] == "chart_fallback":
        return render_chart_fallback(entry)
    return "%s\n  ERROR: %s" % (entry["symbol"], entry.get("error"))


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------

def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Quarterly results summary for NSE/BSE stocks "
                    "(Yahoo quoteSummary, chart fallback). Plain symbols "
                    "get .NS appended; dot suffixes pass through.")
    parser.add_argument("symbols", nargs="+",
                        help="e.g. RELIANCE TCS SBIN BEL or TCS.BO")
    parser.add_argument("--json", action="store_true",
                        help="machine-readable JSON output")
    parser.add_argument("--quarters", type=int, default=4,
                        help="quarters to show (default 4; Yahoo usually "
                             "returns only 4 for Indian listings)")
    parser.add_argument("--chart-only", action="store_true",
                        help="skip fundamentals, show chart stats only")
    parser.add_argument("--save", action="store_true",
                        help="also write trader-in/facts.json in the "
                             "current working directory")
    parser.add_argument("--timeout", type=int, default=20,
                        help="per-request timeout in seconds (default 20)")
    args = parser.parse_args(argv)

    session = YahooSession(timeout=args.timeout)
    entries = []
    for raw_symbol in args.symbols:
        try:
            entries.append(analyse(session, raw_symbol, args.quarters,
                                   chart_only=args.chart_only))
        except Exception as exc:  # one bad symbol must not kill the run
            entries.append({
                "input": raw_symbol,
                "symbol": normalize_symbol(raw_symbol),
                "status": "error",
                "error": "unexpected failure: %s" % exc,
            })

    payload = {
        "generated_at_ist": ist_now(),
        "source_note": "Yahoo Finance (quoteSummary with cookie+crumb; "
                       "chart API fallback). Verify results on NSE/BSE "
                       "filings before trading.",
        "endpoint_status": session.last_status,
        "symbols": entries,
    }

    if args.save:
        os.makedirs("trader-in", exist_ok=True)
        path = os.path.join("trader-in", "facts.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, indent=2, ensure_ascii=False)
        print("Wrote %s" % path, file=sys.stderr)

    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print("India results summary - %s" % payload["generated_at_ist"])
        print("Source: Yahoo Finance. Money in Rs crore unless stated. "
              "Verify on NSE/BSE filings.")
        for entry in entries:
            print("")
            print(render(entry))
        print("")
        print("Risk: most day traders lose money; past results do not "
              "predict price. This is information, not advice.")

    return 0 if any(e["status"] != "error" for e in entries) else 1


if __name__ == "__main__":
    sys.exit(main())
