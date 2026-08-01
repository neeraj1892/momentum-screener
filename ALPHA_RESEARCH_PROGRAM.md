# Institutional Alpha Research Program

## 1. Executive Summary

This document establishes a scientifically rigorous, institutional-grade quantitative research program designed to evaluate, validate, and enhance the existing Momentum Strategy. Our objective is to transition the strategy from a heuristic-driven architecture to a statistically validated quantitative pipeline that maximizes long-term risk-adjusted returns (Sharpe/Information ratios) out-of-sample. 

This program treats every strategy component—from Relative Strength (RS) scoring and Trade Quality Score (TQS) to market regime filters and risk budgeting—as a falsifiable hypothesis. By implementing strict experimental protocols, correcting for multiple hypothesis testing, and utilizing robust cross-validation techniques, we aim to systematically isolate true sources of alpha from statistical noise, data mining biases, and spurious correlations.

---

## 2. Research Readiness Assessment

Before conducting any new experiments, the platform must be evaluated for institutional research readiness. Any structural flaws in the data or backtesting engine will invalidate downstream research.

**Critical Evaluation Areas:**

*   **Survivorship Bias:** Does the historical universe include delisted and bankrupt equities? Momentum strategies are highly susceptible to survivorship bias, as the lowest-performing stocks often disappear from standard datasets, artificially inflating historical returns.
*   **Look-Ahead Bias & Point-in-Time Data:** Are we using point-in-time fundamentals and index constituents? If a stock is traded based on its inclusion in an index, we must know exactly when that inclusion was public knowledge.
*   **Corporate Actions Handling:** Are prices accurately adjusted for splits, special dividends, and standard dividends? Total Return must be used for momentum calculations to avoid artificial price drops.
*   **Transaction Costs & Market Impact:** Are slippage, bid-ask spread, and market impact modeled accurately? High-turnover momentum strategies often exhibit high gross alpha that disappears net of costs.
*   **Experiment Tracking:** Is there a systematic registry (e.g., MLflow, Weights & Biases) to log backtest parameters, random seeds, software versions, and performance metrics? Reproducibility is mandatory.

**Gap Analysis:** If any of the above (particularly survivorship bias or slippage modeling) are absent, they must be resolved before proceeding to alpha research.

---

## 3. Alpha Research Roadmap

Projects are prioritized by their expected contribution to uncovering or preserving alpha, independent of engineering complexity.

1.  **Phase 1: Foundation & Baseline Validation (Dependencies: None)**
    *   *Objective:* Establish the exact baseline performance and ensure no data leakage.
    *   *Projects:* Implement transaction cost models, source point-in-time constituent data, and lock the baseline strategy metrics.
2.  **Phase 2: The Ablation Program (Dependencies: Phase 1)**
    *   *Objective:* Strip the strategy to its core to identify which existing features actually generate alpha and which introduce noise.
    *   *Projects:* Isolate RS, EMA alignment, TQS, and Market Regime.
3.  **Phase 3: Feature Interaction & Regime Conditioning (Dependencies: Phase 2)**
    *   *Objective:* Map how factors behave under different market conditions.
    *   *Projects:* Analyze RS decay across volatility regimes, TQS effectiveness in different market caps.
4.  **Phase 4: Signal Enhancement (Dependencies: Phase 2)**
    *   *Objective:* Replace heuristic rules with statistically optimized signals.
    *   *Projects:* Volatility-adjusted momentum, alternative trend definitions.
5.  **Phase 5: Portfolio & Risk Optimization (Dependencies: Phase 4)**
    *   *Objective:* Maximize the Sharpe ratio of the aggregated portfolio.
    *   *Projects:* Volatility-targeting position sizing, sector correlation constraints.

---

## 4. Experimental Design Catalog

Every proposed improvement will be evaluated using standardized protocols to ensure statistical validity.

### Standard Experimental Protocol

*   **Hypothesis:** Clearly state the inefficiency or behavioral anomaly being exploited (e.g., "Investors underreact to recent earnings surprises, causing momentum to persist").
*   **Null Hypothesis ($H_0$):** The proposed feature or rule does not improve the out-of-sample risk-adjusted return compared to the baseline strategy.
*   **Variables:**
    *   *Independent:* The parameter or feature being tested (e.g., lookback period of RS).
    *   *Dependent:* Strategy performance (e.g., Sharpe Ratio, Alpha).
    *   *Controls:* Universe size, transaction costs, risk limits.

