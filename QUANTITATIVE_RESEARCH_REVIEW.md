# Institutional Quantitative Research Review: Momentum Strategy

## 1. Executive Summary

An audit of the current Momentum Strategy has been conducted from a quantitative research perspective. The objective is to evaluate the strategy's potential to generate superior risk-adjusted returns (alpha) and to transition its logic from heuristic-based rules to statistically validated factors.

Currently, the strategy possesses robust institutional-grade risk safeguards, notably its handling of distribution days and EMA extension limits. However, the core alpha generation engine exhibits critical structural flaws that likely deteriorate the Sharpe ratio and maximum drawdown. Specifically, the strategy relies on absolute index outperformance rather than true cross-sectional relative strength, implements mean-reversion entry geometry instead of breakout validation, and features dead code for volatility contraction (VCP).

To achieve institutional-grade performance, the strategy must urgently replace absolute metric thresholds with cross-sectional rankings, correct its entry geometry to capture structural pivots, and rigorously validate all parameters through out-of-sample backtesting.

---

## 2. Feature-by-Feature Review

### 2.1 Relative Strength (RS)
*   **Current State:** Calculates `rs_21d` and `rs_63d` as absolute outperformance percentage against the Nifty 50 benchmark.
*   **Critique:** This measures a combination of beta and index-relative alpha, not momentum. In a strong bull market, 5% outperformance might only be the 40th percentile of the universe.
*   **Recommendation:** **Replace.** Must be replaced with cross-sectional percentile rankings (0-100) computed across the entire tradable universe over 3-month, 6-month, and 12-month lookbacks.

### 2.2 EMA Alignment
*   **Current State:** Hard-gate requiring price > EMA20 > EMA50 > EMA200.
*   **Critique:** Effectively captures trend state, but acts as a binary filter. While supported by momentum literature (moving average crossovers as trend persistence indicators), it is highly collinear with Relative Strength.
*   **Recommendation:** **Keep as Universe Filter.** Maintain as a fast pre-filter to reduce computational load, but do not assign score weight to it, as cross-sectional RS is a stronger predictor of forward returns.

### 2.3 Distribution Days
*   **Current State:** Hard-vetoes stocks with >4 distribution days (down >0.2% on above-average volume) in the last 25 days.
*   **Critique:** Excellent quantitative representation of institutional supply. Effectively filters out 'distribution under the surface'.
*   **Recommendation:** **Keep.** Highly predictive for reducing drawdown.

### 2.4 Fundamental Filters (EPS & Revenue Growth)
*   **Current State:** `eps_growth_min` and `revenue_growth_min` are set to 0.0.
*   **Critique:** A 0% threshold allows low-quality, highly cyclical stocks to pass. Momentum in junk stocks exhibits higher volatility and sharper mean-reversion.
*   **Recommendation:** **Modify Threshold.** Must be increased. Literature supports minimum 15-20% YoY growth to isolate true earnings-driven momentum.

### 2.5 Trade Quality Score (TQS)
*   **Current State:** Appended silently at the end of the pipeline; errors are swallowed. Has no agency in ranking or filtering.
*   **Critique:** A scoring feature is useless if it does not impact the final allocation or ranking.
*   **Recommendation:** **Integrate.** TQS probability must directly modulate the strategy confidence score or serve as a hard minimum threshold.

---

## 3. Missing Alpha Factors

To improve risk-adjusted returns, the following validated factors should be introduced:

1.  **Cross-Sectional Relative Strength (Proven Improvement):**
    *   *Why:* True momentum is relative. Buying the top decile (90th+ percentile) of 6-month momentum historically generates significant alpha.
    *   *Impact:* High. Direct improvement to CAGR and Sharpe.
2.  **Volatility Contraction (VCP) (Strong Hypothesis):**
    *   *Why:* Comparing recent 5-day ATR to 20-40 day ATR identifies supply exhaustion. Current `vcp_contraction_ratio: 0.75` parameter exists but is dead code.
    *   *Impact:* High. Expected to significantly improve Win Rate and Profit Factor by reducing false breakouts.
3.  **Relative Volume at Breakout (Proven Improvement):**
    *   *Why:* High relative volume (e.g., 200%+ of 50-day average) on up days confirms institutional accumulation.
    *   *Impact:* Medium. Acts as a quality multiplier for RS.
