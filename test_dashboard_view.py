"""Tests for dashboard_view: the pure page-model builders."""

from __future__ import annotations

import math

from dashboard_view import allocation, movers, tag_cycle, weighted_beta, with_weights


def h(symbol, value, industry, beta, day_pct):
    return {"symbol": symbol, "company": symbol + " Inc.", "value": value,
            "industry": industry, "beta": beta, "day_change_pct": day_pct}


H = [h("MSFT", 6000, "Software", 1.2, +1.0),
     h("JPM", 3000, "Banking", 0.9, -2.0),
     h("NEW", 1000, "Banking", None, -0.5)]


def trade(symbol, side, notional, valid=True):
    return {"symbol": symbol, "side": side, "notional_usd": notional,
            "is_valid": valid, "rejection_reason": None if valid else "cap",
            "order_status": "filled" if valid else None, "reasoning": "r"}


def cyc(trades):
    return {"id": 1, "timestamp": "2026-11-18 16:30 ET", "trades": trades}


def test_with_weights_is_share_of_invested():
    assert [round(x["weight_pct"], 1) for x in with_weights(H)] == [60.0, 30.0, 10.0]
    assert "weight_pct" not in H[0]  # copies, not mutation


def test_allocation_groups_and_sorts():
    assert [(a["industry"], round(a["pct"], 1)) for a in allocation(H)] == [
        ("Software", 60.0), ("Banking", 40.0)]


def test_weighted_beta_skips_and_names_missing():
    wb = weighted_beta(H)
    assert math.isclose(wb["beta"], (6000 * 1.2 + 3000 * 0.9) / 9000)
    assert wb["excluded"] == ["NEW"]
    assert math.isclose(wb["covered_pct"], 90.0)


def test_all_cash_account():
    assert allocation([]) == []
    assert weighted_beta([])["beta"] is None
    assert movers([]) == {"leaders": [], "laggards": []}
    assert with_weights([]) == []


def test_no_betas_at_all():
    wb = weighted_beta([h("NEW", 1000, "Banking", None, 0.0)])
    assert wb["beta"] is None and wb["excluded"] == ["NEW"]


def test_movers_split_by_sign():
    m = movers(H)
    assert [x["symbol"] for x in m["leaders"]] == ["MSFT"]
    assert [x["symbol"] for x in m["laggards"]] == ["JPM", "NEW"]
    assert set(m["leaders"][0]) == {"symbol", "company", "day_change_pct"}


def test_movers_caps_at_n():
    many = [h(f"S{i}", 100, "X", 1.0, float(i - 5)) for i in range(11)]
    m = movers(many)
    assert [x["day_change_pct"] for x in m["leaders"]] == [5.0, 4.0, 3.0]
    assert [x["day_change_pct"] for x in m["laggards"]] == [-5.0, -4.0, -3.0]


def test_tags():
    assert tag_cycle(cyc([trade("A", "buy", 100)]))["tag"] == "BUY"
    assert tag_cycle(cyc([trade("A", "sell", 100)]))["tag"] == "SELL"
    assert tag_cycle(cyc([trade("A", "buy", 1), trade("B", "sell", 1)]))["tag"] == "BUY+SELL"
    assert tag_cycle(cyc([]))["tag"] == "HOLD"
    rejected_only = cyc([trade("A", "buy", 100, valid=False)])
    tagged = tag_cycle(rejected_only)
    assert tagged["tag"] == "REJECTED"
    assert tagged["trades"] == rejected_only["trades"]


def test_summary_text():
    out = tag_cycle(cyc([trade("ETN", "buy", 2000), trade("AAPL", "sell", 1500),
                         trade("GD", "buy", 900, valid=False)]))
    assert out["summary"] == "ETN $2,000 · AAPL −$1,500 · 1 rejected"
    assert tag_cycle(cyc([]))["summary"] == "No trades"
    assert tag_cycle(cyc([trade("A", "buy", 5, valid=False)]))["summary"] == "1 rejected"


def test_decision_log_carries_trade_reasoning(tmp_path):
    import dashboard
    import db

    path = str(tmp_path / "t.db")
    conn = db.init_db(path)
    conn.execute("INSERT INTO decision_cycles (timestamp, mode, prompt, claude_response,"
                 " portfolio_cash, portfolio_equity) VALUES"
                 " ('2026-11-18T21:30:00+00:00', 'paper', '', '', 1, 2)")
    conn.execute("INSERT INTO trades (cycle_id, symbol, side, notional_usd, reasoning,"
                 " is_valid) VALUES (1, 'ETN', 'buy', 2000, 'electrification', 1)")
    conn.commit()
    conn.close()
    assert dashboard.fetch_decision_log(path)[0]["trades"][0]["reasoning"] == "electrification"


def test_movers_ignore_changes_that_round_to_zero():
    m = movers([h("FLAT", 100, "X", 1.0, -0.004), h("UP", 100, "X", 1.0, 0.004)])
    assert m == {"leaders": [], "laggards": []}


def _status(t, status):
    return {**t, "order_status": status}


def test_unsent_orders_are_not_trades():
    failed = _status(trade("ETN", "buy", 2000), "submit_failed: APIError: insufficient buying power")
    dup = _status(trade("JNJ", "sell", 500), "duplicate_suppressed: client_order_id exists")
    never = _status(trade("GD", "buy", 900), None)
    out = tag_cycle(cyc([failed, dup, never]))
    assert out["tag"] == "FAILED"
    assert out["summary"] == "3 not sent"
    mixed = tag_cycle(cyc([trade("V", "buy", 1000), failed, trade("X", "buy", 1, valid=False)]))
    assert mixed["tag"] == "BUY"
    assert mixed["summary"] == "V $1,000 · 1 not sent · 1 rejected"
    assert tag_cycle(cyc([trade("X", "buy", 1, valid=False)]))["tag"] == "REJECTED"