### Experimental Designs

*   **Walk-Forward Analysis (WFA):** Essential for momentum. We will use rolling, anchored, and unanchored walk-forward windows to capture regime shifts without data snooping.
*   **Block Bootstrapping:** Standard bootstrapping destroys autocorrelation. We will use block bootstrapping to generate synthetic equity curves and construct confidence intervals for expected returns.
*   **Monte Carlo Permutation Tests:** To ensure our factor returns are not random, we will test the strategy against randomly generated portfolios with the exact same turnover and volatility constraints.

### Core Evaluation Metrics

1.  **Sharpe Ratio (Annualized):** The primary measure of risk-adjusted return.
2.  **Information Ratio (IR):** Measures the consistency of alpha generated against the benchmark.
3.  **Calmar Ratio:** (CAGR / Max Drawdown). Crucial for momentum strategies which are prone to severe left-tail crashes (momentum crashes).
4.  **Expectancy & Profit Factor:** Measures the robustness of the win/loss asymmetry.
5.  **Turnover & Capacity:** High turnover limits the AUM scalability of the strategy. We must measure alpha *per unit of turnover*.

---

## 5. Ablation Study Plan

We must dismantle the existing architecture to prove that every component earns its place in the pipeline.

**Protocol:** 
`Full Strategy (Baseline) -> Remove Target Component -> Re-optimize -> Measure $\Delta$ Sharpe`

**Experiments (Ranked by Expected Alpha Impact):**

1.  **Remove Trade Quality Score (TQS):** Does this complex composite score actually outperform a simple, single-factor Relative Strength sort? 
2.  **Remove Market Regime Filter:** Does moving to cash during bear markets improve the Calmar ratio, or does it cause the strategy to miss the highest-alpha recovery phases?
3.  **Remove Distribution Days:** Does counting institutional selling days provide statistically significant predictive power for broad market crashes, or is it merely lagging noise?
4.  **Remove EMA Alignment:** Does requiring a stock to be above its 10/21/50 EMAs improve returns, or does it just introduce execution lag on the best breakouts?
5.  **Remove Sector Strength:** Do we need to buy stocks in leading sectors, or is idiosyncratic stock momentum sufficient?

---

## 6. Feature Interaction Study Plan

Features rarely operate in a vacuum. We will design studies to uncover non-linear interactions.

*   **Regime x Momentum (The Momentum Crash Test):** Does pure RS suffer massive drawdowns during market recoveries (high volatility, positive trend)? *Hypothesis: High RS stocks are often high-beta, which crash when mean-reversion dominates.*
*   **Volume x Breakout (ATR):** Do breakouts (price > ATR channel) with volume > 2x average exhibit a statistically significant higher continuation probability than low-volume breakouts?
*   **TQS x Market Capitalization:** Does the TQS composite score only add alpha in Small/Micro caps where information asymmetry is high, while failing in Large caps where markets are highly efficient?
*   **Sector Momentum x Stock Momentum:** Does buying a 90th percentile RS stock in a 90th percentile RS sector yield higher expectancy than buying the same stock in a 50th percentile sector?

---

## 7. Robustness Testing Plan

A model that only works in the post-2009 quantitative easing bull market is a fragile model. 

**Testing Dimensions:**
*   **Market Regimes:** Sub-divide backtests into explicit regimes: Bull (2013, 2017), Bear (2008, 2022), Sideways/Choppy (2011, 2015), High Volatility (VIX > 30), Low Volatility (VIX < 15).
*   **Universe Stability:** Test the strategy exclusively on Large Caps (S&P 500) vs. Mid/Small Caps (Russell 2000). If the alpha disappears in Large Caps, it is a liquidity premium, not a pure momentum anomaly.
*   **Parameter Sensitivity:** Perturb key parameters (e.g., change RS lookback from 6 months to 5, 7, or 8 months). If the Sharpe ratio collapses, the baseline parameter is overfit.

---

## 8. Portfolio Research Plan

Stock selection is only half the strategy; portfolio construction dictates the risk.

