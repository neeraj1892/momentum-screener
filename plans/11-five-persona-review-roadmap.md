# Feature: Five-Persona Review Roadmap — Correctness, Usability & Strategy Depth

## Summary

Implements the prioritized findings of a five-persona review of the whole app
(retail novice, skeptical quant, financial analyst, long-term conviction
investor, swing trader). Phase 0 fixes verified correctness bugs — including
one that silently prevents five of seven strategies from ever emitting a pick,
a 52-week-high computed from closes, a destructive position-overwrite, and a
statistical cadence bug in the Plan-10 narrative backtest. Phases 1–5 then add
the highest-value capability per persona: plain-language dashboard + position
sizing (retail), watchlist/trigger alerting + R-based trade management (swing),
two-book portfolio with tranches/XIRR/stage-trail exits (long-term),
derived fundamentals + valuation + sector intelligence (analyst), and an IC
panel + inference fixes (quant). It does NOT add broker integration, paid data
providers, LLM features, or auto-trading.

Each phase is independently shippable and ordered by (user value ÷ effort);
Phase 0 is a prerequisite for everything (several later features sit on the
buggy code paths). Execution (decision 2): implement phase-by-phase in the
order written — each phase ships with tests green and a CHANGES_LOG entry
before the next begins. The step order below is the dependency order. All
formerly-open questions are resolved in the Decisions section; the plan is
final and ready to implement.

## Tech Stack Notes

- Python 3.12 via `uv` (`uv run pytest`, `uv run python -m screener ...`) — never bare python/pip (CLAUDE.md §5).
- Single data provider today: yfinance (`screener/data/yfinance_provider.py`), `auto_adjust=True`, 12h price / 48h fundamentals cache. NSE nselib scraper (fragile, degrades gracefully) for delivery/FII-DII. Any new data need must either come from these or ship dark-by-default with a documented capability gate (existing pattern: `screener/data/provider.py` capabilities).
- Web: FastAPI-style app (`screener/web/app.py`) + single-file vanilla-JS pages (`static/index.html`, `static/reco.html`). No build step — shared JS must be a plain `<script src>` file.
- State: `StateStore` (`screener/web/state.py`) — thread-safe, atomic JSON/YAML writes with OS file locks (`screener/paths.py`). All persistence goes through it.
- Honesty invariants are enforced by tests (`tests/narrative/test_honesty_invariants.py`): uncalibrated numbers must be labelled, no fabricated data, missing fields score neutral-50. New features must keep these green.
- Config: `config.yaml` = research config (frozen, hash-stamped); `config.user.yaml` = user overrides via whitelist in `screener/web/settings.py:_ALLOWED`. New user-facing knobs go in both.
- This is not a FastMCP/Athena/Octopus project — the skill's stack sections are adapted to this repo's actual stack.

## Implementation Steps

### Phase 0 — Correctness fixes (verified bugs; do first)

