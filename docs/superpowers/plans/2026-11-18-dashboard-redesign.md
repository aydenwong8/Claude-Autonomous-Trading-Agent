# Dashboard Redesign Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Rebuild `dashboard.html` in the chosen chrome look (light default, dark toggle). Add SMIF-style risk and return metrics, industry allocation, movers, a sortable holdings table and a scrollable decision log.

**Architecture:** Pure metric functions are added to `performance.py`, so the dashboard and the agent's scorecard use one set of definitions. A new `holdings_info.py` fetches per-holding industry (Finnhub, cached) and beta (Alpaca bars). A new `dashboard_view.py` turns raw data into the page model. `dashboard.py` gathers data, and `render_dashboard` injects one JSON blob into a new `dashboard_template.html`. That file is static HTML/CSS/JS, and the output stays one self-contained file.

**Tech Stack:** Python 3 (stdlib + `alpaca-py`), pytest, vanilla HTML/CSS/JS with inline SVG.

**Spec:** `docs/superpowers/specs/2026-11-18-dashboard-redesign-design.md`. Read it before starting any task. Visual reference: `.superpowers/brainstorm/36465-1795038875/content/chrome-v2.html` (on disk, not in git).

## Global Constraints

- Work on a branch `dashboard-redesign` off `main`. Commit messages carry **no** Claude attribution lines (no `Co-Authored-By: Claude`, no "Generated with Claude Code"). This is the operator's standing rule.
- Runtime dependencies stay exactly `alpaca-py`, `anthropic`, `python-dotenv`. New HTTP goes through `fundamentals.http_get_json`.
- The output HTML makes **no external request at view time**: no web fonts, no CDN, no `http(s)://` resource URLs.
- `build_performance` output and the decision prompt stay byte-identical. `venv/bin/python -m pytest -q` passes, including `test_prompt_golden.py` locally.
- All displayed timestamps go through `markettime`. Daily bucketing uses `markettime.fmt_et_date`.
- Metric conventions: daily returns since the first decision cycle, rf = 0, annualise with 252. Gates: `performance.MIN_RETURNS_FOR_RATIOS` (5) for ratio metrics, `performance.MIN_RETURNS_FOR_BETA` (20) for beta, correlation and alpha, and `metrics.MIN_TRADING_DAYS_FOR_ANNUALIZING` (63) for annualised return. A gated metric is `None` in data and shows "—" plus "needs N trading days" on the page.
- SPY-relative metrics join agent and SPY **on date** (as `build_performance` does). The chart may keep `build_comparison`'s positional pairing.
- Theme colours, verbatim from the spec. Light: bg `#f4f5f7 → #e7e9ec`, card `#fcfcfd → #eff1f3`, border `#cfd3d8`, ink `#1d2126`, up `#2f7a4f`, down `#b0413e`. Dark: bg radial `#2b2f35 → #16181b`, card `#23272c → #1a1d21`, border `#33383f`, up `#5fcf92`, down `#f07a72`.
- Font stacks: `ui-serif, "New York", Georgia, serif` (title and headline numbers), `ui-monospace, "SF Mono", Menlo, monospace` (labels and table figures), `system-ui, sans-serif` (body). `font-variant-numeric: tabular-nums` throughout.
- Chrome text gradient goes only on the title and neutral headline numbers. Gains and losses are plain up/down colours with ↑/↓.
- Every fetch fails soft per section. `dashboard.py`'s exit-code behaviour for `run_daily.sh` is unchanged.

## Review Focus

