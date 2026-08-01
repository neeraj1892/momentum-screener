# Design Review — Quantitative Screening & Recommendation Platform

*Reviewer stance: institutional quant trader / systematic researcher / architect / product designer. Reviewed as if this deploys to professionals managing real money. No punches pulled. This is a critique, not a rewrite — every finding cites the actual code.*

---

## 1. Executive Summary

This is an unusually honest retail decision-support system wearing institutional clothing. Its genuine strengths — determinism, factor-level explainability, regime gating, empirical calibration, hard risk vetoes, and a self-auditing pick history — exceed what most retail products offer. But it is **not yet validated**: every probability it displays comes from in-sample, serially-correlated, survivorship-biased simulation on a single unofficial data source. The scoring weights, thresholds, and expected-return parameters are literature folklore, never fitted or stress-tested. Several mechanisms quietly manufacture optimism (the 5% minimum-upside clamp inflates R:R; backtest entries fill at signal-day close while live plans assume next-day entry). The architecture is good; the statistics are unproven; the execution realism is thin. **Deployable as a disciplined idea-generation and journaling tool. Not deployable as a money-management system until the validation gaps below are closed.**

## 2. Overall Rating

**6/10** as a retail/prosumer decision-support product (top decile for explainability and honesty).
**3/10** as an institutional-grade signal generator (fails validation, data redundancy, and execution-modeling bars).

---

## 3. Top 10 Strengths

1. **Determinism everywhere** — same inputs, same outputs, stable tie-breaks; rare even in commercial tools and it is tested (`test_platform_deterministic`, etc.).
2. **Vetoes before scores** — capital preservation encoded as hard rejections (parabolic, extension, distribution days), not soft penalties. This is how professionals think.
3. **Factor-contribution tracing** — every score decomposes to component × weight; nothing is a black box.
4. **Source-blind Recommendation Analyzer** — enforced by test: identical tips from different services score identically. Kills the biggest retail-advisory conflict of interest.
5. **Regime architecture** — 7-class trend×volatility engine, strategy activation matrices, breadth downgrade, backtest regime gate. Most retail screeners have nothing here.
6. **Calibration honesty** — "not calibrated" instead of invented probabilities; bands fall back to pooled stats below n=30; pessimistic same-bar stop-before-target fills.
7. **Pick history as an immutable ledger** — every call recorded with its original reasoning, tracked to outcome, with a process-adherence score. Self-accountability by design.
8. **Provider/capability abstraction** — strategies consume standardized features; enabling a richer provider is a config flip; unimplemented providers degrade gracefully.
9. **Friction acknowledgment** — post-tax expectancy, cost assumptions printed, survivorship warning on every backtest. Most products hide all three.
10. **Circuit breaker + portfolio risk pass** — drawdown-triggered size reduction, sector caps, correlation flags: portfolio thinking, not just stock picking.

---

## 4. Top 20 Weaknesses