1. **Fix the strategy-pick blocking bug.** Add `"status": "candidate"` to the dict returned by `make_candidate()` in `screener/strategies/base.py` (~line 66–87); remove the now-redundant per-strategy copies in `momentum.py:134` / `value.py:96` or leave them (idempotent). Acceptance: new test asserting every `STRATEGY_REGISTRY` entry's candidate passes the `platform.py:147` filter; enabling `swing` in config produces candidates in `screener platform`.
2. **Fix 52-week high/low to use highs/lows.** `screener/indicators/engine.py:228-229`: `high_52w = df["high"].iloc[-253:-1].max()` (prior 252 bars, excluding today), `low_52w` from `df["low"]`. Audit consumers: `dist_to_52w_high_pct` (`:264`), `patterns.breakout_zone`, `narrative/__init__.py:138` breakout level, `narrative/backtest.py:185-190` `breakout_signal` (currently can never fire — `close > max(closes incl. today)` is always False). Acceptance: unit test where a constructed new-high bar sets `breakout_signal=True`; existing tests re-baselined.
3. **Stop `add_position` destroying existing entries.** `screener/web/state.py:157-175` currently delete-then-appends on duplicate symbol. Minimal fix now: reject duplicates with a clear API error ("position exists — remove it first or wait for tranche support"); full tranche support lands in step 27. Acceptance: test that adding the same symbol twice returns an error and preserves the original.
4. **Fix the narrative-backtest gating cadence.** `screener/narrative/backtest.py:107` builds the ONLY dataset at `exploratory_every_days` (10d) while the gate/FDR/holdout run on it with `newey_west_lags: 3` justified for 60d non-overlap. Sample the gating dataset at `sample_every_days` (60), keep the 10d dataset exploratory-only, and derive NW lags in code as `ceil(primary_horizon / cadence_actually_used)`. Fix the dead test `tests/narrative/test_backtest_dataset.py:29-31` to assert against the cadence the gate actually uses. Acceptance: gate path provably consumes non-overlapping windows; lags computed, not configured.
5. **Align regime-override mode mapping.** `screener/pipeline.py:123-130` and `screener/web/app.py:119-126` map an override of "sideways/correction" → value mode, while auto-detection (`screener/regime.py:20-22`) maps the same labels → caution → momentum. Align both to `regime.py`; add interpretation strings for all five dropdown labels in `index.html` (`REGIME_INTERPRETATION` only has 3 keys at `:364-368`). Acceptance: selecting the auto-detected regime in the dropdown produces identical picks and no override warning.
6. **Fix Reco Analyzer sector double-count and circular sector RS.** `recoanalyzer/engine.py:240-241` blends sector inside RS (weight 0.25) AND scores it again standalone at `:269-270`; and sector RS is computed over only the recommended symbols (`engine.py:89-100` → `core/features.py:115-121`), so with few recos a stock's "sector strength" is its own return. Fix: score sector once; compute sector RS from the full universe context or mark the component unavailable (neutral-50 + reason) below a minimum peer count. Acceptance: component weights sum as declared; 3-reco import shows sector "unavailable", not a self-referential score.
7. **Fix backtest equity-curve accounting.** `screener/backtest/engine.py:141-150` deletes positions on exit before the mark-to-market loop (`:224-232`) — exit-day P&L (the worst days) never enters the equity series that Sharpe/Calmar/max-DD are computed from; entries are also marked a day early, and the curve is gross while expectancy is net. Fix: one ledger — mark every position held at any point in the day, book realized exits net of `cost_bps` into the curve, hold entries out until `entry_date`. Acceptance: unit test with a scripted stop-out day showing the loss lands in the equity series; drawdown deepens vs old code on a fixture.
8. **Surface scan failures.** `screener/web/app.py:216-222` swallows scan exceptions — a crashed scan renders as "No momentum picks this scan". Add `StateStore.set_scan_error()`, `last_scan_error` + `scan_progress` (scanned/total) to `StateOut` (`app.py:77-91`), emit progress from `run_scan_background`, render a red error banner and a "scanning… N/500" counter in `index.html`. Acceptance: web test — a scan that raises shows the error state, not the empty-market message.
9. **Drop the partial final bar in resampling.** `screener/narrative/resample.py:16-20` — the current incomplete week/month emits a full W-FRI/ME row, flipping weekly stage mid-week. Drop the last bin unless the period is closed (compare last daily date to bin end). Acceptance: unit test with a mid-week final day showing the partial week excluded.
10. **Renormalize component weights when fundamentals are absent in simulations.** `backtest/engine.py:196-197` and `calibration.py:75` pass `fund={}` → constant 7.5 pts; the docstring claims pro-rata redistribution that doesn't exist (`scorer.py:233-241`). Implement the redistribution in `composite_score` when a component is flagged unavailable, and record on the calibration artifact which component set was active so `attach_evidence` can refuse mismatched bands. Acceptance: historical and live score distributions use the same scale, covered by a golden test (same symbol/date scores equal in scan/backtest/calibrate — also fixes the RS-percentile drift across the three paths: `pipeline.py:280-293` vs `engine.py:178-192` vs `calibration.py:75`).
11. **Fix TQS walk-forward purge + gate.** `tqs/quant/validation.py:13-24` uses embargo as holdout *width*, not a purge gap (train outcomes resolve inside holdout); `recalibrate.py:101` accepts a 10-row holdout; `:143` activates on a bare point estimate. Reuse `narrative/backtest.py`'s `purge_and_split`, gate on a bootstrap-CI lower bound beating the incumbent, raise the holdout floor. Acceptance: test that leaking rows are purged and a 10-outcome holdout cannot flip production weights.
12. **Make the institutional-holding check falsifiable.** `fundamentals/engine.py:106-112` passes `fail_zero=False` → outcome is 100 or 50, never 0: a free upward bias. Allow failure or halve its weight. Acceptance: fixture with 2% institutional holding scores below neutral.

### Phase 1 — Retail novice: understand it, size it, track it