1. **Trade reasoning or a company name containing `</script>` or HTML.** The page must render it as text. Today's `render_dashboard` embeds `json.dumps` raw, so this is a live injection bug. Test in Task 4.
2. **An all-cash account (no holdings).** Allocation is empty, weighted beta is `None`, movers are empty, and the page still renders. Test in Task 3.
3. **A holding bought in the last few days** (fewer than 20 joined returns). Its beta is `None`, it is excluded from weighted beta, and the caption names it. Test in Tasks 2 and 3.
4. **Finnhub key missing, rate-limited, or returning `{}`.** Every holding is "Unclassified", nothing failed is cached, and the page renders. Test in Task 2.
5. **A cycle whose only trades were rejected.** It is tagged `REJECTED`, not `HOLD`, and the trades are still listed. Test in Task 3.

---

## File Structure

| File | Responsibility |
|---|---|
| `performance.py` (modify) | New pure metrics and `build_risk_grid`. `build_performance` untouched. |
| `fundamentals.py` (modify) | `FinnhubClient.profile(symbol)`. |
| `config.py` (modify) | `INDUSTRY_CACHE_PATH`, `INDUSTRY_CACHE_DAYS`, `ETF_SYMBOLS`, `HOLDING_BETA_LOOKBACK_DAYS`. |
| `holdings_info.py` (create) | Industry lookup with a JSON cache. Per-holding beta, as a pure function plus an Alpaca fetch wrapper. |
| `dashboard_view.py` (create) | Pure page-model builders: allocation, weighted beta, movers, cycle tags. |
| `dashboard_template.html` (create) | All markup, CSS and JS. One `/*__PAGE_JSON__*/` placeholder. |
| `dashboard.py` (modify) | Fetchers, `build_page`, `render_dashboard(page)`, `main`. The inline template string is deleted. |
| `test_risk_grid.py`, `test_holdings_info.py`, `test_dashboard_view.py`, `test_dashboard_render.py` (create) | Tests at repo root, alongside the existing ones. |

---

### Task 1: Risk metrics in `performance.py`

**Files:**
- Modify: `performance.py` (add after `beta_and_correlation`)
- Modify: `dashboard.py:238-260` (`compute_sharpe` becomes a wrapper)
- Test: `test_risk_grid.py`

**Interfaces:**
- Produces, all pure (returns are decimal daily returns, lists aligned by index):
  - `sortino(returns: list[float]) -> float | None`: `mean / sqrt(mean(min(r,0)^2)) * sqrt(252)` over all days. `None` below `MIN_RETURNS_FOR_RATIOS` or when downside deviation is 0.
  - `tracking_error_pct(agent: list[float], spy: list[float]) -> float | None`: `stdev(a-s) * sqrt(252) * 100`, gated by RATIOS.
  - `information_ratio(agent: list[float], spy: list[float]) -> float | None`: `mean(a-s) * 252 / (TE/100)`. `None` if TE is `None` or 0.
  - `jensens_alpha_pct(agent: list[float], spy: list[float]) -> float | None`: `(mean(a) - beta*mean(s)) * 252 * 100`, using `beta_and_correlation`'s beta. `None` when beta is `None`.
  - `historical_var_pct(returns: list[float]) -> float | None`: 95% 1-day, `sorted(returns)[int(0.05 * len(returns))] * 100`, a negative number for a loss. Gated by BETA (20).
  - `build_risk_grid(agent_points: list[tuple[str, float]], spy_points: list[tuple[str, float]]) -> dict`: date-join as in `build_performance`, then return the keys below. Fewer than 2 joined days → `{"unavailable": "fewer than two trading days of history"}`.

```
trading_days, annualized_return_pct, annualized_vol_pct, sharpe, sortino,
max_drawdown_pct, current_drawdown_pct, beta, correlation, alpha_annualized_pct,
tracking_error_pct, information_ratio, var_95_pct, var_95_usd,
best_day {date, return_pct} | None, worst_day {date, return_pct} | None,
up_days_pct, gates {ratios: 5, beta: 20, annualizing: 63}
```

`var_95_usd = -var_95_pct / 100 * last agent equity` (a positive dollar loss). For best/worst day, each return is dated by its later day. `up_days_pct` = % of returns > 0. Values are unrounded; the page formats them.

