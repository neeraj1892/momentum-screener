# Institutional Architecture Review — Multi-Expert Panel

*Purpose: identify weaknesses, challenge assumptions, expose risks, recommend simplifications. Not a feature exercise. Each expert reviewed the system independently before synthesis. The panel was instructed to prefer removal over addition and to assume nothing is justified until it survives scrutiny.*

*System under review: the deterministic Nifty 500 platform in this repository — market data layer (Yahoo, provider registry), feature engine, 7 strategies, regime engine, risk engine, calibration/EV engine, positional + day-trade backtesters, pick history, monitor, Recommendation Analyzer with Google Sheets import, FastAPI dashboard. ~6,000 lines, 139 tests, single implemented data provider.*

---

## 1. Executive Summary

The panel's central finding is uncomfortable but unanimous: **this platform has grown features roughly 5× faster than it has grown evidence.** It contains seven trading strategies of which zero have out-of-sample validation, two parallel selection pipelines, two regime engines, roughly 140 configuration parameters, and five different numbers that claim to express "how good is this pick" — built on one fragile, unofficial data source. The engineering quality is genuinely above retail grade (determinism, provenance, atomic state, honest labeling), and two assets are institutionally interesting: the **Recommendation Analyzer** (source-blind due diligence on advisory tips is a real, underserved use case) and the **pick-history forward-test ledger** (a self-accountability mechanism most commercial products deliberately avoid). The panel recommends removing or freezing roughly 40% of current surface area, consolidating the scoring outputs, and spending the next quarter on validation rather than any new capability. Verdict: **Not Yet** (§20).

---

## 2. Independent Review — Principal Software Architect

**What is good.** Provider/capability registry, feature-engine seam, strategy ABC with declarative gating, atomic file writes, config-hash stamping. Layering is mostly correct and the direction of dependencies is clean. Tests are real tests.

**What should be removed.** (a) The legacy `scan` pipeline and legacy `assess_regime` — two code paths produce "the picks," guaranteeing semantic drift; `scan` should be a thin preset over `QuantPlatform`, deleting ~200 lines and one whole regime taxonomy. (b) The vestigial `repository.import_csv/xlsx/json` methods, superseded by the import pipeline — two import paths through one repository is a bug factory. (c) The pattern-detection module's outputs are computed, displayed, and *not weighted in any score* — dead analytical weight; fold the one useful detector (base tightness) into the breakout strategy and delete the rest.

**What creates unnecessary complexity.** Trade-plan dictionaries are hand-assembled in seven places with a shared-by-convention schema; one `PlanBuilder` is overdue. Day-trade rules exist twice (scalar + vectorized) with a single-fixture sync test — this is the most likely silent-divergence bug in the codebase. Outcome-walking logic exists in `monitor.py` and `history.py` with slightly different semantics.

**Technical debt in two years.** JSON-file persistence will corrupt or slow first (pick history grows unboundedly; the lock protects writes, not read-modify-write races between processes). The 140-parameter config with no schema validation means a typo fails at runtime, mid-scan, on a Tuesday. yfinance will break at least twice a year; there is no data-quality quarantine layer, so a bad download silently becomes bad signals.

**Verdict from this chair.** Architecture: B+. Scope discipline: D. Merge the pipelines, add pydantic config validation and SQLite, then freeze the module count.

## 3. Independent Review — Quantitative Researcher

**The evidence base does not support the product surface.** Every probability shown to users descends from one in-sample simulation on survivorship-biased constituents with ~6× overlapping windows. Wilson intervals were added — good — but an interval around a biased point estimate is a precise wrongness. There is **no walk-forward split anywhere**. The scoring weights (25/20/15/15/15/10) are folklore, never fitted, never ablated; nobody can say whether the volume factor adds or subtracts predictive value.

**Factor multicollinearity.** Trend, momentum, relative strength, volume, and patterns are all transformations of the same price series. The composite behaves like ~1.5 independent factors dressed as six. A rank-IC analysis per component against forward returns (deterministic, no ML) would likely show two or three components carry everything. Do this before touching a single weight.

