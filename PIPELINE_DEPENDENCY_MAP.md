# Recommendation Pipeline Dependency Map

This map traces the flow of execution originating from `screener.pipeline.run_scan`, breaking down every component it touches, its designated layer, and identifying architectural boundaries that are being violated.

---

## 1. Application Layer (Orchestration)

The application layer should orchestrate execution without embedding business rules. Currently, the pipeline functions are heavily violating this boundary.

### `pipeline.run_scan`
*   **Called By:** CLI, Web UI (Presentation Layer)
*   **Depends On:** `universe.load_constituents`, `provider.get_benchmark_ohlcv`, `dataquality.check_ohlcv`, `regime.assess_regime`, `regime.compute_breadth`, `regime.compute_sector_rs`, `analyze_symbol`, `analyze_value_symbol`, `calibration.load_calibration`, `TQSService`, `earnings.load_earnings`.
*   **Business Capability:** Entry point for executing a market scan. Manages data fetching loops and constructs the final ranked `ScanResult`.
*   **Boundary Violations (Hidden Coupling):**
    *   **Logic Leak:** Contains hardcoded if-statements mutating the output (e.g., injecting the "Caution regime" warning and mathematically slashing confidence scores).
    *   **Domain Bypass:** Uses the legacy `regime.py` instead of the 7-class `screener.core.regime_engine.py`.
    *   **Explainability Mutation:** Manually calls `_stronger_components` to compare #1 and #2, injecting string explanations directly into the dictionary.
    *   **Identity Coupling:** Invents an identity string for TQS: `f"scan:{c['symbol']}:{c['trade_plan']['as_of']}"` rather than relying on a `RecommendationRegistry` ID.

### `pipeline.analyze_symbol` & `pipeline.analyze_value_symbol`
*   **Called By:** `run_scan`
*   **Depends On:** `universe.passes_tradability`, `indicators.engine.compute_snapshot`, `filters.risk.risk_vetoes`, `filters.trend.ema_alignment`, `scoring.scorer`, `scoring.recommender`.
*   **Business Capability:** Evaluates a single symbol against a specific strategy's criteria.
*   **Boundary Violations:**
    *   **Dead Abstractions:** These application-layer functions implement the exact same capability as `screener/strategies/base.py`, rendering the actual Domain strategy engines dead code. 
    *   **Hardcoded Magic Numbers:** Evaluates `reward_risk < float(cfg.risk.min_rr_ratio)` rather than letting a Strategy class own its edge parameters.

---

## 2. Domain Layer (Core Business Logic)

These modules *should* operate purely on data structures without side effects.

### `data.universe.passes_tradability`
*   **Called By:** `analyze_symbol`, `analyze_value_symbol`
*   **Depends On:** Pandas, OHLCV data.
*   **Layer:** Domain (Universe Selection)
*   **Business Capability:** Rejects illiquid, penny, or circuit-locked stocks.
*   **Status:** Clean. Operates deterministically.

### `indicators.engine.compute_snapshot`
*   **Called By:** `analyze_symbol`, `analyze_value_symbol`
*   **Depends On:** Pandas, OHLCV, Benchmark data.
*   **Layer:** Domain (Feature Engineering)
*   **Business Capability:** Calculates technical indicators (ATR, Volatility, Beta).
*   **Boundary Violations:** By being called manually, it completely bypasses `screener.core.features.FeatureEngine`, which was built to standardize feature generation for the `recoanalyzer`.

### `filters.risk.risk_vetoes` / `filters.trend.ema_alignment` / `scoring.value.value_vetoes`
*   **Called By:** `analyze_symbol`, `analyze_value_symbol`
*   **Depends On:** Snapshot, OHLCV, Config.
*   **Layer:** Domain (Strategy Filters)
*   **Business Capability:** Identifies fatal flaws in a setup (e.g., parabolic extensions, bearish moving averages).
*   **Status:** Clean, but they are orchestrated by the wrong layer (Pipeline instead of Strategy).