- [ ] **Step 1: Create the branch.** `git switch -c dashboard-redesign`

- [ ] **Step 2: Write the failing tests in `test_risk_grid.py`**

```python
import math, performance as perf
from test_performance import _series

R = [0.01, -0.02, 0.03, -0.01, 0.02]

def test_sortino_uses_downside_deviation_over_all_days():
    assert math.isclose(perf.sortino(R), 0.006 / 0.01 * math.sqrt(252))

def test_sortino_none_without_losses_or_history():
    assert perf.sortino([0.01] * 6) is None
    assert perf.sortino(R[:4]) is None

def test_tracking_error_and_information_ratio():
    spy = [0.001 * i for i in range(6)]
    agent = [s + d for s, d in zip(spy, [0.01, -0.01] * 3)]
    assert math.isclose(perf.tracking_error_pct(agent, spy), math.sqrt(0.00012) * math.sqrt(252) * 100)
    assert math.isclose(perf.information_ratio(agent, spy), 0.0, abs_tol=1e-12)
    assert perf.information_ratio(spy, spy) is None  # TE == 0

def test_jensens_alpha_on_a_levered_series():
    spy = [0.01 * math.sin(i) for i in range(25)]
    agent = [2 * s + 0.001 for s in spy]
    assert math.isclose(perf.jensens_alpha_pct(agent, spy), 25.2, rel_tol=1e-9)
    assert perf.jensens_alpha_pct(agent[:19], spy[:19]) is None

def test_historical_var_is_the_fifth_percentile_loss():
    rets = [i / 1000 for i in range(-10, 30)]   # 40 returns
    assert math.isclose(perf.historical_var_pct(rets), -0.8)
    assert perf.historical_var_pct(rets[:19]) is None

def test_risk_grid_short_history_is_unavailable():
    assert "unavailable" in perf.build_risk_grid(_series([100.0]), _series([50.0]))

def test_risk_grid_dates_best_and_worst_and_values_var_in_dollars():
    vals = [100.0, 101.0, 99.0, 102.0] + [102.0 * (1 + 0.001 * (i % 3 - 1)) for i in range(30)]
    grid = perf.build_risk_grid(_series(vals), _series([50.0 + i * 0.1 for i in range(len(vals))]))
    assert grid["best_day"]["date"] == _series(vals)[3][0]
    assert grid["worst_day"]["date"] == _series(vals)[2][0]
    assert math.isclose(grid["var_95_usd"], -grid["var_95_pct"] / 100 * vals[-1])
    assert grid["gates"] == {"ratios": 5, "beta": 20, "annualizing": 63}
    assert grid["annualized_return_pct"] is None  # 33 days < 63
```

- [ ] **Step 3: Run them to confirm they fail.** `venv/bin/python -m pytest test_risk_grid.py -q` → FAIL (`AttributeError: module 'performance' has no attribute 'sortino'`).

- [ ] **Step 4: Implement the six functions in `performance.py`.** Reuse `_returns`, `_stdev`, `drawdowns_pct`, `beta_and_correlation`, `sharpe`, `annualized_vol_pct` and `metrics.compute_annualized_return`. Do not touch `build_performance` or `_period`.

- [ ] **Step 5: Make `dashboard.compute_sharpe` delegate.** The body becomes `perf.sharpe(perf._returns([v for _, v in points]))` (keep the `risk_free_annual` parameter, and raise `NotImplementedError` if it is non-zero, since no caller passes one). `test_sharpe_matches_the_dashboard_definition` must still pass.

- [ ] **Step 6: Run everything.** `venv/bin/python -m pytest -q` → all pass, golden included.

- [ ] **Step 7: Commit.** `git add performance.py dashboard.py test_risk_grid.py && git commit -m "Add the dashboard's risk and return metrics to performance.py"`

---

### Task 2: Per-holding industry and beta (`holdings_info.py`)

