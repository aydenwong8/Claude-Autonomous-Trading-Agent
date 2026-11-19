"""Tests for the dashboard's risk and return metrics in performance.py.

Pure return lists in, numbers out; values are hand-computed so a change in a
definition (not just a refactor) fails here.
"""

from __future__ import annotations

import math

import performance as perf
from test_performance import _series

R = [0.01, -0.02, 0.03, -0.01, 0.02]


def test_sortino_uses_downside_deviation_over_all_days():
    # mean 0.006; downside squares 0.0004 + 0.0001 over 5 days -> 0.0001 -> 0.01
    assert math.isclose(perf.sortino(R), 0.006 / 0.01 * math.sqrt(252))


def test_sortino_none_without_losses_or_history():
    assert perf.sortino([0.01] * 6) is None
    assert perf.sortino(R[:4]) is None


def test_tracking_error_and_information_ratio():
    spy = [0.001 * i for i in range(6)]
    agent = [s + d for s, d in zip(spy, [0.01, -0.01] * 3)]
    assert math.isclose(
        perf.tracking_error_pct(agent, spy), math.sqrt(0.00012) * math.sqrt(252) * 100
    )
    assert math.isclose(perf.information_ratio(agent, spy), 0.0, abs_tol=1e-12)
    assert perf.information_ratio(spy, spy) is None  # TE == 0
    assert perf.tracking_error_pct(agent[:4], spy[:4]) is None


def test_jensens_alpha_on_a_levered_series():
    spy = [0.01 * math.sin(i) for i in range(25)]
    agent = [2 * s + 0.001 for s in spy]
    assert math.isclose(perf.jensens_alpha_pct(agent, spy), 25.2, rel_tol=1e-9)
    assert perf.jensens_alpha_pct(agent[:19], spy[:19]) is None


def test_historical_var_is_the_fifth_percentile_loss():
    rets = [i / 1000 for i in range(-10, 30)]  # 40 returns
    assert math.isclose(perf.historical_var_pct(rets), -0.8)
    assert perf.historical_var_pct(rets[:19]) is None


def test_risk_grid_short_history_is_unavailable():
    assert "unavailable" in perf.build_risk_grid(_series([100.0]), _series([50.0]))


def test_risk_grid_dates_best_and_worst_and_values_var_in_dollars():
    vals = [100.0, 101.0, 99.0, 102.0] + [
        102.0 * (1 + 0.001 * (i % 3 - 1)) for i in range(30)
    ]
    grid = perf.build_risk_grid(
        _series(vals), _series([50.0 + i * 0.1 for i in range(len(vals))])
    )
    assert grid["best_day"]["date"] == _series(vals)[3][0]
    assert grid["worst_day"]["date"] == _series(vals)[2][0]
    assert math.isclose(grid["var_95_usd"], -grid["var_95_pct"] / 100 * vals[-1])
    assert grid["gates"] == {"ratios": 5, "beta": 20, "annualizing": 63}
    assert grid["annualized_return_pct"] is None  # 33 days < 63
    assert grid["trading_days"] == len(vals) - 1


def test_risk_grid_joins_on_date():
    agent = _series([100.0 + i for i in range(30)])
    spy = [p for i, p in enumerate(_series([50.0 + i for i in range(30)])) if i != 10]
    assert perf.build_risk_grid(agent, spy)["trading_days"] == 28
