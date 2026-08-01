# Quantitative Review: Momentum Strategy

As a quantitative researcher, I have audited the momentum strategy's execution logic, feature set, thresholds, and scoring model. 

While the platform contains strong institutional safeguards (e.g., risk vetoes and distribution day counting), the core alpha generation engine diverges significantly from proven momentum literature (Minervini, O'Neil, Darvas) in several critical ways.

Below is an evaluation of the current implementation and prioritized recommendations for improving recommendation quality.

---

## 1. The "Relative Strength" Fallacy
**Literature (O'Neil CANSLIM):** 
O'Neil mandates buying stocks in the top 20% of the market (IBD RS Rating >= 80). True momentum requires comparing a stock's performance against *all other stocks*.
**Current Implementation:** 
The platform calculates `rs_21d` and `rs_63d` as the absolute outperformance percentage against the Nifty 50 benchmark (`relative_strength_score` in `scorer.py`). 
**The Flaw:** 
Outperforming the index by 5% during a strong bull market might only place a stock in the 40th percentile of the universe. The model is currently scoring "beta" and "alpha vs index", not true cross-sectional relative strength.
**Recommendation (High Priority):** 
Modify the `FeatureEngine` to calculate cross-sectional percentile rankings (0-100) for 3-month and 6-month returns across the entire Nifty 500 universe.

## 2. Missing Volatility Contraction (VCP)
**Literature (Minervini):**
Mark Minervini's core edge is the Volatility Contraction Pattern (VCP)—identifying stocks where price volatility and volume strictly contract from left to right inside a base, signaling supply exhaustion.
**Current Implementation:**
`config.yaml` contains a `vcp_contraction_ratio: 0.75` parameter, but this is **dead configuration**. There is zero logic in `scorer.py` or `risk.py` evaluating VCP. The scoring model simply checks for high absolute volume and EMA alignment.
**The Flaw:**
The system will confidently recommend "messy" bases with high intra-week volatility simply because they have upward momentum. These setups fail at a drastically higher rate than tight, VCP-compliant bases.
**Recommendation (High Priority):**
Implement a `vcp_score` that compares recent ATR (last 5 days) to past ATR (20-40 days prior) and penalizes wide, loose price action.

## 3. Entry Geometry is Mechanical, Not Structural
**Literature (Darvas, Minervini):**
Momentum breakouts require a specific structural pivot point (a "Darvas Box" ceiling or a VCP pivot). You buy *exactly* as it clears that resistance, proving institutional demand.
**Current Implementation:**
`build_trade_plan()` (`recommender.py`) calculates the buy zone mechanically using ATR: `buy_low = close - 0.5 * atr`, `buy_high = close + 0.25 * atr`. 
**The Flaw:**
This is a mean-reversion/pullback entry logic applied to a momentum strategy. It completely ignores horizontal resistance. The system is telling the user to "buy near yesterday's close" rather than identifying the actual breakout trigger level. 
**Recommendation (Medium Priority):**
Calculate local pivot points (max high of the last 15-20 days) and set the `buy_zone` exactly at `pivot - 1%` to `pivot + 2%`.

## 4. Fundamental Quality is Too Lenient
**Literature (O'Neil):**
The "C" and "A" in CANSLIM demand explosive current and annual earnings growth (typically > 25%).
**Current Implementation:**
`config.yaml` sets `eps_growth_min: 0.0` and `revenue_growth_min: 0.0`. 
**The Flaw:**
This allows low-quality, cyclical junk that happens to be catching a short-term bid to score perfectly fine on fundamentals, dragging down the win rate during market corrections.
**Recommendation (Medium Priority):**
Increase the EPS and Revenue growth thresholds for the momentum strategy to at least 15-20%.

## 5. Excellent Risk Safeguards (Strengths)
It is worth noting where the implementation excels:
*   **Distribution Days:** The logic accurately counts distribution days (down >0.2% on higher than average volume) and hard-vetoes stocks with >4 in 25 days. This perfectly mirrors institutional distribution tracking.
*   **Extension Limits:** The `max_ext_above_ema50_pct` hard-cap at 20% effectively prevents the system from recommending late-stage, over-extended parabolic charts. 

## 6. Trade Quality Score (TQS) Integration is Toothless
**Current Implementation:**
TQS is appended to the candidate dictionary at the very end of the pipeline inside a `try/except` block that silently swallows errors. 
**The Flaw:**
TQS has no agency. A stock with a terrible TQS score will still be ranked #1 if the deterministic `composite_score` likes it. 
**Recommendation (Low Priority):**
Once TQS is fully calibrated, the `MomentumStrategy` should incorporate the TQS probability directly into the `confidence` calculation or use it as a hard gate.
