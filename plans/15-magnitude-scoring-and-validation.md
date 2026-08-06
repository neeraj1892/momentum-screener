# Plan 15 — Honest score resolution + a real-edge search

> **Reframed after measurement (Phase 0 done).** The original premise —
> "magnitude-scoring will make the numbers earn ✓ backtested" — is **disproven
> by the data**. This plan now runs two honest tracks the user chose:
> **A) make the numbers stop looking fake, without a false ✓**, and
> **B) search for a factor that actually has within-Stage-2 edge (earnings).**

## Phase 0 finding (measured — 8,752 Stage-2 obs, 40 independent dates)

Within Stage 2, IC of every current factor vs 60-day forward relative return:

| Factor | IC | t | |
|---|---|---|---|
| risk_score | +0.070 | +2.49 | 1-of-19; fails multiple-testing (need ~2.9); wrong sign for "safety" |
| all health metrics (stage_health, trend/base/breakout/pullback…) | ±0.01–0.04 | <1.55 | **noise** |
| evidence checks (macd, obv, RS, timeframes…) | ±0.00–0.03 | <1.5 | **noise** (macd wrong-signed) |
| opportunity, scenario prob, extension | ~0 | <1 | noise |

**Conclusion:** no current factor robustly predicts which Stage-2 stock outperforms.
The engine's *validated* edge is **between stages** (stage-separation +2.79%,
risk→drawdown strongly significant), not within-Stage-2 selection. Therefore
magnitude-rescoring can make scores *vary* but **cannot** make them *predict* — so
Track A ships with honest "not backtested" labels, never a ✓.

## Track A — Cosmetic honesty (numbers stop being byte-identical), no false ✓

Goal: two different Stage-2 stocks (ABCAPITAL vs AETHER) show *different* numbers
that reflect their visible magnitudes — labelled as **descriptive strength, not
predicted return**. Nothing here claims validation.

**A1 — Real weekly/monthly (`core/features.py:221`, `pipeline.py`).** Thread a deep
`long_df`/`long_benchmark` into `analyze_narrative` on the live-scan path (cheap now
via the plan-14 shared cache: `self.stack.primary.get_ohlcv(symbol, long_lookback_days)`
slices the warmed deep frame). Fetch the deep benchmark once into the scan `ctx`, not
per-symbol. Result: `confluence`/`timeframes_effective` become genuine per stock
instead of pinned at 63.3 / 1-of-3.
*Verify:* confluence varies across the cohort; `timeframes_effective` reaches 2–3 for
names with enough history; `run_scan` result shape unchanged (add fields only).

**A2 — Magnitude-based, cohort-relative evidence (`evidence.py`).** Score each check by
the factor's cross-sectional rank/z within the day's cohort instead of a fixed boolean
weight, so +9.6% slope scores above +2.4%. Keep the `[5,95]` band (rescale, not clamp)
and determinism.
*Verify:* ABCAPITAL and AETHER get different evidence/narrative/scenario numbers that
order with their magnitudes; `validate.py::validate_narrative_cohort` passes with margin.

**A3 — Honest labelling.** Every one of these scores keeps a visible "descriptive,
not backtested" qualifier (reuse the 3-state tag). **No ✓** is emitted for any of them.
The dashboard must not imply the varied numbers predict returns.

## Track B — Search for real within-Stage-2 edge: earnings surprise (SUE)

The one candidate factor plausibly *orthogonal* to price that could separate Stage-2
names. From `research/quarterly-earnings-and-estimates.md`: actuals-only SUE is the
realistic free build; the binding constraint is **point-in-time** discipline.

**B0 — Feasibility (do first, cheap, no repo code).** Can we get *point-in-time*
quarterly EPS for NSE names — i.e. the value as known on each historical sample date,
using the actual report/filing date, not a restated current snapshot? Prototype SUE =
`(EPS_q − EPS_{q−4})/price` from yfinance `get_quarterly_financials` (+ screener.in
fallback) on a handful of symbols, and honestly assess whether history is reconstructable
without look-ahead. **If not point-in-time-able for free, stop and report** — a
look-ahead-contaminated factor is worse than none.

**B1 — Wire SUE into `build_dataset` and re-run the IC panel.** Add SUE as a factor
(point-in-time), recompute the within-Stage-2 IC exactly as Phase 0 did.
*Decision gate:* only if SUE shows sign-consistent within-Stage-2 IC (t clearing
multiple-testing) does it proceed to a verb/overlay + holdout gate. Otherwise: honest null.

## Honest guards (binding on both tracks)
- Track A varies numbers but claims **no** predictive validity — labels stay honest.
- Track B only earns a ✓ through the embargoed holdout gate, point-in-time, survivorship-caveated.
- No look-ahead: earnings used only as known at each sample date.
- No new indicators for Track A beyond magnitudes already in `snapshot`.

## Status
- Phase 0: **done** — no within-Stage-2 edge in current factors (above).
- Track A: pending implementation (A1 first — genuine data improvement).
- Track B: **B0 feasibility launched.**
