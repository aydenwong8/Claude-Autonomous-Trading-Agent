# Dashboard redesign — design

Date: 2026-11-18
Scope: `dashboard.py` and the `dashboard.html` it writes. Nothing the agent reads changes.

## Why

The current dashboard works but the operator doesn't like looking at it. They
want two things from the rebuild:

1. **It should look good.** In their words, "the flashiness". The visual
   direction is a brushed-chrome look, settled through mockups (below).
2. **More metrics.** The page should show the same risk and return measures as the
   operator's student-managed investment fund (SMIF) dashboard, adapted to a bot
   with about four months of history.

It also needs to stay scannable. The decision-cycle log currently runs down the
whole page and has to become a contained, scrollable box.

The page should open with the numbers already there. It is regenerated after
every daily run by `run_daily.sh`, and that stays exactly as it is.

## Goals

- A restyled, self-contained `dashboard.html` in the chosen chrome look, with
  light and dark themes.
- The sections listed below, in that order, all computed from data the
  project already has or can fetch on the same API keys.
- Every new metric defined once, in the same place as the agent's own scorecard,
  so the dashboard and the prompt never disagree.

## Non-goals

- **The operator's personal portfolio.** They will adapt the format themselves
  later. A record of their own trades is a separate future project.
- 1Y, 5Y, year-by-year and monthly tables, and the SMIF "measurement window"
  toggle. With about 85 trading days of history they would be empty or noise.
  Everything here runs on daily data since inception.
- The look-through risk model (SPMO holdings and what-if analysis). That is a separate project.
- Any change to what the agent sees. `build_performance` / `your_performance`
  output and the decision prompt stay byte-identical, so `test_prompt_golden.py`
  must still pass.

## Anti-goals (a failure even if it technically works)

- A number on the dashboard that disagrees with the same-named number in the
  agent's scorecard.
- Chrome effects that make gains and losses or table figures harder to read.
- Any external request at view time: no web fonts, no CDN scripts. That is an
  existing project rule (CLAUDE.md, `dashboard.py` docstring).
- Breaking the scheduled run. `run_daily.sh` calls `dashboard.py --mode paper`,
  and that call and its exit-code behaviour must keep working.

## Constraints

- Runtime dependencies stay `alpaca-py`, `anthropic`, `python-dotenv`. Any new
  HTTP goes through the standard library, as `fundamentals.py` already does.
- Output is one HTML file with inline CSS, JS and SVG.
- Timestamps shown go through `markettime` (ET).
- Paper/live stays a flag, not a code path.
- Prerequisite: the working tree currently has uncommitted changes to
  `dashboard.py`, `performance.py` and `CLAUDE.md`, which switch SPY to
  total-return closes. Commit those before starting, so this work and that fix
  stay separate and scheduled runs don't record `code_dirty`.

## Visual design (decided with the operator)

Reference mockup:
`.superpowers/brainstorm/36465-1795038875/content/chrome-v2.html`.
That folder is gitignore-worthy scratch, so copy the mockup into the spec folder
if it needs to persist.

- **Two themes, one page.** Light is the default. It follows
  `prefers-color-scheme`, and a switch in the corner overrides it. The override
  is remembered in `localStorage`, wrapped in try/catch, and the page must
  render correctly without it.
- **Light theme ("A", brushed silver):** pale steel background
  (`#f4f5f7 → #e7e9ec`), cards with a faint diagonal gradient
  (`#fcfcfd → #eff1f3`) and 1px `#cfd3d8` borders, graphite ink `#1d2126`.
- **Dark theme ("B", gunmetal):** radial charcoal background (`#2b2f35 → #16181b`),
  cards `#23272c → #1a1d21`, borders `#33383f`.
- **Chrome lettering** (a vertical metallic gradient clipped to text) goes only on
  the page title and **neutral** headline numbers (value, cash, Sharpe, beta…).
  Gains and losses are plain green or red with ↑/↓ arrows in both themes
  (light `#2f7a4f` / `#b0413e`, dark `#5fcf92` / `#f07a72`).
- **Polished-silver table header** in both themes: a horizontal-band gradient
  with near-black text.
- **A 1px top highlight** on every card (`inset 0 1px 0`), white in light and
  ~6% white in dark. This is what makes the grey read as metal.