1. **Minimum-upside clamp fabricates edge.** `build_trade_plan`: `upside = max(min_upside_pct, …)` — a setup whose structure supports only 2% upside is *reported* as 5%, then passes the R:R≥1.5 gate on invented numbers. Same pattern in value and mean-reversion plans. This is the single most dangerous line in the codebase.
2. **Backtest/live timing mismatch.** Backtest enters at signal-day close; live plans state entry next session. Overnight drift on momentum names is systematically positive → backtests flatter live results.
3. **Calibration samples are serially correlated.** Signals sampled every 5 sessions with 30-session outcome windows overlap ~6×; n=142 "independent" setups may be ~25 effective. Probabilities carry far wider error bars than displayed.
4. **Survivorship bias acknowledged but unfixed.** No dated constituent lists ship; every historical statistic is computed on today's winners.
5. **No out-of-sample anything.** No walk-forward, no train/validation split, no bootstrap, no Monte Carlo. Every parameter has seen all the data.
6. **Correlated factors double-count.** Trend, momentum, RS, volume, patterns are all functions of the same price series; the weighted sum treats them as independent evidence. Effective weight on "price went up recently" is ~75%.
7. **Cross-strategy score incomparability.** Platform portfolio ranks momentum's 81 against breakout's 81 as equals; the scales are constructed differently per strategy. Ranking across them by raw total is apples-vs-oranges.
8. **Breadth from scanned subset.** Scanning 4 symbols computes "market breadth" from those 4 (visible in the tests). A partial scan can downgrade the regime and flip the entire platform into value mode.
9. **Regime-blind probabilities.** Calibration pools all regimes; a bull-market P(T1)=82% is displayed unchanged in a correction.
10. **Duplicated day-trade signal logic.** `detect_setups` (scalar, live) and `find_signal_days` (vectorized, backtest) implement the same rules twice; one sync test covers one setup on one bar. Divergence here silently invalidates all day-trade evidence.
11. **Two regime systems.** Legacy `assess_regime` (scan) and `MarketRegimeEngine` (platform) can disagree; a user running `scan` and `platform` the same evening may get contradictory modes.
12. **Earnings dates invisible.** A 20–30 day hold straddles quarterly results with coin-flip gap risk; the system neither knows nor warns. For India, this is the largest single unmodeled risk per trade.
13. **No market-impact / participation cap.** Sizing caps by % of capital, never by % of ADV. With larger capital configured, the engine will happily size a position at multiples of daily traded value.
14. **Slippage unmodeled.** 30 bps round trip covers brokerage+STT at best; breakout buy-stops on momentum names routinely slip 20–50 bps more. Day-trade expectancy (±0.3–0.5%/trade) can be entirely consumed.
15. **Single fragile data source.** Yahoo's unofficial API: no data-quality layer (split glitches, missing days, zero-volume bars), no second source to cross-check, silent staleness if downloads partially fail.
16. **Concurrent-writer data loss.** CLI and UI both write `pick_history.json` / state JSONs last-writer-wins; simultaneous scan + monitor cycle can drop records. Also all state paths are CWD-relative — running the CLI from another directory silently creates a second, divergent ledger.
17. **Confidence is a formula, not a probability.** (agreement×35 + score×35 + RR×20 + liquidity×10) — the constants are invented; "confidence 87" has no calibrated meaning, unlike the evidence block next to it.
18. **Fundamental layer is a thin snapshot.** Point-in-time TTM values, no quarterly trajectory, no earnings acceleration, no promoter pledging/delivery data; "fundamentals 15%" implies more diligence than exists.
19. **No charts.** A trading dashboard with entries, stops, and patterns, and not a single price chart to verify any claim visually.
20. **`hold: 9999` shelf-life** means a "Hold" recommendation is literally never marked expired — it lingers in analytics forever, dragging service statistics.

## 5. Critical Bugs / Design Flaws

- **(W1) Upside floor inflating R:R** — a correctness bug, not a preference. Gate on *raw* structural upside; clamp only for display.
- **(W2) Entry-timing mismatch** — backtests must fill at next open to match the shipped plans.
- **(W8) Subset breadth** — require a minimum scanned-universe size (e.g., ≥100) before breadth may downgrade regime.
- **(W16) State-path fragility + last-writer-wins JSON** — anchor state to a project-root path; add file locking or a single-writer daemon.
- **Beta guard is weak**: `b == b` NaN-checks exist, but a 60-session minimum on inner join means a recently listed stock gets NaN beta → risk score silently docked 15, never surfaced as a data-quality flag.
- **Daytrade Sharpe/Sortino are computed from a pseudo-equity curve** built by sequential compounding of overlapping trades at exit dates — the ratios are not meaningful and should not be displayed as if they were.

## 6. Statistical Concerns

- In-sample calibration; overlapping windows (effective n ≪ reported n); no confidence intervals on P(T1)/P(T2) — display Wilson intervals at minimum.
- No multiple-testing control: seven strategies × dozens of thresholds probed on one history — the false-discovery risk is high and unquantified.
- ATR·√h·0.8 expected-return model: the 0.8 drift factor is unjustified; holding-period return distributions are fat-tailed and skewed, and a single point estimate hides that. Empirical quantiles from calibration (P10/P50/P90) already exist in spirit — use them.
- Score→probability mapping assumes band stationarity across regimes and years; no drift monitoring.
- Backtest position marking approximates portfolio return as mean of open-position returns (ignores cash weight when <2 positions) — CAGR is only indicative.
- No stress tests: 2008, Mar-2020, small-cap 2018 carnage; no scenario for "all correlations →1".

## 7. Missing Data Sources (ranked by impact)

1. **Earnings calendar** — removes the largest per-trade unmodeled risk; trivial to source. *Impact: high, effort: low.*
2. **Delivery percentage (NSE bhavcopy)** — the strongest free accumulation-vs-churn signal in India; directly upgrades the volume factor.
3. **Point-in-time index constituents** — converts every backtest/calibration number from "flattered" to "trustworthy".
4. **Corporate actions/adjusted-data verification source** (second price feed) — data-quality insurance for everything downstream.
5. **FII/DII flows + shareholding pattern changes (promoter pledge!)** — institutional-quality and operator-stock detection.
6. **India VIX** — volatility regime should use implied, not just realized, vol.
7. **Intraday bars (broker API)** — makes "intraday" honest; enables VWAP, opening-range logic, better fills modeling.
8. **Options chain / OI** — support-resistance from max-pain/OI walls; sentiment.
9. **Sector indices (official)** — replace equal-weight constituent proxy for sector RS.
10. **News/announcements feed** — pump filtering, halt awareness. Lower priority: order book, alt-data.

