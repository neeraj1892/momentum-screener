# Feature: Momentum Pick Stability + Narrative Cross-Sectional Resolution

> **STATUS: IMPLEMENTED.** All 12 steps are in. Suite: 763 passed, 1 failure
> (`test_consolidation.py::test_unvalidated_strategies_ship_disabled`) that was
> already failing at baseline and is unrelated (a stray, gitignored
> `strategy_validation_swing.json` in the repo root).
>
> Decisions taken without waiting on the open questions, all reversible via
> config: **Q1** incumbency compares only against the immediately-previous scan,
> not a running chain, so a pick that genuinely falls behind by more than
> `tie_epsilon` still loses its slot next scan. **Q2** `tie_epsilon: 0.5`.
> **Q3** the `min_universe_for_percentile_rank: 30` switch is left alone
> (out of scope). **Q4** insufficient-data risk maps to a neutral 50 and sorts
> mid-pack, labelled `Insufficient data`. **Q5** answered by reading the code —
> `backtest.py::resolve_calibration` already invalidates an artifact whose
> `config_hash` no longer matches, and the two new config keys change the
> fingerprint, so the cascade self-heals; no artifact exists in the repo today
> anyway. **Q6** stale symbols are excluded, not carried with a flag.
> **Q7** unconfirmed — the mechanism behind `Risk 5` / `Intermediate: Unknown`
> is reproduced in isolation, but tying it to the user's specific 6 symbols
> still needs one real scan with `consistency_warnings` captured.
>
> Found and fixed while implementing, not in the original plan: **the price
> cache key was silently discarding both the lookback window and the date.**
> `_safe()` preserves `.`, so `Path.with_suffix('.parquet')` on
> `RELIANCE.NS_400_2026-07-31` treated `.NS_400_2026-07-31` as the suffix and
> replaced all of it — every equity collapsed to `RELIANCE.parquet`. The 400-day
> scan fetch and the ~2500-day `long_lookback_days` fetch therefore shared one
> cache file and overwrote each other within the TTL. Fixed in
> `yfinance_provider.py::_ext`; without it, step 2's dated key would have had no
> effect at all.

## Summary

Two defects, investigated and measured against this repo (not inferred from the
report alone).

**(1) Momentum picks change between scans.** Some of that is *correct* — prices
move, so tomorrow's ranking should differ. But three mechanisms make picks change
when they should not, including *within the same trading day on a fresh scan*:

- **Cohort-dependent scoring (measured).** `scorer.py::_percentile_rank` ranks each
  symbol's relative strength against `ctx.universe_rs_values`, which
  `pipeline.py:370-379` builds from *whichever symbols happened to load this run*.
  Dropping 3 of 40 symbols changed the composite score of **37 of 37** surviving
  symbols. Nothing about those 37 stocks changed — only the reference set did.
- **Inconsistent as-of snapshot (confirmed by code read).**
  `yfinance_provider.py:72` keys the OHLCV cache on `{ticker}_{lookback_days}`
  with **no date**, under a 12-hour TTL, and line 79 anchors the fetch window to
  `datetime.now()`. Symbols therefore expire independently: one scan can mix bars
  cached last night with bars fetched minutes ago, over *different-length windows*.
  There is also no guard dropping an incomplete final candle, so an intraday scan
  and a post-close scan read different history. The module docstring's claim that
  "repeated runs on the same day are ... fully reproducible" does not hold.
- **A cutoff finer than the model's resolution (measured).** In a 40-symbol run,
  **23 of 39** adjacent rank pairs were separated by less than the cohort-induced
  drift, and **2 pairs were exact ties** decided by alphabetical symbol order
  (`services.py:17`). The top-N boundary is being decided by differences the model
  cannot actually resolve.

Verdict: day-to-day change is partly legitimate; same-day change on a re-scan is
a bug. This plan makes a scan reproducible for a fixed as-of date, makes the
ranking honest about ties, and adds a churn diagnostic that explains every
entry/exit so the question "is this right?" is answerable per scan rather than
re-litigated.

