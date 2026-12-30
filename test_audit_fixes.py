"""Regressions from the 2026-12-30 audit: old snapshots, frozen prices, new
exchanges, full exits, and malformed replies. Fakes only, no network."""

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import agent
import broker
import config
import markettime
import theses
from models import PendingOrder, PortfolioState, Position, ProposedTrade, ValidatedTrade

NOW = datetime(2026, 12, 29, 21, 55, tzinfo=timezone.utc)
CASE = {"thesis": "t", "target": "g", "invalidation": "i"}


class FakeClient:
    """Alpaca's raw endpoints. TXSE is an exchange alpaca-py 0.43.5 cannot parse."""

    def __init__(self, positions=(), assets=None):
        self.positions = list(positions)
        self.assets = assets or {}
        self.submitted = []

    def get(self, path, data=None):
        if path == "/positions":
            return self.positions
        return self.assets.get(path.removeprefix("/assets/"), {"tradable": True, "exchange": "TXSE"})

    def get_account(self):
        return SimpleNamespace(cash="50000", equity="100000")

    def get_orders(self, _request):
        return []

    def submit_order(self, order_data):
        self.submitted.append(order_data)
        return SimpleNamespace(id=f"order-{len(self.submitted)}", status="accepted")


@pytest.fixture
def client(monkeypatch):
    fake = FakeClient()
    monkeypatch.setattr(broker, "_trading_client", lambda mode: fake)
    monkeypatch.setitem(agent.validate_trades.__globals__, "_trading_client", lambda mode: fake)
    return fake


@pytest.fixture
def conn():
    c = agent.init_db(":memory:")
    yield c
    c.close()


def book(value=8539.118542, qty=25.116288188, held=True, **pending):
    positions = {"AAPL": Position("AAPL", qty, value, 300.0)} if held else {}
    return PortfolioState(50_000.0, 100_000.0, positions, NOW, **pending)


def sell(usd, trigger="risk"):
    return ProposedTrade("AAPL", "sell", usd, "r", exit_trigger=trigger)


def buy(usd=500.0, symbol="CFR"):
    return ProposedTrade(symbol, "buy", usd, "r", **CASE)


# --- 1. An old snapshot must not trade ---------------------------------------

@pytest.mark.parametrize("minutes, sent", [
    (config.__dict__.get("MAX_SNAPSHOT_AGE_MINUTES", 60) - 1, True),
    (config.__dict__.get("MAX_SNAPSHOT_AGE_MINUTES", 60) + 1, False),
])
def test_orders_need_a_recent_snapshot(client, monkeypatch, minutes, sent):
    monkeypatch.setattr(markettime, "now_utc", lambda: NOW + timedelta(minutes=minutes))
    v = ValidatedTrade(buy(), True)
    broker.execute_trades([v], "paper", "2026-12-29", NOW)
    assert bool(client.submitted) is sent
    assert v.is_valid is sent
    if not sent:
        assert v.order is None
        assert "snapshot too old" in v.rejection_reason


# --- 3. Frozen prices --------------------------------------------------------

def series(last_bar, n=60):
    return [SimpleNamespace(close=100.0 + i, volume=1e6, timestamp=last_bar - timedelta(days=n - 1 - i))
            for i in range(n)]


def test_a_symbol_that_stopped_trading_leaves_the_screen():
    bars = {
        "LIVE": series(NOW),
        "LATE": series(NOW - timedelta(days=config.__dict__.get("SCREEN_MAX_BAR_LAG_DAYS", 5))),
        "QRVO": series(NOW - timedelta(days=80)),
    }
    assert set(agent.compute_screen_stats(list(bars), get=lambda chunk: bars)) == {"LIVE", "LATE"}


def test_delisted_symbols_are_not_buyable():
    assert not {"QRVO", "ROKU", "WBD", "KVUE"} & set(config.WATCHLIST)
    assert len(config.WATCHLIST) == len(set(config.WATCHLIST)) == 1490


# --- 4. An exchange alpaca-py does not know ----------------------------------

def test_a_stock_on_an_unknown_exchange_can_be_bought(client):
    (v,) = agent.validate_trades([buy()], book(), "paper")
    assert (v.is_valid, v.rejection_reason) == (True, None)


def test_a_holding_on_an_unknown_exchange_is_read(client):
    client.positions = [{"symbol": "CFR", "exchange": "TXSE", "qty": "2",
                         "market_value": "250", "avg_entry_price": "120"}]
    assert broker.fetch_portfolio_state("paper").positions["CFR"].market_value == 250.0


# --- 5. Full exits -----------------------------------------------------------

def test_an_exit_at_the_value_shown_to_the_model_sells_every_share(client, monkeypatch):
    monkeypatch.setattr(markettime, "now_utc", lambda: NOW)
    state = book()
    shown = round(state.positions["AAPL"].market_value, 2)
    assert shown > state.positions["AAPL"].market_value
    validated = agent.validate_trades([sell(shown)], state, "paper")
    assert validated[0].rejection_reason is None
    broker.execute_trades(validated, "paper", "2026-12-29", NOW)
    (order,) = client.submitted
    assert (order.qty, order.notional) == (25.116288188, None)
    assert order.client_order_id == "agt-2026-12-29-AAPL-sell-all"


def test_a_trim_is_still_sold_by_dollars(client, monkeypatch):
    monkeypatch.setattr(markettime, "now_utc", lambda: NOW)
    validated = agent.validate_trades([sell(1000.0)], book(), "paper")
    broker.execute_trades(validated, "paper", "2026-12-29", NOW)
    assert (client.submitted[0].qty, client.submitted[0].notional) == (None, 1000.0)