**Five of seven strategies have zero backtest coverage.** The positional backtester simulates only the momentum gate-set; swing, breakout, mean-reversion, and trend-following ship on literature priors alone. Shipping an unvalidated strategy is worse than not having it: it dilutes the calibrated strategies' credibility and pollutes pick-history statistics with untested logic. Freeze them behind flags defaulting to off.

**What is defensible.** The day-trade module has its own honest backtester with pessimistic fills. Momentum has calibration, however flawed. The pick history is the single most valuable statistical asset the platform owns — it is an unbiased forward test accumulating daily. In six months it can answer questions no backtest here can.

**Demanded evidence, in order:** point-in-time universes; anchored walk-forward for momentum; per-component rank-IC; block-bootstrap drawdown intervals; calibration-curve reconciliation of pick-history outcomes vs claimed P(T1). Until items 1–2 exist, all displayed EVs should carry a visible "unvalidated" watermark.

## 4. Independent Review — Professional Trader

**Would I use this?** Parts. The Recommendation Analyzer, immediately — every trader in India drowns in Telegram/WhatsApp tips, and a machine that coldly re-scores them, flags "too late," and tracks which service actually performs is worth paying for. The monitor's re-verdicting of open positions is honest work. The pick ledger that cannot forget its failures — respect; nobody sells that because it embarrasses the seller.

**What I would ignore.** The score decimals and the confidence number — I read grade, R:R, invalidation level, done. Sector RS blending, pattern labels, factor contributions: analyst theater for my purposes; keep them behind a click. Seven strategies is not a feature, it's indecision — a shop runs one or two edges it knows cold. Momentum with a regime gate is one edge. Everything else here is a hypothesis wearing a strategy's name.

**Actionability gaps.** No charts — I will not take an entry I cannot see; this is disqualifying for daily use, full stop. No earnings-date flag — I've been gapped 8% through "quality setups" enough times to know this is the real risk in a 25-day hold, and the platform is blind to it. Buy-stop breakout entries with EOD data and no slippage model means the day-trade expectancies are fiction until proven otherwise; the honest labeling ("next-day brackets") is appreciated but the fill assumptions still flatter.

**Does it encourage good behavior?** Yes — better than almost anything retail. Hard vetoes, forced stops, process score, circuit breaker. The machine has better discipline than most traders. That is the product, if the makers realize it.

## 5. Independent Review — Portfolio Manager

