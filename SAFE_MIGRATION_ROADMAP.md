# Safe Migration Roadmap: Recommendation Pipeline

## 1. Executive Summary
The objective is to safely migrate the momentum platform's recommendation pipeline to the target institutional architecture without disrupting existing workflows or losing active business logic. 

Previous reviews correctly identified the architectural drift and hidden coupling, but the resulting migration plan recommended a "big bang" extraction of the execution loop (`analyze_symbol`). This carries unacceptable regression risk for a production system. 

This revised strategy adopts a **Strangler Fig** approach. We will prioritize a Golden Master safety net, wrap legacy functions in modern abstractions without changing their logic, and migrate responsibilities one at a time. The system will remain deployable after every commit.

---

## 2. Migration Readiness Assessment
*   **Strengths:** The system produces deterministic rankings, meaning it is highly suitable for Golden Master testing. Advanced target abstractions (`Strategy`, `FeatureEngine`) already exist in the codebase.
*   **Weaknesses:** There is no end-to-end regression test that locks the exact output of `run_scan`. The pipeline is heavily coupled to legacy implementations (`regime.py`).
*   **Verdict:** Ready for migration, provided Phase 0 (Golden Master) is completed strictly before any structural changes.

---

## 3. Review of Existing Migration Plan
The previous roadmap proposed in the Compliance Review was too aggressive:
*   *Previous Step 1 (Refactor `pipeline.py` to use `build_strategies` and rip out `analyze_symbol`)*: **Unsafe.** Moving business logic into new classes while simultaneously changing the orchestrator guarantees regressions.
*   *Previous Step 2 (Introduce SQLite)*: **Incorrect Ordering.** Persistence technology should never be introduced before the Domain Repository interface is stabilized. 

---

## 4. Safer Migration Sequence
Instead of replacing, we will **Wrap -> Extract -> Retire**.
1.  **Golden Master Strategy** (Safety Net)
2.  **Legacy Wrappers** (Orchestration transition)
3.  **Domain Service Extraction** (Explainability & Ranking)
4.  **Repository Interfaces** (Persistence Abstraction)
5.  **Logic Migration** (Retiring legacy functions)
6.  **Persistence Migration** (SQLite)

---

## 5. Golden Master Testing Strategy
Before touching any business logic, we must build a regression safety net.
*   **Snapshot Data:** Freeze a specific day's universe and market data (e.g., `2026-01-15`) into static CSV/Parquet files in a `tests/fixtures/golden/` directory.
*   **Pin Outputs:** Execute the current `run_scan()` against this frozen data and save the exact `ScanResult` JSON output.
*   **Deterministic Assertion:** Create a pytest (`test_golden_ranking.py`) that runs the pipeline on the frozen data and asserts strict equality with the pinned JSON.
*   **Rule:** Every subsequent refactoring commit must pass this test. If the test fails, the commit is rejected. Intentional schema changes require explicit test regeneration.

---

## 6. Dependency Reduction Plan
To reduce the deep coupling in `pipeline.py` safely, we will extract non-strategy logic into domain services:
*   **`ExplainabilityEngine`:** Extract `_stronger_components` and the caution-regime string injections.
*   **`RankingEngine`:** Extract the hardcoded tie-breaking sort `(-score, -confidence, symbol)`.
*   **`ScanRegistry` (Interface):** Isolate the I/O of saving scan results from the generation of scans.

---

## 7. Legacy Code Retirement Plan
We will never delete code that contains active logic.
*   **`analyze_symbol` & `analyze_value_symbol`:** Will be wrapped by `LegacyMomentumStrategy` first. They will only be deleted in **Phase 5**, once their internals have been carefully ported line-by-line into the true `MomentumStrategy`.
*   **`screener.regime` (Binary Regime):** Will be retired in **Phase 5**. The legacy wrapper will use it until it dies.
*   **`pick_history.json`:** Will be retired in **Phase 6**. It will be dual-written alongside SQLite until the database is verified.

---

## 8. Final Implementation Roadmap

### Phase 0: The Safety Net
*   **Objective:** Prevent regressions during refactoring.
*   **Action:** Implement the Golden Master test against a frozen dataset.
*   **Risk:** Low. No production code changes.

### Phase 1: Orchestration Wrappers
*   **Objective:** Decouple `pipeline.py` orchestration without moving business logic.
*   **Action:** 
    1. Create a `LegacyMomentumStrategy(Strategy)` class. 
    2. In its `.evaluate()` method, simply call the existing `analyze_symbol()` function.
    3. Modify `pipeline.py` to loop over `build_strategies()` and call `.evaluate()`.
*   **Business/Technical Value:** The pipeline becomes strategy-agnostic immediately, while the business logic remains perfectly untouched in the old functions.
*   **Rollback Strategy:** Revert orchestration loop in `pipeline.py`.

### Phase 2: Domain Service Extraction
*   **Objective:** Remove ranking and string manipulation from the pipeline loop.
*   **Action:** Extract `_stronger_components` and the Caution Regime string injector into an `ExplainabilityService`. Extract the sorting logic into a `RankingService`.
*   **Risk:** Low. Logic is just moving files. Golden Master will catch any dictionary key mismatches.

### Phase 3: Repository Pattern (JSON)
*   **Objective:** End scan ephemerality without introducing database risk.
*   **Action:** Define a `ScanRepository` interface. Implement `JsonScanRegistry` that saves the final `ScanResult` to a flat JSON file at the end of the pipeline.
*   **Risk:** Low. Pure addition.

### Phase 4: Strategy Logic Extraction
*   **Objective:** Retire `analyze_symbol` and migrate logic to true Strategy abstractions.
*   **Action:** 
    1. Gradually move the logic from `analyze_symbol` into the real `MomentumStrategy` and `ValueStrategy`.
    2. Migrate them to use `FeatureEngine` instead of manual snapshot generation.
    3. Delete `LegacyMomentumStrategy` and `analyze_symbol` once empty.
*   **Risk:** High. This alters feature generation. Golden Master testing is critical here to ensure `FeatureEngine` produces identical scores to the legacy manual generation.

### Phase 5: Regime Cutover
*   **Objective:** Move from binary regimes to the 7-class engine.
*   **Action:** Plumb `screener.core.regime_engine` into the pipeline. Pass the new context to the modern Strategies.
*   **Risk:** Medium. Requires explicit verification that strategy behavior aligns with the new continuous classifications.

### Phase 6: Persistence Migration
*   **Objective:** Institutional-grade auditability.
*   **Action:** 
    1. Implement `SqlScanRegistry` and `SqlRecommendationRegistry`.
    2. Dual-write to both JSON and SQLite.
    3. Validate SQLite data integrity, then switch reads to SQLite and deprecate JSON.
*   **Risk:** Medium. Standard DB migration risk. Dual-writing provides a perfect rollback safety net.
