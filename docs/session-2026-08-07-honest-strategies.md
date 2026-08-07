# Session summary — making the strategies honest (and actually better)

**Date:** 2026-08-07 · **Branch:** `narrative-backtest-productionization`

The whole session had one thread: don't let the screener *claim* more than it can
prove. Every change to a live pick or a strategy label had to be earned by a
backtest, and every near-miss / unvalidated signal had to be visibly flagged —
never dressed up as full quality. What follows is what shipped, what's proven,
and what's still owed.

## What shipped (commit map)

| Commit | What | Status |
|---|---|---|
| `96d72b3` | Share one deep OHLCV fetch across all strategies (plan 14) | infra |
| `31768d3` | Narrative backtest: auto-recalibration + honest 3-state calibration labels | infra |
| `af0a0d3` | Point-in-time universe history 2016–2025 (survivorship fix) | infra |
| `3cd38f9` | Add value+momentum strategy (cheap/quality AND trending) | **UNVALIDATED** (labelled) |
| `0cb9ecf` | **Cut MACD+OBV from momentum scorer** | ✅ **A/B-validated** |
| `b30aaef` | Swing backtest config (10%/6%/45d) + compounders top-10 | tuning |
| `7b32763` | Genuine micro-cap screen: broad universe + screener.in market cap | infra |
| `990d563` | Quality screens: rank & show best with honest near-miss flags | behaviour |
| `cc66fc2` | Self-maintaining historical data: reconcile-on-scan + idle backfill | infra |
| `0927b13` | Fix scan error-flood: bhavcopy price fallback + reconcile universe fix | fix |

## The one validated edge

**Cutting MACD and OBV from the momentum composite is the only change this session
that earned a backtested ✓.** Evidence:
- MACD was wrong-signed on the holdout (Spearman IC ≈ −0.027); OBV was noise.
- A/B on the swing config: with them in → whipsaw; with them **out** → CAGR ≈ 28.4%,
  Sharpe ≈ 1.20, permutation **p = 0.008**.
- Config defaults flipped: `momentum.use_macd: false`, `volume.use_obv: false`.

A reweighting hypothesis was tested in the same pass and **rejected** — the referee
backtest showed it would have *hurt*, so weights were left unchanged. (Recording the
negative result matters: it's the guardrail working.)

Caveat on magnitude: that 28% was measured on the **current** universe, so it still
carries survivorship optimism. The honest re-run on the point-in-time universe is
listed under Follow-ups — expect the number to come down.

## Honest labels, not fake ticks

- **Narrative** calibration now has three real states instead of "heuristic not
  backtested": stage_health is validated; action/evidence honestly show they
  retained priors (the harness didn't beat the prior, so we say so).
- **value_momentum** and **compounders** depend on fundamentals with no free
  point-in-time history → they *cannot* run the holdout backtest. They ship enabled
  by explicit request but the dashboard flags them **UNVALIDATED**. Their picks are a
  judgment funnel, not a proven signal.
- Quality screens (value_momentum, compounders) were starving on thin data. Fixed to
  **rank-and-show-best** with `match_quality` (full / value-only / trend-only / weak)
  and explicit `missed_gates` flags, so a one-legged near-miss can surface without
  being mislabelled as a full match.

## Survivorship & delisted-name pricing

- Built a point-in-time universe history (`data/universe_history/*.csv`): broad
  bhavcopy 2016–2021, Nifty-500 Wayback 2022–2024, Nifty Total Market going forward.
- Built a bhavcopy-derived OHLCV store (`.cache/bhavcopy_ohlcv/`) that prices names
  yfinance has no history for — DHFL, JETAIRWAYS, AARVEEDEN, etc. This is what lets a
  backtest see the losers, not just the survivors.
- **Caveat:** bhavcopy prices are RAW (unadjusted for splits); yfinance is
  auto-adjusted. Acceptable for delisted losers (they rarely split near death); full
  split-adjustment is a follow-up.

## Self-maintaining data

`auto_reconcile: true` — every scan tops up the price cache and universe history; if
the app sits idle for days, the next scan backfills the gap. No manual reconciliation.
Guarded by `config_hash` + staleness so it doesn't re-fire once fresh.

## The error-flood fix (last thing this session)

Running a scan flooded stdout with yfinance 404 ("possibly delisted") + 401 ("Invalid
Crumb"). Root cause: the auto-triggered narrative recalibration fetches the
**point-in-time** universe (which by design includes since-delisted names) from
yfinance, which can't serve dead tickers. Fixes:
1. `get_ohlcv_or_bhavcopy(provider, symbol, lookback)` — yfinance first, then the
   bhavcopy store. Delisted names now *price* instead of erroring. Wired into
   `cmd_narrative_backtest`. Verified: DHFL → 1,367 rows, AARVEEDEN → 2,018 rows.
2. Silenced yfinance's own per-symbol ERROR logger (expected noise for a survivorship
   universe).
3. `reconcile_universe_history` now writes the **scan** universe (Nifty Total Market
   ~742), not the broad EQUITY_L list (~2,075, ETF-polluted). Removed the bad snapshot
   it had written.

The fallback lives ONLY in backtest paths — the **live scan and daytrade paths never
get it**, so live picks are never silently priced off stale bhavcopy data.

## Follow-ups owed (honest debt)

1. **Honest-magnitude momentum backtest.** `cmd_backtest` / the strategy-backtest
   button still run on the *current* universe. Re-run on the point-in-time union +
   bhavcopy fallback so the CAGR/Sharpe reflect survivorship reality. Expect the 28%
   to shrink.
2. **Split-adjust the bhavcopy store** so delisted-name levels are comparable to
   yfinance-adjusted survivors within one backtest window.
3. Universe definition is heterogeneous across the history window (broad bhavcopy →
   Nifty-500 → Nifty Total Market). Decide on one consistent point-in-time definition
   before trusting cross-era magnitudes.

## Standing rule (binding)

No manufacturing a validated ✓ by p-hacking. A change to live picks or a strategy
label must be earned by a backtest. Near-misses and unvalidated strategies stay
visibly flagged.