**Files:**
- Modify: `fundamentals.py` (`FinnhubClient`), `config.py`
- Create: `holdings_info.py`
- Test: `test_holdings_info.py`

**Interfaces:**
- Consumes: `fundamentals.FinnhubClient`, `fundamentals.LookupFailed`, `fundamentals.RateLimiter`, `performance.beta_and_correlation`, `performance._returns`.
- Produces:
  - `FinnhubClient.profile(self, symbol: str) -> dict` → `self._call("/stock/profile2", symbol=symbol)`.
  - config: `INDUSTRY_CACHE_PATH = "cache/industry.json"`, `INDUSTRY_CACHE_DAYS = 30`, `ETF_SYMBOLS = frozenset({"SPY", "QQQ"})`, `HOLDING_BETA_LOOKBACK_DAYS = 252`.
  - `industries_for(symbols: list[str], profile: Callable[[str], dict] | None, cache_path: Path, today: date) -> dict[str, str]`. ETF symbols → `"ETF"` with no call. A fresh cache entry (fetched < 30 days ago) → cached value, no call. Otherwise call `profile`, take `finnhubIndustry`, and cache `{"industry", "fetched"}`. An empty or missing field, a `LookupFailed`, or `profile is None` → `"Unclassified"`, **not cached**. A corrupt or missing cache file is treated as empty. Write the cache atomically (temp file plus `os.replace`).
  - `holding_betas(closes: dict[str, list[tuple[str, float]]], spy: list[tuple[str, float]]) -> dict[str, float | None]`. Per symbol: date-join with SPY, keep the last `HOLDING_BETA_LOOKBACK_DAYS + 1` closes, and take `beta_and_correlation(...)[0]` on the returns.
  - `fetch_holding_betas(symbols: list[str], today: date) -> dict[str, float | None]`. One `StockBarsRequest` for `symbols + ["SPY"]`, daily, `feed=DataFeed.IEX`, `adjustment=Adjustment.ALL`, starting 380 calendar days before `today`. Key dates with `bar.timestamp.date().isoformat()`, as `dashboard.fetch_spy_closes` does. Any exception → a warning and every symbol `None`.
  - `fetch_industries(symbols: list[str], today: date) -> dict[str, str]`. Builds a `FinnhubClient` from `FINNHUB_API_KEY` (missing → `profile=None`) and calls `industries_for`.

- [ ] **Step 1: Write the failing tests** (in `test_holdings_info.py`, using `tmp_path`):

```python
def test_etf_needs_no_lookup(tmp_path): calls=[]; out = hi.industries_for(["SPY"], calls.append, tmp_path/"c.json", D); assert out == {"SPY": "ETF"} and calls == []
def test_fresh_cache_hit_skips_call / test_stale_cache_refetches  # fetched 29 vs 31 days before D
def test_failure_and_empty_profile_are_unclassified_and_not_cached  # profile raises LookupFailed("HTTP 429"), and returns {}
def test_no_key_means_unclassified(tmp_path): assert hi.industries_for(["MSFT"], None, tmp_path/"c.json", D) == {"MSFT": "Unclassified"}
def test_corrupt_cache_is_ignored(tmp_path)  # file contains "not json"
def test_beta_of_a_one_and_a_half_times_spy_series():
    spy = _series(_wiggle(40, 0.0005, 0.01)); stock = closes whose daily returns are exactly 1.5x spy's
    assert math.isclose(hi.holding_betas({"X": stock}, spy)["X"], 1.5, rel_tol=1e-9)
def test_new_holding_has_no_beta():  # 10 closes → None
def test_beta_joins_on_date_not_position():  # stock missing 3 SPY dates still gives 1.5
```

`D = date(2026, 11, 18)`. `_series` and `_wiggle` come from `test_performance`.