**(2) Market narrative fields are byte-identical across unrelated symbols.**
Reproduced: running `analyze_narrative` over 8 *different* seeded uptrends
produced `confluence_score` 95.0, `wave_confidence` 95, alternate 1%,
`trend_intermediate`, and `biggest_risk: gap` as **exactly constant**, plus the
verbatim reported strings `"stage 2, evidence score 95/100, timeframes aligned"`
and `"150-day MA slope is rising +25%; positive relative strength vs. benchmark
+20%; Stage 2 (Advancing) +15%"`. Root cause is one pattern repeated in six
places: **the narrative layer scores booleans with fixed weights and then clamps
the result to [5, 95]**, so every healthy Stage-2 stock lands on the identical
saturated value, while the fields that *did* vary per symbol (health,
trend-quality, base, accumulation) are the ones computed from continuous
magnitudes. Two of the reported values have an additional, more serious cause:
`Risk 5` and `Intermediate: Unknown` co-occur when stage/SMA-150 inputs are
absent, and `assess_risk` then **renormalizes over the two surviving components
and reports missing data as "Very Low" risk**.

This plan does **not** add new indicators, ML, or an LLM to the narrative, does
not change what the momentum strategy screens for, and does not re-tune scoring
weights.

## Tech Stack Notes

- Python 3.12, pandas/numpy, `uv` for every invocation (`uv run pytest`), per
  `CLAUDE.md` §5. No FastMCP/Athena/Octopus in this repo — the skill's default
  stack notes do not apply; conventions below are taken from this codebase.
