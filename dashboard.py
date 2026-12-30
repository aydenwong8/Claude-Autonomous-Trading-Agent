"""Generate a static HTML performance dashboard: agent portfolio vs. buy-and-hold SPY.

Pulls the account's daily equity curve from Alpaca's portfolio-history endpoint,
pulls dividend-adjusted SPY daily closes for the same window, indexes both to a $100k start, and
renders a self-contained dashboard.html (no server, no external requests at
view time) alongside the decision-cycle / trade log from trading_agent.db.

Run: python dashboard.py [--mode paper|live] [--db-path trading_agent.db] [--out dashboard.html]
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import config
import dashboard_view as view
import holdings_info
import markettime
import metrics
import performance as perf
from agent import _data_client, _trading_client
from broker import fetch_asset, fetch_raw_positions


def experiment_start(db_path: str) -> datetime | None:
    """The first decision cycle's timestamp — when the agent began deciding.

    This, not the account's funding date, is what the experiment is measured
    from: equity before the first cycle is just cash sitting in an account.
    """
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    except sqlite3.OperationalError:
        return None
    try:
        row = conn.execute("SELECT MIN(timestamp) FROM decision_cycles").fetchone()
    finally:
        conn.close()
    return datetime.fromisoformat(row[0]) if row and row[0] else None


def fetch_agent_equity_curve(mode: str, db_path: str) -> list[tuple[str, float]]:
    """Daily (date, equity) points since the first decision cycle, zero days dropped.

    The window is anchored to the experiment's own start rather than a fixed
    lookback. A rolling `period` silently redefines the headline number every
    day it runs and eventually excludes the portfolio's construction entirely —
    a 1-month window run on 2026-09-02 began on 2026-08-03, after every position
    but one had already been opened, and reported +0.18% against a since-
    inception +4.18%. Alpha vs. SPY is the whole point of the project; it has to
    cover the whole experiment.
    """
    from alpaca.trading.requests import GetPortfolioHistoryRequest

    client = _trading_client(mode)
    start = experiment_start(db_path)
    # `period` and `start` are mutually exclusive at the API, and `end` is not
    # optional alongside `start`: given a start with no end, the endpoint
    # applies its default one-month period and returns a window ending a month
    # after the start — which for this account silently truncated the curve at
    # 2026-08-14 and dropped the three most recent weeks. Falling back to a long
    # period keeps the dashboard renderable against an empty database.
    request = (
        GetPortfolioHistoryRequest(start=start, end=markettime.now_utc(), timeframe="1D")
        if start
        else GetPortfolioHistoryRequest(period="1A", timeframe="1D")
    )
    hist = client.get_portfolio_history(request)
    points = []
    for ts, equity in zip(hist.timestamp, hist.equity):
        if equity and equity > 0:
            # Bucket on the market's calendar day, not UTC's — an evening
            # snapshot is 20:00+ UTC and would otherwise land on tomorrow.
            date = markettime.fmt_et_date(datetime.fromtimestamp(ts, tz=timezone.utc))
            points.append((date, float(equity)))
    return points


def fetch_account_summary(mode: str, holdings: list[dict]) -> dict:
    """Cash, equity, and today's P&L, with equity derived from `holdings`.

    Equity is deliberately computed as (sum of position values + cash) using the
    same position snapshot the holdings table renders, rather than read from
    account.equity. The broker marks positions continuously, so an independent
    account call lands a few seconds later at slightly different prices and the
    headline number would disagree with the table it sits above.

    Day P&L is that equity against the prior session's closing equity. Cash is
    reported against the 5% minimum buffer the validation stage enforces, so a
    position-sizing squeeze is visible on the dashboard.
    """
    account = _trading_client(mode).get_account()
    cash = float(account.cash)
    last_equity = float(account.last_equity)
    equity = sum(h["value"] for h in holdings) + cash
    return {
        "cash": cash,
        "equity": equity,
        "cash_pct": (cash / equity * 100) if equity else 0.0,
        "min_cash_buffer_pct": config.MIN_CASH_BUFFER_PCT * 100,
        "day_pnl_usd": equity - last_equity,
        "day_pnl_pct": (equity / last_equity - 1) * 100 if last_equity else 0.0,
    }


def fetch_holdings(mode: str) -> list[dict]:
    """Current positions with per-holding day change and unrealised return.

    Company names come from the broker asset record; a lookup failure falls
    back to the ticker rather than dropping the row.
    """
    client = _trading_client(mode)
    holdings = []
    for p in fetch_raw_positions(client):
        try:
            company = fetch_asset(client, p["symbol"])["name"]
        except Exception:
            company = p["symbol"]
        holdings.append(
            {
                "company": company,
                "symbol": p["symbol"],
                "price": float(p["current_price"]),
                "qty": float(p["qty"]),
                "value": float(p["market_value"]),
                "day_change_usd": float(p["unrealized_intraday_pl"]),
                "day_change_pct": float(p["unrealized_intraday_plpc"]) * 100,
                "roi_usd": float(p["unrealized_pl"]),
                "roi_pct": float(p["unrealized_plpc"]) * 100,
            }
        )
    holdings.sort(key=lambda h: h["value"], reverse=True)
    return holdings


def fetch_spy_closes(start: str, end: str) -> list[tuple[str, float]]:
    """Daily SPY closing prices between start and end (inclusive), as trading-day sequence."""
    from alpaca.data.requests import StockBarsRequest
    from alpaca.data.timeframe import TimeFrame
    from alpaca.data.enums import Adjustment, DataFeed

    client = _data_client()
    req = StockBarsRequest(
        symbol_or_symbols=["SPY"],
        timeframe=TimeFrame.Day,
        start=datetime.fromisoformat(start).replace(tzinfo=timezone.utc),
        end=datetime.fromisoformat(end).replace(hour=23, minute=59, tzinfo=timezone.utc),
        feed=DataFeed.IEX,
        # Total return, not price return. alpaca-py defaults to RAW, which drops
        # SPY's dividends while the agent's equity keeps every dividend its own
        # holdings pay — a benchmark understated by each quarter's payout.
        adjustment=Adjustment.ALL,
    )
    bars = client.get_stock_bars(req)
    return [(bar.timestamp.date().isoformat(), float(bar.close)) for bar in bars["SPY"]]


def fetch_decision_log(db_path: str) -> list[dict]:
    """Decision cycles with their trades, most recent first."""
    conn = sqlite3.connect(db_path)
    cycles = conn.execute(
        "SELECT id, timestamp, mode, portfolio_cash, portfolio_equity FROM decision_cycles ORDER BY id DESC"
    ).fetchall()
    log = []
    for cid, ts, mode, cash, equity in cycles:
        trades = conn.execute(
            """SELECT symbol, side, notional_usd, is_valid, rejection_reason, order_status,
                      reasoning
               FROM trades WHERE cycle_id = ? ORDER BY id""",
            (cid,),
        ).fetchall()
        log.append(
            {
                "id": cid,
                "timestamp": markettime.fmt_et(ts),
                "mode": mode,
                "cash": cash,
                "equity": equity,
                "trades": [
                    {
                        "symbol": t[0],
                        "side": t[1],
                        "notional_usd": t[2],
                        "is_valid": bool(t[3]),
                        "rejection_reason": t[4],
                        "order_status": t[5],
                        "reasoning": t[6],
                    }
                    for t in trades
                ],
            }
        )
    conn.close()
    return log


STALE_RUN_AFTER = timedelta(hours=24)


def fetch_last_successful_run(db_path: str, now: datetime | None = None) -> dict | None:
    """Newest successful run_log row, with whether it is older than 24h.

    Returns None when the agent has never completed a run — or when the db
    pre-dates run_log, which reads the same way from the dashboard's point of
    view: no successful cycle we can point at.
    """
    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute(
            "SELECT timestamp FROM run_log WHERE outcome = 'success' ORDER BY timestamp DESC LIMIT 1"
        ).fetchone()
    except sqlite3.OperationalError:
        return None
    finally:
        conn.close()

    if not row:
        return None

    timestamp = row[0]
    parsed = markettime.to_eastern(timestamp)
    if parsed is None:
        return {"timestamp": timestamp, "stale": False}

    age = (now or markettime.now_utc()) - parsed
    return {
        # Runs are logged in UTC; show them on market time like everything else.
        "timestamp": markettime.fmt_et(timestamp),
        "stale": age > STALE_RUN_AFTER,
    }


TRADING_DAYS_PER_YEAR = 252
# Below this, the standard deviation of a handful of days says nothing useful —
# better to show "not yet" than a confident-looking number built on 3 returns.
MIN_RETURNS_FOR_SHARPE = 5


def compute_sharpe(
    points: list[tuple[str, float]], risk_free_annual: float = 0.0
) -> float | None:
    """Annualised Sharpe ratio from a daily equity curve — performance.sharpe's
    definition, so the dashboard and the agent's scorecard cannot disagree.

    Returns None below the minimum history or on a perfectly flat curve.
    """
    if risk_free_annual:
        raise NotImplementedError("only a zero risk-free rate is supported")
    return perf.sharpe(perf._returns([v for _, v in points]))


def build_comparison(
    agent_points: list[tuple[str, float]], spy_points: list[tuple[str, float]]
) -> dict:
    """Align the two series by trading-day sequence (see dashboard.py docstring caveat:
    Alpaca's account-history day boundaries don't always match market-data day
    boundaries 1:1, so we pair by position rather than by date string) and index
    both to 100 at day 0.
    """
    n = min(len(agent_points), len(spy_points))
    agent_points = agent_points[-n:]
    spy_points = spy_points[-n:]

    agent_base = agent_points[0][1]
    spy_base = spy_points[0][1]

    series = []
    for (_, agent_eq), (spy_date, spy_close) in zip(agent_points, spy_points):
        series.append(
            {
                "date": spy_date,
                "agent_equity": agent_eq,
                "agent_index": agent_eq / agent_base * 100,
                "spy_close": spy_close,
                "spy_index": spy_close / spy_base * 100,
            }
        )

    agent_return_pct = (agent_points[-1][1] / agent_base - 1) * 100
    spy_return_pct = (spy_points[-1][1] / spy_base - 1) * 100

    running_peak = agent_points[0][1]
    max_drawdown_pct = 0.0
    for _, eq in agent_points:
        running_peak = max(running_peak, eq)
        drawdown = (eq / running_peak - 1) * 100
        max_drawdown_pct = min(max_drawdown_pct, drawdown)

    return {
        "series": series,
        "agent_return_pct": agent_return_pct,
        "spy_return_pct": spy_return_pct,
        "alpha_pp": agent_return_pct - spy_return_pct,
        "max_drawdown_pct": max_drawdown_pct,
        "current_equity": agent_points[-1][1],
        "sharpe": compute_sharpe(agent_points),
        "sharpe_min_days": MIN_RETURNS_FOR_SHARPE,
    }


def fetch_behavioral_metrics(db_path: str, agent_points: list[tuple[str, float]]) -> dict:
    """The README's evaluation metrics that aren't derivable from the equity curve alone.

    Annualised return is computed off the broker's daily curve (the same series
    the chart uses); the behavioural measures come from the decision log.
    """
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return {
            # Already a percentage; multiplying again showed +2103.6% for ~21%.
            "annualized_return_pct": metrics.compute_annualized_return(agent_points),
            "annualized_min_days": metrics.MIN_TRADING_DAYS_FOR_ANNUALIZING,
            "turnover": metrics.compute_turnover(conn, agent_points),
            "rejection": metrics.compute_rejection_stats(conn),
            "consistency": metrics.compute_decision_consistency(conn),
        }
    finally:
        conn.close()


TEMPLATE_PATH = Path(__file__).with_name("dashboard_template.html")


def build_page(
    *,
    mode: str,
    comparison: dict,
    risk: dict,
    holdings: list[dict],
    industries: dict[str, str],
    betas: dict[str, float | None],
    account: dict | None,
    decisions: list[dict],
    behavioral: dict | None,
    last_run: dict | None,
    generated_at: str,
) -> dict:
    """The single JSON blob the template renders. Pure.

    This is the seam between data and layout: another portfolio can be shown
    with the same template by building this dict from its own sources.
    """
    enriched = view.with_weights([
        {**h, "industry": industries.get(h["symbol"], holdings_info.UNCLASSIFIED),
         "beta": betas.get(h["symbol"])}
        for h in holdings
    ])
    series = comparison.get("series") or []
    return {
        "mode": mode,
        "generated_at": generated_at,
        "as_of": series[-1]["date"] if series else None,
        "last_run": last_run,
        "account": account,
        "comparison": comparison,
        "risk": risk,
        "holdings": enriched,
        "allocation": view.allocation(enriched),
        "weighted_beta": view.weighted_beta(enriched),
        "movers": view.movers(enriched),
        "decisions": [view.tag_cycle(c) for c in decisions],
        "behavioral": behavioral,
    }


def render_dashboard(page: dict) -> str:
    """Inject the page model into the template. Every "<" in the data becomes
    \\u003c, so no string in it (trade reasoning, a company name) can close
    the script tag or open markup."""
    data_json = json.dumps(page).replace("<", "\\u003c")
    return TEMPLATE_PATH.read_text().replace("/*__PAGE_JSON__*/", data_json, 1)


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate the agent-vs-SPY performance dashboard")
    parser.add_argument("--mode", choices=["paper", "live"], default="paper")
    parser.add_argument("--db-path", default=config.DEFAULT_DB_PATH)
    parser.add_argument("--out", default="dashboard.html")
    args = parser.parse_args()
    config.assert_mode_allowed(args.mode)

    agent_points = fetch_agent_equity_curve(args.mode, args.db_path)
    if not agent_points:
        raise SystemExit("No account equity history yet — fund the paper account and run a cycle first.")

    spy_points = fetch_spy_closes(agent_points[0][0], agent_points[-1][0])
    comparison = build_comparison(agent_points, spy_points)
    decision_log = fetch_decision_log(args.db_path)
    last_run = fetch_last_successful_run(args.db_path)
    holdings = fetch_holdings(args.mode)
    account = fetch_account_summary(args.mode, holdings)
    behavioral = fetch_behavioral_metrics(args.db_path, agent_points)
    today = date.fromisoformat(markettime.fmt_et_date(markettime.now_utc()))
    symbols = [h["symbol"] for h in holdings]

    page = build_page(
        mode=args.mode,
        comparison=comparison,
        risk=perf.build_risk_grid(agent_points, spy_points),
        holdings=holdings,
        industries=holdings_info.fetch_industries(symbols, today),
        betas=holdings_info.fetch_holding_betas(symbols, today),
        account=account,
        decisions=decision_log,
        behavioral=behavioral,
        last_run=last_run,
        generated_at=markettime.fmt_et(markettime.now_utc()),
    )
    html_out = render_dashboard(page)
    with open(args.out, "w") as f:
        f.write(html_out)
    print(f"Wrote {args.out}")


if __name__ == "__main__":
    main()