- [ ] **Step 2: Run them.** `venv/bin/python -m pytest test_holdings_info.py -q` → FAIL (`ModuleNotFoundError: holdings_info`).
- [ ] **Step 3: Add the config constants and `FinnhubClient.profile`, then implement `holdings_info.py`** to the Interfaces above.
- [ ] **Step 4: Run.** `venv/bin/python -m pytest -q` → all pass.
- [ ] **Step 5: Smoke-test against the real APIs** (read-only): `venv/bin/python -c "import agent, holdings_info as h, datetime as d; t=d.date.today(); print(h.fetch_industries(['MSFT','SPY'],t), h.fetch_holding_betas(['MSFT'],t))"` → MSFT gets a non-"Unclassified" industry, SPY gets `"ETF"`, and MSFT's beta is a float near 1. `cache/industry.json` exists.
- [ ] **Step 6: Commit.** `git add fundamentals.py config.py holdings_info.py test_holdings_info.py && git commit -m "Look up holdings' industry (cached) and trailing-year beta"`

---

### Task 3: Page-model builders (`dashboard_view.py`) and log reasoning

**Files:**
- Create: `dashboard_view.py`
- Modify: `dashboard.py:159-196` (`fetch_decision_log`: also select `reasoning`)
- Test: `test_dashboard_view.py`

**Interfaces:**
- Consumes: holding dicts as produced by `dashboard.fetch_holdings`, plus `industry: str` and `beta: float | None` (added in Task 4).
- Produces (all pure):
  - `with_weights(holdings: list[dict]) -> list[dict]`: copies with `weight_pct` = value / total invested × 100.
  - `allocation(holdings) -> list[dict]`: `[{"industry", "value", "pct"}]`, grouped, pct of invested, sorted by value descending. `[]` for no holdings.
  - `weighted_beta(holdings) -> dict`: `{"beta": float | None, "covered_pct": float, "excluded": [symbols with beta None]}`. Beta is Σ value×beta / Σ value over holdings that **have** a beta. `None` if there are none.
  - `movers(holdings, n: int = 3) -> dict`: `{"leaders": [...], "laggards": [...]}` by `day_change_pct`. Leaders are the top n with pct > 0, laggards the bottom n with pct < 0. Each item is `{"symbol", "company", "day_change_pct"}`.
  - `tag_cycle(cycle: dict) -> dict`: a copy with `tag` and `summary`. Tag from **valid** trades: buys only → `"BUY"`, sells only → `"SELL"`, both → `"BUY+SELL"`, none valid but some rejected → `"REJECTED"`, no trades → `"HOLD"`. Summary: valid trades as `"ETN $2,000"` for a buy and `"AAPL −$1,500"` for a sell (U+2212 minus, whole dollars, comma thousands), joined by `" · "`, then `" · N rejected"` if any. No trades → `"No trades"`.
  - Each trade dict in `fetch_decision_log` gains `"reasoning": str | None`.

- [ ] **Step 1: Write the failing tests** in `test_dashboard_view.py`:

```python
H = [h("MSFT", 6000, "Software", 1.2, +1.0), h("JPM", 3000, "Banking", 0.9, -2.0), h("NEW", 1000, "Banking", None, -0.5)]
def test_allocation_groups_and_sorts(): assert [(a["industry"], round(a["pct"], 1)) for a in allocation(H)] == [("Software", 60.0), ("Banking", 40.0)]
def test_weighted_beta_skips_and_names_missing(): wb = weighted_beta(H); assert math.isclose(wb["beta"], (6000*1.2+3000*0.9)/9000) and wb["excluded"] == ["NEW"] and math.isclose(wb["covered_pct"], 90.0)
def test_all_cash_account(): assert allocation([]) == [] and weighted_beta([])["beta"] is None and movers([]) == {"leaders": [], "laggards": []}
def test_movers_split_by_sign(): m = movers(H); assert [x["symbol"] for x in m["leaders"]] == ["MSFT"] and [x["symbol"] for x in m["laggards"]] == ["JPM", "NEW"]
def test_tags(): BUY, SELL, BUY+SELL, HOLD and REJECTED cases; assert tag_cycle(rejected_only)["tag"] == "REJECTED"
def test_summary_text(): assert tag_cycle(cyc([buy("ETN", 2000), sell("AAPL", 1500), rejected("GD", 900)]))["summary"] == "ETN $2,000 · AAPL −$1,500 · 1 rejected"
```