4.  **Earnings Surprise / SUE (Strong Hypothesis):**
    *   *Why:* Post-Earnings Announcement Drift (PEAD) is one of the most robust anomalies in finance. Standardized Unexpected Earnings (SUE) captures this.
    *   *Impact:* Medium to High.

---

## 4. Feature Redundancy Analysis

*   **EMA Alignment vs. Cross-Sectional RS:** Both measure trend. A stock in the 95th percentile of RS almost certainly has positive EMA alignment. Scoring both over-weights trend. *Action: Use EMA as a boolean filter, RS as the continuous scoring feature.*
*   **ATR vs. Volatility:** Ensure that ATR is used for volatility-adjusted position sizing, while standard deviation of returns is used for risk scoring. Mixing the two in a composite score creates redundant penalties for volatile stocks.

---

## 5. Threshold Review

Current thresholds must be tested rather than assumed:

*   **Maximum Extension (EMA50):** Currently hard-capped at 20%.
    *   *Critique:* Seems reasonable to prevent late-stage base entries, but 20% might be too tight for small-caps or too loose for mega-caps.
    *   *Action:* Parameter sweep (10%, 15%, 20%, 30%) stratified by market capitalization.
*   **Reward/Risk Ratio:** Currently hardcoded minimums.
    *   *Critique:* R/R is highly dependent on Win Rate. A 1.5 R/R is excellent if Win Rate is 50%, but terrible if Win Rate is 30%.
    *   *Action:* Optimize based on historical strategy expectancy.
