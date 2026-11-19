"""Pure builders for the dashboard's page model: no broker, no DB, no I/O.

Holdings are the dicts dashboard.fetch_holdings returns, plus `industry` and
`beta` (None when there is too little history). Weights are shares of
**invested** capital, not of equity, as on the SMIF page.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any


def _invested(holdings: list[dict]) -> float:
    return sum(h["value"] for h in holdings)


def with_weights(holdings: list[dict]) -> list[dict]:
    total = _invested(holdings)
    return [{**h, "weight_pct": h["value"] / total * 100 if total else 0.0} for h in holdings]


def allocation(holdings: list[dict]) -> list[dict]:
    total = _invested(holdings)
    by_industry: dict[str, float] = defaultdict(float)
    for h in holdings:
        by_industry[h["industry"]] += h["value"]
    rows = [{"industry": k, "value": v, "pct": v / total * 100} for k, v in by_industry.items()]
    return sorted(rows, key=lambda r: r["value"], reverse=True)


def weighted_beta(holdings: list[dict]) -> dict[str, Any]:
    """Value-weighted beta over the holdings that have one; the rest are named."""
    covered = [h for h in holdings if h.get("beta") is not None]
    covered_value = _invested(covered)
    total = _invested(holdings)
    return {
        "beta": (sum(h["value"] * h["beta"] for h in covered) / covered_value
                 if covered_value else None),
        "covered_pct": covered_value / total * 100 if total else 0.0,
        "excluded": [h["symbol"] for h in holdings if h.get("beta") is None],
    }


def movers(holdings: list[dict], n: int = 3) -> dict[str, list[dict]]:
    def item(h: dict) -> dict:
        return {"symbol": h["symbol"], "company": h["company"],
                "day_change_pct": h["day_change_pct"]}

    # A move that rounds to 0.00% at display precision is not a move.
    shown = [h for h in holdings if round(h["day_change_pct"], 2) != 0]
    ranked = sorted(shown, key=lambda h: h["day_change_pct"], reverse=True)
    return {
        "leaders": [item(h) for h in ranked if h["day_change_pct"] > 0][:n],
        "laggards": [item(h) for h in reversed(ranked) if h["day_change_pct"] < 0][:n],
    }


def _usd0(x: float) -> str:
    return f"${round(x):,}"


# order_status prefixes broker.execute_trades writes when an accepted trade
# never became an order this run (see CLAUDE.md, "Orders in flight").
UNSENT_PREFIXES = ("submit_failed", "duplicate_suppressed")


def was_sent(trade: dict) -> bool:
    """A valid trade that actually reached the broker in this cycle."""
    status = trade.get("order_status")
    return bool(trade["is_valid"]) and status is not None and not status.startswith(UNSENT_PREFIXES)


def tag_cycle(cycle: dict) -> dict:
    """A copy of a decision-log cycle with a `tag` and a one-line `summary`.

    Only trades that reached the broker count as BUY/SELL. A cycle with none
    is REJECTED when guardrails refused everything, FAILED when something
    passed validation but was never sent, and HOLD when nothing was proposed.
    """
    trades = cycle.get("trades", [])
    sent = [t for t in trades if was_sent(t)]
    unsent = sum(1 for t in trades if t["is_valid"] and not was_sent(t))
    rejected = sum(1 for t in trades if not t["is_valid"])
    sides = {t["side"] for t in sent}
    if sides == {"buy"}:
        tag = "BUY"
    elif sides == {"sell"}:
        tag = "SELL"
    elif sides:
        tag = "BUY+SELL"
    elif unsent:
        tag = "FAILED"
    elif rejected:
        tag = "REJECTED"
    else:
        tag = "HOLD"

    parts = [
        f"{t['symbol']} {_usd0(t['notional_usd'])}" if t["side"] == "buy"
        else f"{t['symbol']} \u2212{_usd0(t['notional_usd'])}"
        for t in sent
    ]
    if unsent:
        parts.append(f"{unsent} not sent")
    if rejected:
        parts.append(f"{rejected} rejected")
    return {**cycle, "tag": tag, "summary": " · ".join(parts) or "No trades"}