Here `h(symbol, value, industry, beta, day_pct)` builds a holding dict, and `buy`, `sell` and `rejected` build trade dicts with `is_valid`.

- [ ] **Step 2: Run them.** `venv/bin/python -m pytest test_dashboard_view.py -q` → FAIL (`ModuleNotFoundError`).
- [ ] **Step 3: Implement `dashboard_view.py`, and add `reasoning` to `fetch_decision_log`'s SELECT and dict.**
- [ ] **Step 4: Run.** `venv/bin/python -m pytest -q` → all pass.
- [ ] **Step 5: Commit.** `git add dashboard_view.py dashboard.py test_dashboard_view.py && git commit -m "Build the dashboard's allocation, beta, movers and cycle tags"`

---

### Task 4: New template, page assembly and the top of the page

**Files:**
- Create: `dashboard_template.html`
- Modify: `dashboard.py` (`render_dashboard`, new `build_page`, `main`; delete `DASHBOARD_TEMPLATE`)
- Test: `test_dashboard_render.py`

**Interfaces:**
- Consumes: Tasks 1–3.
- Produces:
  - `build_page(*, mode, comparison, risk, holdings, account, decisions, behavioral, last_run, generated_at: str) -> dict`, with exactly these keys: `mode, generated_at, as_of` (the last comparison date), `last_run, account, comparison, risk, holdings` (with `industry`, `beta`, `weight_pct`), `allocation, weighted_beta, movers, decisions` (tagged), `behavioral`. Pure.
  - `render_dashboard(page: dict) -> str`: reads `dashboard_template.html` next to `dashboard.py` (`Path(__file__).with_name(...)`) and replaces `/*__PAGE_JSON__*/` with `json.dumps(page).replace("<", "\\u003c")`.
  - `main()`: the existing fetches, plus `fetch_industries`, `fetch_holding_betas` (today = `date.fromisoformat(markettime.fmt_et_date(markettime.now_utc()))`), and `perf.build_risk_grid(agent_points, spy_points)`; then `build_page` → `render_dashboard` → write. The CLI flags are unchanged.
  - Template contract: `<script>const PAGE = /*__PAGE_JSON__*/;</script>`, followed by one render function per section, each guarded so a missing or `None` section renders a "not available" note and doesn't throw. The ids later tasks fill: `#chart`, `#allocation`, `#movers`, `#holdings`, `#log`, `#behaviour`, `#footer`.

- [ ] **Step 1: Write the failing tests** in `test_dashboard_render.py`, with a small `sample_page()` fixture built from `build_page` on literal inputs:

```python
def test_page_is_self_contained():
    out = dashboard.render_dashboard(sample_page())
    assert not re.search(r'(src|href)\s*=\s*["\']https?:', out) and "@import" not in out and "fonts.googleapis" not in out
def test_script_text_in_data_cannot_break_out():
    p = sample_page(); p["decisions"][0]["trades"][0]["reasoning"] = "</script><img src=x onerror=alert(1)>"
    out = dashboard.render_dashboard(p)
    template = Path(dashboard.__file__).with_name("dashboard_template.html").read_text()
    assert "</script><img" not in out and out.count("</script>") == template.count("</script>")
def test_placeholder_replaced_and_data_round_trips():
    out = dashboard.render_dashboard(sample_page())
    blob = re.search(r"const PAGE = (.*?);</script>", out, re.S).group(1)
    assert json.loads(blob)["as_of"] == sample_page()["as_of"]
def test_build_page_keys():
    assert set(sample_page()) == {"mode","generated_at","as_of","last_run","account","comparison","risk","holdings","allocation","weighted_beta","movers","decisions","behavioral"}
```

