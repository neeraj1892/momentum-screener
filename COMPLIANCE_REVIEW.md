# Institutional Recommendation Architecture Review

## 1. Executive Summary

The current implementation of the momentum platform represents a system in transition. It has successfully established robust baseline quantitative models (Risk, Scoring, TQS) and operates effectively as a single-pass screener. However, the core execution flow (`screener/pipeline.py`) remains structurally anchored to its legacy design as an ephemeral script. 

While advanced architectural primitives exist elsewhere in the codebase (e.g., the 7-class `MarketRegimeEngine`, the `Strategy` abstractions, and the `FeatureEngine`), they are either bypassed or completely unintegrated by the main pipeline. The platform successfully generates high-quality candidates but fundamentally fails to persist scan state, track identity across runs, or route dynamically between independent strategies. The system is functional but not yet institutional.

---

## 2. Architecture Compliance Matrix

| Component | Status | Notes | Priority |
|-----------|--------|-------|----------|
| Market Regime Engine | Partially Implemented | Exists in `core/regime_engine.py` (7-class) but `pipeline.py` still uses legacy binary switch from `regime.py`. | P0 |
| Strategy Engines | Partially Implemented | Abstractions (`strategies/base.py`) and implementations exist, but `pipeline.py` ignores them and uses hardcoded functions. | P0 |
| Trade Quality Score (TQS) | Implemented | Hooked into `pipeline.py`, but noted as uncalibrated. | P2 |
| Feature Registry | Partially Implemented | `FeatureEngine` exists in `core`, but `pipeline.py` manually calculates snapshots bypassing it. | P1 |
| Evidence Engine | Implemented | `calibration.py` tracks evidence and is attached properly. | - |
| Explainability Engine | Partially Implemented | Generates "why" logic, but is tightly coupled directly inside pipeline evaluation functions. | P1 |
| Recommendation Engine | Partially Implemented | Tightly coupled in `pipeline.py`. Generates one monolithic list of candidates. | P0 |
| Recommendation Registry | Drifted | Platform picks rely on legacy `history.py` (mutating JSON). External picks use `recoanalyzer`. No unified, immutable DB. | P1 |
| Scan Registry | Missing | Scans are entirely ephemeral. No persistence of `ScanResult` state at time T. | P0 |
| Recommendation Diff Engine | Missing | Cannot answer why candidates enter/exit across scans. | P1 |
| Recommendation Timeline | Drifted | `history.py` mutates state in place rather than using an immutable event log. | P2 |
| Decision Audit | Missing | Without Scan Registry and Config tracking, deterministic replay is impossible. | P1 |
| Portfolio Construction | Implemented | `RiskEngine` successfully handles this in `core/risk.py`. | - |
| Risk Management | Implemented | Risk vetoes and ATR sizing are robust. | - |
| Continuous Validation | Partially Implemented | Outcomes are tracked, but strategy alpha isn't continuously fed back into allocation. | P2 |

---

## 3. Implementation Gaps

Focusing strictly on completing the target architecture without inventing new features, the following gaps are verified:
- **Missing Components**: `StrategyAllocationEngine`, `RecommendationDiffEngine`, `ScanRegistry`, `DecisionAuditEngine`.
- **Missing Integrations**: The main loop (`pipeline.py`) does not integrate the `FeatureEngine`, `MarketRegimeEngine`, or `screener.strategies` framework.
- **Missing Persistence**: System relies exclusively on JSON (`pick_history.json`). The requested SQLite/SQLAlchemy layer is absent.
- **Missing State Preservation**: Rejected candidates and scan metadata vanish post-execution. 
- **Missing Tests**: No determinism tests proving that a historical scan can be exactly reproduced given a config hash and data snapshot.

---

## 4. Architectural Drift Report

### Drift 1: Pipeline Execution Flow
- **Current Implementation**: `pipeline.py` uses a hardcoded `if mode == "value": analyze_value_symbol(...) else: analyze_symbol(...)` paradigm.
- **Intended Architecture**: Pipeline invokes the `StrategyAllocationEngine`, which distributes execution dynamically across decoupled `Strategy` classes.
- **Why they differ**: The abstractions were built in `screener/strategies` and `core/regime_engine.py`, but the main execution loop was never refactored to consume them.
- **Recommended Fix**: Delete `analyze_symbol` and `analyze_value_symbol`. Refactor `run_scan` to loop over `build_strategies(cfg)` and execute `.evaluate()`.
- **Estimated Effort**: Medium (2-3 days).
- **Risk**: High (touches core evaluation loop).