13. **Share the plain-language layer with the main dashboard.** Extract `GLOSSARY`, `reasonText`, `volatilityStory`, `earningsStory` from `reco.html:131-208` into `static/plain.js`; `<script src>` from both pages; apply at `index.html:528` (`why_selected`), `:543-549` (`factorLine`), `:561-569` (`evLine`); add `COL_HELP`-style tooltips for ATR, β, ann.vol, ADTV, P(T1), EV, and grade bands (A≥80 … from `core/utils.py:15-19`). Acceptance: no raw scorer string (e.g. "OBV rising (accumulation)") renders untranslated on `/`.
14. **Answer "how many shares?" on every pick + honest loss framing.** Attach `core/risk.py` sizing to scan picks in the pipeline (inputs already collected: `risk_engine.capital`, `risk_per_position_pct` via settings); add `Shares`, `Amount ₹`, `You risk ₹` columns to `PICK_COLS` (`index.html:486`), copying the day-trade table pattern (`:763-774`). Add a persistent "Quantitative analysis, not investment advice — any pick can lose money" bar linking the README Honesty section. Acceptance: every pick row shows qty/₹-at-risk; banner always visible.
15. **First-run onboarding + button clarity.** When `last_scan == null`, render a 3-step "Start here" card (run full scan ~10–20 min first time → read picks → record what you buy). Rename the three top buttons ("Refresh my positions" / "Re-download prices" / "Find new picks (full scan)"). Acceptance: fresh state shows the card; buttons self-describe.
16. **Complete the position lifecycle.** Add `qty` to `PositionIn` (`app.py:33-38`), `positions.yaml`, and the form; show ₹ P&L beside %. Add "I bought this" on each pick row (pre-fills the form from the pick) and replace bare ✕ with "I sold this" → exit price/date → `closed_positions` ledger in StateStore + realized-P&L summary line ("7 closed: 4W/3L, net +₹8,430"); keep ✕ as "remove (mistake)". Add a verdict legend under Open positions and give HOLD vs BOOK distinct colors (`index.html:34` — currently byte-identical CSS). Acceptance: web tests for buy→sell round-trip producing a ledger entry; legend present.
17. **Disclose silent defaults.** Positions with blank stop/target inherit −4%/+8% (`monitor.py:51-56`) and a ~20-session forced exit (`:79-82`) invisibly. Show derived values greyed with tooltips; tooltip on `Held / left` explaining the expiry consequence. Acceptance: defaults visible in the positions table.
18. **Fix the Quick Start + gate research controls.** README: `cd momentum-screener` (not `momentum`), Windows uv install lines, stated runtimes; add `[project.scripts] screener = "screener.cli:main"` to `pyproject.toml` so the documented `screener scan` exists. Hide the "Narrative backtest (research)" panel (`index.html:257-267`) behind an Advanced toggle; require typed confirmation for `mode=fit` (it writes calibration artifacts that change future scores). Acceptance: `uv run screener scan` works; fit needs confirmation.

### Phase 2 — Swing trader: setups, triggers, trade management

