"""Per-holding facts the dashboard needs and the broker doesn't give: industry and beta.

Industry is Finnhub's `finnhubIndustry` (its own classification, not GICS
sectors), cached per symbol for `config.INDUSTRY_CACHE_DAYS`. Beta is each
holding's daily returns against SPY over the trailing
`config.HOLDING_BETA_LOOKBACK_DAYS`, joined on date.

Both fail soft: a failed or empty lookup is "Unclassified" (and is not cached,
so the next render retries), a failed bar fetch leaves every beta None. The
dashboard renders either way.
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

import config
import performance as perf
from fundamentals import FinnhubClient, LookupFailed, RateLimiter

UNCLASSIFIED = "Unclassified"


def _read_cache(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_cache(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".industry-")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=1, sort_keys=True)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _fresh(entry: Any, today: date) -> bool:
    try:
        fetched = date.fromisoformat(entry["fetched"])
    except (TypeError, KeyError, ValueError):
        return False
    return today - fetched < timedelta(days=config.INDUSTRY_CACHE_DAYS)


def industries_for(
    symbols: list[str],
    profile: Callable[[str], dict] | None,
    cache_path: Path,
    today: date,
) -> dict[str, str]:
    """Industry per symbol. `profile` is FinnhubClient.profile, or None without a key."""
    cache = _read_cache(cache_path)
    out: dict[str, str] = {}
    changed = False
    for symbol in symbols:
        if symbol in config.ETF_SYMBOLS:
            out[symbol] = "ETF"
            continue
        entry = cache.get(symbol)
        if _fresh(entry, today) and entry.get("industry"):
            out[symbol] = entry["industry"]
            continue
        industry = None
        if profile is not None:
            try:
                data = profile(symbol)
                if isinstance(data, dict):
                    industry = data.get("finnhubIndustry")
            except LookupFailed as e:
                print(f"warning: industry lookup for {symbol} failed ({e})")
        if industry:
            cache[symbol] = {"industry": industry, "fetched": today.isoformat()}
            changed = True
            out[symbol] = industry
        else:
            out[symbol] = UNCLASSIFIED
    if changed:
        try:
            _write_cache(cache_path, cache)
        except OSError as e:
            # Only the caching is lost; this render still has its industries.
            print(f"warning: could not write {cache_path} ({e})")
    return out


def fetch_industries(symbols: list[str], today: date) -> dict[str, str]:
    key = os.environ.get("FINNHUB_API_KEY", "").strip()
    profile = None
    if key:
        profile = FinnhubClient(key, RateLimiter(config.FINNHUB_CALLS_PER_MIN, 60.0)).profile
    else:
        print("warning: FINNHUB_API_KEY is not set; industries shown as Unclassified")
    return industries_for(symbols, profile, Path(config.INDUSTRY_CACHE_PATH), today)


def holding_betas(
    closes: dict[str, list[tuple[str, float]]], spy: list[tuple[str, float]]
) -> dict[str, float | None]:
    """Beta to SPY per symbol from (date, close) series, joined on date."""
    spy_by_date = dict(spy)
    keep = config.HOLDING_BETA_LOOKBACK_DAYS + 1
    out: dict[str, float | None] = {}
    for symbol, series in closes.items():
        joined = [(px, spy_by_date[d]) for d, px in series if d in spy_by_date][-keep:]
        stock_r = perf._returns([px for px, _ in joined])
        spy_r = perf._returns([s for _, s in joined])
        out[symbol] = perf.beta_and_correlation(stock_r, spy_r)[0]
    return out


def fetch_holding_betas(symbols: list[str], today: date) -> dict[str, float | None]:
    """One batched daily-bars request (total-return adjusted, IEX), then holding_betas."""
    if not symbols:
        return {}
    try:
        from alpaca.data.enums import Adjustment, DataFeed
        from alpaca.data.requests import StockBarsRequest
        from alpaca.data.timeframe import TimeFrame

        from broker import _data_client

        start = datetime.combine(today - timedelta(days=380), datetime.min.time(),
                                 tzinfo=timezone.utc)
        bars = _data_client().get_stock_bars(StockBarsRequest(
            symbol_or_symbols=sorted(set(symbols) | {"SPY"}),
            timeframe=TimeFrame.Day,
            start=start,
            feed=DataFeed.IEX,
            adjustment=Adjustment.ALL,
        ))
        data = bars.data
        series = {
            s: [(b.timestamp.date().isoformat(), float(b.close)) for b in data.get(s, [])]
            for s in set(symbols) | {"SPY"}
        }
    except Exception as e:  # any failure degrades the column, never the page
        print(f"warning: holding beta fetch failed ({type(e).__name__}: {e})")
        return {s: None for s in symbols}
    # Not popped: SPY can itself be a holding (its beta is then 1.0).
    return holding_betas({s: series[s] for s in symbols}, series["SPY"])