- Scoring paths are deliberately deterministic and pure (`scorer.py` docstring:
  "identical inputs always produce identical scores"; `scenarios.py`: "no ML
  model, no randomness"). Every fix must preserve that — the instability is in
  *what the inputs are*, not in randomness.
- The honesty contract (plans/07, plans/08) requires uncalibrated heuristics to
  carry a disclaimer and forbids false-certain 0/100 scores. The [5, 95] bounds
  must be *preserved as bounds*; the fix is to stop reaching them by saturation,
  not to remove them.
- `narrative/validate.py` already enforces `5 <= score <= 95` per symbol and runs
  from `pipeline.py:348`. It has no cross-symbol rule, which is why total
  degeneracy passed every check.
- State is JSON under `.state/`, written atomically via `paths.atomic_write_json`.
  `.state/scan_registry.json` is 24 MB / 1664 scans, almost all of them
  test-fixture runs (RELIANCE/WIPRO/TCS) — real universe scans are not currently
  retained, and `narrative_index` is not persisted at all. Step 4 depends on
  persisting enough to diff two scans.

## Implementation Steps

### Part A — momentum pick stability

1. **Pin every scan to one as-of date.** In `pipeline.py::run_scan`, derive
   `as_of` once from the benchmark's last bar, then drop any symbol whose history
   does not reach `as_of` into `result.errors` with a distinct
   `stage: "stale_history"` reason instead of scoring it. Store `as_of` on
   `ScanResult` and in the registry record.
   *Acceptance signal:* a scan over a universe where 2 symbols are deliberately
   stale reports exactly those 2 as `stale_history`, and `ScanResult.as_of`
   equals the benchmark's last bar date.

2. **Make the price cache as-of-addressed.** In
   `yfinance_provider.py::_ohlcv`, include the resolved trading date in the cache
   stem (`{ticker}_{lookback_days}_{YYYY-MM-DD}`) and anchor the fetch window to
   that date rather than `datetime.now()`. Drop a final bar that is not a
   completed session.
   *Acceptance signal:* two `_ohlcv` calls straddling the 12-hour TTL for the same
   trading date return frames with identical index and identical final close;
   before the change they can differ.

3. **Make ties explicit instead of alphabetical.** In
   `services.py::RankingService.rank_candidates`, keep the existing deterministic
   sort but (a) add a configurable `tie_epsilon` (default 0.5, `config.yaml`
   `scoring.tie_epsilon`) that groups candidates whose composite scores are within
   epsilon, and (b) break those ties in favour of the **incumbent** — a symbol
   present in the previous scan's top-N — before falling back to symbol order.
   Read the previous scan via `JsonScanRegistry.latest_for_regime`. Annotate each
   grouped candidate with `tied_with: [symbols]` so the UI can stop implying a
   strict order.
   *Acceptance signal:* a fixture with two candidates 0.1 pts apart returns the
   incumbent first across repeated scans, and both carry `tied_with`; with the
   gap widened past epsilon the stronger score wins regardless of incumbency.

4. **Report pick churn with attribution.** Add
   `screener/reporting/churn.py::diff_scans(previous, current)` returning
   entered / exited / retained symbols and, for each change, the per-component
   score delta (`score["components"]`) plus whether the change is explained by
   price movement or by cohort/threshold effects. Surface it in the `scan` CLI
   output and in `/api/scan/history`.
   *Acceptance signal:* for two scans differing by one pick, the diff names the
   entering and exiting symbol and attributes the swap to a named component
   delta; a scan re-run against an unchanged as-of reports zero churn.

5. **Record the RS cohort.** Persist `rs_cohort_size` and `as_of` alongside each
   candidate so a cohort change is visible after the fact, and log a warning when
   the cohort for the same `as_of` differs from the previous scan's.
   *Acceptance signal:* the registry record for a scan carries the cohort size;
   re-scanning the same as_of with a shrunken universe logs the warning.

### Part B — narrative resolution

6. **Replace saturation with a monotone rescale.** In `evidence.py:185`, map the
   raw combined fraction onto [5, 95] linearly (`5 + raw * 90`) instead of
   computing `raw * 100` and clamping. Apply the same treatment to
   `confidence.py::structural_confidence` (currently `min(raw, 0.95)`) and to
   `narrative/__init__.py:268-283` (`structural_quality`, `narrative_score`).
   *Acceptance signal:* the 8-uptrend probe yields ≥6 distinct `evidence_score`
   values where it previously yielded 3, and no value falls outside [5, 95].

7. **Score confluence on effective information, not dict keys.** In
   `confluence.py::check_consistency`, count a timeframe as contributing only when
   it supplies a *known* direction or stage, scale `confluence_score` by that
   effective coverage, and return `timeframes_effective`. This is a correctness
   fix, not cosmetics: at the live-scan `lookback_days` of 400, weekly and monthly
   `classify_stage` return `None` (they need 150 bars of *their own* timeframe),
   so `known_stages` contains only the daily stage, `stage_consistent` is
   **trivially true**, all 3 timeframes count as "present and aligned", and the
   score pins to the 95 cap. `analyze_narrative`'s own docstring already documents
   this "costume" problem for `trend_long`; confluence has the same disease.
   *Acceptance signal:* a symbol whose weekly/monthly stages are `None` scores
   materially below 95 and reports `timeframes_effective: 1`; passing a genuine
   `long_df` raises it.

8. **Give evidence weights and "why this stock" real magnitudes.** Two changes in
   `evidence.py`: (a) normalize `weight_pct` in `weighted_evidence` over the
   passed set so it sums to 100% instead of the current 110–120% (the raw priors
   are correct for scoring — `recalibrate.py::evidence_score` already divides by
   the weight total — they are only wrong to *display* as shares of 100); and
   (b) extend `_CHECK_LABELS` for the numeric checks so the measured value is
   included ("150-day MA slope rising 4.2%", "relative strength +11.3% vs
   benchmark", "relative volume 1.7x"). This is what makes `why_this_stock` differ
   between two Stage-2 stocks.
   *Acceptance signal:* displayed weights sum to 100 ± 1; `why_this_stock` strings
   are distinct across the 8-uptrend probe (currently 2 distinct values for 8
   symbols).

9. **Stop reporting missing data as low risk.** In `risk.py::assess_risk`, require
   a minimum surviving weight coverage (default 0.6, `config.yaml`
   `narrative.risk.min_weight_coverage`) before emitting a score. Below it, return
   the neutral 50 with `category: "Insufficient data"` and the missing components
   named, rather than renormalizing. Measured today: with only `volatility` and
   `liquidity` present, a deep-liquid low-ATR large cap scores **5.9 / "Very
   Low"** — missing inputs rendering as the *safest possible* reading. Separately,
   `_market_component` maps only `bull`/`caution`/`bear`, so a 7-class label such
   as `"Strong Bull"` silently drops market risk — accept the legacy label or map
   both.
   *Acceptance signal:* the `stage=None`, `sma150=NaN` case returns 50 /
   "Insufficient data" naming `market, gap, event, structural`; the
   fully-populated Stage-2 case still returns ≈29 / "Low".

10. **Unpin the alternate wave confidence.** In `waves.py::wave_read`,
    `headroom = max(1.0, min(conf - 1, 95 - conf))` makes the alternate a pure
    function of the primary — exactly what the docstring claims it is not: at
    `conf=95` the alternate can only be 1%, at `conf=90` only 5%. Report the
    alternate's own `_count_score` (bounded [5, 95]) and state in the payload that
    the pair is not a probability distribution, rather than forcing a sum ≤ 95.
    *Acceptance signal:* two symbols with equal primary confidence but different
    `_count_score` alternates report different alternate confidences.

11. **Make `biggest_risk` a sentence, not a component name.** In
    `compose.py::build_thesis_summary`, render `risk["dominant_risk"]` through a
    component→phrase map that includes the value ("stretched 24% above its 150-day
    average") instead of emitting the bare token `gap`.
    *Acceptance signal:* `thesis_summary["biggest_risk"]` contains a number and
    differs across symbols with different dominant components.

12. **Add the cross-symbol invariant that would have caught all of this.** Add
    `validate.py::validate_narrative_cohort(results)` asserting that, for a cohort
    of ≥20 symbols, each headline field (`confluence_score`, `evidence_score`,
    `narrative_score`, `risk_score`, `wave_confidence`, `trend_intermediate`,
    `why_this_stock`, `thesis_summary.primary_thesis`) has more than one distinct
    value, and that no numeric field has >60% of its mass on a single value. Call
    it from `pipeline.py` where per-symbol `validate_narrative` already runs; warn
    in production, fail in tests, matching the existing module contract.
    *Acceptance signal:* the check fails against today's code and passes after
    steps 6–11.

## Files Affected

| File | Action | Notes |
|------|--------|-------|
| `screener/pipeline.py` | MODIFY | Per-scan `as_of`, stale-history exclusion, cohort recording, cohort validator call. **High blast radius** — `run_scan` has fan-in 14. |
| `screener/data/yfinance_provider.py` | MODIFY | Date-keyed cache stem, as-of-anchored window, incomplete-bar drop. |
| `screener/scoring/services.py` | MODIFY | `tie_epsilon` grouping + incumbency tie-break in `rank_candidates`. |
| `screener/scoring/scorer.py` | READ | Confirms the `_percentile_rank` cohort dependence; no change needed once the cohort is stabilized. |
| `screener/narrative/evidence.py` | MODIFY | Steps 6, 8 — rescale, weight normalization, magnitude-bearing labels. |
| `screener/narrative/confluence.py` | MODIFY | Step 7 — effective-coverage scoring. |
| `screener/narrative/confidence.py` | MODIFY | Step 6 — rescale instead of `min(raw, 0.95)`. |
| `screener/narrative/risk.py` | MODIFY | Step 9 — weight-coverage floor, regime label mapping. |
| `screener/narrative/waves.py` | MODIFY | Step 10 — drop the `headroom` squeeze. |
| `screener/narrative/compose.py` | MODIFY | Step 11 — `biggest_risk` phrasing. |
| `screener/narrative/__init__.py` | MODIFY | Step 6 — `structural_quality` / `narrative_score` rescale. |
| `screener/narrative/validate.py` | MODIFY | Step 12 — new cohort validator. |
| `screener/reporting/churn.py` | CREATE | Step 4 — `diff_scans` with component attribution. |
| `screener/registry.py` | MODIFY | Persist `as_of` + `rs_cohort_size`; `latest_for_regime` already exists for step 3. |
| `screener/cli.py` | MODIFY | Surface the churn diff in `scan` output. |
| `screener/web/app.py` | MODIFY | Expose churn diff on `/api/scan/history`. |
| `screener/web/static/index.html` | MODIFY | Render `tied_with`, `timeframes_effective`, `Insufficient data` risk category. |
| `config.yaml` | MODIFY | `scoring.tie_epsilon`, `narrative.risk.min_weight_coverage`. |
| `tests/test_pick_stability.py` | CREATE | Steps 1–5 — as-of pinning, cohort effect, tie/incumbency, churn diff. |
| `tests/narrative/test_cross_symbol_resolution.py` | CREATE | Step 12 — the degeneracy invariant. |
| `screener/narrative/scenarios.py` | READ | No change: `primary_prob = 50 + (evidence-50)*0.6` is sound; the constant 77/23 is downstream of the saturated evidence score and resolves via step 6. |
| `screener/narrative/trend.py` | READ | No change: the fallback chain is correct. `Unknown` is a symptom of absent stage/slope inputs, addressed by step 9's honesty and step 1's exclusion. |
| `screener/narrative/stage_health.py` | READ | `distribution_risk` is a 3-valued boolean ladder (50 ±15/−20) — same disease, lower priority; see Out of Scope. |

## Code Conventions to Follow

- **Pure-function narrative modules.** Each `narrative/*.py` module is a pure
  function over already-computed fields and says so in its docstring (`evidence.py`:
  "no new indicators are computed here"). Keep that: steps 6–11 must not compute a
  new indicator or fetch anything.
- **Scoring service pattern.** Ranking changes belong in
  `services.py::RankingService` as a `@staticmethod` returning a new sorted list,
  as it does today — not inlined into `pipeline.py`.
- **Config access.** `cfg.get("section")` guarded, with a literal default when
  absent — as in `risk.py::_risk_cfg` and `pipeline.py:365-369`. Never assume a
  config key exists.
- **State writes.** Through `paths.atomic_write_json` under `paths.file_lock`,
  never a bare `open().write()` — see `registry.py::_save`.
- **Honesty comments.** Uncalibrated heuristics carry an explicit
  "literature prior / not backtested" note (`evidence.py:65`, `rating.py:5`).
  Any new threshold (`tie_epsilon`, `min_weight_coverage`) needs the same marker.
- **Deliberate simplifications** are marked `# ponytail: <ceiling>, <upgrade path>`
  (`pipeline.py:401`, `paths.py`).
- **Tests.** `tests/test_*.py` and `tests/narrative/test_*.py`, seeded synthetic
  fixtures from `tests/conftest.py` (`make_uptrend(seed=...)`,
  `make_bull_benchmark()`), plain `assert`, no mocks of internal logic. The
  autouse `_isolate_scan_registry` fixture redirects registry writes to `tmp_path`
  — new tests touching `run_scan` must not bypass it.
- Run everything as `uv run pytest`.

## Caveats and Risks

- **`run_scan` is high blast radius** (fan-in 14: CLI, web, platform, backtest,
  daytrade, tests). Steps 1 and 5 change its result shape; add fields, do not
  rename or remove existing ones.
- **Step 3 introduces path dependence by design.** Incumbency tie-breaking means
  the pick list depends on the previous scan, so a scan is no longer a pure
  function of today's prices alone. That is the intended trade (stability over
  strict statelessness) but it must be documented in the UI and must not leak
  into `backtest/` or `calibration.py`, which need a stateless ranking — gate it
  on an explicit `incumbents` argument that those paths do not pass, otherwise
  backtest results become self-referential and optimistically biased.
- **Step 2 will invalidate the existing `.cache/ohlcv`** (currently empty, so the
  practical cost is one full refetch) and increases cache size roughly linearly in
  distinct trading dates. Add no eviction in this change; note the growth.
- **Step 2 increases network calls** on the first scan of each trading date, and
  yfinance is rate-limited (`pause_s` exists for this). A ~500-symbol universe
  refetch is the cost; verify it against the configured pause before shipping.
- **Steps 6–7 change every historical narrative number.** Any calibration
  artifact fitted against the old saturated scores (`narrative_backtest.json`,
  consumed by `evidence.py::_effective_check_weights` and
  `rating.py::_action_calibrated`) becomes stale and must be invalidated, or
  fitted weights will be applied to a different scale. Check
  `backtest.py::resolve_calibration` for a config-hash guard before assuming this
  is handled.
- **Step 7 will lower confluence for most symbols**, which lowers
  `narrative_score` and can change `rating` bands (`rating.py` thresholds 75/55).
  This is a corrected reading, not a regression, but it *will* look like one on a
  dashboard diff — communicate it.
- **Step 9 will move symbols from "Very Low" to "Insufficient data" risk**, which
  changes `opportunity.py` (it blends `100 - risk_score`) and the `Sort: Risk`
  ordering. Decide how "Insufficient data" sorts.
- **`validate.py`'s `5 <= score <= 95` rule interacts with step 6.** The rescale
  keeps values inside the bound, but confirm the boundary cases (raw 0 → 5,
  raw 1 → 95) still pass rather than tripping the range check.
- **The pre-existing failing test** `tests/test_consolidation.py` and the
  timing-fragile `test_web.py` are unrelated to this work; do not let them mask a
  real regression. Baseline before starting.
- No auth/IAM/cost surface in this repo; the only external cost driver is
  yfinance call volume noted above.

## Out of Scope

- Re-tuning `scoring.weights`, `CHECK_WEIGHTS`, or any rating threshold. This
  plan changes *resolution and reproducibility*, not the model's opinions.
- Backtesting or calibrating the narrative heuristics. They stay explicitly
  uncalibrated with their disclaimers intact.
- Making `stage_health`'s remaining boolean-ladder metrics
  (`distribution_risk`, `breakout_readiness`, `pullback_quality`) continuous.
  Same underlying disease, but the user reported these as *varying*, so they are
  not the presenting problem.
- Fetching `long_df` for every scan to make weekly/monthly stage real. Step 7
  makes the *absence* honest; actually sourcing 10 years per symbol on every scan
  is a separate performance decision (plan 11 step 29 deliberately made it opt-in).
- Enabling `experimental.strategy_orchestration`, or touching the
  orchestrator/fusion/decision-engine path.
- Purging the 24 MB of test-fixture scans from `.state/scan_registry.json`, and
  the separate question of why test runs ever reached it.
- The `compounder` post-scan screen, day-trade, and recommendation-analyzer
  surfaces.
- LLM-generated narrative text. `compose.py` stays template-based.

## Open Questions

1. **Incumbency window for step 3** — should a pick hold its slot against a
   within-epsilon challenger indefinitely, or for a bounded number of scans? An
   unbounded incumbency can freeze a stale pick in place.
2. **`tie_epsilon` value.** 0.5 is proposed from the measured gap distribution
   (23/39 pairs below 0.4). Is 0.5 the right resolution claim, or should it be
   derived per scan from the observed cohort drift?
3. **Should `min_universe_for_percentile_rank: 30` stay a hard switch?** Today a
   29-symbol scan uses the fixed clamp curve and a 30-symbol scan uses percentiles
   — a discontinuity that changes every score at the boundary. Blend, or accept?
4. **How should `Insufficient data` risk sort and size?** It currently maps to a
   neutral 50, which places it mid-pack rather than flagging it.
5. **Does any calibration artifact currently exist** that step 6/7 would
   invalidate, and is there a config-hash guard that already refuses a stale one?
6. **Should stale-history symbols (step 1) be excluded or carried with a flag?**
   Excluding shrinks the RS cohort on a bad data day; flagging keeps the cohort
   but scores an inconsistent window.
7. **Was the reported `Risk 5` / `Intermediate: Unknown` cohort in fact a
   low-history set?** The mechanism is confirmed in isolation, but confirming it
   on the user's actual 6 symbols requires one real scan with
   `consistency_warnings` captured — `bare_unknown_trend_horizon` should already
   be firing in the logs.

## Acceptance Criteria

- [ ] Two consecutive `run_scan` calls with the same `as_of` and unchanged
      universe produce **identical** candidate symbol lists, order, and scores.
- [ ] A scan reports `as_of`, and every scored symbol's history ends on it;
      symbols that do not reach it appear in `errors` with `stage: "stale_history"`.
- [ ] Dropping N symbols from the universe no longer changes the *relative* order
      of the survivors within `tie_epsilon`, and the cohort size is recorded.
- [ ] Candidates within `tie_epsilon` carry `tied_with`, and the UI no longer
      presents them as strictly ranked.
- [ ] Incumbency tie-breaking is reachable only through an explicit argument, and
      `backtest/` + `calibration.py` demonstrably do not pass it.
- [ ] A scan diff names every entered/exited pick with a per-component score
      attribution; an unchanged re-scan reports zero churn.
- [ ] `validate_narrative_cohort` fails on the current `main` and passes after
      steps 6–11 — proving the invariant has teeth.
- [ ] Over 8 differently-seeded uptrends, none of `confluence_score`,
      `evidence_score`, `narrative_score`, `wave_confidence`, alternate
      confidence, `why_this_stock`, or `thesis_summary.primary_thesis` is constant.
- [ ] Displayed evidence weights sum to 100 ± 1 (was 110–120).
- [ ] `why_this_stock` contains measured magnitudes and differs between two
      Stage-2 symbols.
- [ ] A symbol with `stage=None` and `sma150=NaN` reports risk 50 /
      "Insufficient data" naming the missing components — never "Very Low".
- [ ] A symbol with `None` weekly/monthly stage reports `timeframes_effective: 1`
      and a confluence score materially below 95.
- [ ] Every score remains within [5, 95]; `validate_narrative` reports no new
      violation types.
- [ ] Any new threshold carries its "literature prior / not backtested" marker.
- [ ] `uv run pytest` shows no new failures against the recorded baseline
      (`test_consolidation.py` pre-existing).