19. **Watchlist + trigger alerting.** New `watchlist.yaml` via StateStore: `{symbol, trigger, trigger_type, stop, target, volume_multiple, invalidate_by}`. Evaluator emits TRIGGERED / APPROACHING (≤1%) / INVALIDATED / EXPIRED; wire into the existing monitor scheduler (`web/app.py:662-669`) and alert diff (`state.py:81-103`); UI section + "watch this" button on picks/stage rows. Notifications stay macOS-only via the existing `notify.py` `osascript` path (decision 3) — the in-UI alert log is the cross-platform surface. Acceptance: a symbol crossing its trigger on the next monitor pass produces an alert entry (and a desktop notification on macOS).
20. **R-based trade management verdicts.** Extend positions with `initial_stop`, `partials[]`; compute R-multiple, MAE/MFE. Replace the monitor ladder (`monitor.py:71-96`): <+1R HOLD; ≥+1R MOVE STOP TO ENTRY; T1 hit BOOK HALF + trail remainder (20-EMA or prior pivot); close below 50-EMA/pivot low EXIT — and fix the rule that full `ema20>ema50>ema200` alignment loss forces EXIT (`:75-77`) while `correction.py:59-61` simultaneously calls the same bar a Healthy Pullback. Per-strategy hold windows replace the global `targets.holding_days_max` for monitor expiry. Acceptance: fixture where a healthy 20-EMA pullback yields HOLD-with-trail, not EXIT; R shown per position.
21. **Structure-based stops and real entry triggers.** Use zigzag pivots (`narrative/zigzag.py`, `filters/trend.py:swing_points`) for stops instead of `tail(5).min()` of closes (`swing.py:46`) / `tail(30)` close-min (`recommender.py:24`); make the 3%-minimum-stop floor (`recommender.py:27`) a config knob (it currently doubles the risk on tight bases). Promote `breakout_confirmation` from decoration (`cli.py:48`) to a real buy-stop trigger that enters the R:R math, with "cancel if not triggered by <date>" (pattern exists in `daytrade/engine.py:156-157`). Acceptance: plan output shows trigger-based entry + pivot stop; R:R computed at trigger.
22. **Setup library + RS line.** Add detectors: EMA20/50 pullback-and-reclaim as a first-class screen (today it only lives inside the disabled swing strategy), breakout-retest (remember the broken level, alert on retest hold), true VCP (N successive contractions with shrinking depth + volume dry-up per leg — current proxy is a single ATR ratio, `patterns.py:30-34`). Add the RS *line* (stock/benchmark ratio series) with RS-at-new-high detection — the highest-value pre-breakout tell; currently RS is only scalar spreads (`indicators/engine.py:176-185`). Acceptance: each detector returns trigger + invalidation + measured-move target (from `history.longest_impulse_pct`) with unit tests on constructed fixtures.
23. **Strategy-agnostic validation harness, then rewrite swing.** Generalize `calibration.simulate_positional` (hardcodes the momentum stack, `calibration.py:54-80`): at each sampled date build features → `strat.evaluate()` → `core/outcomes.walk_levels` on the candidate's own stop/T1/T2 + time exit, reusing the embargo/holdout/FDR machinery from `narrative/backtest.py`. Then rewrite `strategies/swing.py`: ATR-normalized pullback depth (fixed 2–8% band today, `swing.py:30`), EMA20-reclaim confirmation (not one up-close, `:29`), declare `relative_strength` in `required_features` (`:15-16` — undeclared dependency), config-driven knobs, measured-move target instead of `+2.0` fudge (`:49`). Enable only if it passes its own walk-forward. Acceptance: `screener validate-strategy swing` (or equivalent) produces an evidence artifact; config comment "no backtest evidence" becomes obsolete.
24. **"Trade today?" panel.** One dashboard block: regime label/confidence, breadth %, index-level distribution-day count (per-stock version exists at `filters/risk.py:40-46`), follow-through-day flag, circuit-breaker state, and a `new_entries_allowed` bool the scan honors. Acceptance: panel renders from existing engines; scan respects the bool.

### Phase 3 — Long-term conviction investor: two books, tranches, compounders