- [ ] **Step 2: Run them** → FAIL (no `build_page`).
- [ ] **Step 3: Write `dashboard_template.html`: the shell, theme, header, summary cards and risk grid.**
  - CSS custom properties for both themes, from Global Constraints and the mockup's `.light` / `.dark` blocks. Dark applies under `@media (prefers-color-scheme: dark)` when `:root:not([data-theme="light"])`, and under `:root[data-theme="dark"]`. `body` gets an explicit background.
  - Theme switch in the header. It sets `data-theme` on `<html>` and persists it under the `localStorage` key `dash-theme`, with every access in try/catch.
  - Header: chrome title "Agent vs. SPY", "As of {as_of} close", a mode badge, and a stale-run banner when `last_run.stale` (keep today's wording).
  - Summary cards (4): Portfolio value · Cash (with % of equity, down-coloured below `account.min_cash_buffer_pct`) · Total return (sub: SPY % and excess pp) · Day P&L ($ and %).
  - Risk grid: the 14 metrics in the spec's order and captions, in a 4-column grid that drops to 2 columns under 900px and 1 under 560px. A `None` value shows "—" plus "needs {gate} trading days", using `risk.gates`. VaR shows % and $, with "{trading_days} days of history". Best and worst day show their dates.
  - Placeholder containers with the ids listed above.
  - Card styling: 1px top highlight `inset 0 1px 0 var(--sheen)`. Chrome gradient text only on the title and neutral numbers.
- [ ] **Step 4: Rewrite `render_dashboard`, add `build_page`, update `main`, and delete `DASHBOARD_TEMPLATE`.**
- [ ] **Step 5: Run.** `venv/bin/python -m pytest -q` → all pass.
- [ ] **Step 6: Live render and look.** Run `venv/bin/python dashboard.py --out /tmp/dash.html`, open it in a browser, and check both themes, the toggle surviving a reload, and the 1100px / 700px / 400px widths with no horizontal page scroll. Header numbers must equal the old page's (equity, total return, alpha, Sharpe, max drawdown).
- [ ] **Step 7: Commit.** `git add dashboard_template.html dashboard.py test_dashboard_render.py && git commit -m "Move the dashboard to a template with chrome theme, summary cards and risk grid"`

---

### Task 5: Agent vs. SPY chart

**Files:** Modify `dashboard_template.html`.

**Interfaces:** Consumes `PAGE.comparison.series` (`[{date, agent_equity, agent_index, spy_close, spy_index}]`). Port `renderLegend`, `renderChart` and `renderTable` from the pre-Task-4 `dashboard.py` (`git show main:dashboard.py`, around lines 636–860).

- [ ] **Step 1: Port the three functions into `#chart`,** keeping the crosshair, end dots, direct labels, first/last date labels and the "View as table" toggle.
- [ ] **Step 2: Restyle to the theme.** Gridlines use the border token. Agent is the heavier line (2.5px) in graphite `#2a2f35` on light and `#e6e9ec` on dark. SPY is 1.5px in a muted blue that passes 3:1 contrast against the card in both themes (check with the `dataviz` skill's validator). The tooltip uses card colours.
- [ ] **Step 3: Live render and look.** Same command as Task 4 Step 6. The crosshair works, the table toggle works, and the lines are distinct in both themes.
- [ ] **Step 4: Commit.** `git commit -am "Restyle the agent vs. SPY chart for the chrome theme"`

---

### Task 6: Industry allocation, movers, sortable holdings

**Files:** Modify `dashboard_template.html`.

**Interfaces:** Consumes `PAGE.allocation`, `PAGE.weighted_beta`, `PAGE.movers` and `PAGE.holdings`.

- [ ] **Step 1: `#allocation`.** Title "Industry allocation", caption "% of invested capital · as of {as_of} close". Bars use a silver gradient on the track token, with the value in monospace. A right-hand panel shows weighted beta in chrome serif ("vs. 1.00 S&P 500"), then "excludes {symbols}, no beta yet" when `excluded` is non-empty, then invested capital in $. On an empty allocation, show "All cash".
- [ ] **Step 2: `#movers`.** Two side-by-side panels, "Leaders" and "Laggards", "by day change %": ticker (monospace, bold), company, and the arrowed %. An empty side shows "None today".
- [ ] **Step 3: `#holdings`.** Columns in this order: Ticker · Company · Industry · Price · Beta · Shares · Value · Day % · Return $ · Return % · Weight. The polished-silver header has sort arrows. A click sorts and a second click reverses. Default sort is weight descending, nulls always last. The table scrolls sideways in its own wrapper. Shares show up to 4 decimals for fractional quantities (keep today's formatter). Beta `None` → "—".
- [ ] **Step 4: Live render and look.** Sort every column both ways. Check the narrow width. The weighted beta caption names any excluded names.
- [ ] **Step 5: Commit.** `git commit -am "Add industry allocation, movers and a sortable holdings table"`

---

### Task 7: Decision log, behaviour, footer, docs, ship

**Files:** Modify `dashboard_template.html`, `CLAUDE.md` (module table: `holdings_info.py`, `dashboard_view.py`, `dashboard_template.html`; update the `dashboard.py` row) and `.gitignore` (add `.superpowers/`). Regenerate `dashboard.html`.

**Interfaces:** Consumes `PAGE.decisions` (tagged, with trade `reasoning`) and `PAGE.behavioral`. Port `renderBehavioral` from `git show main:dashboard.py` (~line 945) with its explanatory notes.

- [ ] **Step 1: `#log`.** A fixed-height box (`max-height: 420px; overflow-y: auto`) with a sticky header row, newest first. Each row: ET timestamp · tag pill (`BUY` / `SELL` / `BUY+SELL` / `HOLD` / `REJECTED`; `REJECTED` uses the down colour) · summary · equity. A click expands the row to show each trade with side, notional, order status, `REJECTED: {rejection_reason}` when invalid, and `reasoning`. Rows are collapsed by default. All text goes through `textContent`, never `innerHTML`.
- [ ] **Step 2: `#behaviour`.** The ported behaviour metrics in the card-grid style, with notes in small text.
- [ ] **Step 3: `#footer`.** The total-return SPY caveat and the date-pairing caveat (wording from `git show main:dashboard.py`, ~line 551), plus "Generated {generated_at} · regenerate with `python dashboard.py`".
- [ ] **Step 4: Run.** `venv/bin/python -m pytest -q` → all pass.
- [ ] **Step 5: Live check against the agent's scorecard.** `venv/bin/python -c "import agent, sqlite3, performance as p, markettime as m, json; print(json.dumps(p.fetch_performance(sqlite3.connect('trading_agent.db'),'paper',m.now_utc())['since_inception'], indent=1))"`. Sharpe, volatility, max drawdown, beta and correlation must match the risk grid to 2 decimals. A mismatch means **stop and report it**; don't pick one silently.
- [ ] **Step 6: Full visual pass.** `venv/bin/python dashboard.py`, then open `dashboard.html`: both themes, three widths, log scroll and expand, every section populated, no console errors.
- [ ] **Step 7: Update the docs, add `.superpowers/` to `.gitignore`, and commit.** `git add -A dashboard_template.html CLAUDE.md .gitignore dashboard.html && git commit -m "Add the scrollable decision log and behaviour metrics; regenerate dashboard"`
- [ ] **Step 8: Check `run_daily.sh` compatibility.** `bash -n run_daily.sh` passes, and `venv/bin/python dashboard.py --mode paper; echo $?` prints `0`.