**Capital allocation is per-trade, not portfolio-level.** Fixed-fractional 1% with sector caps and a total-position cap is fine hygiene, but there is no portfolio heat cap (sum of open risk), no gross-exposure control by regime, and no notion of strategy sleeves with budgets. Seven strategies emitting picks into one ranked list compared by *incomparable scores* (each strategy's 0–100 is constructed differently) is the single worst portfolio decision in the system — the ranking across strategies is arbitrary. Either normalize within-strategy to percentiles or allocate per-sleeve; do not pretend an 81 breakout equals an 81 value pick.

**Correlation handling is cosmetic.** Pairwise flags at selection time, nothing ongoing, no factor lens (everything here is long Indian mid-cap beta with a momentum tilt — in a real drawdown these "diversified" positions are one position). A simple average-pairwise-correlation and beta-weighted exposure summary at portfolio level would say more than the current flags.

**What to remove.** The "optimal shortlist" in the Recommendation Analyzer overlaps ~90% with the risk engine's portfolio pass — one portfolio constructor, used by both. Kelly display (suggested in earlier reviews): do not add; with these error bars Kelly is a foot-gun.

**Missing that matters.** Cash as a position (regime says Bear → report should say "recommended exposure: 20%", not just fewer picks). A monthly capital-efficiency statement (deployed vs idle, turnover, realized P&L) — the Marwadi ledger idea from the earlier review was right and remains unbuilt.

## 6. Independent Review — Risk Manager

**Failure modes not handled.** (1) Bad data day: Yahoo returns a partial/corrupt series → indicators mis-compute → picks are emitted with no anomaly gate. A three-line sanity check (price continuity, volume>0, date gaps) before any scoring is the highest value-per-line addition available. (2) The stop-is-executable assumption: Indian circuits and gaps make the "risk 4.3%" label a soft floor, not a bound; gap-adjusted sizing was recommended previously and remains absent. (3) Concurrent CLI+UI writers are lock-protected per write but not transactional per read-modify-write; the pick ledger can still lose an update under race. (4) No kill switch for a *strategy* — the circuit breaker throttles global size but a specific broken strategy keeps emitting.

**False precision remains the cultural risk.** Grades and intervals helped, but `EV +3.001%` still appears in machine outputs consumed by users. Anything past one decimal is noise theater.

**The circuit breaker is directionally right and referentially wrong** — it keys off system picks, which the user may not have traded. Wire it to the user's recorded outcomes (journal) or clearly label it "strategy health," not account protection.

**Tail scenario absent.** March-2020: every position gaps through stops simultaneously, correlations → 1, the regime engine flips to Bear *after* the damage. What does the platform tell the user that morning? Nothing currently — a pre-scripted drawdown playbook (deterministic: exposure floors by drawdown level) would convert the platform from fair-weather advisor to actual risk tool.

**What survives scrutiny.** Vetoes-before-scores, honest fill modeling, post-tax reporting, the refusal to fabricate probabilities. The bones are trustworthy; the flesh is optimistic.

## 7. Independent Review — Product Manager

**The minimum lovable product is hiding inside a research platform.** User problems actually solved here: (1) "I get tips and don't know which to trust" → Recommendation Analyzer + service analytics. (2) "I hold positions and don't know when to exit" → monitor verdicts. (3) "Did my/its past calls actually work?" → pick history. That triad is coherent, differentiated, and shippable. The seven-strategy quant platform is a *different product* for a different (smaller, more demanding) user, and currently dilutes both.

**Anti-features (impressive-sounding, low measurable value today):** trend-following/swing/mean-reversion/breakout strategies (unvalidated, quadruple the explanation surface); factor-contribution traces on every pick (auditors love it, users never read it — keep in JSON, drop from default UI); the 7-class regime × volatility overlay (users act on three states: risk-on / careful / risk-off); advisory-vs-system what-if (genuinely clever, but premature before basic outcomes accumulate — V2); nine provider stubs (two honest ones beat nine pending ones on a pricing page).

**Settings audit: ~140 config keys.** A user-meaningful set is ~12 (capital, risk %, universe floor, horizon band, notifications...). The rest is researcher config masquerading as product settings — split the file: `config.yaml` (user) vs `research.yaml` (frozen defaults, hash-stamped).

**Incomplete workflows.** Import → analyze → *act* → record actual trade → learn: the "act/record" step (journal) is missing, breaking the learning loop the analytics promise. Alerting ends at a macOS toast — a daily digest (email/Telegram) is the retention feature.

## 8. Independent Review — UX Designer

**The dashboard is a spreadsheet wearing dark mode.** Eleven-plus numbers per pick row at equal visual weight; four stacked sections on one page plus a second tab; zero visualizations in a product about price movement. Decision fatigue is structural: the user's question is "what do I do today?" and the interface answers "here is everything we computed."

**Information hierarchy fix (no new features):** one "Today" strip at top — *n* actions: new picks (grade + R:R + invalidation only), positions needing action, expiring items. Everything else collapses behind progressive disclosure — the pick-history expandable-row pattern already in the codebase is the right pattern; apply it everywhere. Per pick, the default view needs exactly four elements: chart with entry/stop/target drawn, grade, R:R, the one-line reason. The other 30 fields are the detail view.

**Terminology audit.** "Composite 81.16 / Grade A / Confidence 87 / EV +3.0 / P(T1) 82%" — five trust signals with different scales and different epistemic statuses, presented as peers. Users will average them mentally, which is meaningless. One primary (grade), one evidence line (P(T1) with n), everything else on demand.

**Discoverability.** `calibrate` is the difference between invented and evidenced numbers, yet it's a CLI-only rite of passage; the dashboard should detect its absence and offer a one-click run with progress. The reco tab's import is good UX (preview → fix → commit is the correct shape); the main dashboard should learn from it.

---

## 9. Expert Agreements

1. **Freeze or remove the four unvalidated strategies** (swing, breakout, mean-reversion, trend-following) until each has its own backtest evidence. (Architect, Quant, Trader, PM, Product — 5/7 explicitly.)
2. **The Recommendation Analyzer + monitor + pick history triad is the product's differentiated core.** (Trader, Product, PM, Risk.)
3. **One selection pipeline, one regime engine, one plan builder, one outcome walker.** (Architect, Quant, Product.)
4. **Consolidate the five trust signals into grade + calibrated evidence.** (Trader, UX, Risk, Product.)
5. **Charts and earnings-date awareness are the two highest-value missing capabilities; both beat any new strategy.** (Trader, UX, Product, Quant.)
6. **Walk-forward validation and point-in-time universes precede any statistical claim.** (Quant, Risk, Architect; none disputed.)
7. **Data-quality gate before scoring.** (Risk, Architect, Quant.)

## 10. Expert Disagreements

- **Keep the strategy framework vs delete it.** Architect: keep the ABC/registry — it is cheap, tested, and the correct seam even with two strategies enabled. Product: delete unshipped optionality; frameworks for hypothetical futures are debt. **Stronger evidence: Architect** — the framework is ~300 lines, already amortized, and gating is config-level; the cost Product fears is UI surface, which flags-off solves.
- **Backtests vs forward test as the validation spine.** Quant: no deployment without walk-forward. Trader: all backtests here are structurally flattered; the pick ledger's live record is the only number I'd trust — ship conservative and let the forward test speak. **Unresolved; both funded** — they answer different questions (design validity vs deployment monitoring); neither substitutes.
- **Circuit breaker.** Risk: keep, behavioral guardrails compound. Quant: triggering off ≤10 serially-correlated pick outcomes is statistically indistinguishable from noise; it will fire and un-fire randomly. **Stronger evidence: Quant on the trigger, Risk on the concept** — keep, but require n≥10 closed and relabel "strategy health throttle."
- **Value strategy.** PM: the only strategy with a fundamentally different return driver — keep for regime coverage. Quant: its inputs (yfinance snapshot fundamentals) are too thin to call it value investing; it's a drawdown-recovery heuristic with a fundamentals veneer. **Stronger evidence: Quant** — keep enabled (it's the Bear-regime answer) but rename honestly ("quality pullback") until better fundamental data exists.
- **What-if advisory-vs-system tracking.** Product: defer to V2. Quant/Trader: it's already built, deterministic, and is the analyzer's future moat — keep. **Stronger evidence: keep** — the cost is sunk and the data accrues only if it runs.