### Drift 2: Lifecycle Tracking
- **Current Implementation**: `history.py` uses in-place JSON mutations (e.g., changing status from `open` to `target1_hit` and saving over the old state).
- **Intended Architecture**: Immutable event log tracking every transition (`Generated -> Published -> ...`).
- **Why they differ**: Legacy implementation was sufficient for a standalone script but fails auditability requirements.
- **Recommended Fix**: Implement `RecommendationRepository` backed by a SQLite database capturing state changes as rows.
- **Estimated Effort**: High.
- **Risk**: Medium.

---

## 5. Code Quality Findings

| Issue | Location | Severity | Description |
|-------|----------|----------|-------------|
| **Tight Coupling** | `pipeline.py` | High | Business logic (trend gating, risk vetoes, formatting) is deeply embedded in the execution loop. |
| **Dead Code / Premature Abstraction** | `strategies/*.py` | Medium | The strategy classes are well-designed but completely unused by the active platform. |
| **Hidden Business Rules** | `pipeline.py` | Medium | "Caution regime" hardcodes a confidence haircut mathematically directly inside the pipeline. |
| **Duplicate Logic** | `pipeline.py` | Low | Explanation string construction and candidate dictionary packing are duplicated across momentum/value functions. |

---

## 6. Refactoring Plan

Avoid complete redesign. The smallest set of changes to align the system includes:
1. **Unify Feature Generation**: Update `pipeline.py` to use `FeatureEngine.compute_symbol()` rather than manually generating `snapshot` and pulling fundamentals.
2. **Strategy Decoupling**: Rip out `analyze_symbol` in `pipeline.py`. Re-wire it to initialize the active strategies and call `.evaluate(features)`. 
3. **Plumb the Regime Engine**: Replace `screener.regime` with `screener.core.regime_engine`.
4. **Implement the Scan Registry**: At the bottom of `run_scan()`, dump the entire `ScanResult` payload (with UUID, timestamp, config_hash) to disk.

---

## 7. Technical Debt Backlog

### P0 (Must Fix Immediately - Blocking Institutional Grade)
- Integrate `screener/strategies/base.py` into `pipeline.py`.
- Implement `ScanRegistry` to end scan ephemerality.
- Integrate `core/regime_engine.py` to replace binary market regimes.

### P1 (Before Production)
- Migrate `pick_history.json` and `recoanalyzer` JSON stores to SQLite via SQLAlchemy.
- Implement `RecommendationDiffEngine` to compare current scan against the previous scan UUID.
- Implement `DecisionAuditEngine` to lock `config_hash` and `tqs_version` to scan outputs.

### P2 (Future Improvements)
- Implement `StrategyAllocationEngine` to split candidate pools by dynamic allocation percentages rather than monolithic lists.
- Build continuous alpha validation loops to grade strategy performance automatically.

---

## 8. Testing Improvements

The current testing suite focuses on functional unit logic (`test_tqs`, `test_recoanalyzer`, `test_filters_scoring`). 
**Minimum Additions Required:**
1. **Golden Dataset Scan Test**: Snapshot a mocked universe on a specific date, run the pipeline, and assert that the generated UUID-tagged candidates strictly match a saved JSON snapshot (Regression guard).
2. **Strategy Isolation Test**: Assert that a scan run with only `MomentumStrategy` active yields zero value candidates.
3. **Auditability Test**: Verify that providing a `ScanID` to the system can successfully reconstruct the exact market inputs and config hash used.

---

## 9. Implementation Roadmap

Optimized for incremental delivery without breaking existing workflows.

**Step 1: The Abstraction Cutover (Effort: Medium, Risk: High)**
- **Description**: Refactor `pipeline.py` to use `FeatureEngine` and `build_strategies()`. Remove hardcoded analysis paths.
- **Dependencies**: None. Code is already written in `core/` and `strategies/`.
- **Benefit**: Achieves true strategy separation; removes dead code.

**Step 2: The Persistence Layer (Effort: High, Risk: Medium)**
- **Description**: Introduce SQLite/SQLAlchemy. Replace `history.py` and `recoanalyzer.repository` with unified SQL Repositories.
- **Dependencies**: Step 1 (clean domain models).
- **Benefit**: Provides relational indexing, prevents lock contention, sets up auditability.

**Step 3: State & Diff Tracking (Effort: Medium, Risk: Low)**
- **Description**: Implement `ScanRegistry` persistence and the `RecommendationDiffEngine`.
- **Dependencies**: Step 2 (Database availability).
- **Benefit**: Resolves ephemerality. Users can finally answer "what changed since yesterday".

**Step 4: Continuous Allocation (Effort: Low, Risk: Low)**
- **Description**: Build the `StrategyAllocationEngine` to route the 7-class regime into percentage distributions per strategy.
- **Dependencies**: Step 1.
- **Benefit**: Smooths portfolio construction during market transitions (e.g. from Bull to Correction).