*   **Position Sizing (Volatility Targeting):** Experiment: Compare Equal-Weight sizing vs. Inverse-Volatility sizing (Risk Parity). *Hypothesis: Sizing based on inverse ATR equalizes risk contribution and prevents high-volatility stocks from dominating portfolio variance.*
*   **Sector Correlation & Constraints:** Experiment: Cap maximum sector exposure to 20%. Momentum often crowds into single sectors (e.g., Tech in 1999, Energy in 2022). Does constraining this improve the Information Ratio?
*   **Turnover Optimization:** Experiment: Compare strict threshold rebalancing (sell immediately when RS drops below 70) vs. hysteresis bands (sell when RS drops below 60, but only buy when above 80). *Objective: Reduce transaction costs without sacrificing factor exposure.*

---

## 9. Statistical Validation Framework

To prevent the team from deploying overfit models, strict statistical hurdles are enforced:

*   **Minimum Sample Size:** Backtests must span at least 15 years, covering at least two major recessionary environments (e.g., 2008, 2020) and multiple interest rate regimes.
*   **Deflated Sharpe Ratio (DSR):** Standard significance tests ($t$-tests) are invalid if we run 100 backtests and only present the best one. We will use DSR to adjust the required statistical significance based on the number of experiments conducted (Multiple Hypothesis Correction).
*   **Out-of-Sample (OOS) Vaulting:** 
    *   Train Set: 60% of data (Model building & parameter selection).
    *   Validation Set: 20% of data (Hyperparameter tuning via Walk-Forward).
    *   Test Set: 20% of data (Strictly isolated). A model can only be tested on this dataset *once* before a final deployment decision is made.
*   **Acceptance Criteria:** A change is only adopted if it improves the Deflated Sharpe Ratio with > 95% confidence out-of-sample, without significantly increasing maximum drawdown or turnover.

---

## 10. Prioritized Research Backlog

| Priority | Classification | Experiment | Exp. Alpha Impact | Confidence | Research Effort | Eng. Effort |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | **Must Do** | Implement Survivorship Bias & Point-in-Time Data checks | High | High | Medium | High |
| 2 | **Must Do** | Ablation: Remove TQS vs. Pure Relative Strength | High | High | Low | Low |
| 3 | **High Value** | Portfolio: Inverse-Volatility Position Sizing | High | Medium | Medium | Medium |
| 4 | **High Value** | Interaction: Momentum Crashes (Regime x RS) | Medium | High | High | Low |
| 5 | **High Value** | Feature: Idiosyncratic Volatility-Adjusted Momentum | Very High | Medium | High | Medium |
| 6 | **Nice to Have** | Ablation: Remove Distribution Days filter | Low | High | Low | Low |
| 7 | **Experimental** | Portfolio: Hysteresis bands for turnover reduction | Medium | Low | Medium | High |

---

## 11. The Highest-Conviction Improvement

If constrained to making only **one** improvement to maximize long-term risk-adjusted returns, it is to replace standard price momentum (Relative Strength) with **Idiosyncratic Volatility-Adjusted Momentum (Idio-Mom)**.

### The Recommendation
Divide the standard momentum score by the stock's idiosyncratic volatility (the volatility not explained by the market beta). Rank stocks based on this "smoothness" of momentum rather than raw magnitude.

### Why It Is the Highest Conviction Idea
Standard momentum often selects highly volatile, lottery-like stocks. Academic literature (e.g., *Blitz and van Vliet, 2007*; *Blitz, Huij, and Martens, 2011*) definitively shows that risk-adjusted momentum is significantly stronger when applied to low-volatility, steady-trending equities. High-volatility momentum is prone to massive mean-reversion and "momentum crashes" when market regimes shift.

### Exact Validation Plan
1.  **Construct Portfolios:** Run a decile sort every month. Portfolio 1 uses standard RS. Portfolio 2 uses RS divided by 90-day historical standard deviation.
2.  **Backtest:** 15-year walk-forward analysis.
3.  **Evaluate:** Measure the Calmar Ratio and Sharpe Ratio of both long-only top-decile portfolios.

### Success Criteria
The Idio-Mom portfolio must achieve a statistically significant higher Sharpe Ratio ($p < 0.05$) and reduce the Maximum Drawdown by at least 15% relative to the standard RS portfolio.

### Failure Criteria
If the Information Ratio of Idio-Mom relative to standard RS is negative or not statistically significant, or if the turnover increases to the point where net returns are lower, the hypothesis is rejected and we retain the baseline RS metric.