## 11. Critical Weaknesses

1. Zero out-of-sample validation anywhere; all probabilities in-sample on biased universes.
2. Cross-strategy ranking by incomparable scores in the portfolio pass.
3. Single unofficial data source, no anomaly quarantine.
4. Five-of-seven strategies without any backtest.
5. No charts; no earnings awareness — the two gaps users hit daily.
6. Duplicate logic pairs (pipelines, regimes, plans, outcome walkers, day-trade rules) awaiting divergence bugs.

## 12. Hidden Risks

Yahoo API deprecation (no fallback provider implemented); JSON state corruption under concurrent read-modify-write; config typos discovered at runtime; the calibration file silently describing a strategy that config changes have since altered (hash exists but nothing *enforces* re-calibration); users reading "confidence 87" as win probability; NSE dummy/renamed symbols corrupting universe joins after index reshuffles.

## 13. Unsupported Assumptions

Scoring weights; RSI 55–70 "ideal" band; ADX≥25; 20%-extension veto; ATR·√h·0.8 drift; compat matrix values; health thresholds (0.97 / 10% extension); breaker thresholds; that Nifty-500 momentum persists at 20–30 day horizons after 2018 (regime-dependent, untested here); that sector equal-weight RS proxies sector strength.

## 14. Missing Evidence