## 8. Missing Features (ranked by impact)

1. **Walk-forward validation harness** — nothing else matters until this exists.
2. **Earnings-aware gating** (skip/flag picks reporting within window).
3. **Regime-conditional calibration** (P(T1) by band × regime).
4. **Charts in the dashboard** (price + entry/stop/target/EMA overlay per pick).
5. **Cross-strategy score normalization** (rank/percentile within strategy before portfolio ranking).
6. **ADV participation cap in sizing.**
7. **Probability distributions instead of point targets** (P10/P50/P90 outcome bands).
8. **RS percentile vs full universe** (MarketSmith-style 1–99) rather than only vs Nifty.
9. **Alert routing** (the monitor already knows; it should reach the user beyond a Mac notification — email/Telegram).
10. **Trade journal integration** — pick history tracks *system* picks; let users log actual fills to compute their personal slippage-vs-plan and true process score.

## 9. Architectural Improvements

The architecture is the strongest part — provider registry, feature engine, strategy gating, shared risk engine are correctly separated. Remaining issues: **(a)** retire or thin the legacy scan pipeline — two parallel selection paths (scan vs platform) and two regime engines guarantee drift; make `scan` a preset over the platform. **(b)** Single source of truth for day-trade signal rules (generate scalar and vectorized forms from one spec, or test-enforce equality across a grid of fixtures). **(c)** A `PlanBuilder` service — six modules hand-assemble the same trade-plan dict; one builder ends key drift. **(d)** Replace JSON stores with SQLite (one file, transactional, concurrent-safe, queryable history) — solves W16 wholesale. **(e)** Config schema validation (pydantic) so a YAML typo fails at load, not mid-scan. **(f)** Stamp every report with config-hash + data-as-of + code version for true reproducibility audits.

## 10. UI/UX Improvements

Prioritize the decision, not the data: today's dashboard is a wall of numbers with equal visual weight. **(a)** Lead each pick with a chart and three facts: grade, R:R, invalidation level; fold everything else behind the click (the reasons-expansion pattern from pick history is right — extend it everywhere). **(b)** One combined "today's actions" strip: new picks + positions needing action + expiring recommendations, instead of four separate tables. **(c)** Retail-misunderstanding guards: "confidence 87" needs a tooltip ("rule-agreement index, not win probability"); P(T1) needs its n and interval beside it always. **(d)** The word "Intraday" should be renamed "Next-day brackets" in the UI — truth-in-labeling. **(e)** Empty-state onboarding is good; add a first-run "run calibration" prompt since uncalibrated EV is the most common confused state. **(f)** Table virtualization before pick history grows unbounded.

## 11. Risk Management Improvements

Position sizing is sound (fixed-fractional, caps, breaker) but incomplete: **(a)** ADV participation cap (≤5–10% of 20-day ADV). **(b)** Portfolio heat cap — total open risk (Σ distance-to-stop × size) ≤ 4–6% of capital, not just position count. **(c)** Gap-risk model: stops are treated as executable; report each pick's historical overnight-gap distribution and size on gap-adjusted risk, not stop distance. **(d)** Kelly-fraction sanity display: with calibrated p/b, show fractional-Kelly implied size next to the fixed 1% so users see when 1% is actually aggressive. **(e)** Correlation flags exist at selection; add ongoing portfolio-level correlation monitoring in the monitor loop. **(f)** The circuit breaker keys off *system* pick outcomes even if the user traded none of them — journal integration (Missing Feature 10) fixes the mismatch.

## 12. Validation Improvements

In order: **(1)** point-in-time universes; **(2)** anchored walk-forward (fit thresholds on years 1–3, test 4, roll); **(3)** block bootstrap on trade sequences for drawdown/expectancy intervals; **(4)** Monte Carlo entry-jitter (±1 day, ±25 bps fills) to measure fragility; **(5)** regime-sliced reporting as first-class output; **(6)** slippage model per liquidity bucket; **(7)** capacity analysis (at what capital does the edge die?); **(8)** paper-trade reconciliation — the pick history *is* a forward test; formalize it: after 6 months, compare live pick outcomes to calibration predictions (calibration curve). That last one is free and more convincing than any backtest.

## 13. Quick Wins (<1 day each) — ALL IMPLEMENTED