*   **Distribution Days Limit:** Currently > 4 in 25 days.
    *   *Critique:* Strongly supported by practitioner literature (O'Neil), but should be validated against Nifty specific data.

---

## 6. Scoring Model Critique

*   **Linear Composite Score:** The current deterministic sorting `(-total_score, -confidence, symbol)` likely uses a linear combination of features. This assumes features are orthogonal and independent, which they are not.
*   **Regime Haircuts:** The pipeline manually hacks confidence (`caution_confidence_haircut`) during caution regimes.
    *   *Critique:* Mathematically unsound. Regime should condition the expected return, not arbitrarily subtract from a confidence score.
*   **Recommendation:** Move towards a rank-based composite or a tree-based probability model (like XGBoost) if enough historical labeled data (TQS) is available. For now, normalize all continuous features to Z-scores before combining.

---

## 7. Trade Planning Review

*   **Entry Geometry (CRITICAL FLAW):**
    *   *Current State:* Buy zones are ATR-derived (`close - 0.5 * atr` to `close + 0.25 * atr`).
    *   *Critique:* This is mean-reversion (pullback) logic applied to a momentum strategy. It completely ignores horizontal resistance and structural pivots, resulting in buying "randomly" near the previous close rather than at the point of institutional breakout.
    *   *Recommendation:* Calculate local structural pivots (e.g., maximum high of the last 15-20 days). Set the buy zone strictly around the pivot (e.g., `pivot - 0.5%` to `pivot + 1.5%`).
*   **Position Sizing:** Must be inversely proportional to ATR (Volatility Parity) to ensure equal risk contribution per trade.

---

## 8. Risk Management Review

*   **Strengths:** Extension limits and distribution day tracking effectively protect against late-stage bases and hidden selling.
*   **Weaknesses:** The pipeline lacks sector-level risk correlation. If 8 out of 10 top recommendations are in the IT sector, the portfolio is highly exposed to sector-specific shocks.
*   **Recommendation:** Implement Sector Maximum Exposure limits in the portfolio allocator, and penalize candidate scores if the sector RS is deteriorating.

---

## 9. Market Regime Review

*   **Current State:** Requires a minimum universe of 100 stocks to calculate breadth, and applies a manual confidence haircut in 'caution' regimes.
*   **Critique:** The 100-stock limit is an arbitrary pipeline constraint, not a statistical requirement. The 'caution' regime logic is hardcoded in the pipeline script rather than the regime engine.
*   **Recommendation:** The Regime Engine should produce a continuous "Regime Risk Score" (0.0 to 1.0) based on moving average breadth and 52-week high/low ratios. The Momentum Strategy should dynamically adjust its target cash allocation or minimum RS threshold based on this continuous score.

---

## 10. Experimental Validation Plan

Every proposed change must be tested. Below is the framework for the two most critical experiments.

### Experiment 1: Cross-Sectional RS vs. Absolute RS
*   **Hypothesis:** Ranking stocks by 6-month cross-sectional percentile return captures momentum persistence better than absolute outperformance vs Nifty 50.
*   **Expected Benefit:** Increase in CAGR and Sharpe Ratio.
*   **Required Data:** 10 years of Nifty 500 daily price data; survivor-bias free if possible. Corporate actions correctly handled.
*   **Experimental Design:** Long-only quintile portfolio backtest. Rebalance monthly. Portfolio A uses current absolute RS. Portfolio B uses Cross-Sectional Percentile RS.
*   **Success Criteria:** Portfolio B top quintile outperforms Portfolio A top quintile with statistical significance (p < 0.05) and higher Sharpe by >10%.
*   **Failure Criteria:** Portfolio B shows lower absolute returns or a higher Max Drawdown than Portfolio A.
*   **Statistical Confidence:** High sample size (500 stocks over 10 years, ~120 rebalances). Avoid overfitting by testing out-of-sample on unseen market years.

### Experiment 2: Structural Pivot Entry vs. ATR Mean-Reversion Entry
*   **Hypothesis:** Entering momentum stocks at structural resistance pivots yields a higher Win Rate and Expectancy than entering at an arbitrary ATR band around the previous close.
*   **Expected Benefit:** Increase in Win Rate and Profit Factor.
*   **Required Data:** Tick or hourly data for intra-day breakout validation across 5 years.
*   **Experimental Design:** Event-study backtest. Identify all instances where EMA alignment and RS conditions are met. Track forward 20-day returns of trades triggered by the ATR rule vs. trades triggered by the Pivot Breakout rule.
*   **Parameter Sweep:** Target R-multiples: 1R, 2R, 3R. Stop-loss parameters: ATR-based vs pivot-based.
*   **Success Criteria:** Pivot entry shows > 10% higher Win Rate at the 1R target level compared to ATR entry.
*   **Statistical Confidence:** Medium, as breakout modeling requires precise intraday execution assumptions (slippage, gaps).

---

## 11. Research & Backtesting Roadmap

1.  **Phase 1: Data & Baseline (Weeks 1-2):** Establish the exact historical performance of the *current* heuristic ruleset to serve as the benchmark.
2.  **Phase 2: Alpha Factor Replacement (Weeks 3-4):** Implement and validate Cross-Sectional RS and True VCP scoring. Run ablation studies.
3.  **Phase 3: Trade Plan Geometry (Week 5):** Optimize entry pivots and ATR-based stop losses.
4.  **Phase 4: Regime Conditioning (Week 6):** Backtest strategy performance strictly during varied regimes to optimize dynamic exposure sizing.

---

## 12. Prioritized Improvement Backlog

| Priority | Initiative | Classification | Expected Alpha Impact | Expected CAGR Impact | Expected Sharpe Impact | Expected Drawdown Impact | Implementation Effort | Research Confidence | Risk of Overfitting |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | **Replace Absolute RS with Cross-Sectional Percentile RS** | Proven Improvement | High | High | High | Medium | Medium | High | Low |
| 2 | **Fix Entry Geometry (Use Structural Pivots instead of ATR bands)** | Proven Improvement | Medium | Medium | High | High | Medium | High | Low |
| 3 | **Implement actual VCP (Volatility Contraction) Scoring** | Strong Hypothesis | Medium | Medium | High | High | High | Medium | Medium |
| 4 | **Increase Fundamental Thresholds (EPS/Rev > 20%)** | Strong Hypothesis | Low | Low | Medium | High | Low | Medium | Low |
| 5 | **Integrate TQS into core Strategy Confidence calculation** | Proven Improvement | Medium | Medium | Medium | Low | Low | High | Low |
| 6 | **Optimize Max Extension Limits via Parameter Sweep** | Experimental Idea | Marginal | Marginal | Marginal | Marginal | Medium | Low | High |