Walk-forward results; PIT-universe backtests; per-factor rank-IC; realized slippage on breakout entries; calibration curve (claimed P(T1) vs realized, from pick history); strategy-level live hit rates; sensitivity of picks to ±10% threshold perturbation (fragility test).

## 15. Features to Remove

Legacy `scan` pipeline + `assess_regime` (fold into platform preset); repository legacy import methods; unweighted pattern reporting (fold one detector into breakout); "optimal shortlist" duplicate portfolio logic in reco engine (delegate to RiskEngine); confidence score as a separate displayed number; provider stubs from user-facing docs/UI (keep registry entries).

## 16. Features to Simplify

Regime display → 3 user states (map internally from 7); config → 12 user keys + frozen research file; pick default view → 4 elements + chart; day-trade quality score → fold into R:R ordering; analytics tables → one service scoreboard.

## 17. Features to Merge

monitor + history outcome logic → one `OutcomeEvaluator`; 7 plan dict assemblers → `PlanBuilder`; scalar+vector day-trade rules → single spec, dual-compiled or grid-tested; reco portfolio-fit + risk-engine portfolio pass → one constructor; StateStore/PickHistory/MappingStore/Repository JSON scaffolding → one small persistence class (→ SQLite later).

## 18. Technical Debt Forecast (24 months)

JSON stores hit size/corruption limits (~mo 6–12); yfinance breakage forces emergency provider work (~any time); config sprawl makes support impossible ("what settings are you on?" → 140 answers); duplicate-logic pairs diverge after an innocent edit (~first quarter someone touches daytrade); untyped dict contracts between strategies/reporting break silently when a key renames; test suite (139) is healthy but fixture-tuned — seed changes have already caused churn thrice, indicating over-fit fixtures.

## 19. Product Roadmap

**Immediate (this month) — EXECUTED:** ✅ one regime engine (legacy binary logic deleted; `assess_regime` is a mapper over the 7-class engine); ✅ one plan builder (`scoring/plan.py`, six hand-assemblers replaced); ✅ one outcome walker (`core/outcomes.py`, shared by monitor + history); ✅ one import path (legacy repo import methods deleted); ✅ reco portfolio-fit delegates to the shared RiskEngine; ✅ pattern bonus removed (breakout keeps its three detectors); ✅ data-quality gate before all scoring; ✅ the four unvalidated strategies ship disabled (`strategies.*.enabled: false` with re-enable instructions); ✅ trust signals consolidated (grade leads; confidence removed from displays, kept in JSON); ✅ candlestick charts with entry/stop/T1/T2 overlays on every pick; ✅ earnings-date awareness (`earnings.csv` → window flags + monitor warnings); ✅ config split (`config.user.yaml` overlay; research config frozen + hash-stamped); ✅ day-trade live/backtest rule-sync grid test.
**Next release:** walk-forward harness + PIT universes for momentum + day-trade; calibration-curve dashboard from pick history; trade journal (record actual fills) closing the learning loop; SQLite migration; digest notifications; portfolio heat cap + within-strategy percentile ranking.
**Future:** second data provider (Kite or NSE) unlocking delivery %; re-enable frozen strategies one at a time *only* with their own walk-forward evidence; regime-conditioned calibration; capital-efficiency ledger; advisory-vs-system analytics maturation; multi-user deployment.

## 20. Final Verdict

**Not Yet.**

An institutional team would credit this platform for properties most retail software never attains — determinism, provenance, self-auditing pick history, honest labeling of its own biases — and would still decline to approve it, on three grounds that no amount of polish offsets: (1) **no out-of-sample evidence** exists for any strategy, while user-facing numbers imply calibrated foreknowledge; (2) **portfolio construction ranks incomparable scores** across strategies, making the flagship "platform" output analytically indefensible as built; (3) **operational fragility** (one unofficial data feed, no anomaly gating, file-based state) is below the floor for anything touching money. All three are repairable with the Immediate/Next-release roadmap above — none requires new features, and the panel's strongest consensus is that the path to approval runs through deletion and validation, not addition. The forward test already running in the pick ledger is the platform's honest heartbeat: in six months it will either corroborate the calibration or indict it, and either outcome is worth more than everything on the current backlog.