1. ✅ R:R gated on unclamped upside across momentum, value, breakout, mean-reversion, trend-following, day-trade, and reco-analyzer plans; below-band setups are rejected with an explicit "not inflated to pass" reason.
2. ✅ Positional backtest and calibration both fill at the next session's open; `assumptions.entry_fill` records it.
3. ✅ Breadth may only influence regime when ≥100 symbols were scanned (`regime.breadth_min_universe`), in both the legacy pipeline and the platform.
4. ✅ All state anchors to the project root (`screener/paths.py`); JSON writes are atomic (tmp+rename) under an OS-level file lock.
5. ✅ Wilson 95% intervals + n shown with P(T1)/P(win) in CLI and dashboard, with an explicit overlapping-samples caveat.
6. ✅ "Next-day brackets (EOD signals)" naming in UI and strategy label; Sharpe/Sortino/CAGR removed from day-trade backtests with an explanatory note.
7. ✅ `hold` shelf-life 365 days.
8. ✅ Config-hash stamped on platform reports, backtest assumptions, calibration files, and reco reports; platform reports also carry code version.

## 14. Medium Enhancements (1–2 weeks)

1. Walk-forward harness with per-window reports.
2. Earnings-calendar integration + pick gating.
3. SQLite migration for all stores.
4. Charts (lightweight-charts/uPlot) with plan overlays.
5. Regime-conditional calibration + drift monitor.
6. Delivery % via NSE bhavcopy ingestion (provider #2, proves the capability system).
7. Cross-strategy rank normalization + portfolio heat cap.
8. Unified PlanBuilder + single-source day-trade rules.

## 15. Long-Term Roadmap

Quarter 1: validation core (walk-forward, PIT universes, bootstrap, capacity) — until then, all live sizing conservative. Quarter 2: data breadth (broker API for intraday + delivery, FII/DII, options OI; India VIX regime input) and execution realism (slippage models, gap-adjusted sizing). Quarter 3: product depth — journal + reconciliation loop, calibration-curve dashboard, scenario/sensitivity analysis, portfolio optimizer over strategy sleeves, alert routing, multi-user service deployment (auth, DB, scheduled workers). Throughout: quarterly re-fit + out-of-sample re-verification as standing process, not event.

## 16. Feature Interaction Review (overlap & consolidation)

- **Duplicate selection pipelines:** legacy `pipeline.run_scan` vs `platform.QuantPlatform` re-implement universe→gates→rank; momentum/value logic is shared but orchestration and regime systems are forked. *Consolidate: scan = platform preset.*
- **Two regime engines** (`regime.assess_regime`, `core.regime_engine.MarketRegimeEngine`): map legacy labels from the 7-class engine and delete the binary one.
- **Trade-plan assembly duplicated 6×** (recommender, value, breakout, swing, mean-reversion, trend-following, daytrade bracket): extract `PlanBuilder`.
- **Confidence computed 2 ways** (recommender.confidence_score vs reco engine inline): one service.
- **Two outcome trackers** with overlapping semantics: `monitor.py` (positions you hold) and `history.py` (picks the system made) share stop/target/expiry walking logic — extract a shared `OutcomeEvaluator`; keep the two front-ends.
- **Day-trade rules duplicated** scalar/vectorized (noted above).
- **Liquidity scoring** appears in confidence, reco engine, and daytrade gates with different scales — one shared liquidity feature with one scale.
- **Reusable across all five modules already (good):** FeatureEngine, RiskEngine sizing, calibration/evidence, sector RS, universe layer, notify, StateStore. The consolidation direction is correct; finish it before adding strategy #8.

## 17. Competitive Position (condensed)

**Stronger than** TradingView/ChartInk (no deterministic multi-factor scoring, no EV calibration, no portfolio risk pass there), Trendlyne/MarketsMojo (their scores are black boxes; this one shows factor contributions and records its own failures), and most retail tools on honesty features (post-tax reporting, survivorship warnings, process score — essentially unique). **Weaker than** MarketSmith/Minervini on RS methodology (no 1–99 percentile vs full market, no proper RS-line new-high detection), CAN SLIM on earnings (no quarterly EPS acceleration — the "C" and "A" are simply absent), StockEdge on India-specific data (delivery, FII/DII, block deals), TradingView on charts/alerts/UX polish, and every institutional system on validation rigor and execution modeling. Net: differentiated brain, undernourished data, unproven statistics.

## 18. Final Verdict

Ship it as what it honestly is: a deterministic, self-auditing decision-support and journaling platform that makes a trader more disciplined. Do not ship it as a probability machine: its probabilities are in-sample estimates on biased data with overstated sample sizes, and two identified mechanisms (upside clamp, entry timing) actively flatter the reported edge. The quick wins list is small and high-leverage — items 1–4 are days of work and change the integrity of every number the system prints. The forward test is already running in the pick history; in six months the platform can grade itself with the one statistic no reviewer can argue with: did the calls work at the rates it claimed. **Fix the eight quick wins before the next real rupee is sized by this system.**
