# Hidden Business Rules Catalog

This document catalogs the business logic currently embedded directly within `screener/pipeline.py` (including `analyze_symbol`, `analyze_value_symbol`, and `run_scan`). 

Because `pipeline.py` acts as a monolithic script, many rules that belong in specific strategies or domain engines have leaked into the main execution flow.

---

## 1. Filtering & Tradability Rules

### Rule: Universe Tradability Gate
*   **Logic:** Rejects any symbol that fails `passes_tradability` (checks `min_price`, `min_adtv_crore`, and `max_circuit_days`).
*   **Current Location:** Hardcoded at the top of `analyze_symbol` and `analyze_value_symbol`.
*   **Recommendation:** **Move to Domain Service.** This is a universal prerequisite for the platform, not a strategy-specific rule. It should become part of a `UniverseFilter` or run inside the `FeatureEngine` before candidates are even passed to strategies.

### Rule: EMA Trend Alignment
*   **Logic:** Rejects a candidate if `ema_alignment(snapshot)` fails (assuming `require_ema_alignment` is enabled).
*   **Current Location:** Hardcoded in `analyze_symbol`.
*   **Recommendation:** **Move to Strategy.** This is a highly specific requirement for a trend-following strategy. It belongs exclusively inside `MomentumStrategy.evaluate()`.

### Rule: Risk & Value Vetoes
*   **Logic:** Immediately rejects candidates if `risk_vetoes` (momentum) or `value_vetoes` (value) return any flags.
*   **Current Location:** `analyze_symbol` and `analyze_value_symbol`.
*   **Recommendation:** **Move to Strategy.** Strategies should be responsible for interpreting risk factors. A breakout strategy might tolerate risks that a value strategy rejects.

---

## 2. Trade Plan & Risk/Reward Rules

### Rule: Minimum Reward-to-Risk Ratio
*   **Logic:** Rejects candidates if the calculated `reward_risk` is below the configured threshold (`cfg.risk.min_rr_ratio` for momentum, `cfg.value.min_rr_ratio` for value).
*   **Current Location:** Hardcoded in `analyze_symbol` and `analyze_value_symbol`.
*   **Recommendation:** **Move to Strategy.** The acceptable risk/reward ratio is a core definition of a strategy's edge.

### Rule: Structural Upside Banding
*   **Logic:** Rejects candidates if their expected structural upside is below the target band (`upside_below_band` is True). Prevents the system from "inflating" weak setups just to pass the R/R ratio.
*   **Current Location:** Hardcoded in `analyze_symbol` and `analyze_value_symbol`.
*   **Recommendation:** **Move to Strategy.** This is a strategy-specific trade plan validation rule.

---

## 3. Regime Adjustments

### Rule: Caution Regime Confidence Haircut
*   **Logic:** If the active regime is "caution" and the mode is "momentum", the pipeline mathematically reduces the candidate's confidence by `caution_confidence_haircut` and forcefully injects a warning string into `explanation["possible_risks"]`.
*   **Current Location:** Hardcoded in `run_scan`.
*   **Recommendation:** **Move to Strategy / Explainability Engine.** `pipeline.py` should not be mutating dictionaries or hardcoding "momentum". The `MomentumStrategy` should receive the active regime in its context and adjust its own confidence score accordingly.

### Rule: Sample-Size Breadth Constraint
*   **Logic:** Market breadth is only allowed to influence the regime calculation if the scan evaluated `breadth_min_universe` (default 100) or more symbols.
*   **Current Location:** Hardcoded in `run_scan`.
*   **Recommendation:** **Move to Market Regime Engine.** The regime engine should govern its own validity constraints based on sample sizes, rather than relying on the pipeline script to gate its inputs.

---

## 4. Evidence & Calibration Rules

### Rule: Dummy Evidence for Value Mode
*   **Logic:** Checks `if c["mode"] == "momentum": attach_evidence(...) else:` inject dummy evidence (`calibrated: False`, `note: "value-mode calibration not yet available"`).
*   **Current Location:** Hardcoded in `run_scan`.
*   **Recommendation:** **Move to Strategy.** The pipeline should not need to know which strategies are calibrated. Each `Strategy.evaluate()` should consult the `EvidenceEngine` / `CalibrationService` and attach its own historical statistics.

---

## 5. Scoring, Ranking, & Explainability

### Rule: Deterministic Global Tie-Breaking
*   **Logic:** Candidates are sorted by `(-total_score, -confidence, symbol)` to guarantee that identical scans yield identical rankings.
*   **Current Location:** Hardcoded in `run_scan`.
*   **Recommendation:** **Move to Domain Service.** This should become the standard sorting behavior inside a `ScanAssembler` or the `RecommendationRegistry` when it persists a scan.

### Rule: Runner-Up Comparative Explanation
*   **Logic:** The pipeline dynamically compares the #1 pick against the #2 pick using `_stronger_components(cand, runner_up)`, generating a custom string (`"why_outranked_others"`) and injecting it into the top pick's explanation dictionary.
*   **Current Location:** Hardcoded at the bottom of `run_scan`.
*   **Recommendation:** **Move to Explainability Engine.** This is a classic "Diff" problem. The pipeline should not construct explanation strings. A dedicated explainability engine should compare the two `Recommendation` objects and generate the text.

---

## 6. Integration Boundaries

### Rule: TQS Silent Failures
*   **Logic:** TQS execution is wrapped in a generic `except Exception` block. If TQS crashes, the error is logged, and the scan silently continues without TQS scores.
*   **Current Location:** `run_scan`.
*   **Recommendation:** **Remain in place (with modification).** Resiliency is good, but the error should be properly attached to the `ScanResult.warnings` list (as per the new Scan Registry architecture) rather than silently eaten by the pipeline logger.

### Rule: Earnings Calendar Injection
*   **Logic:** Iterates over all generated candidates and runs `flag_pick(c, calendar)` to inject earnings warnings.
*   **Current Location:** `run_scan`.
*   **Recommendation:** **Move to Feature Engine or Risk Engine.** Earnings dates are a universal fundamental feature/risk. They should be resolved during the initial feature generation phase, not patched onto the dictionaries at the end of the pipeline.
