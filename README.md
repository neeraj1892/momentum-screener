# Momentum — Quantitative Trading Platform for Indian Equities

A fully deterministic, modular quant platform for the Nifty Total Market (~750 NSE names). Seven strategies (momentum, value, swing, breakout, mean reversion, trend following, next-day brackets) run over standardized engineered features, gated by a 7-class market regime engine and a shared risk engine with position sizing, sector exposure caps, correlation control, and a drawdown circuit-breaker. Positions live in one of **two books** — a trading book (R-based management, per-strategy hold windows) and a long-term core book (stage-trail exits, tranches, XIRR, dividends) — plus a standalone `compounders` quality-durability screen for the core book. A watchlist evaluates trigger conditions on symbols you don't yet hold. A separate Recommendation Analyzer performs independent due diligence on tips from external advisory services, importable straight from Google Sheets. No AI or LLM is involved in any stock selection — every score is reproducible arithmetic, traceable to individual factor contributions and historical performance.

> This tool produces quantitative analysis, not investment advice. Momentum strategies lose money in adverse markets; position sizing and final judgement are yours. Read the Honesty & Limitations section before trusting any number with real money.

---

## Quick Start

Requires [uv](https://docs.astral.sh/uv/):

- macOS/Linux: `brew install uv` or `curl -LsSf https://astral.sh/uv/install.sh | sh`
- Windows (PowerShell): `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`

```bash
cd momentum-screener
uv sync                                   # installs pinned Python 3.12 + deps, incl. the `screener` command
uv run screener ui                        # dashboard at http://127.0.0.1:8765
```

First useful session:

```bash
uv run screener platform        # run all 7 strategies (first run: ~10-20 min downloading ~500 histories over the network; seconds after, from .cache/)
uv run screener calibrate --years 5   # build historical evidence (P(T1), EV) — ~5-15 min depending on history depth; do this once, re-run quarterly
```

Data is cached in `.cache/` so subsequent runs the same day take seconds. Fallback without uv: `python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt` (Python 3.10+) — then run `python -m screener ...` instead of `uv run screener ...`.

---

## Data Sources & Providers

### Enabled by default (zero setup)

| Source | What it supplies | Notes |
|---|---|---|
| **Yahoo Finance** (`yfinance`) | Daily OHLCV for all NSE stocks (`eod_prices`), best-effort fundamentals — ROE, D/E, cash flow, growth, margins, PE, institutional holding, dividend yield (`fundamentals_basic`); quarterly + annual balance sheet/cash-flow statements (`fundamentals_detailed`, `annual_financials`); dividend history; ~9 NSE sectoral index return series (`sector_indices`) | No API key. Unofficial API — occasionally rate-limited or stale. The only implemented provider today. |
| **NSE archives** | Nifty Total Market constituent list (~750), refreshed on every scan | Free official CSV; a bundled snapshot (`data/niftytotalmarket_snapshot.csv`) is the fallback when NSE is unreachable. |
| **NSE event calendar** (`nselib`) | Earnings-results dates, auto-merged into `earnings.csv` on `screener scan` | Same anti-bot fragility class as the rest of `nse_provider.py` — degrades gracefully, never blocks a scan; manual entries in `earnings.csv` always win over auto-fetched ones. |
| **Benchmark** | Nifty 50 (`^NSEI`) via Yahoo | Drives regime detection, relative strength, beta. |

What the default setup **cannot** see: intraday prices, order book, options chain, live quotes, official market breadth. Delivery percentage and FII/DII flows are fetched via the `nse` provider (see below) and now have real consumers (delivery trend feeds volume scoring; FII/DII feeds a regime tilt). Promoter pledging has no free source at all — see "Promoter pledge" below. Features needing an unavailable capability stay dark and anything depending on them degrades gracefully (missing fundamentals score neutral-50; strategies missing required features disable themselves with an explanation).

### Declared providers (config-flip away, implementation pending)

Enabling any of these today is safe — the platform reports them as "implementation pending" and continues. When a provider class is implemented and registered, its capabilities activate automatically with **zero strategy-code changes**.

| Provider | Would unlock | To enable |
|---|---|---|
| `zerodha_kite` | `intraday_prices`, `live_quotes`, `order_book`, `options_chain` | Kite Connect subscription (~₹500/mo) + `api_key`/`access_token` in config + provider class. Richest single upgrade. |
| `upstox` | `intraday_prices`, `live_quotes`, `order_book` | Free API with an Upstox account + `api_key` + provider class. |
| `fyers` | `intraday_prices`, `live_quotes` | Fyers API credentials + provider class. |
| `alphavantage` | `intraday_prices`, `fundamentals_basic` (second source) | Free API key (rate-limited) + provider class. |
| `twelvedata` | `intraday_prices` | API key + provider class. |
| `polygon` | `intraday_prices`, `options_chain` | Paid key; limited India coverage. |
| `tradingview` | `eod_prices` (verification source) | No official API; scraping fragility. |

`nse` (`delivery_data`, `fii_dii_flows`, earnings calendar) is already implemented (`screener/data/nse_provider.py`, via `nselib`) and **enabled by default** — it's not in the table above because it isn't pending, it's live. It's the anti-bot-fragile class of scraper (session/cookie handling, no official API), so every fetch degrades gracefully and never blocks a scan. `market_breadth_official` is the one capability it doesn't yet supply — breadth is computed from constituent closes vs. 200-EMA instead.

### Concall/quarterly/annual-results analysis — feasibility verdict

**Quarterly financials ship today, free.** Yahoo Finance (already imported, no new dependency) exposes `.quarterly_financials` — revenue and net income by quarter — via `fundamentals_detailed`. NSE coverage through yfinance is patchy but it costs nothing and is already installed, so this slice is on by default (see "Earnings & results analysis" below).

**Concall transcripts and full annual reports do not ship.** Getting the raw text requires either scraping NSE/BSE announcement PDFs (anti-bot, brittle sessions) or a paid aggregator (Trendlyne/Tijori) — plus a PDF-parsing dependency and an LLM summarization client, none of which exist in this repo today. `get_concall_text` / `get_annual_report_text` exist on `MarketDataProvider` as documented no-op stubs (return `None`) so the interface is ready when someone builds that provider; nothing is implemented, no network calls, no new package. Note this stays presentation-only, off by default, and never touches stock selection — "No AI or LLM is involved in any stock selection" (above) still holds.

### How to enable / add a provider

1. Flip the flag in `config.yaml`:
   ```yaml
   providers:
     zerodha_kite: {enabled: true, api_key: "...", access_token: "..."}
   ```
2. Run `uv run python -m screener strategies` — it shows active providers, pending ones, the combined capability set, and which strategies/features are ready or disabled and why.
3. To actually implement one: write a class with three methods (`get_ohlcv`, `get_benchmark_ohlcv`, `get_fundamentals` — see `screener/data/provider.py`), declare its `capabilities`, and register a factory in `PROVIDER_REGISTRY` (`screener/data/providers.py`). Everything downstream — features, strategies, Recommendation Analyzer import enrichment — picks it up automatically.

### The capability → feature → strategy chain

Providers declare **capabilities** → the feature engine computes only **features** whose capabilities exist → each strategy declares **required features** and disables itself when they're missing:

- `eod_prices` → price history, EMA alignment, ATR, volatility, beta, RS (+ full RS line, RS-at-new-high), sector strength, breadth, liquidity, patterns (incl. pullback-reclaim, multi-leg VCP), zigzag pivots → powers all seven strategies. (`filters/patterns.py::breakout_retest` is implemented and unit-tested but has no production caller yet — not part of any strategy or the watchlist today.)
- `fundamentals_basic` → fundamental quality, valuation, earnings growth, institutional ownership, dividend yield → **required by the Value strategy** (it disables without them); optional boost for Momentum.
- `delivery_data` → delivery % as a 5d/20d **trend**, not a single day's reading → feeds Momentum's and the Reco Analyzer's volume scoring.
- `fii_dii_flows` → a mild regime-confidence tilt on strongly one-sided FII flow (`regime.py::fii_dii_tilt`) — the first real consumer; an uncalibrated literature prior, clearly labelled.
- `intraday_prices` / `order_book` / `live_quotes` → true intraday entries for the Next-day-brackets strategy (today it works honestly from EOD data).
- `options_chain` → OI-based support/resistance (future analysis dimension in the Recommendation Analyzer, flag exists).
- `fundamentals_detailed` → quarterly revenue/profit yoy block, 8-quarter revenue/margin trend, ROCE, net-debt trend, interest coverage, OCF/PAT, `fundamental_coverage_pct` (`analysis_quarterly_results`, on by default — yfinance declares this capability).
- `annual_financials` → the `compounders` screen's multi-year ROE/CAGR/D-E/OCF-PAT durability checks (yfinance `.financials`/`.balance_sheet`).
- `sector_indices` → real NSE sectoral-index return series for the sector-intelligence table (rank, rank-change, quadrant), replacing the old constituent-averaged sector number wherever it was consumed (the momentum RS blend, sector RS reporting).

### Universe, caching, freshness

The universe is the Nifty Total Market (~750 names — Nifty 500 plus the Midcap/Smallcap/Microcap 250 tail), EQ series only, minus dummy entries, with tradability floors (price ≥ ₹100, 20-day traded value ≥ ₹20 Cr, no abnormal circuit history). Price caches expire after 12h, fundamentals after 48h (`data.cache_ttl_hours`); the constituent list refreshes every scan. `--refresh` on any command forces a full re-download. **Point-in-time universes:** drop dated constituent CSVs into `data/universe_history/` (named `YYYY-MM-DD.csv`) and backtests/calibration can use the list as it stood, removing survivorship bias; without them every historical statistic carries an explicit survivorship warning. **Long-horizon data:** `data.long_lookback_days` (~2500 sessions, ~10 years) is a separate, opt-in deeper fetch used only when a computation genuinely needs weekly/monthly bars (the `compounders` screen, long-term Stage classification) — it never inflates the cost of an ordinary daily scan.

---

## Commands

Global flags: `--config path/to/config.yaml`, `--refresh` (ignore caches).

| Command | What it does |
|---|---|
| `platform` | The full pipeline: providers → features → 7-class regime → all active strategies → risk-engine portfolio (sizing, sector caps, correlation flags, circuit breaker) → report with factor contributions. `--json report.json` for machine output. |
| `strategies` | Which strategies are ready/disabled given current providers, their horizons and regime activation maps. |
| `scan` | Focused daily screen: top-2 momentum picks (or value picks in a bear regime) with full trade plans. `--show-rejections` explains every rejected stock. |
| `analyze SYMBOL` | Deep-dive one stock; gates reported but not enforced. |
| `daytrade` | Up to 3 next-morning bracket orders (2–5% targets, 1–3 day holds) with exact position sizing. `--capital 500000` overrides capital; `--backtest --years 3` validates the setups historically. |
| `monitor` | Re-evaluates open positions from `positions.yaml`, book-aware: the trading book gets an R-based verdict (HOLD / MOVE STOP TO ENTRY / BOOK HALF / WARN / EXIT), the core book gets `stage_trail`'s verdict (HOLD / REDUCE / EXIT off a weekly 150-MA close, never a time clock). |
| `history` | Every pick ever issued and its outcome (T1/T2 hit, stopped, expired, needs-update) + process-adherence score. `--update` refreshes outcomes, `--verbose` shows original reasoning. |
| `calibrate --years 5` | Replays historical setups → empirical P(T1)/P(T2)/EV by score band, with Wilson intervals. Re-run quarterly or after threshold changes. |
| `backtest --years 5` | Positional strategy simulation: win rate, drawdown, Sharpe, profit factor, expectancy gross **and post-tax**. `--start/--end` for regime slices. `backtest.exit_mode: trail` + `pyramid: true` in config test let-winners-run variants. |
| `reco import <url-or-file>` | Import recommendations from a Google Sheets link, CSV, XLSX, or JSON (see below). `reco preview` = dry run. |
| `reco analyze` | Score every imported recommendation: 9 components, regime fit, health, verdict, entry validation, portfolio fit, advisory-vs-system comparison. |
| `reco add/remove/list/analytics/map/mappings` | Manual entry, service performance analytics, ticker-mapping management. |
| `validate-strategy NAME` | Strategy-agnostic walk-forward validation harness: builds the same feature set any strategy consumes, walks the candidate's own stop/T1/T2, and gates on an embargo-purged, FDR-disciplined, bootstrap-CI holdout — the exact machinery `narrative-backtest` uses, generalized to any strategy. Writes `strategy_validation_<name>.json`; never flips the strategy on by itself. `--years`/`--symbols` scope the run. |
| `compounders` | Quality-durability screen for the long-term core book: ROE consistency across years, clean multi-year revenue/profit CAGR, flat-or-falling D/E, OCF/PAT, positive sector RS, genuine weekly Stage 2 — deliberately skips the momentum risk vetoes (parabolic/RSI/beta exclusions would wrongly exclude real compounders). See below for the exact, undisclosed-tolerance details of each check. Outputs a ranked list with a 3-level tranche plan (initial / add-on-pullback / add-on-breakout) and no fixed price target. Labelled "screen, not backtested advice." |
| `microcaps` | Dual-horizon (short-term trading + long-term investing) screen over the separate Nifty Microcap 250 universe, through twelve named-check lenses including six investor personas (Jhunjhunwala, Buffett, Kacholia, Bakshi, Greenblatt, Cassel). Cap tier is index-membership-first, `market_cap` only a fallback. NOT CALIBRATED, no backtest. See below for the full detail. |
| `narrative-backtest` | Point-in-time replay backtest of the Stage + Wave narrative engine: 3 pre-registered primary hypotheses (stage separation, action-within-Stage-2, risk-vs-drawdown), each reported with a Newey-West t-stat, block-bootstrap CI, survivorship-sensitivity bound, and a regime-conditional breakdown, plus an exploratory cross-sectional IC panel (sign-consistent, FDR-disciplined). (`narrative/backtest.py::parameter_sensitivity_sweep` — a plateau/spike verdict over a config-parameter grid — is implemented and unit-tested but not called by this command or wired into its report yet; it's not part of the output today.) `--report` is read-only. **There is no `--fit` flag — omitting `--report` IS the write path**: a bare `screener narrative-backtest` fits against the embargoed holdout and, if the gate passes, WRITES `narrative_backtest.json`, changing future narrative scores, with no confirmation prompt. The dashboard's equivalent trigger requires typing a confirmation phrase first; the bare CLI invocation does not — always pass `--report` unless you specifically intend to refit. |
| `ui` | Web dashboard with background monitoring + desktop notifications. |

## Dashboard (`screener ui`)

Main page: a first-run "Start here" onboarding card; a persistent not-investment-advice banner; open positions with auto-refreshed R-based verdicts (HOLD / MOVE STOP TO ENTRY / BOOK HALF / WARN / REDUCE / EXIT, every 30 min, macOS notification on any change) showing R-multiple, ₹ P&L beside %, and greyed-out tooltips wherever a stop/target/hold-window is a silent config default rather than something you set; a verdict legend; a **watchlist** (add a trigger price/type/stop/target — "watch this" from any pick — evaluated on the same monitor cycle, surfaced as TRIGGERED/APPROACHING/INVALIDATED/EXPIRED); a **"Trade today?" panel** (regime, breadth, index distribution-day count, follow-through-day flag, circuit-breaker state, and the `new_entries_allowed` bool the scan itself honors); latest picks with grades, factor breakdowns, plain-language translations of every scorer string, and concrete position sizing (Shares / Amount ₹ / You-risk ₹) on every row, plus an "I bought this" button that pre-fills the add-position form; "I sold this" on any open position (exit price/date → a `closed_positions` ledger with realized P&L, summarized as "N closed: xW/yL, net +₹Z" — separate from the ✕ "remove (mistake)" button, which drops a position with no ledger entry); a **portfolio panel** for the core book (cost basis, market value, unrealized P&L, XIRR, dividend income, allocation % — tranche-aware); a **sector table** (rank, rank-change, quadrant per sector); next-day brackets; pick history with expandable original reasoning; alert log. Auto-runs a full scan weekdays at 16:15 (`ui.daily_scan_time`). Research-grade controls (the narrative-backtest report/fit runner) sit behind an "Advanced" toggle, off by default. The **Recommendation Analyzer tab** (top-left link) has the sortable comparison dashboard, add/import forms, Google Sheets preview-and-commit flow, portfolio fit, and service analytics.

## Recommendation Analyzer + Google Sheets import

Evaluates externally-recommended stocks with identical quantitative standards regardless of source (enforced by test — the service name is metadata only). Paste a shareable Google Sheets link in the UI or run `reco preview "<link>" --service "MyAdvisor"`. The importer reads every worksheet, auto-detects headers, and infers columns from flexible vocabularies ("Call Price"→entry, "Objective"→target, "Cut Loss"→stop). Company names resolve to NSE tickers through exact match → your confirmed mappings → alias database → NSE master data → fuzzy matching; ambiguous names are never guessed — they come back REQUIRES_REVIEW with ranked candidates, and your confirmation is remembered forever. Missing entry/target/stop never block import: the existing plan engine suggests levels with confidence, reason, method, and provenance; advisory values are never overwritten, and the analyzer tracks "advisory followed" vs "system levels followed" performance per service. Every row lands in exactly one status bucket with a suggested fix — nothing is silently discarded.

## Stage analysis & Market Narrative engine

Every scanned symbol is independently annotated by two engines that don't feed the scoring/ranking path at all — they partition and explain, they don't select:

- **Stage analysis** (Weinstein's 4-stage classification, `screener/stage.py`) buckets every symbol into Stage 1 (basing) / 2 (advancing) / 3 (topping) / 4 (declining), with sub-stage maturity (1A/1B early/late-basing, 2A–2D early-breakout through extended, 3A/3B, 4A–4C) off the 150-day MA and its slope. Rendered as a sortable, filterable table on the dashboard.
- **Market Narrative** (`screener/narrative/`) composes, per symbol: the stage, a heuristic Elliott-style wave read (explicitly *not* rule-validated Elliott Wave — a labelled heuristic), a confluence/consistency check across timeframes, bull/bear evidence checks, a stage-health scorecard, a risk score and category, an opportunity score, scenario probabilities with invalidation levels, and a recommended action (Buy/Hold/Reduce/Watchlist/Avoid/Wait) — every heuristic number is tagged "(heuristic · not backtested)" unless a holdout-gated calibration artifact backs it (see `narrative-backtest` above). A held symbol currently in a healthy pullback surfaces an "Add on Pullback — you hold this" card, distinct from the same signal on a symbol you don't own.

## Trade Quality Score (TQS)

Every pick carries a TQS block — see `TQS_DESIGN.md` for the full statistical design and the retail-facing explanation. Today it reports **UNCALIBRATED** honestly: the evidence ledger records every scored pick's feature snapshot, outcomes resolve daily, and once ≥100 pooled (≥300 per-strategy) outcomes exist, `screener tqs recalibrate` fits weights (measured Information Coefficients with shrinkage — nothing hand-picked), builds monotone calibration tables, validates on an embargoed holdout, and activates versioned artifacts *only if* the new fit beats the incumbent out-of-sample. Then set `tqs: {engine: calibrated}` in `config.user.yaml` and picks show a calibrated success probability with its interval, sample size, and base-rate lift. `screener tqs status` shows evidence progress; `screener tqs rollback` re-activates the previous artifact version. The entire quantitative engine is replaceable behind a stable interface — the domain model, API, UI, persistence, and explanations never change when the mathematics does (enforced by architecture tests).

## Two books: trading vs. core

Every position carries a `book: "trading" | "core"` field (existing `positions.yaml` entries with no `book` default to `"trading"` — fully backward compatible). The **trading book** keeps the R-based ladder above. The **core (long-term) book** runs a completely different `stage_trail` exit engine instead: HOLD while Stage 2 and price is above a *rising* 150-day MA; REDUCE on Stage 3 (or a late/extended sub-stage) plus real distribution evidence; EXIT only on a **weekly** close below the 150-MA or a Stage 4 classification — never on a holding-day clock, never on the trading book's momentum ladder. Its trailing stop ratchets as `max(150-day MA, high-water-mark − trail_atr_mult × ATR)`. Capital can be split explicitly (`risk_engine.core_capital` / `trading_capital` in `config.yaml`); leaving both unset keeps every pre-existing config's behavior unchanged (100% of `capital` counts as the trading book). The core book is exempt from the drawdown circuit-breaker — a trading-book losing streak should never shrink or block a long-term position.

Core-book positions are tranche-based: `add_position` appends a new tranche to an existing symbol rather than rejecting a duplicate (superseding the earlier hard-reject-until-tranche-support stopgap). The portfolio panel (dashboard + `GET /api/portfolio`) reports weighted-average cost, market value, unrealized P&L, **XIRR** (hand-rolled Newton's-method solver — no new dependency) on the actual dated cashflows, dividend income (`yf.Ticker().dividends`), and per-tranche LTCG (>12 months, 12.5%) vs. STCG (20%) tax treatment, replacing the old single-flat-STCG assumption.

## `screener compounders` — quality-durability screen

A standalone screen for the core book, not a scored/ranked scan strategy. The exact checks, precisely (not the marketing-rounded version):

- ROE ≥15% in at least 3 of the last (up to 4) years, with low year-to-year variance.
- Revenue CAGR positive, and a **net-income** CAGR positive with **no loss-making year** in the window — this is a profit-growth proxy, not a true EPS CAGR (share count outstanding isn't tracked by this provider), and "no collapse year" means never *loss-making*, not never a steep decline: a single year where profit drops 90% still passes as long as it stayed positive.
- D/E "flat-or-falling": the most recent reading must be no more than **5% above** the oldest reading in the window — an undisclosed tolerance, and the comparison is newest-vs-oldest only, not monotonic across every year in between.
- OCF/PAT >0.7 (cash-quality-of-earnings), positive sector relative strength, and a genuine **weekly** Stage 2/2A/2B classification (using the opt-in `data.long_lookback_days` deep fetch — not the same daily-chart-in-costume read that a short lookback silently falls back to).

Deliberately skips the momentum strategies' risk vetoes (parabolic/RSI/beta exclusions would incorrectly disqualify real compounders by construction). Output is a ranked list, sorted by a durability score derived from the checks above (the CLI's own output stays alphabetical; only the dashboard panel is ranked), with a 3-level tranche plan — initial entry, add-on-pullback (to the rising 150-MA), add-on-breakout (52-week high) — and no fixed price target, honestly labelled "screen, not backtested advice."

## `screener microcaps` — dual-horizon micro-cap screen

A standalone screen over its **own, separate universe and cohort** — the Nifty Microcap 250, not the main scan's Nifty Total Market universe. Since the Total Market switch above, the Microcap 250 is a *subset* of the main scan's symbols, so a name can appear here and be absent from the momentum picks purely because `universe.min_adtv_crore` (₹20 Cr/day) rejected it there — this screen uses its own, deliberately looser floors (`microcap.min_price: 10.0`, `microcap.min_adtv_crore: 0.5`). The dashboard panel and CLI output both say this explicitly.

Cap tier is a **hard market-cap ceiling, not just the index name**: NSE's own Microcap 250 is rank 251-500 by market cap across the broader universe, which in practice routinely includes names well above what most Indian retail/brokerage taxonomies call "micro-cap" — confirmed in production use, where the screen surfaced what read as small-caps despite the index's name. So `market_cap` (one raw yfinance field, unit unverified) is checked against `microcap.micro_cap_max_crore` (₹1,000 Cr) for every Microcap-250 member: under the ceiling, tier stays "micro"; **above it, the tier is relabeled to "small" (or "mid_or_larger"), overriding the index name** — a disagreement is never silently reconciled (`agrees: false`, and `basis: "market_cap_relabel"` on the result). A symbol with no market cap to check keeps the index's own "micro" read but flagged `basis: "index_membership_unconfirmed"`, never silently trusted either way. The screen runs **two independent shortlists** off this split — "micro" and "small" — each up to `microcap.shortlist_size`, so the (usually more numerous) relabeled-small names can never crowd the true micro-caps out of contention; the report and every surface (CLI, API, dashboard) present them as two separate lists, never one mixed one.

Twelve named-check lenses score every shortlisted symbol on two independent axes — a short-horizon trading read (market trend, stage, technicals, index performance, liquidity) and a long-horizon investing read (six investor-persona lenses — Jhunjhunwala, Buffett, Kacholia, Bakshi, Greenblatt, Cassel — plus capital and liquidity, sign-flipped for the long book). Missing inputs lose their vote via proportional weight redistribution rather than a neutral-50 fill; a lens with nothing computable returns `score: None`, never a fabricated number.

Data gaps, reported honestly rather than hidden: no enterprise value or EBIT (Greenblatt is a Magic-Formula **proxy** — ROCE + an earnings-yield proxy `1/PE` — and says so in its own verdict text); no float, no insider-buy data, no forensic-accounting detail for Bakshi's torpedo-avoidance checks beyond what `interest_coverage`/`net_debt_trend`/`ocf_pat_ratio` already give; promoter/pledge data is the same manual `shareholding.csv` the rest of the platform uses — when it's absent, the Bakshi and Cassel lenses say "partially blind" in their reasons rather than passing silently. Deep fundamentals fetches only run for the top `microcap.shortlist_size` (25) symbols by a cheap technical-composite ranking — the same shortlist-only cost discipline as `compounders`. Delivery-percentage data currently degrades to "missing" in practice (`get_delivery_data` is called on whichever single provider is passed in, matching `compounders`'s own calling convention, rather than routing through the capability-aware provider stack) — a known limitation, not a fabricated reading.

Ships **NOT CALIBRATED** like the Recommendation Analyzer's decision layer: every weight and threshold is a declared prior, never validated on a holdout, and there is no backtest behind this screen at all (no dated point-in-time micro-cap universe exists to make one honest). `uv run screener microcaps --symbols SYM1 SYM2 --json out.json`, `POST /api/microcaps` + `GET /api/microcaps/status`, or the dashboard panel.

## Sector intelligence

Replaces the old single 63-day equal-weight sector number with real NSE sectoral-index return series (`sector_indices` capability) across three windows (21/63/126 sessions), percentile-ranked against each other, with rank *change* across windows classified into the standard rotation quadrant — leading / weakening / lagging / improving. Feeds the momentum relative-strength blend directly and renders as a rank/change/quadrant table on the dashboard, keyed by the flat NSE `industry` string. Separately, `sector_intelligence.py::sector_breadth` computes per-sector breadth (% above 200-EMA, % near a 52-week high) keyed at FinanceDatabase's finer `industry_group` level (which splits the ~101-of-500 Nifty symbols the flat `industry` string lumps into one "Financial Services" bucket) — implemented and unit-tested, but **not wired into the dashboard or any strategy yet** (deliberately not merged into the rank/quadrant table above: the two taxonomies don't line up by name, so a merge would silently mismatch more often than it matched).

## Strategy validation policy

Following the institutional review, **strategies without their own backtest evidence ship disabled**: breakout, mean-reversion, and trend-following are `enabled: false` in config. Momentum (calibrated), value (bear-regime coverage), next-day brackets (own backtester), and **swing** are on by default. Swing was rewritten to be ATR-normalized and config-driven with its own strategy-agnostic validation harness (`screener validate-strategy swing`, writing `strategy_validation_swing.json`) — enable/disable any strategy with one line in `config.user.yaml`, and re-run `validate-strategy` after any threshold change to keep the evidence artifact current.

## Earnings awareness

`earnings.csv` (`symbol,date` rows) at the project root now **auto-populates from NSE's event calendar** on every `screener scan` (same anti-bot fragility class as the rest of the NSE integration — degrades gracefully, never blocks a scan), merged with rather than replacing any manually-maintained rows. Every pick whose holding window contains a known earnings date gets a prominent gap-risk flag, and the monitor warns when an open position reports within ~10 sessions. Post-results, a self-referential earnings surprise (actual vs. a 4-quarter-trend extrapolation) plus the 1-day/5-day price reaction can move a Recommendation Analyzer call's health status to "Deteriorated" — a results miss used to be invisible to that ladder. No file and no network → the feature stays fully dormant (never guessed).

## Promoter pledge (`shareholding.csv`)

Promoter share pledging is one of the most reliable operator-stress red flags for Indian equities, and there is no reliable free source for it. Same dormant-until-provided pattern as `earnings.csv`: drop a manually-maintained `shareholding.csv` (`symbol,promoter_pct,pledged_pct,as_of`) at the project root and a pledge-level veto fires above the threshold (default 20%); no file → the veto never fires, never guessed, and no NSE/BSE scraping is attempted for this.

## Earnings & results analysis (experimental)

Two independent flags, both effectively off unless a real capability backs them — zero behavior change unless you opt in or install a new provider:

| Flag | Default | Gates |
|---|---|---|
| `reco_analyzer.flags.analysis_quarterly_results` | `true` | Quarterly revenue/net-profit yoy block in `reco analyze` output. Auto-activates because yfinance already declares `fundamentals_detailed` — no setup needed. Set to `false` to turn it off. |
| `experimental.earnings_analysis` | `false` | Concall-transcript / annual-report plain-language summarization. Stays dark today regardless of this flag — no provider declares `concall_transcripts` yet. |

To light up transcripts, a future contributor must supply all three:
1. A provider implementing `get_concall_text(symbol)` (and optionally `get_annual_report_text`) that declares the `concall_transcripts` capability — an NSE/BSE PDF scraper or a paid aggregator (Trendlyne/Tijori).
2. An LLM summarization step turning that raw text into the plain-language block (no LLM client exists in this repo today).
3. `experimental.earnings_analysis: true` in `config.yaml`.

Until all three exist, `reco analyze`'s `analysis_dimensions.earnings_transcript_summary` reports `enabled: false` with reason `"dark — needs transcript provider + experimental.earnings_analysis"`.

## Configuration (`config.yaml` + `config.user.yaml`)

Config is split in two: `config.yaml` is the **research config** (thresholds, weights, ~150+ parameters — treat as frozen; every report is stamped with its hash), and `config.user.yaml` (copy from `config.user.example.yaml`) holds the dozen settings users actually change: capital, risk per position, picks per scan, holding window, UI port/cadence, strategy enablement.

Everything is config-driven; no code edits for tuning. Key sections: `providers` (data-source flags), `strategies` (enable/disable each, picks per strategy, per-strategy hold windows), `risk_engine` (capital or `core_capital`/`trading_capital` split, risk % per position, caps, correlation threshold, circuit breaker), `targets_core` (the long-term book's exit rules — no holding-day cap, no upside cap), `regime`/`regime_engine` (breadth guard, 7-class thresholds), `scoring`/`targets` (momentum weights, 5–10% band, holding window), `value` (incl. `pe_max_by_sector` overrides), `sector` (blend weight into the RS score), `data.long_lookback_days` (opt-in deep fetch for weekly/monthly analysis), `daytrade` (capital, 1% risk sizing, setup thresholds — a separate intraday pool, distinct from `core_capital`/`trading_capital`), `backtest` (costs 30 bps, STCG tax 20%, exit mode, pyramiding), `calibration`, `narrative_backtest` (horizons, embargo/holdout, FDR alpha, permutation/bootstrap trial counts), `reco_analyzer` (import flags, component weights, health thresholds), `ui` (port, monitor cadence, notifications). A config hash is stamped on every report so results are traceable to exact parameters.

## Files on disk

| Path | What | Safe to delete? |
|---|---|---|
| `.cache/` | Downloaded price/fundamental data | Yes — re-downloads |
| `.state/ui_state.json` | Dashboard state, alerts, **and the `closed_positions` realized-P&L ledger** | **No** — deleting it loses your realized-P&L history, not just alerts |
| `.state/pick_history.json` | Permanent pick ledger + outcomes | **No** — this is your track record |
| `.state/import_learning.json` | Learned ticker/column mappings | Resettable via `reco mappings --reset` |
| `.state/scan_registry.json` | Every completed scan (regime, candidates, rejections) | Yes, but it's user data — truncate/archive deliberately rather than deleting as a side effect |
| `recommendations.json` | Imported/added recommendations + timelines | **No** — advisory history |
| `calibration.json` | Historical evidence statistics | Yes — re-run `calibrate` |
| `narrative_backtest.json` | Last narrative-backtest fit/gate result (see the `narrative-backtest` command above) | Yes — re-run to regenerate |
| `strategy_validation_<name>.json` | `validate-strategy`'s holdout-gate evidence artifact for one strategy | Yes — re-run `validate-strategy` |
| `tqs_features.yaml` | Declarative TQS feature/block registry (`screener/tqs/registry.py`) | **No** — checked-in config, not generated state |
| `positions.yaml` | Your open positions — trading + core book, tranches, qty (copy `positions.example.yaml`) | Yours to manage |
| `watchlist.yaml` | Symbols you're waiting on with a trigger price/type (copy `watchlist.example.yaml`) | Yes — re-add as needed |
| `earnings.csv` | Auto-populated from NSE + any manual rows you add | Rebuilds on next scan (manual rows preserved) |
| `shareholding.csv` | Manual quarterly promoter holding/pledge % (you supply) | Enables the pledge veto |
| `data/universe_history/` | Optional dated constituent lists (you supply) | Enables point-in-time backtests |

All state anchors to the project folder regardless of where you run commands; writes are atomic and lock-protected, so the CLI and dashboard can run simultaneously.

## Honesty & Limitations — read this

The platform is deliberately honest about what it doesn't know; extend that honesty to your own use of it.

**(1)** Backtests and calibration simulate on today's Nifty Total Market unless you supply point-in-time lists — survivorship bias flatters every historical number (warning printed on each run, and every primary narrative-backtest hypothesis ships an explicit survivorship-sensitivity bound alongside its point estimate). **(2)** Calibration probabilities are in-sample and computed from overlapping windows — the displayed n overstates the effective sample (Wilson intervals shown; treat them as floors on uncertainty). **(3)** Data is end-of-day from an unofficial API with no second source. **(4)** "Confidence" is a rule-agreement index, not a calibrated win probability — the evidence block next to it is the calibrated part. **(5)** Backtests fill at next open with 30 bps costs and report post-tax expectancy, but slippage beyond that isn't modeled — most punishing for the day-trade module. **(6)** Earnings dates auto-populate from NSE where reachable, but that fetch is the same anti-bot-fragile class as the rest of the NSE integration — verify a critical hold's earnings date yourself before an important entry. **(7)** The PE-percentile-vs-own-history and PEG figures use the stock's *current* trailing EPS held constant across the lookback window (yfinance exposes no point-in-time historical EPS series) — a proxy, not a true historical PE series; treat it as directional, not exact. **(8)** The FII/DII regime tilt and the delivery-%-trend volume scoring are literature priors with no holdout-IC evidence behind them yet — clearly labelled uncalibrated wherever they surface, same as the narrative engine's heuristic checks. **(9)** The `swing` strategy ships enabled with a real, ATR-normalized/config-driven rewrite and its own validation harness (`screener validate-strategy swing`), but no fresh holdout-gated evidence artifact is bundled with this release — run `validate-strategy swing` yourself and review `strategy_validation_swing.json` before trusting its picks with real money, and disable it again in `config.user.yaml` if the holdout gate fails for your data window. **(10)** The NSE sectoral-index tickers backing the sector-intelligence table were verified live against Yahoo Finance's chart endpoint at the time this was written; Yahoo publishes no official mapping and could rename or retire one — a missing ticker degrades gracefully (that sector just drops from the table), it never blocks a scan.

The full self-critique lives in `DESIGN_REVIEW.md` (institutional review, rated 6/10 retail / 3/10 institutional with reasons) and `REVIEW.md` (ten investor-lens analysis). The pick history is a live forward test — after a few months, compare its realized hit rates to calibration's claims before sizing up.

## Tests

```bash
uv run pytest -q        # 600 tests: indicator math, gates, determinism,
                        # regime/strategy activation, risk engine, importer,
                        # outcome tracking, API endpoints, watchlist triggers,
                        # R-based trade management, walk-forward validation,
                        # tranches/XIRR, sector intelligence, narrative-backtest
                        # inference (IC panel, permutation, bootstrap CI)
```

## Architecture & further reading

`ARCHITECTURE.md` — module map and design decisions. `DESIGN_REVIEW.md` — brutal pre-deployment review with ranked roadmap (walk-forward validation is the top item). `REVIEW.md` — the platform through ten lenses from Marcus Aurelius to Jim Simons, with the three implemented synthesis changes.
