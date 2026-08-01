# Momentum — Quantitative Trading Platform for Indian Equities

A fully deterministic, modular quant platform for the Nifty 500. Seven strategies (momentum, value, swing, breakout, mean reversion, trend following, next-day brackets) run over standardized engineered features, gated by a 7-class market regime engine and a shared risk engine with position sizing, sector exposure caps, correlation control, and a drawdown circuit-breaker. A separate Recommendation Analyzer performs independent due diligence on tips from external advisory services, importable straight from Google Sheets. No AI or LLM is involved in any stock selection — every score is reproducible arithmetic, traceable to individual factor contributions and historical performance.

> This tool produces quantitative analysis, not investment advice. Momentum strategies lose money in adverse markets; position sizing and final judgement are yours. Read the Honesty & Limitations section before trusting any number with real money.

---

## Quick Start

Requires [uv](https://docs.astral.sh/uv/) (`brew install uv` or `curl -LsSf https://astral.sh/uv/install.sh | sh`):

```bash
cd momentum
uv sync                                   # installs pinned Python 3.12 + deps
uv run python -m screener ui              # dashboard at http://127.0.0.1:8765
```

First useful session:

```bash
uv run python -m screener platform        # run all 7 strategies (first run: 10-20 min downloading ~500 histories)
uv run python -m screener calibrate --years 5   # build historical evidence (P(T1), EV) — do this once, re-run quarterly
```

Data is cached in `.cache/` so subsequent runs the same day take seconds. Fallback without uv: `python3 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt` (Python 3.10+).

---

## Data Sources & Providers

### Enabled by default (zero setup)

| Source | What it supplies | Notes |
|---|---|---|
| **Yahoo Finance** (`yfinance`) | Daily OHLCV for all NSE stocks (`eod_prices`), best-effort fundamentals — ROE, D/E, cash flow, growth, margins, PE, institutional holding (`fundamentals_basic`) | No API key. Unofficial API — occasionally rate-limited or stale. The only implemented provider today. |
| **NSE archives** | Nifty 500 constituent list, refreshed on every scan | Free official CSV; a bundled snapshot (`data/nifty500_snapshot.csv`) is the fallback when NSE is unreachable. |
| **Benchmark** | Nifty 50 (`^NSEI`) via Yahoo | Drives regime detection, relative strength, beta. |

What the default setup **cannot** see: intraday prices, delivery percentage, FII/DII flows, promoter pledging, order book, options chain, live quotes, official market breadth. Features needing these stay dark and anything depending on them degrades gracefully (missing fundamentals score neutral-50; strategies missing required features disable themselves with an explanation).

### Declared providers (config-flip away, implementation pending)

Enabling any of these today is safe — the platform reports them as "implementation pending" and continues. When a provider class is implemented and registered, its capabilities activate automatically with **zero strategy-code changes**.

| Provider | Would unlock | To enable |
|---|---|---|
| `nse` (direct APIs/bhavcopy) | `delivery_data`, `market_breadth_official` | Free but brittle (session/cookie handling). Needs a provider class. |
| `zerodha_kite` | `intraday_prices`, `live_quotes`, `delivery_data`, `order_book`, `options_chain` | Kite Connect subscription (~₹500/mo) + `api_key`/`access_token` in config + provider class. Richest single upgrade. |
| `upstox` | `intraday_prices`, `live_quotes`, `order_book` | Free API with an Upstox account + `api_key` + provider class. |
| `fyers` | `intraday_prices`, `live_quotes` | Fyers API credentials + provider class. |
| `alphavantage` | `intraday_prices`, `fundamentals_basic` (second source) | Free API key (rate-limited) + provider class. |
| `twelvedata` | `intraday_prices` | API key + provider class. |
| `polygon` | `intraday_prices`, `options_chain` | Paid key; limited India coverage. |
| `tradingview` | `eod_prices` (verification source) | No official API; scraping fragility. |

No provider currently declares `fii_dii_flows` — FII/DII analysis stays dark until one is added.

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

- `eod_prices` → price history, EMA alignment, ATR, volatility, beta, RS, sector strength, breadth, liquidity, patterns → powers all seven strategies.
- `fundamentals_basic` → fundamental quality, valuation, earnings growth, institutional ownership → **required by the Value strategy** (it disables without them); optional boost for Momentum.
- `delivery_data` → delivery % (real accumulation vs churn) → optional upgrade to Momentum's volume factor.
- `intraday_prices` / `order_book` / `live_quotes` → true intraday entries for the Next-day-brackets strategy (today it works honestly from EOD data).
- `options_chain` → OI-based support/resistance (future analysis dimension in the Recommendation Analyzer, flag exists).
- `fundamentals_detailed` → quarterly revenue/profit yoy block in the Recommendation Analyzer (`analysis_quarterly_results`, on by default — yfinance declares this capability).

### Universe, caching, freshness

The universe is the Nifty 500, EQ series only, minus dummy entries, with tradability floors (price ≥ ₹100, 20-day traded value ≥ ₹20 Cr, no abnormal circuit history). Price caches expire after 12h, fundamentals after 48h (`data.cache_ttl_hours`); the constituent list refreshes every scan. `--refresh` on any command forces a full re-download. **Point-in-time universes:** drop dated constituent CSVs into `data/universe_history/` (named `YYYY-MM-DD.csv`) and backtests/calibration can use the list as it stood, removing survivorship bias; without them every historical statistic carries an explicit survivorship warning.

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
| `monitor` | Re-evaluates open positions from `positions.yaml` → HOLD / WARN / REDUCE / BOOK / EXIT verdicts. |
| `history` | Every pick ever issued and its outcome (T1/T2 hit, stopped, expired, needs-update) + process-adherence score. `--update` refreshes outcomes, `--verbose` shows original reasoning. |
| `calibrate --years 5` | Replays historical setups → empirical P(T1)/P(T2)/EV by score band, with Wilson intervals. Re-run quarterly or after threshold changes. |
| `backtest --years 5` | Positional strategy simulation: win rate, drawdown, Sharpe, profit factor, expectancy gross **and post-tax**. `--start/--end` for regime slices. `backtest.exit_mode: trail` + `pyramid: true` in config test let-winners-run variants. |
| `reco import <url-or-file>` | Import recommendations from a Google Sheets link, CSV, XLSX, or JSON (see below). `reco preview` = dry run. |
| `reco analyze` | Score every imported recommendation: 9 components, regime fit, health, verdict, entry validation, portfolio fit, advisory-vs-system comparison. |
| `reco add/remove/list/analytics/map/mappings` | Manual entry, service performance analytics, ticker-mapping management. |
| `ui` | Web dashboard with background monitoring + desktop notifications. |

## Dashboard (`screener ui`)

Main page: open positions with auto-refreshed verdicts (every 30 min; macOS notification on any change), latest picks with grades and factor breakdowns, next-day brackets, pick history with expandable original reasoning, alert log. Auto-runs a full scan weekdays at 16:15 (`ui.daily_scan_time`). The **Recommendation Analyzer tab** (top-left link) has the sortable comparison dashboard, add/import forms, Google Sheets preview-and-commit flow, portfolio fit, and service analytics.

## Recommendation Analyzer + Google Sheets import

Evaluates externally-recommended stocks with identical quantitative standards regardless of source (enforced by test — the service name is metadata only). Paste a shareable Google Sheets link in the UI or run `reco preview "<link>" --service "MyAdvisor"`. The importer reads every worksheet, auto-detects headers, and infers columns from flexible vocabularies ("Call Price"→entry, "Objective"→target, "Cut Loss"→stop). Company names resolve to NSE tickers through exact match → your confirmed mappings → alias database → NSE master data → fuzzy matching; ambiguous names are never guessed — they come back REQUIRES_REVIEW with ranked candidates, and your confirmation is remembered forever. Missing entry/target/stop never block import: the existing plan engine suggests levels with confidence, reason, method, and provenance; advisory values are never overwritten, and the analyzer tracks "advisory followed" vs "system levels followed" performance per service. Every row lands in exactly one status bucket with a suggested fix — nothing is silently discarded.

## Trade Quality Score (TQS)

Every pick carries a TQS block — see `TQS_DESIGN.md` for the full statistical design and the retail-facing explanation. Today it reports **UNCALIBRATED** honestly: the evidence ledger records every scored pick's feature snapshot, outcomes resolve daily, and once ≥100 pooled (≥300 per-strategy) outcomes exist, `screener tqs recalibrate` fits weights (measured Information Coefficients with shrinkage — nothing hand-picked), builds monotone calibration tables, validates on an embargoed holdout, and activates versioned artifacts *only if* the new fit beats the incumbent out-of-sample. Then set `tqs: {engine: calibrated}` in `config.user.yaml` and picks show a calibrated success probability with its interval, sample size, and base-rate lift. `screener tqs status` shows evidence progress; `screener tqs rollback` re-activates the previous artifact version. The entire quantitative engine is replaceable behind a stable interface — the domain model, API, UI, persistence, and explanations never change when the mathematics does (enforced by architecture tests).

## Strategy validation policy

Following the institutional review, **strategies without their own backtest evidence ship disabled**: swing, breakout, mean-reversion, and trend-following are `enabled: false` in config. Momentum (calibrated), value (bear-regime coverage), and next-day brackets (own backtester) are on by default. Enable a frozen strategy only after validating it yourself — one line in `config.user.yaml`.

## Earnings awareness

There is no reliable free earnings API for NSE, so dates are user-supplied: create `earnings.csv` (`symbol,date` rows) at the project root. Every pick whose holding window contains a known earnings date gets a prominent gap-risk flag, and the monitor warns when an open position reports within ~10 sessions. No file → the feature stays dormant (never guessed).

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

Config is split in two: `config.yaml` is the **research config** (thresholds, weights, ~140 parameters — treat as frozen; every report is stamped with its hash), and `config.user.yaml` (copy from `config.user.example.yaml`) holds the dozen settings users actually change: capital, risk per position, picks per scan, holding window, UI port/cadence, strategy enablement.

Everything is config-driven; no code edits for tuning. Key sections: `providers` (data-source flags), `strategies` (enable/disable each, picks per strategy), `risk_engine` (capital, risk % per position, caps, correlation threshold, circuit breaker), `regime`/`regime_engine` (breadth guard, 7-class thresholds), `scoring`/`targets` (momentum weights, 5–10% band, holding window), `value`, `daytrade` (capital, 1% risk sizing, setup thresholds), `backtest` (costs 30 bps, STCG tax 20%, exit mode, pyramiding), `calibration`, `reco_analyzer` (import flags, component weights, health thresholds), `ui` (port, monitor cadence, notifications). A config hash is stamped on every report so results are traceable to exact parameters.

## Files on disk

| Path | What | Safe to delete? |
|---|---|---|
| `.cache/` | Downloaded price/fundamental data | Yes — re-downloads |
| `.state/ui_state.json` | Dashboard state, alerts | Yes — loses alert history |
| `.state/pick_history.json` | Permanent pick ledger + outcomes | **No** — this is your track record |
| `.state/import_learning.json` | Learned ticker/column mappings | Resettable via `reco mappings --reset` |
| `recommendations.json` | Imported/added recommendations + timelines | **No** — advisory history |
| `calibration.json` | Historical evidence statistics | Yes — re-run `calibrate` |
| `positions.yaml` | Your open positions (copy `positions.example.yaml`) | Yours to manage |
| `data/universe_history/` | Optional dated constituent lists (you supply) | Enables point-in-time backtests |

All state anchors to the project folder regardless of where you run commands; writes are atomic and lock-protected, so the CLI and dashboard can run simultaneously.

## Honesty & Limitations — read this

The platform is deliberately honest about what it doesn't know; extend that honesty to your own use of it. **(1)** Backtests and calibration simulate on today's Nifty 500 unless you supply point-in-time lists — survivorship bias flatters every historical number (warning printed on each run). **(2)** Calibration probabilities are in-sample and computed from overlapping windows — the displayed n overstates the effective sample (Wilson intervals shown; treat them as floors on uncertainty). **(3)** Data is end-of-day from an unofficial API with no second source. **(4)** "Confidence" is a rule-agreement index, not a calibrated win probability — the evidence block next to it is the calibrated part. **(5)** Backtests fill at next open with 30 bps costs and report post-tax expectancy, but slippage beyond that isn't modeled — most punishing for the day-trade module. **(6)** Earnings dates are invisible: a 20–30 day hold can straddle results; check before entering. The full self-critique lives in `DESIGN_REVIEW.md` (institutional review, rated 6/10 retail / 3/10 institutional with reasons) and `REVIEW.md` (ten investor-lens analysis). The pick history is a live forward test — after a few months, compare its realized hit rates to calibration's claims before sizing up.

## Tests

```bash
uv run pytest -q        # 139 tests: indicator math, gates, determinism,
                        # regime/strategy activation, risk engine, importer,
                        # outcome tracking, API endpoints
```

## Architecture & further reading

`ARCHITECTURE.md` — module map and design decisions. `DESIGN_REVIEW.md` — brutal pre-deployment review with ranked roadmap (walk-forward validation is the top item). `REVIEW.md` — the platform through ten lenses from Marcus Aurelius to Jim Simons, with the three implemented synthesis changes.
