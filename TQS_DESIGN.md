# Trade Quality Score (TQS) — Design Specification

*Panel: Principal Software Architect, Quantitative Researcher, Professional Trader, Portfolio Manager, Risk Manager, Statistician, Product Manager. This is a design document, not an implementation. Where the panel disagreed, the disagreement and its resolution are recorded. Where evidence is insufficient to finalize a component, the gap is stated explicitly rather than papered over with an invented constant — per the critical rule.*

---

## 1. Executive Summary

The panel designed TQS as a **calibrated probability, not a composite opinion**. Formally: *TQS estimates the probability that this trade setup reaches its Target 1 before its stop within its holding window, given all deterministic evidence, based on the realized outcomes of comparable historical setups.* The number shown to users is that probability × 100, always accompanied by its uncertainty interval, its evidence base (n), and the strategy's base rate so users see *lift*, not just level.

This objective was chosen because it is the only candidate that is simultaneously **falsifiable** (a calibration curve either matches reality or it doesn't), **strategy-independent** (every current and future strategy already emits the same plan schema — entry, stop, T1, window — via the shared PlanBuilder, and the same outcome walker resolves every pick), and **already fed by existing infrastructure** (the pick-history ledger is the training set; the calibration engine is the prototype).

The single most important finding: **TQS cannot be honestly enabled today.** The pick ledger currently holds near-zero resolved outcomes; the existing calibration statistics are in-sample, survivorship-biased, and serially correlated. The design therefore specifies a staged rollout: **TQS-v0** (evidence percentile, explicitly *not* a probability) ships immediately; **TQS-v1** (calibrated probability) activates automatically per strategy only when hard evidence thresholds are met (§15). Shipping a probability before then would violate every principle the platform claims.

## 2. Recommended Design (overview)

```
per scan cohort (one strategy, one day):
  standardized features ──► redundancy-reduced evidence blocks (§4)
        ──► cross-sectional percentile ranks (§5)
        ──► weighted evidence score  E ∈ [0,1]   (weights: IC + shrinkage, §6)
        ──► calibration table (binned, monotone, per strategy)   (§6-7)
        ──► TQS = 100 × P̂(T1 before stop, within window)
              + Wilson interval, n, base rate, contributions, completeness
gating: hard vetoes stay OUTSIDE TQS — rejected setups are never scored.
TQS ranks survivors; it never rescues a vetoed trade.
```

Two-layer separation is the core architectural decision (Architect + Statistician, unopposed): the **evidence layer** (what does the setup look like?) is strategy-relative and cross-sectional; the **calibration layer** (what happened to setups that looked like this?) is longitudinal and empirical. Layer one is available from day zero; layer two is earned.

## 3. Mathematical Objective (Task 1)

**Chosen: P(plan success) = P(price touches Target 1 before stop, within the holding window | evidence), estimated from matched historical cohorts.**

Rejected alternatives, with reasons:

- *"Composite Recommendation Quality"* — unfalsifiable. A number with no ground truth cannot be validated, only argued about. This is what the current component scores are; TQS must be better than that.
- *"Expected return / Expected Outcome"* — falsifiable but statistically harder: returns are fat-tailed and skewed, so mean estimates need far larger samples for the same confidence, and a single outlier distorts calibration. Deferred to TQS-v2 as a *display companion* (median and IQR of cohort returns), never the score itself.
- *"Statistical Edge (post-cost expectancy)"* — the right long-run objective but compounds two estimations (probability × magnitude); estimate the probability first, honestly, then extend.
- *"Historical Similarity"* — a mechanism, not an objective; it appears inside the design (§6) as the calibration table.
- *"Risk-Adjusted Opportunity"* — collapses two questions (quality, sizing) that this platform deliberately separates (RiskEngine owns sizing).

Binary "T1-before-stop-within-window" was chosen over "T2" or "any profit" because (Trader): T1 is the decision-relevant event — it's where stops move to breakeven and risk effectively ends; and (Statistician): higher base rates than T2 mean faster calibration convergence for a fixed ledger size.

## 4. Inputs & Feature Classification (Tasks 2–3)

Every deterministic input available in the platform today, grouped, with redundancy verdicts:

| Block | Inputs (existing platform features) | Redundancy verdict |
|---|---|---|
| **A. Trend/Momentum** | EMA alignment & slopes, RSI, MACD state, ADX, ROC, higher-highs/lows, relative strength (21/63d), pattern tightness | Heavily **correlated** (all price-derived — a documented finding). Collapse to ONE block score; internal members averaged by rank (§5). |
| **B. Setup Geometry** | reward/risk, distance to resistance (52w high), extension above 50 EMA, raw structural upside, distance to support/stop | Partially derived from A but adds independent info (plan-relative). Keep as own block; drop `expected_upside_pct` as a *separate* feature (duplicates R:R numerator). |
| **C. Volatility/Risk** | ATR%, annualized vol, beta, drawdown control, ATR stability | ATR% and ann. vol are near-duplicates (ρ≈0.9); keep ATR%, drop ann. vol from scoring (keep in display). |
| **D. Liquidity** | ADTV, relative volume, OBV direction, up/down volume ratio | Rel-volume/OBV/UD-ratio are one "participation" signal — average of ranks. ADTV is a *gate*, not a quality gradient above the floor (Trader) — excluded from score, kept as veto. |
| **E. Fundamental Quality** | ROE, D/E, OCF, growth, margins, institutional holding (the existing 0–100 quality score) | Independent of A–D. One block. Missing → excluded with completeness penalty (§8), never neutral-imputed *inside TQS* (imputation biased the old composite). |
| **F. Market Context** | 7-class regime, volatility overlay, breadth, sector RS | Regime is **not a feature** — it is a *stratification variable* for calibration (§6): the same evidence means different things in different regimes. Sector RS stays as a feature within F. |
| **G. Evidence Maturity** | recommendation age, health state (Reco Analyzer), data completeness, calibration staleness | Meta-inputs: age/health adjust *eligibility and confidence*, not the evidence score. |
| **Excluded** | Recommendation source (mandated source-blindness); Sharpe/Sortino of the *platform* (not setup-specific); portfolio context (§11); pattern labels beyond tightness (removed in review); confidence score (deprecated). | |

**Gap identified (critical rule):** the correlation structure above is asserted from construction knowledge, not measured. Before v1 weight fitting, compute the Spearman correlation matrix of all candidate features across ≥500 historical setups and let the *measured* clusters (ρ > 0.7) define the blocks. The A–G grouping is the prior, not the answer.

## 5. Normalization Strategy (Task 6, part 1)

**Cross-sectional percentile rank within the strategy cohort** (all candidates of that strategy passing gates in the trailing 250 trading days), i.e. `rank_i = (# cohort values ≤ x_i) / cohort size` ∈ [0,1].

Justification: distribution-free (no Gaussian assumption — these features are fat-tailed and bounded in odd ways); no arbitrary constants (z-scores need location/scale choices; min-max needs range choices); robust to outliers; naturally strategy-relative (an ADX of 28 means different things in a day-trade cohort vs a trend-following cohort), which is what makes the framework strategy-independent. Direction conventions (higher-is-better vs bands like RSI) are declared once per feature in a schema file — RSI-type band features are transformed to "distance from band center" *before* ranking, eliminating the current hand-tuned taper constants.

Block score = mean of member ranks (equal within block — members of a block are near-duplicates by construction, so differential weighting inside a block is noise-fitting).

## 6. Feature Importance & Weight Calibration (Tasks 4–5)

**Do not invent weights — measure them.** Chosen method: **per-block rank Information Coefficient with shrinkage toward equal weights.**

- For each block b, compute Spearman IC_b = corr(rank of block score, outcome ∈ {0,1}) over the *training window* of resolved setups.
- Raw weight w̃_b = max(IC_b, 0) — a block with zero or negative measured signal earns zero weight; nothing is kept for sentiment.
- **Shrinkage:** w_b = λ·w̃_b/Σw̃ + (1−λ)·(1/B), with λ = n/(n + n₀) where n = resolved outcomes in the window and n₀ = 300 (the sample size at which measured ICs deserve half the say). This is deterministic James–Stein-style shrinkage: tiny ledgers behave like equal weights; large ledgers trust the measurement. n₀ = 300 is itself a prior — validated in Phase 2 by sensitivity analysis (does OOS IC materially change for n₀ ∈ [150, 600]? If not, the choice is immaterial; if yes, pick the OOS-max).
- **Caps:** no block may exceed 2× equal weight; prevents one lucky window from dominating.

Rejected: multivariate regression / SHAP (unstable and overfit-prone at these sample sizes; SHAP additionally imports a model, violating the audit story); mutual information (needs binning choices = hidden constants; rank IC is its monotone cousin with none); pure expert weights forever (the current system — already indicted by review).

**Evidence score:** E = Σ_b w_b · blockrank_b ∈ [0,1].

**Calibration table (E → probability):** within each (strategy × regime-group) cell, bin training setups by E into deciles (merging adjacent bins until every bin holds ≥ 30 resolved outcomes), record the realized T1-before-stop rate per bin, and **enforce monotonicity** by pooling adjacent violators (PAVA — the deterministic pool-adjacent-violators algorithm; standard, constant-free). Regime-group = {Bull-ish, Sideways/Correction, Bear} (three groups, because seven regimes × bins would starve every cell — Statistician overruled the Quant's wish for full 7-way stratification on sample-size grounds; revisit at 3,000+ outcomes).

**Cadence (Task 5 answers):** recalibrate every quarter *or* every +200 newly resolved outcomes, whichever first; weights fit on an **anchored walk-forward window** (all resolved outcomes up to the version date, *excluding* the most recent 60 days — those are the embargo/holdout); a new weight version ships **only if** its holdout rank-IC ≥ the incumbent's; otherwise the incumbent persists and the failure is logged. Minimum to leave v0: **300 resolved outcomes** for a per-strategy table; strategies below that use the pooled all-strategy table with visibly wider intervals; below **100 pooled**, TQS-v1 refuses to activate at all.

## 7. Mathematical Framework (Task 6, consolidated)

```
inputs:    x_1..x_k              (standardized features, this candidate)
ranks:     r_i = cohort percentile of x_i                (§5)
blocks:    B_b = mean(r_i : i ∈ b)                       (§4/§5)
evidence:  E = Σ_b w_b·B_b,  w from IC+shrinkage         (§6)
score:     TQS = 100 · P̂(success | E, strategy, regime-group)
            where P̂ = PAVA-monotone binned rate from the ledger
output:    {tqs, wilson_95_interval, n_bin, base_rate,
            lift = tqs − 100·base_rate, contributions, completeness,
            version stamps}
```

Every constant in the framework is one of: a structural choice justified above (percentiles, PAVA, Wilson), a threshold with a stated validation plan (n₀=300, bin-min 30, embargo 60d), or absent. There are **no tuned magic numbers** of the "RSI 55–70 scores 100" kind anywhere in TQS — that entire class of constants lives (and dies) in the gates, which remain deliberately outside the score.

## 8. Explainability Framework (Task 7)

Per score, always:

- **Contributions:** c_b = w_b·(B_b − 0.5), signed. Top-3 positive and top-3 negative shown as plain sentences ("Trend evidence is in the 88th percentile of comparable momentum setups → +9").
- **Missing information:** blocks with unavailable features (e.g., fundamentals dark) are *removed* and remaining weights renormalized; the score carries `completeness = available weight / total weight` and displays it ("scored on 78% of evidence — fundamentals unavailable").
- **Contradictory evidence:** agreement index = 1 − stdev(B_1..B_B)/0.5; below 0.5, the UI states "evidence is split" and names the opposing blocks.
- **Why high / why low** falls out of contributions; **the probability sentence is fixed-format:** "Historically, {n} comparable setups in {regime-group} succeeded {p}% of the time [{lo}–{hi}%], vs a {base}% base rate."

No unexplained numbers: every displayed digit traces to a rank, a weight version, or a ledger count.

## 9. Historical Validation Framework (Task 8)

TQS is "genuinely useful" only if all four hold out-of-sample (embargoed 60-day holdout + rolling forward):

1. **Calibration:** per-decile predicted vs realized success rate; max |gap| ≤ 10 pts and no systematic sign.
2. **Discrimination:** Spearman IC(TQS, outcome) ≥ 0.05 sustained over ≥2 quarters (small but honest — anything claiming 0.3 at these horizons is broken).
3. **Lift:** top-quintile realized success ≥ base rate + 10 pts.
4. **Stability:** population-stability index of E's distribution < 0.25 quarter-over-quarter; breach → investigate before recalibrating.

Sliced by strategy, regime-group, and sector; slices that fail get flagged in-product ("TQS is not currently validated for Bear-regime day trades"). The **calibration-curve dashboard** is the single accountability artifact — plotted from the pick ledger, which is precisely the forward test the platform already runs.

## 10. Strategy Independence (Task 10)

Guaranteed structurally, not by promise: TQS consumes only (a) the standardized FeatureSet, (b) the standardized plan schema (every strategy already emits entry/stop/T1/window through the shared PlanBuilder), and (c) resolved outcomes from the shared outcome walker. A future strategy inherits TQS by doing what it must do anyway — emit plans and record picks. It starts on the pooled calibration table (wide intervals, labeled), earns its own table at 300 resolved outcomes. Zero strategy-specific code in the scorer; the *cohort* mechanism (§5) supplies all strategy-relativity.

## 11. Portfolio Awareness (Task 11)

**Excluded from TQS core — deliberately.** Setup quality and portfolio fit are different questions with different owners: TQS must be a property of the *trade*, stable regardless of who looks at it, or it ceases to be auditable and comparable (two users with different books would see different "quality" for the same setup, and the calibration ledger would be unlearnable). Portfolio concentration, correlation, sector exposure, and sizing remain the RiskEngine's overlay, displayed *beside* TQS ("TQS 68 — but 3rd correlated financials position, size reduced"). PM dissented (wanted correlation inside the score); Statistician's counter — portfolio-conditional outcomes can't be calibrated from a single-book ledger — carried the panel.

## 12. Performance, Versioning, Auditability (Tasks 12, 14)

- **Incremental:** cohort percentiles are O(n log n) per scan (n ≈ 500); calibration tables and weight vectors are precomputed artifacts loaded per run, refreshed quarterly. Nothing here threatens the current scan budget.
- **Artifacts:** `tqs/weights_<version>.json` (weights, window, ICs, shrinkage λ, holdout report) and `tqs/calibration_<version>.json` (bins, counts, rates, PAVA trace) — committed, immutable, hash-addressed.
- **Version stamp on every score:** `{tqs_algo: semver, feature_schema: v, weight_set: hash, calibration_table: hash, ledger_as_of: date, config_hash}` — reproducing any historical score = replaying frozen artifacts, which the determinism of every upstream layer already guarantees.
- Recalibration appends artifacts; it never mutates them. A score from 2026 is recomputable in 2030.

## 13. Risks & Failure Modes (Task 13)

**Where it fails:** regime breaks (calibration learned in one market, applied in another — mitigated by regime-group tables, *not solved*: a 2020-style discontinuity invalidates all tables simultaneously); cohort clustering (50 correlated breakout signals in one week are ~5 effective observations — mitigation: cap same-sector same-week ledger entries in training); ledger contamination (outcomes from since-changed gate configs — mitigation: outcomes are keyed to config-hash; calibration uses only outcomes from compatible gate versions); slow drift (PSI monitor, §9).

**When the score must refuse (hard rules):** data-quality gate failed → no score; completeness < 50% → no score (show "insufficient evidence", not a number); pooled resolved outcomes < 100 → TQS-v1 disabled platform-wide (v0 percentile shown instead); calibration artifact older than two scheduled cycles → score displays with a stale-calibration warning and the version date; any veto fired → not scored (vetoed setups are outside the ledger by construction).

**When users should distrust it:** immediately after regime transitions; for strategies on the pooled table; when the interval is wider than ±15 pts; when agreement index says the evidence is split. All four states are surfaced in-product, not buried in docs.

## 14. Future Evolution (Tasks 9, 13)

The improvement loop is entirely evidence-driven and AI-free: ledger grows → quarterly recalibration re-measures block ICs (feature importance evolves as markets do) → holdout gate accepts or rejects the new version → calibration dashboard publishes the running score-vs-reality record. Planned evolutions, each gated on ledger size: per-strategy tables (300), full regime stratification (3,000), TQS-v2 outcome-magnitude companion (median/IQR cohort return, 1,000), sector-conditional tables (5,000), measured correlation-based block redefinition (500). Weak-strategy detection falls out for free: a strategy whose realized base rate underperforms its TQS-implied rate across two cycles is flagged for freezing — the platform learns which of its own edges are real without a single learned parameter.

## 15. Implementation Roadmap

- **Phase 0 — now:** feature schema + block definitions; TQS-v0 = equal-weight evidence percentile, displayed as "Evidence percentile: 84th (not calibrated — no probability claimed)"; version/artifact plumbing; refuse-conditions.
- **Phase 1 — evidence accumulation (~1–2 quarters):** the ledger resolves outcomes daily (already live); measure feature correlation matrix at 500 setups → finalize blocks; build the calibration dashboard.
- **Phase 2 — at 100 pooled / 300 per-strategy resolved outcomes:** fit ICs, shrinkage weights, PAVA tables on anchored walk-forward; if holdout gates pass, TQS-v1 activates per strategy, automatically, visibly versioned.
- **Phase 3 — steady state:** quarterly recalibration, validation slices in-product, v2 extensions per §14.

**The explicitly identified gap (critical rule):** the ledger today contains too few resolved outcomes to fit *any* weight or calibration table honestly, and the existing calibration engine's statistics (in-sample, survivorship-biased, overlapping) are **not** admissible as TQS training data — TQS-v1 trains exclusively on forward-recorded pick-ledger outcomes. The design is complete; the evidence must now be earned. No formula was invented where evidence was absent.

---

## 16. README Section (production copy)

### What is the Trade Quality Score?

The Trade Quality Score (TQS) is a single number from 0 to 100 that summarizes the overall quality of a trade setup based on all the deterministic evidence the platform can measure — trend, setup geometry, volatility, liquidity participation, fundamentals, and market conditions. It exists to help you **compare opportunities and understand their strengths and weaknesses**, not to tell you to buy or sell.

Interpret it as: *"out of past setups that looked like this one, this is how often the plan worked (reached its first target before its stop)."* A TQS of 68 with a base rate of 50 means: setups with evidence this strong succeeded about 68% of the time historically, versus 50% for a typical setup of this strategy. Every score shows its uncertainty range and how many historical setups it is based on.

Do **not** interpret it as a prediction for this specific stock, a probability of profit on your account, or advice. It is a statistical summary of the past behavior of *comparable* situations — nothing more.

### How is it calculated?

Each candidate's evidence is compared against recent setups of the same strategy and expressed as percentiles ("trend evidence stronger than 88% of comparable setups"). Related indicators are grouped so nothing is double-counted. Group weights are not hand-picked: they are measured from the platform's own recorded track record — evidence types that historically distinguished winners from losers earn more weight, with statistical safeguards that keep small samples from producing overconfident weights. The weighted evidence is then mapped to a success rate using the actual outcomes of past setups in similar market conditions. Every score explains its top positive and negative contributors, flags missing or contradictory evidence, and carries version stamps so any score can be reproduced exactly, years later.

Until enough real recorded outcomes exist for a strategy, TQS honestly downgrades itself: you'll see an **evidence percentile** clearly labeled "not calibrated" instead of a probability. The upgrade to a true calibrated score happens automatically, per strategy, when the track record is large enough — and the calibration dashboard lets you check the score's honesty (claimed vs realized success rates) at any time.

### Why should you trust it?

Because it never asks you to. Every calculation is deterministic — same data, same result, no AI, no black box. The weights come from measured history, not opinion. The score's own predictions are continuously compared against what actually happened, in the open. When evidence is missing, it says so; when the sample is small, it shows wide uncertainty; when it cannot be computed honestly, it refuses and tells you why.

### Limitations

TQS is statistical, not prophetic. A high score does not guarantee success; a low score does not guarantee failure. It is built from past outcomes, and markets change — regime shifts, news, and events no deterministic model can capture will always dominate individual cases. Past performance does not guarantee future results. TQS is not financial advice.

> **Trade Quality Score (TQS) — Disclaimer.** The Trade Quality Score is a deterministic, evidence-based statistical indicator designed to summarize the overall quality of a trade setup using multiple validated inputs. It is intended solely as a decision-support tool to help compare opportunities and understand their strengths and weaknesses. The score does not predict future prices, guarantee profits, or recommend buying or selling any security. Financial markets are influenced by many unpredictable factors, including macroeconomic events, company-specific news, liquidity, and investor behavior, which cannot be fully captured by any deterministic model. A high Trade Quality Score does not guarantee a successful trade, and a low score does not guarantee failure. Investors should always perform their own research, consider their financial objectives, understand the associated risks, and consult a qualified financial advisor where appropriate before making investment decisions.