- **Silver-gradient fills** on the sector bars.
- **Typography:** serif for headline numbers and the title, monospace for small
  uppercase labels and all table figures, sans for body text. Fixed-width
  digits (`font-variant-numeric: tabular-nums`) everywhere. Because web fonts
  are ruled out, use system stacks: `ui-serif, "New York", Georgia, serif` /
  `ui-monospace, "SF Mono", Menlo, monospace` / `system-ui, sans-serif`.
  The mockups used Fraunces/Plex, and the system fonts are a deliberate
  substitute (builder's call, flagged).
- **Layout:** card grids of 4 columns, collapsing to 2 and then 1 on narrow
  windows. No horizontal page scroll. The holdings table may scroll sideways
  inside its own container.

## Page sections, top to bottom

Every card shows a small "as of {ET date} close" or a window note where the
SMIF page does. A metric that needs more history than exists shows "—" with
"needs N trading days", as the current Sharpe tile does. Never show a number
computed on too few points.

### 1. Header
Title "Agent vs. SPY", as-of date, paper/live badge, theme switch, and the
existing stale-run warning (`fetch_last_successful_run`) when it fires.

### 2. Summary cards (4)
Portfolio value · Cash (with % of equity, red below the 5% buffer as today) ·
Total return since inception (sub: SPY return and excess in pp) · Day P&L ($ and %).
Same sources as the current tiles.

### 3. Risk and return grid
Daily returns since the first decision cycle, rf = 0, 252-day annualisation.
Sub-captions state the basis, as SMIF does.

| Metric | Definition |
|---|---|
| Annualised return | existing `metrics.compute_annualized_return` (gated at 63 days) |
| Annualised volatility | stdev(daily) × √252 (`performance.annualized_vol_pct`) |
| Sharpe | existing definition |
| Sortino | mean(daily) / downside deviation × √252, where downside deviation = √(mean(min(r,0)²)) over all days |
| Max drawdown | existing |
| Current drawdown | from the running peak |
| Beta vs SPY | `performance.beta_and_correlation` on the date-joined series |
| Correlation to SPY | same |
| Annualised alpha | Jensen's: (mean(r_p) − β·mean(r_m)) × 252 |
| Tracking error | stdev(r_p − r_m) × √252 |
| Information ratio | mean(r_p − r_m) × 252 / TE |
| 95% 1-day VaR | historical: 5th percentile of daily returns, shown as % and as $ of current equity, with the day count it rests on |
| Best / worst day | max / min daily return, with dates |
| Up days | % of days with a positive return |

Gates: ratio metrics use `performance.MIN_RETURNS_FOR_RATIOS` and beta-family
metrics use `MIN_RETURNS_FOR_BETA`. The VaR card says how few points it rests on.

**Where the code lives:** new pure functions go in `performance.py` beside the
existing ones (one definition each), taking plain return lists. `build_performance`
does not start calling them, so the prompt is unchanged. The dashboard's own
`compute_sharpe` and drawdown code should switch to the `performance.py`
versions if that doesn't change their output. Builder to confirm on real data;
if any value moves, stop and report it, don't silently pick one.

Alignment: `performance.py` joins agent and SPY on date, while `dashboard.build_comparison`
pairs by position. The new SPY-relative metrics use the date join, matching the
scorecard. The chart may keep its position pairing.

### 4. Agent vs. SPY chart
Keep the existing SVG chart (indexed to 100, crosshair, end labels, "view as
table"), restyled to the theme. Series colours must stay clearly distinct in
both themes and pass contrast (use the `dataviz` skill when building). Agent
should be the more prominent line.

### 5. Sector allocation + weighted beta
- Left: horizontal silver bars, % of **invested** capital by industry, sorted
  descending.
- Right: weighted beta (Σ weight × per-holding beta over invested capital,
  labelled "vs. 1.00 S&P 500") and invested capital in $.
- **Industry source (builder's call, flagged):** Finnhub `stock/profile2`
  `finnhubIndustry`, which uses the existing `FINNHUB_API_KEY`. Cache per symbol
  under `cache/` and refresh after 30 days. SPY/QQQ and other ETFs show
  as "ETF". A failed lookup shows "Unclassified", never drops the holding. Finnhub's
  industries are not GICS sectors. Label the card "Industry allocation" so it
  doesn't claim otherwise.

### 6. Movers
Leaders and laggards: the top 3 and bottom 3 holdings by day change %, with
ticker and company name.

### 7. Holdings table (sortable)
Columns: Ticker · Company · Industry · Price · Beta · Shares · Value · Day % ·
Return $ · Return % · Weight. Click a header to sort, and click again to reverse. Default sort
is weight, descending. Return $ and % are the broker's unrealised P&L against
average entry, as today.

**Per-holding beta (builder's call, flagged):** daily returns against SPY over the
trailing 252 trading days, from one batched Alpaca daily-bars request
(total-return adjusted, IEX feed, as SPY is fetched today). A name with fewer
than `MIN_RETURNS_FOR_BETA` days shows "—" and is excluded from the weighted beta.
Weighted beta's caption then says so.

### 8. Decision log (contained, scrollable)
- A fixed-height box (about 420px) that scrolls internally, newest first, with a sticky header row.
- One row per cycle: ET date and time · tag (`BUY`, `SELL`, `BUY+SELL`, or `HOLD` when it
  made no trades) · a one-line summary (e.g. "ETN $2,000 · AAPL −$1,500", or
  "No trades") · equity. Rejected trades are shown and tagged `REJECTED`, never dropped.
- A row can expand to show each trade's `reasoning` (already in `trades`) and
  order status. Collapsed by default.

### 9. Behaviour metrics
The existing content (turnover, rejection stats, decision consistency, with
their explanatory notes), made compact in the same card grid style.

### Footer
Existing caveats (total-return SPY, the pairing note), set small.

## Code shape

- Moving the HTML/CSS/JS out of the Python string into a template file next to
  `dashboard.py` is allowed and encouraged. The output must still be one
  self-contained file.
- Data for the page stays a single JSON blob embedded in the page, separate
  from layout. This is the seam the operator will reuse for their own portfolio
  later.
- All fetches keep failing soft per section: a failed industry or beta lookup
  degrades that column, it doesn't fail the page. The top-level exit code
  semantics `run_daily.sh` relies on stay the same.

## Testing and verification

- Unit tests for each new `performance.py` function on hand-computed series
  (style of `test_performance.py`), including the below-gate → `None` paths.
- Test industry lookup: cache hit, cache expiry, failure → "Unclassified",
  ETF → "ETF".
- `venv/bin/python -m pytest -q` passes, including the golden prompt test locally.
- Generate the real page with `venv/bin/python dashboard.py` and check it by
  eye in both themes and at a narrow width. Confirm the headline numbers match the
  agent's latest `your_performance` (Sharpe, vol, max drawdown, beta, correlation).
- Commit the regenerated `dashboard.html` as the repo already does.

## Left to the builder

Exact spacing and sizes, chart series colours (within the contrast rule), the
theme switch's design, expand/collapse interaction details, and whether to split
`dashboard.py` into smaller modules.