25. **Two books, two rulebooks.** Add `book: core|trading` to the position schema (`positions.example.yaml`, `monitor.py:30-42`, `PositionIn`); add a `targets_core:` config block (no `holding_days_max`, no upside cap, `exit_mode: stage_trail`); branch `monitor.py` on book; split `risk_engine.capital` into core/trading pools; exempt the core book from the circuit breaker (`core/risk.py:48`). Acceptance: a core-book position is never expired by the 30-day clock and never EXIT-ed by the momentum ladder.
26. **`stage_trail` exit engine for the core book.** Implement `stage.py:56-58`'s own playbook, which `monitor.py:75-81` currently contradicts: HOLD while Stage 2 and close > rising 150-MA; REDUCE on Stage 3 / `2D` + distribution; EXIT only on weekly close below the 150-MA or Stage 4; ratcheting trail = `max(150MA, high_water − trail_atr_mult×ATR)` (port the math from `backtest/engine.py:103-133`, including removing the 2× time cap at `:130` for this mode). Replace the countdown UI with `months_held` + stage age for core positions. Acceptance: fixture of a 2-year Stage-2 advance with five 20-EMA touches → zero EXIT verdicts until the Stage-3 transition.
27. **Tranches, XIRR, dividends, tax lots.** Position schema → `tranches: [{qty, price, date, note}]`; `add_position` appends a tranche (supersedes step 3's duplicate-block). Compute weighted-avg cost, XIRR on the dated cashflows (small Newton/brentq loop — scipy already available), dividend income (`yf.Ticker().dividends` + add `dividendYield` to `_FUNDAMENTAL_FIELDS`, `yfinance_provider.py:24-38`), and LTCG (>12 m, 12.5%) vs STCG per tranche — replacing the STCG-only assumption (`config.yaml` `stcg_tax_pct`). Portfolio panel: cost basis / market value / unrealized / XIRR / dividend income / allocation %. Acceptance: multi-tranche fixture reproduces a hand-computed XIRR; UI shows the panel.
28. **`screener compounders` — quality-durability screen.** New provider method `get_annual_financials()` (`yf.Ticker().financials` + `.balance_sheet`, ~4y) behind a capability flag. Screen: ROE ≥15% in ≥3 of 4 years with low variance, positive multi-year EPS/revenue CAGR without a collapse year, D/E flat-or-falling, OCF/PAT >0.7, sector RS positive, stage 2A/2B — and deliberately skip `filters/risk.py` vetoes (parabolic/RSI/beta exclude compounders by construction). Output: long-term buy list with a tranche plan (initial + add on 150-MA pullback + add on 52w-high breakout — levels already computed in `narrative/__init__.py:108-145`), no fixed target. New `strategies/compounder.py`, `horizon = "multi-year"`. Acceptance: command produces a ranked list with tranche plans; honesty label "screen, not backtested advice".
29. **Make long-horizon trend real, then load-bearing.** With `data.lookback_days: 400`, weekly/monthly `classify_stage` always returns None (needs 150 bars) and `trend_long` silently falls back to the DAILY read (`trend.py:64-69`) — every "Long-term Uptrend" label is a daily chart in costume, and confluence's `stage_consistent` is trivially true (`confluence.py:37-38`). Add `data.long_lookback_days` (~2500) used when narrative timeframes include weekly/monthly; gate the compounders list on genuine weekly Stage 2; wire `build_portfolio_role()` (`rating.py:125-157` — currently "never reads positions.yaml") to actual holdings so "Add on Pullback" fires on names you own (join `narrative_index` to monitor results in `web/state.py` — both already in `ui_state.json`). Acceptance: weekly stage non-None for long-history symbols; a held symbol in a healthy pullback surfaces an "Add on Pullback — you hold this" card.

### Phase 4 — Financial analyst: fundamentals with depth and context

30. **Derived-fundamentals layer.** Wire the three unfetched yfinance statements (`quarterly_balance_sheet`, `quarterly_cashflow`, `cashflow` — only `quarterly_financials` is wired, `yfinance_provider.py:116-139`) behind the existing `fundamentals_detailed` capability. Compute per symbol: 8-quarter revenue/margin series (level + slope), OCF/PAT, ROCE, net-debt trend, interest coverage. Ship `fundamental_coverage_pct` beside every score so neutral-50 reads as "unknown" not "average" (feed it into reco `confidence`, `recoanalyzer/engine.py:411-415`, which is currently score-restated). Sector-key the hardcoded thresholds (ROE 0.15, margin 0.08) off the NSE industry string already in hand. Acceptance: fundamentals block shows trends + coverage; bank fixture uses bank thresholds.
31. **Valuation context + the missing analyst gate.** PE percentile vs own 5-year history (long history plumbing exists — `narrative_backtest.years: 10`), PE vs sector median, PEG. In the Reco Analyzer add the implied-exit-multiple check: flag any tip whose target implies a PE above the stock's own ~90th historical percentile — the first question an analyst asks of a tip, absent today (`recoanalyzer/engine.py:313-321` computes R:R without ever sanity-checking the target). Make `value.pe_max: 35` sector-relative. Acceptance: a 40%-target tip on a 60x-PE stock gets a valuation flag with the implied multiple shown.
32. **Sector intelligence.** Replace the single 63-day equal-weight number (`regime.py:60-79`) with: NSE sector indices via yfinance (^NSEBANK, ^CNXIT, …) as return series; three windows (21/63/126d) → percentile-ranked groups with rank *change* → improving/leading/weakening/lagging quadrant; per-sector breadth (% above 200-EMA, % near 52w high); rank at the FinanceDatabase `industry_group` level (fetched and thrown away today, `core/features.py:150-151` — the NSE `industry` taxonomy puts 101 of 500 names in "Financial Services"). Acceptance: dashboard sector table with rank + change + quadrant; momentum RS blend consumes the new series.
33. **Automated earnings calendar + fundamental deterioration.** Auto-populate `earnings.csv` from NSE's event-calendar endpoint (same accepted-fragility class as `nse_provider.py`; keep manual CSV as override) — the event-risk component (`narrative/risk.py:106-124`, weight 0.10) is dormant today because the file doesn't exist. Post-results: self-referential surprise (actual vs 4-quarter-trend extrapolation) + 1d/5d price reaction; add a fundamental-deterioration branch to the reco health ladder (`recoanalyzer/engine.py:337-391` — currently a results miss cannot deteriorate a call). Also fix `yoy()`'s silent QoQ fallback labelled as YoY (`fundamentals/engine.py:132-147`) and guard the base-effect blowups in `_earnings_trend_score` (`engine.py:713-728` — winsorize; don't average revenue and profit growth so a margin collapse can't read as +20%). Acceptance: fresh install has a populated calendar; a scripted results-miss moves a reco to Deteriorated.
34. **Close the India-data honesty gaps.** FII/DII flows are fetched (`nse_provider.py:101-134`) and consumed by nothing — either add a consumer (regime tilt or reported field) or stop listing `analysis_fii_dii` as an active dimension. Delivery %: use a 5d/20d trend, not one day's reading (`scoring/scorer.py:139-156`), and pass it to the reco `volume_score` (`recoanalyzer/engine.py:239` omits it). Promoter pledge: implement the P1 veto already scoped in `INTELLIGENCE_STUDY.md:47,145` fed by a manual quarterly `shareholding.csv` (symbol, promoter_pct, pledged_pct, as_of — same dormant-until-provided pattern as `earnings.csv`; decision 5). Acceptance: no analysis dimension claims to be active while producing nothing (testable invariant).

### Phase 5 — Quant: inference you can trust

35. **Cross-sectional IC panel.** Per-date Spearman IC for every factor (evidence checks, health metrics, risk/opportunity scores) × horizon {20,60,120}: mean IC, NW t-stat, IC IR, rolling 12-month IC, decay curve, Q1–Q5 quantile spreads, sliced by regime. Replace the pooled Spearman in `_family_evidence_factors` (`narrative/backtest.py:631-648`) and make it the input to `_fit_evidence_weights` — with sign-consistency (bullish check needs IC>+τ; `:865-867` currently weights by `abs(ic)`, so a *negatively* predictive bullish check gets a large positive weight) and FDR over the factor sweep (it currently bypasses FDR while gating production, `evidence.py:113-118`). Acceptance: report shows the IC panel; fitted weights provably sign-consistent and FDR-disciplined.
36. **Inference fixes on the primaries.** Permutation test within-date on the Buy−Hold spread (currently pooled across dates and testing max−min over 3 verbs, `backtest.py:496-532` — anti-conservative and not the registered hypothesis); Fisher-z before averaging Spearman ρ (`:469-481`); attach `block_bootstrap_ci` (implemented+tested, called from nowhere — `bootstrap_blocks` is a dead knob) to all three primaries; call `survivorship_sensitivity()` (also never invoked) inside the edge report so every headline ships its bound; wire `load_constituents_asof` into `cmd_narrative_backtest`/`cmd_calibrate`. Acceptance: report shows CI + survivorship bound per primary; permutation p from within-date scheme.
37. **Regime-conditional reporting.** Stamp each backtest row with the 7-class regime at that date (row schema `backtest.py:160-191` has no regime field, so conditioning is impossible by construction); report primaries as FM means within regime buckets; add per-regime breakdown to `compute_metrics`. Acceptance: edge report has a regime table.
38. **Robustness + PIT groundwork.** Parameter-sensitivity sweeps over the hand-picked thresholds (RSI band, ADX 25, ext 20%, ATR 4% …) with a plateau-vs-spike verdict; deflated-Sharpe / spec-count accounting; change the data-quality path to *repair* suspected unadjusted splits rather than silently dropping the symbol (`pipeline.py:96-103` — an adjustment failure is currently indistinguishable from an exclusion); document `data/universe_history/` population (monthly index reshuffle lists) as the prerequisite for survivorship-free claims. Acceptance: sweep report exists; split-repair covered by a fixture.

## Files Affected

| File | Action | Notes |
|------|--------|-------|
| screener/strategies/base.py | MODIFY | add status key (step 1) — **high blast radius** (all 7 strategies) |
| screener/indicators/engine.py | MODIFY | 52w high/low from highs/lows (step 2) — **high blast radius** (patterns, narrative, backtest) |
| screener/web/state.py | MODIFY | duplicate guard → tranches, closed ledger, scan error, watchlist (3,8,16,19,27) |
| screener/narrative/backtest.py | MODIFY | cadence, IC panel, permutation, CI, survivorship (4,35,36,37) |
| screener/pipeline.py | MODIFY | regime mapping, sizing attach, split-repair (5,14,38) — **high blast radius** |
| screener/web/app.py | MODIFY | regime mapping, StateOut fields, qty, endpoints (5,8,16,19) |
| screener/recoanalyzer/engine.py | MODIFY | sector double-count, valuation gate, health ladder, coverage (6,31,33,34) |
| screener/backtest/engine.py | MODIFY | equity ledger, remove trail time-cap for core mode (7,26) |
| screener/narrative/resample.py | MODIFY | drop partial final bin (9) |
| screener/scoring/scorer.py | MODIFY | weight renormalization, delivery trend (10,34) — **high blast radius** |
| screener/calibration.py | MODIFY | component-set flag, strategy-agnostic harness (10,23) |
| screener/tqs/quant/validation.py, recalibrate.py | MODIFY | purge + CI gate (11) |
| screener/fundamentals/engine.py | MODIFY | fail_zero, yoy fix, derived metrics, sector thresholds (12,30,33) |
| screener/web/static/plain.js | CREATE | shared glossary/translator (13) |
| screener/web/static/index.html | MODIFY | translator, sizing cols, onboarding, legend, panels (13–17,24,32) |
| screener/web/static/reco.html | MODIFY | import shared plain.js (13) |
| screener/core/risk.py | MODIFY | sizing on picks, book-aware circuit breaker (14,25) |
| README.md, pyproject.toml | MODIFY | quick start, [project.scripts] (18) |
| screener/notify.py | READ | macOS osascript path stays as-is (decision 3) |
| screener/monitor.py | MODIFY | R-ladder, book branch, stage_trail (20,25,26) — **high blast radius** |
| screener/scoring/recommender.py | MODIFY | pivot stops, trigger entries, min-stop knob (21) |
| screener/filters/patterns.py | MODIFY | retest, true VCP, reclaim detectors (22) |
| screener/strategies/swing.py | MODIFY | rewrite after harness (23) |
| screener/strategies/compounder.py | CREATE | quality-durability screen (28) |
| screener/data/yfinance_provider.py | MODIFY | statements, dividends, annual financials (27,28,30) |
| screener/narrative/trend.py, rating.py, __init__.py | MODIFY | long lookback, portfolio-role join (29) |
| screener/regime.py | MODIFY | sector indices, rotation, index distribution days (24,32) |
| screener/earnings.py | MODIFY | NSE calendar auto-populate (33) |
| screener/cli.py | MODIFY | new commands: compounders, validate-strategy, watch (19,23,28) |
| config.yaml, config.user.example.yaml, screener/web/settings.py | MODIFY | new knobs + whitelist entries (throughout) |
| tests/** | CREATE/MODIFY | every step lists its acceptance test |
| screener/data/provider.py, screener/paths.py, screener/core/outcomes.py | READ | base classes / shared utils — do not touch |

## Code Conventions to Follow

- **Strategy pattern**: subclass in `screener/strategies/`, declare `required_features`, `horizon`, regime map; build candidates via `make_candidate` (see `strategies/momentum.py`). Register in `STRATEGY_REGISTRY`.
- **State/persistence**: everything through `StateStore` methods with `self._lock` + atomic write (see `state.py:set_narrative_backtest` added in plan 10 as the freshest example).
- **Web endpoints**: request→spawn background thread→poll status, serialized by a lock — copy the scan/narrative-backtest pattern (`app.py`, plan-10 endpoints). Pydantic response models in `StateOut` style.
- **Honesty rules**: any uncalibrated/heuristic number carries an explicit label in output (see `narrative/compose.py:91-92` "(heuristic · not backtested)"); missing data scores neutral with a reason, never fabricated; enforced by `tests/narrative/test_honesty_invariants.py` — extend that file for new claims.
- **Config**: research knobs in `config.yaml` with inline comments and literature-prior notes (see `narrative.risk` block); user-facing knobs also whitelisted in `web/settings.py:_ALLOWED` with plain-English `help`.
- **Tests**: `tests/test_<area>.py` / `tests/narrative/test_<module>.py`, synthetic seeded OHLCV fixtures for determinism (see `tests/narrative/test_backtest_dataset.py`); run with `uv run pytest`.
- **Error handling**: degrade gracefully with a recorded reason (provider capability pattern, `data/providers.py:110-126`); never silently drop — if unavoidable, log and surface (step 38 makes this stricter).

## Caveats and Risks

- **Step 2 (52w high/low) re-baselines many numbers** — breakout levels, distances, pattern flags, and any calibration artifact fitted on the old definition. Re-run `calibrate` and `narrative-backtest` after; stale `config_hash` handling already reverts calibrations safely.
- **Step 1 activates dormant code paths**: swing/breakout/mean-reversion/trend-following candidates will start flowing wherever enabled. They remain config-disabled by default; do not enable until step 23's validation exists.
- **Steps 7/10 change reported backtest/calibration numbers** (usually for the worse — that's the point). Communicate in CHANGES_LOG.md; users' saved evidence blocks will shift.
- **Position schema migrations** (qty, book, tranches) must read old-format `positions.yaml` without loss — write a loader that upgrades in place and keeps a `.bak`.
- **monitor.py is high blast radius**: verdicts feed the UI, alerts, and pick history. Land steps 20/25/26 behind the `book`/mode switch with the legacy ladder as default for existing positions.
- **NSE endpoints (earnings calendar, sector data) are anti-bot and brittle** — same fragility class as nselib; every fetch needs the degrade-gracefully pattern and a bundled/manual fallback.
- **yfinance statement fetches (steps 27/28/30) add ~2-4 network calls per symbol** — cache with long TTLs (48h+) and make full-universe fetch opt-in per run, or scans get materially slower.
- **Plan-10 interaction**: step 4 modifies the just-shipped narrative backtest; its 397-test suite must stay green, and any existing `narrative_backtest.json` artifact becomes stale (config-hash mechanism handles this).
- **No delisted-ticker data**: even with PIT constituent lists, yfinance can't serve delisted names — survivorship claims stay bounded, not eliminated (step 36 ships the bound honestly).

## Out of Scope

- Broker integration, order placement, auto-trading (GTT etc.) — the app stays analysis-only.
- New paid data providers (Kite/Trendlyne/Tijori); provider *interfaces* are used as-is.
- Concall/annual-report LLM summarization (stays behind `experimental.earnings_analysis`, dark).
- Mobile app, auth/multi-user, cloud deployment.
- Rewriting the Elliott wave engine or the plan-10 statistical framework beyond the listed fixes.
- Options/futures analysis.

## Decisions (open questions resolved — final)

1. **Duplicate positions before tranches land (step 3)**: hard-reject with a clear error. Safer than auto-averaging, zero migration risk, and step 27's tranche support supersedes it cleanly.
2. **Delivery order**: implement phase-by-phase in the order written, each phase shipped (tests green, CHANGES_LOG entry) before the next starts. Phase 0 + Phase 1 first — highest value per effort and Phase 0 is a prerequisite for everything else. No separate 11a–11f documents; this plan is the single source, phases are the checkpoints.
3. **Notifications**: macOS-only, as today (`notify.py` osascript — the testing machine is a Mac). No Telegram/webhook/Windows sink. The dashboard alert log remains the cross-platform fallback surface; `notify.py` is untouched.
4. **Compounders universe (step 28)**: keep the existing ₹100 / ₹20 Cr ADTV floors. Data quality below those floors (yfinance coverage, circuit noise) would undermine the durability screen; add a config note that the floors are the knob to relax later, deliberately.
5. **Promoter pledge/shareholding (step 34)**: manual quarterly CSV (`shareholding.csv`: symbol, promoter_pct, pledged_pct, as_of), same dormant-until-provided pattern as `earnings.csv`. Honest, zero scraper fragility; the pledge veto fires only when data exists. NSE/BSE scraping deferred.
6. **Capital pools (step 25)**: explicit `risk_engine.core_capital` / `risk_engine.trading_capital` keys. Backward compatible: if only `capital` is present, it all counts as the trading book (current behavior unchanged). `daytrade.capital` stays as-is — it already exists and folding it in is scope creep; document that it is a separate intraday pool.

## Acceptance Criteria

- [ ] Enabling any strategy in `STRATEGY_REGISTRY` yields candidates that pass the platform filter (test present).
- [ ] `high_52w` uses intraday highs of the prior 252 bars; a constructed new-high bar fires `breakout_signal`.
- [ ] Adding an existing symbol via the API cannot destroy the prior entry (pre-tranche: error; post-step-27: appends a tranche).
- [ ] Narrative-backtest gating dataset is non-overlapping at `sample_every_days`; NW lags derived from the actual cadence; the dead cadence test is fixed.
- [ ] Selecting the auto-detected regime as an override changes nothing and shows no warning.
- [ ] Backtest Sharpe/max-DD are computed on an equity curve that includes exit-day losses and costs.
- [ ] A crashed scan renders an error banner, never the "no picks" empty state; scans show progress N/total.
- [ ] Main dashboard renders zero untranslated scorer strings; every pick shows Shares / Amount ₹ / You-risk ₹; a not-advice bar is always visible.
- [ ] Positions support qty and a sell flow producing a realized-P&L ledger; HOLD and BOOK are visually distinct with a legend.
- [ ] A core-book position in a healthy Stage-2 pullback receives HOLD/trail, never the 30-day expiry or alignment EXIT.
- [ ] Multi-tranche positions produce a hand-verified XIRR; LTCG vs STCG assigned per tranche.
- [ ] `screener compounders` outputs a ranked durability list with tranche plans and an honesty label.
- [ ] Weekly/monthly stages are computed on real long-lookback data; `trend_long` no longer silently equals the daily read.
- [ ] Reco Analyzer: sector counted once; tip targets sanity-checked against implied exit multiple; a results miss can move a call to Deteriorated.
- [ ] Edge report ships per-primary bootstrap CI, survivorship bound, and regime breakdown; fitted evidence weights are sign-consistent and FDR-disciplined.
- [ ] Full suite green under `uv run pytest`, including `test_honesty_invariants.py` extended for all new claims.