def test_shares_already_being_sold_are_not_sold_again(client):
    state = book(pending_sell_value={"AAPL": 1000.0})
    (v,) = agent.validate_trades([sell(7539.11)], state, "paper")
    assert v.is_valid and v.exit_qty is None


def test_a_second_sell_after_a_partial_one_is_not_a_full_exit(client):
    first, second = agent.validate_trades([sell(1000.0), sell(7539.11)], book(), "paper")
    assert second.is_valid and second.exit_qty is None


def status(conn):
    return conn.execute("SELECT status, exit_trigger FROM theses").fetchone()


@pytest.fixture
def exiting(conn, client, monkeypatch):
    """A case whose exit order the broker has accepted but not filled."""
    monkeypatch.setattr(markettime, "now_utc", lambda: NOW)
    conn.execute("""INSERT INTO theses (symbol, opened_at, thesis, target, invalidation, status)
                    VALUES ('AAPL', ?, 't', 'g', 'i', 'open')""", (NOW.isoformat(),))
    validated = agent.validate_trades([sell(8539.12)], book(), "paper")
    broker.execute_trades(validated, "paper", "2026-12-29", NOW)
    theses.apply_thesis_lifecycle(conn, validated, [], book(), NOW, 1)
    return conn


def test_an_accepted_exit_does_not_close_the_case(exiting):
    assert status(exiting) == ("open", "risk")


def test_a_filled_exit_closes_the_case_with_its_trigger(exiting):
    assert theses.settle_exits(exiting, book(held=False), NOW + timedelta(days=1)) == 1
    assert status(exiting) == ("closed", "risk")


def test_an_exit_still_in_flight_is_left_alone(exiting):
    order = PendingOrder("AAPL", "sell", None, 25.1, "new", None)
    for held in (True, False):
        state = book(held=held, pending_orders={"AAPL": [order]})
        assert theses.settle_exits(exiting, state, NOW) == 0
        assert status(exiting) == ("open", "risk")


def test_an_exit_that_never_filled_keeps_the_case_open(exiting):
    assert theses.settle_exits(exiting, book(), NOW + timedelta(days=1)) == 0
    assert status(exiting) == ("open", None)


# --- 6. Malformed replies stop before any order ------------------------------

def reply(review=None, trade=None):
    r = {"symbol": "AAPL", "verdict": "hold", "note": "n"} | (review or {})
    t = {"symbol": "AAPL", "side": "sell", "notional_usd": 5, "reasoning": "r"} | (trade or {})
    return json.dumps({"reviews": [r], "trades": [t]})


@pytest.mark.parametrize("bad", [
    {"review": {"verdict": None}}, {"review": {"verdict": ""}}, {"review": {"verdict": "sell"}},
    {"review": {"symbol": None}}, {"review": {"thesis": ["a"]}}, {"review": {"note": 3}},
    {"trade": {"symbol": ""}}, {"trade": {"side": None}}, {"trade": {"reasoning": {}}},
    {"trade": {"exit_trigger": ["risk"]}},
])
def test_a_malformed_reply_is_refused_at_parse_time(bad):
    with pytest.raises(ValueError, match="malformed"):
        agent._parse_trades_response(reply(**bad))


def test_null_commentary_is_read_as_empty(conn):
    trades, reviews, _ = agent._parse_trades_response(
        reply({"note": None, "thesis": None}, {"reasoning": None}))
    assert (reviews[0].note, reviews[0].thesis, trades[0].reasoning) == ("", None, "")
    agent.log_decision_cycle(conn, "p", "r", [ValidatedTrade(trades[0], False, "x")],
                             reviews, book(), NOW, "paper")


# --- The whole cycle, on fakes ------------------------------------------------

def test_an_exit_runs_from_order_to_closed_case(client, monkeypatch, tmp_path):
    """Two cycles: the first sells all of AAPL, the second finds it gone."""
    db = str(tmp_path / "t.db")
    clock = {"now": NOW}
    monkeypatch.setattr(markettime, "now_utc", lambda: clock["now"])
    monkeypatch.setattr(agent, "PROMPT_LOG_DIR", str(tmp_path), raising=False)
    monkeypatch.setattr(agent, "write_prompt_log", lambda *a: "prompt.txt")
    monkeypatch.setattr(agent, "fetch_performance", lambda *a: None)
    monkeypatch.setattr(agent, "fundamentals_for", lambda *a: {})
    monkeypatch.setattr(agent, "fetch_market_context", lambda w, p: agent.MarketContext(
        prices={"AAPL": 340.0}, articles=[], news_lookup_failed=set(), market_news=[],
        watchlist=w, screen={}, candidates=[]))
    replies = iter([
        reply({"verdict": "exit"}, {"notional_usd": 8539.12, "exit_trigger": "risk"}),
        json.dumps({"reviews": [], "trades": []}),
    ])
    monkeypatch.setattr(agent, "get_claude_decision", lambda prompt: (
        *agent._parse_trades_response(next(replies)), (1, 1)))
    c = agent.init_db(db)
    c.execute("""INSERT INTO theses (symbol, opened_at, thesis, target, invalidation, status)
                 VALUES ('AAPL', ?, 't', 'g', 'i', 'open')""", (NOW.isoformat(),))
    c.commit()

    client.positions = [{"symbol": "AAPL", "qty": "25.116288188",
                         "market_value": "8539.118542", "avg_entry_price": "300"}]
    agent.run_decision_cycle("paper", ["AAPL"], db)
    assert status(c) == ("open", "risk")
    assert client.submitted[0].qty == 25.116288188

    client.positions, clock["now"] = [], NOW + timedelta(days=1)
    agent.run_decision_cycle("paper", ["AAPL"], db)
    assert status(c) == ("closed", "risk")
    assert len(client.submitted) == 1
    c.close()