### `scoring.scorer.composite_score` / `scoring.value.value_score`
*   **Called By:** `analyze_symbol`, `analyze_value_symbol`
*   **Depends On:** Snapshot, Fundamentals, Industry Rel Strength.
*   **Layer:** Domain (Scoring)
*   **Business Capability:** Generates quantitative ranking arrays.

### `scoring.recommender.build_trade_plan` / `build_explanation`
*   **Called By:** `analyze_symbol`, `analyze_value_symbol`
*   **Depends On:** Scores, Snapshot.
*   **Layer:** Domain (Explainability & Trade Logic)
*   **Business Capability:** Calculates Entry/Stop/Target geometry and generates human-readable reasoning strings.
*   **Boundary Violations:** Relies on unstructured dictionaries. Changes to the explanation schema heavily break the `pipeline.py` script.

---

## 3. Infrastructure Layer (I/O and External Integration)

### `data.provider.MarketDataProvider`
*   **Called By:** `run_scan`, `analyze_symbol` (for fundamentals)
*   **Depends On:** External APIs / local Parquet files.
*   **Layer:** Infrastructure (Data Access)
*   **Business Capability:** Supplies raw prices and fundamentals.

### `data.universe.load_constituents`
*   **Called By:** `run_scan`
*   **Depends On:** `requests`, local CSV files.
*   **Layer:** Infrastructure
*   **Business Capability:** Resolves the Nifty 500 index constituents.

### `tqs.service.TQSService`
*   **Called By:** `run_scan`
*   **Depends On:** `tqs.domain`, external models (if enabled).
*   **Layer:** Infrastructure / Anti-Corruption Layer
*   **Business Capability:** Evaluates candidates through an external/independent Quality Score model.
*   **Boundary Violations:** TQS failure is swallowed silently by `run_scan` and logged, hiding degradation.

### `calibration.load_calibration` / `earnings.load_earnings`
*   **Called By:** `run_scan`
*   **Depends On:** Local JSON/CSV files.
*   **Layer:** Infrastructure
*   **Business Capability:** Loads historical backtest edges and upcoming corporate actions.

---

## 4. Architectural Circularity & Refactoring Roadmap

### Summary of Hidden Coupling
1. **The "FeatureEngine" Bypass:** The pipeline computes its own snapshots and fundamentals manually, whereas `recoanalyzer/engine.py` correctly uses `core.features.FeatureEngine`.
2. **The "Regime" Schism:** The pipeline uses `screener.regime` (Binary) instead of `screener.core.regime_engine` (7-Class).
3. **The "Strategy" Schism:** The pipeline uses `analyze_symbol` instead of `screener.strategies.base.Strategy`.

### Safe Refactoring Roadmap
To safely decouple this pipeline without breaking behavior, follow this exact sequence:

1. **Extract Tradability to `FeatureEngine`**
   * Move `passes_tradability` into the standard `FeatureEngine` sequence. This prevents the pipeline from having to fetch OHLCV, check tradability, and then compute snapshots.

2. **Migrate `analyze_symbol` into `MomentumStrategy`**
   * Copy the exact contents of `analyze_symbol` into `screener.strategies.momentum.MomentumStrategy.evaluate()`. 
   * Ensure the strategy consumes the `FeatureEngine` dictionary output.
   * Do the same for `analyze_value_symbol` -> `ValueStrategy`.

3. **Refactor `run_scan` Iteration Loop**
   * Remove the `if mode == "value": analyze_value_symbol else: analyze_symbol` block.
   * Replace it with a loop over `build_strategies(cfg)`.
   * Pass the `FeatureEngine` output context directly into `Strategy.evaluate()`.

4. **Extract `_stronger_components` to `ExplainabilityEngine`**
   * Remove the tie-breaker logic at the end of `run_scan`. Create a small Domain service that takes two ranked candidates and injects the `"why_outranked_others"` key.

5. **Cut Over Regime Engines**
   * Finally, replace `screener.regime` with `screener.core.regime_engine` inside `run_scan`, and pass the 7-class string into the `StrategyContext`.
