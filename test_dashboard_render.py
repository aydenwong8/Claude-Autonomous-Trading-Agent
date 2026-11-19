"""Tests for the dashboard page assembly and rendering (no broker)."""

from __future__ import annotations

import json
import re
from pathlib import Path

import dashboard
import performance as perf
from test_performance import _series

PAGE_KEYS = {"mode", "generated_at", "as_of", "last_run", "account", "comparison",
             "risk", "holdings", "allocation", "weighted_beta", "movers", "decisions",
             "behavioral"}


def sample_page() -> dict:
    agent = _series([100_000.0, 101_000.0, 100_500.0, 102_000.0])
    spy = _series([500.0, 502.0, 501.0, 503.0])
    holdings = [{"company": "Microsoft", "symbol": "MSFT", "price": 500.0, "qty": 10.0,
                 "value": 5000.0, "day_change_usd": 20.0, "day_change_pct": 0.4,
                 "roi_usd": 300.0, "roi_pct": 6.4}]
    decisions = [{"id": 1, "timestamp": "2026-01-04 16:30 ET", "mode": "paper",
                  "cash": 1.0, "equity": 2.0,
                  "trades": [{"symbol": "MSFT", "side": "buy", "notional_usd": 5000.0,
                              "is_valid": True, "rejection_reason": None,
                              "order_status": "filled", "reasoning": "cloud"}]}]
    return dashboard.build_page(
        mode="paper",
        comparison=dashboard.build_comparison(agent, spy),
        risk=perf.build_risk_grid(agent, spy),
        holdings=holdings,
        industries={"MSFT": "Technology"},
        betas={"MSFT": 1.1},
        account={"cash": 97_000.0, "equity": 102_000.0, "cash_pct": 95.1,
                 "min_cash_buffer_pct": 5.0, "day_pnl_usd": 1500.0, "day_pnl_pct": 1.5},
        decisions=decisions,
        behavioral=None,
        last_run={"timestamp": "2026-01-04 16:35 ET", "stale": False},
        generated_at="2026-01-04 17:00 ET",
    )


def _template() -> str:
    return Path(dashboard.__file__).with_name("dashboard_template.html").read_text()


def test_build_page_keys():
    page = sample_page()
    assert set(page) == PAGE_KEYS
    assert page["as_of"] == "2026-01-04"
    h = page["holdings"][0]
    assert (h["industry"], h["beta"], h["weight_pct"]) == ("Technology", 1.1, 100.0)
    assert page["decisions"][0]["tag"] == "BUY"


def test_page_is_self_contained():
    out = dashboard.render_dashboard(sample_page())
    assert not re.search(r'(src|href)\s*=\s*["\']https?:', out)
    assert "@import" not in out and "fonts.googleapis" not in out


def test_script_text_in_data_cannot_break_out():
    page = sample_page()
    page["decisions"][0]["trades"][0]["reasoning"] = "</script><img src=x onerror=alert(1)>"
    page["holdings"][0]["company"] = "<b>Evil</b>"
    out = dashboard.render_dashboard(page)
    assert "</script><img" not in out and "<b>Evil" not in out
    assert out.count("</script>") == _template().count("</script>")


def test_placeholder_replaced_and_data_round_trips():
    page = sample_page()
    page["decisions"][0]["trades"][0]["reasoning"] = "</script> & <tags>"
    out = dashboard.render_dashboard(page)
    assert "/*__PAGE_JSON__*/" not in out
    blob = re.search(r"const PAGE = (.*?);</script>", out, re.S).group(1)
    data = json.loads(blob)
    assert data["as_of"] == page["as_of"]
    assert data["decisions"][0]["trades"][0]["reasoning"] == "</script> & <tags>"


def test_template_has_every_section_container():
    t = _template()
    for section in ("chart", "allocation", "movers", "holdings", "log", "behaviour", "footer"):
        assert f'id="{section}"' in t
