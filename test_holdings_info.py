"""Tests for holdings_info: industry lookup with its cache, and per-holding beta."""

from __future__ import annotations

import json
import math
from datetime import date, timedelta

import holdings_info as hi
from fundamentals import LookupFailed
from test_performance import _series, _wiggle

D = date(2026, 11, 18)


class Profile:
    """Stands in for FinnhubClient.profile; records the symbols asked for."""

    def __init__(self, answers: dict):
        self.answers = answers
        self.calls: list[str] = []

    def __call__(self, symbol: str) -> dict:
        self.calls.append(symbol)
        answer = self.answers[symbol]
        if isinstance(answer, Exception):
            raise answer
        return answer


def _cache(path, entries: dict) -> None:
    path.write_text(json.dumps(entries))


def test_etf_needs_no_lookup(tmp_path):
    profile = Profile({})
    assert hi.industries_for(["SPY"], profile, tmp_path / "c.json", D) == {"SPY": "ETF"}
    assert profile.calls == []


def test_lookup_is_cached(tmp_path):
    path = tmp_path / "c.json"
    profile = Profile({"MSFT": {"finnhubIndustry": "Technology"}})
    assert hi.industries_for(["MSFT"], profile, path, D) == {"MSFT": "Technology"}
    assert json.loads(path.read_text())["MSFT"] == {
        "industry": "Technology", "fetched": D.isoformat()}


def test_fresh_cache_hit_skips_call(tmp_path):
    path = tmp_path / "c.json"
    _cache(path, {"MSFT": {"industry": "Software",
                           "fetched": (D - timedelta(days=29)).isoformat()}})
    profile = Profile({})
    assert hi.industries_for(["MSFT"], profile, path, D) == {"MSFT": "Software"}
    assert profile.calls == []


def test_stale_cache_refetches(tmp_path):
    path = tmp_path / "c.json"
    _cache(path, {"MSFT": {"industry": "Software",
                           "fetched": (D - timedelta(days=31)).isoformat()}})
    profile = Profile({"MSFT": {"finnhubIndustry": "Technology"}})
    assert hi.industries_for(["MSFT"], profile, path, D) == {"MSFT": "Technology"}
    assert profile.calls == ["MSFT"]


def test_failure_and_empty_profile_are_unclassified_and_not_cached(tmp_path):
    path = tmp_path / "c.json"
    profile = Profile({"JPM": LookupFailed("HTTP 429"), "XYZ": {}})
    assert hi.industries_for(["JPM", "XYZ"], profile, path, D) == {
        "JPM": "Unclassified", "XYZ": "Unclassified"}
    cached = json.loads(path.read_text()) if path.exists() else {}
    assert "JPM" not in cached and "XYZ" not in cached


def test_no_key_means_unclassified(tmp_path):
    assert hi.industries_for(["MSFT"], None, tmp_path / "c.json", D) == {
        "MSFT": "Unclassified"}


def test_corrupt_cache_is_ignored(tmp_path):
    path = tmp_path / "c.json"
    path.write_text("not json")
    profile = Profile({"MSFT": {"finnhubIndustry": "Technology"}})
    assert hi.industries_for(["MSFT"], profile, path, D) == {"MSFT": "Technology"}


def _levered(spy: list[tuple[str, float]], k: float) -> list[tuple[str, float]]:
    """Closes whose daily returns are exactly k times SPY's."""
    out = [(spy[0][0], 100.0)]
    for (_, prev), (d, cur) in zip(spy, spy[1:]):
        out.append((d, out[-1][1] * (1 + k * (cur / prev - 1))))
    return out


def test_beta_of_a_one_and_a_half_times_spy_series():
    spy = _series(_wiggle(40, 0.0005, 0.01))
    assert math.isclose(hi.holding_betas({"X": _levered(spy, 1.5)}, spy)["X"], 1.5,
                        rel_tol=1e-9)


def test_new_holding_has_no_beta():
    spy = _series(_wiggle(40, 0.0005, 0.01))
    assert hi.holding_betas({"NEW": _levered(spy, 1.5)[-10:]}, spy) == {"NEW": None}


def test_beta_joins_on_date_not_position():
    spy = _series(_wiggle(40, 0.0005, 0.01))
    stock = _levered(spy, 1.5)
    # SPY missing three of the stock's dates: still paired correctly, so still 1.5.
    spy_gappy = [p for i, p in enumerate(spy) if i not in (5, 6, 7)]
    stock_gappy = [p for i, p in enumerate(stock) if i not in (5, 6, 7)]
    beta = hi.holding_betas({"X": stock_gappy}, spy_gappy)["X"]
    assert math.isclose(beta, hi.holding_betas({"X": stock_gappy}, spy)["X"])
    shifted = hi.holding_betas({"X": stock[3:]}, spy)["X"]
    assert math.isclose(shifted, 1.5, rel_tol=1e-9)


def test_beta_uses_the_trailing_lookback_only():
    spy = _series(_wiggle(300, 0.0005, 0.01))
    # 0x SPY for the first 40 closes, 1.5x after. The 252-return window
    # starts at close 48, so only the 1.5x part is inside it.
    stock = _levered(spy[:40], 0.0)
    for (_, prev), (d, cur) in zip(spy[39:], spy[40:]):
        stock.append((d, stock[-1][1] * (1 + 1.5 * (cur / prev - 1))))
    assert math.isclose(hi.holding_betas({"X": stock}, spy)["X"], 1.5, rel_tol=1e-9)


def test_unwritable_cache_still_returns_industries(tmp_path):
    cache_dir_in_the_way = tmp_path / "c.json"
    cache_dir_in_the_way.mkdir()  # a directory where the cache file should be
    profile = Profile({"MSFT": {"finnhubIndustry": "Technology"}})
    assert hi.industries_for(["MSFT"], profile, cache_dir_in_the_way, D) == {"MSFT": "Technology"}
    assert [p.name for p in tmp_path.iterdir()] == ["c.json"]  # no temp file left behind


def test_non_dict_profile_is_unclassified(tmp_path):
    profile = Profile({"MSFT": ["unexpected"], "JPM": "text"})
    assert hi.industries_for(["MSFT", "JPM"], profile, tmp_path / "c.json", D) == {
        "MSFT": "Unclassified", "JPM": "Unclassified"}
