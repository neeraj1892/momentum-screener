# Architecture

## Platform layers (v2)

```
CONFIG (feature flags)
  providers.* ──► Provider Registry (screener/data/providers.py)
                    yfinance [implemented] · nse · kite · upstox · fyers ·
                    alphavantage · twelvedata · polygon · tradingview [declared]
                    └─► capability set: eod_prices, intraday_prices,
                        fundamentals_basic, delivery_data, fii_dii_flows,
                        order_book, options_chain, live_quotes, ...
        │
        ▼
FEATURE ENGINEERING (screener/core/features.py)
  standardized FeatureSet per symbol — EMA alignment, ATR, volatility, beta,
  RS, sector strength, liquidity, valuation, earnings growth, institutional
  ownership, momentum indicators. Features whose capabilities are missing
  are simply absent; nothing downstream touches provider-specific data.
        │
        ▼
MARKET REGIME ENGINE (screener/core/regime_engine.py)
  7-class: Strong Bull / Bull / Sideways / Correction / Bear
           x High Volatility / Normal / Low Volatility, breadth-aware
        │
        ▼
STRATEGY FRAMEWORK (screener/strategies/)
  momentum · value · swing · breakout · mean_reversion · trend_following ·
  intraday — each declares required_features (auto-disables when a
  capability is missing) and suitable regimes (auto-disables when the
  market doesn't support its edge). Consumes FeatureSets only.
        │
        ▼
RISK ENGINE (screener/core/risk.py)
  fixed-fractional sizing, per-position value caps, sector exposure caps,
  total position cap, pairwise correlation flags
        │
        ▼
REPORTING (screener/reporting/report.py)
  every score traced to factor contributions (component x weight);
  volatility profile; calibrated P(T1)/P(T2)/EV where available
```

Orchestrated by `QuantPlatform` (screener/platform.py); run with
`python -m screener platform`. Enabling a new provider or premium feature
is a config flip: the capability set widens, features light up, and
strategies that were waiting on them activate — no strategy code changes.
An enabled provider without an implementation is reported as
"implementation pending" and its capabilities stay dark.

The `scan` / `monitor` / `daytrade` commands remain as focused front-ends
over the same engines (legacy pipeline below); `platform` is the superset.

## Legacy scan pipeline (v1, still supported)

```
Nifty 500 constituents (NSE archive → bundled snapshot fallback)
        ↓
Market Data Layer        screener/data/provider.py   (ABC — swappable)
                         screener/data/yfinance_provider.py (disk-cached)
        ↓
Data Normalization       provider.normalize_ohlcv → canonical OHLCV schema
        ↓
Tradability Filter       universe.passes_tradability (price/liquidity/circuits)
        ↓
Indicator Engine         indicators/engine.py — EMA, RSI, MACD, ADX, ROC,
                         ATR, OBV, beta, RS vs Nifty (hand-rolled, Wilder
                         smoothing, zero heavy dependencies)
        ↓
Trend Gate               filters/trend.py — EMA stack + higher highs/lows
        ↓
Risk Vetoes              filters/risk.py — extension, parabolic, gap
                         exhaustion, distribution, overbought, beta, ATR
        ↓
Pattern Detection        filters/patterns.py — flat base, VCP, breakout
                         zone, bull-flag pullback
        ↓
Fundamental Engine       fundamentals/engine.py — neutral-on-missing scoring
        ↓
Scoring Engine           scoring/scorer.py — weighted composite /100
        ↓
Ranking + Trade Plans    pipeline.py + scoring/recommender.py — top 2,
                         entry/stop/targets, confidence, explainability
        ↓
CLI                      cli.py — scan / analyze / backtest
```

The backtester (`backtest/engine.py`) replays the same gates and scoring
walk-forward over historical data with stop/target/time exits and
transaction costs.

## Design decisions

**Determinism.** No randomness anywhere in selection. Ties break on symbol
name. Caches are date-stamped so a re-run on the same data reproduces the
same output byte-for-byte. This is a hard constraint: it makes every pick
auditable and every backtest honest.

**Provider abstraction.** All engines consume the canonical OHLCV frame and
a flat fundamentals dict. Swapping Yahoo for Kite Connect is one new class
implementing three methods; business logic is untouched.

**Hard gates before soft scores.** Capital preservation is encoded as
vetoes, not penalties — a parabolic stock is rejected, not merely scored
down. The weighted model only ranks stocks that are already acceptable.

**Neutral-on-missing fundamentals.** Free sources are patchy for India.
Missing fields score the configured neutral value (50) so data gaps never
systematically favour or punish a stock. D/E is skipped for financials
where leverage is structural.

**Backtest honesty.** Fundamentals are excluded from backtests (no free
point-in-time data — using today's fundamentals would be lookahead bias).
Stops assume gap-through fills at the worse price. Costs default to 30 bps
round-trip.

## Known v1 limitations

Delivery percentage, promoter pledging, FII/DII trends, sector breadth and
advance/decline need NSE/paid sources — the hooks exist (provider ABC,
config thresholds) but no free reliable feed. Circuit-history uses a price
proxy (near-10% daily moves) rather than exchange circuit lists.

## Roadmap

Phase 2: FastAPI service (`GET /scan`, `/top-picks`, `/backtest`,
`/score/{ticker}`, `/analysis/{ticker}`) as a thin layer over `pipeline.py`;
APScheduler for the 4:00 pm IST daily run; PostgreSQL/TimescaleDB for
history instead of parquet cache. Phase 3: Kite Connect provider (delivery
%, live quotes), Screener.in fundamentals importer, sector relative-strength
module, Next.js dashboard, Docker deployment. The module boundaries above
were drawn so each of these lands without refactoring.
