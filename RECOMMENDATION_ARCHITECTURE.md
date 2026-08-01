# Institutional Recommendation Registry & Decision Audit Architecture

## 1. Executive Summary
This document proposes a comprehensive re-architecture of the momentum platform to transition from an ephemeral, script-based scanner into an institutional-grade recommendation platform. The current implementation evaluates the market and produces a single list of candidates, but fails to persist the state of the scan, track the identities of recommendations across scans, or gracefully handle multiple independent strategies. This proposal introduces a persistent **Recommendation Registry**, a **Strategy Allocation Engine**, and a **Recommendation Diff Engine** to ensure that every decision is tracked, explainable, reproducible, and evaluated continuously.

## 2. Current Architecture Review
Based on a review of `screener/pipeline.py`, `screener/history.py`, `screener/scoring/recommender.py`, and `screener/core/regime_engine.py`, the current architecture has several systemic limitations:
* **Coupled Execution**: `pipeline.py` (`run_scan`) hardcodes the strategy logic into two monolithic functions: `analyze_symbol` (for momentum) and `analyze_value_symbol` (for value). 
* **Binary Regime Switch**: `run_scan` relies on `screener/regime.py` which provides a simple binary `mode` (momentum vs value). Although `screener/core/regime_engine.py` contains a 7-class regime engine, it is not fully integrated into the main pipeline to distribute allocations.
* **Ephemeral Output**: Scans produce `ScanResult` instances that are displayed but not permanently stored. While `screener/history.py` tracks the outcomes of *picks*, it does not store the full state of a *scan*, the rejected candidates, or the differences between sequential scans.
* **Mixed Results**: `pipeline.py` produces a single `candidates` list, rather than strategy-specific recommendation lists.

## 3. Architecture Diagram

```mermaid
graph TD
    MD[Market Data] --> MRE[Market Regime Engine]
    MRE --> SAE[Strategy Allocation Engine]
    
    SAE -->|Allocation %| SE1[Momentum Engine]
    SAE -->|Allocation %| SE2[Value Engine]
    SAE -->|Allocation %| SE3[Swing Engine]
    SAE -->|Allocation %| SE4[Breakout Engine]
    
    SE1 --> RR[Recommendation Registry]
    SE2 --> RR
    SE3 --> RR
    SE4 --> RR
    
    RR --> SR[Scan Registry]
    RR --> RDE[Recommendation Diff Engine]
    RR --> RTE[Recommendation Timeline Engine]
    
    RDE --> PE[Portfolio Construction]
    PE --> RM[Risk Management Engine]
    
    SR --> DAE[Decision Audit Engine]
    RR --> DAE
    
    DAE --> EE[Explainability Engine]
    RR --> CV[Continuous Validation Framework]
```

## 4. Architectural Weaknesses (Problems 1-8)
1. **Ephemerality**: `run_scan` generates transient candidates. If a user rescans, candidates vanish without a trace.
2. **Missing Scan History**: There is no historical ledger of what a scan looked like at time $T$. `history.py` deduplicates by date, discarding intraday scan updates.
3. **No Recommendation Identity**: Candidates are dictionaries, missing persistent IDs linking them across time.
4. **Weak Lifecycle Management**: `history.py` has states (`open`, `target1_hit`, `expired`), but lacks granular states for the recommendation itself (e.g., `Superseded`, `Viewed`).
5. **No Diff Engine**: The system cannot answer why MRF disappeared and Mphasis appeared between Scan 128 and 129.
6. **No Timeline**: The timeline of a recommendation's state changes is not persisted as an event log.
7. **Implicit Strategy Identity**: `pipeline.py` attaches `mode="momentum"`, but this is insufficient for versioning and configuration tracking.
8. **Strategy Interference**: Sorting all candidates into one master list masks the performance of individual strategies.

## 5. Recommendation Registry Design
The **Recommendation Registry** becomes the Source of Truth.
* **Aggregate Root**: `Recommendation`
* **Responsibilities**: Store every generated recommendation. 
* **Persistence**: Migrating from `pick_history.json` to a structured SQL database (e.g., SQLite/PostgreSQL) to support indexing and relational queries.
* **Core Services**: `RecommendationRepository`, `ScanRepository`, `SupersessionService`.

## 6. Recommendation Identity Model
Every recommendation must be immutable and possess a globally unique identifier (UUID).
```python
@dataclass(frozen=True)
class Recommendation:
    id: UUID
    scan_id: UUID
    strategy_id: str             # e.g., "momentum"
    strategy_version: str        # e.g., "v1.2.0"
    symbol: str
    created_at: datetime
    configuration_hash: str
    feature_version: int         # Links to tqs_features.yaml schema_version
    tqs_version: str
    calibration_version: str
    market_regime_label: str     # e.g., "Strong Bull / Normal"
    composite_score: float
    confidence_score: float
    evidence_hash: str
    previous_recommendation_id: UUID | None
    next_recommendation_id: UUID | None
    status: RecommendationStatus
```

## 7. Recommendation Lifecycle
Recommendations will transition through a strict state machine:
`Generated` -> `Validated` -> `Published` -> (`Viewed` / `Bookmarked` / `Added To Watchlist`) -> `Entered` -> (`Target 1 Hit` / `Target 2 Hit` / `Stop Hit` / `Expired` / `Withdrawn`) -> `Archived`.
If a recommendation is dropped from a subsequent scan before entry, it transitions to `Superseded`.

## 8. Recommendation Diff Engine
Every new Scan triggers the `RecommendationDiffEngine`.
* It loads the previous `Scan` for the identical strategy.
* Computes `Added`, `Removed`, `Rank Changes`, `Score Changes`.
* **Explanation Generation**: Uses `screener/scoring/recommender.py` components to calculate the delta (e.g., `Mphasis now has higher composite score. Sector Relative Strength improved (+12%).`).
* **Supersession**: Links the removed recommendation's `next_recommendation_id` to the newly added recommendation.

## 9. Recommendation Timeline
Instead of mutating states in place (like `history.py` currently does), we will use an **Event Log** (Event Sourcing lite):
```json
{
  "recommendation_id": "UUID",
  "timestamp": "10:15:00",
  "event": "GENERATED",
  "metadata": {"rank": 2}
}
```

## 10. Scan Registry
`ScanResult` will be persisted as an immutable ledger entry.
```python
@dataclass
class ScanExecution:
    id: UUID
    timestamp: datetime
    universe_size: int
    configuration_hash: str
    market_regime: str
    strategy_allocations: dict[str, float]
    execution_time_ms: int
    warnings: list[str]
```

## 11. Strategy Identity Model
Strategies must explicitly declare their identity and execution context.
The existing `screener/strategies/base.py` `Strategy` class must be extended:
```python
class Strategy(ABC):
    name: str = "momentum"
    version: str = "1.0.0"       # Must be added
    label: str = "Momentum"
```
Every output candidate from `Strategy.evaluate()` must include the `version` and `configuration_hash`.

## 12. Strategy Separation
`pipeline.py` must be refactored to stop merging recommendations into a single `candidates` list.
The UI and API must return a segregated payload:
```json
{
  "strategies": {
    "momentum": {"candidates": [...], "allocation_pct": 20},
    "value": {"candidates": [...], "allocation_pct": 45}
  }
}
```

## 13. Strategy Allocation Engine
**Problem 10 Resolution**: Instead of a hard binary switch (`if mode == "value"`), the `StrategyAllocationEngine` translates the 7-class market regime into continuous allocations.
* **Bear**: Value (45%), Momentum (0%), Cash (55%)
* **Strong Bull**: Momentum (60%), Breakout (20%), Value (0%), Cash (20%)
* *Evidence Required*: We need backtested data on `Breakout` and `Swing` under different historical regimes before hardcoding these allocation percentages. Until then, allocations should be configurable via `config.yaml`.

## 14. Market Regime Review
`screener/core/regime_engine.py` provides a superior 7-class architecture compared to `screener/regime.py`. 
**Recommendation**: Fully deprecate `screener/regime.py`. Plumb `MarketRegimeEngine.classify()` directly into the `StrategyAllocationEngine`.

## 15. Decision Audit Engine
To reconstruct decisions years later, the platform must store:
1. `config_hash` mapping to historical configurations.
2. Market Data snapshots (or rely on the immutable historical data lake).
3. The exact version of `tqs_features.yaml` (`FeatureRegistry.fingerprint`).
The Audit Engine will retrieve the `Scan ID`, load the exact configuration and data snapshot, and re-run the `Strategy.evaluate()` to prove determinism.

## 16. Continuous Validation Framework
Extend `history.py` (`update_outcomes`) into a Continuous Validation Engine that answers:
* *Was regime detection correct?* By comparing predicted 63-day forward volatility vs actual.
* *Which strategies are producing alpha?* By tracking the aggregated hit rate of each strategy independently.

## 17. Domain Model
* **Aggregates**: `Scan`, `Recommendation`, `TradePlan`, `TradeOutcome`.
* **Value Objects**: `MarketRegime`, `ScoreComponent`, `RiskMetrics`.

## 18. Database Changes
* Deprecate `pick_history.json`.
* Introduce SQLAlchemy/SQLite (or PostgreSQL for multi-user).
* **Tables**: `scans`, `recommendations`, `recommendation_events`, `trade_outcomes`, `strategy_configurations`.

## 19. API Changes
* `GET /api/scans/latest` -> Returns segregated lists per strategy.
* `GET /api/recommendations/{id}/timeline` -> Returns lifecycle events.
* `GET /api/scans/{id}/diff` -> Returns added/removed candidates.

## 20. UI Changes
* Convert "Top Picks" to a tabbed or compartmentalized view: `Momentum`, `Value`, `Swing`.
* Add visual "Diff Indicators" (e.g., green up-arrow, red down-arrow) next to recommendations.
* Add an "Audit Trail" button opening a modal showing the exact timeline and reasoning for why a stock replaced another.

## 21. Event Model
Publish domain events internally:
`ScanCompletedEvent`, `RecommendationSupersededEvent`, `TargetHitEvent`.

## 22. Persistence Model
Use Repository Pattern. `SQLRecommendationRepository` to handle saving and loading aggregates.

## 23. Migration Strategy
1. **Phase 1**: Implement Database & Repositories in parallel with `pick_history.json`.
2. **Phase 2**: Refactor `pipeline.py` to use `screener/strategies/base.py` and `StrategyAllocationEngine`.
3. **Phase 3**: Wire `RecommendationDiffEngine` to run after every scan.
4. **Phase 4**: Switch API endpoints to read from the DB. Deprecate legacy JSON.

## 24. Regression Testing Strategy
* Create a snapshot of `MarketDataProvider` for a specific date (e.g., 2026-01-15).
* Assert that the generated `Scan` matches a known golden `Scan`.
* Assert that the `RecommendationDiffEngine` accurately identifies differences when configuration tweaks are made.

## 25. Scalability Review
Transitioning to a Database resolves the concurrent write issues inherent to `pick_history.json` locking (`self._lock`). The Event Log will grow rapidly; partitioning by month/year may be required long-term.

## 26. Failure Modes
* **Database Lock/Timeout**: Scans fail to save. Mitigation: In-memory queueing and retry policies.
* **Missing Historical Configs**: Audit Engine fails. Mitigation: Enforce strict configuration immutability (Config Hashes).

## 27. Risk Assessment
* **Complexity Overhead**: High. Moving from a script to a distributed event-driven model increases cognitive load.
* **Data Drift**: If market data changes retroactively (e.g., corporate actions), the Audit Engine's deterministic replay might fail. We must persist *adjusted* prices at the time of the scan.

## 28. Immediate P0 Improvements
1. Modify `run_scan` in `pipeline.py` to instantiate and execute `Strategy` classes from `screener.strategies` rather than hardcoding `analyze_symbol`.
2. Introduce a lightweight `ScanRegistry` to save the `candidates` payload with a unique `Scan ID` and timestamp to disk.

## 29. Medium-Term Roadmap
* Build the `StrategyAllocationEngine`.
* Build the `RecommendationDiffEngine`.
* Migrate to SQLite/SQLAlchemy.

## 30. Long-Term Architecture
The proposed pipeline exactly matches the user's requested architecture:
Market Data -> Market Regime Engine -> Strategy Allocation Engine -> Independent Strategy Engines -> Recommendation Registry -> Recommendation Diff/Timeline Engine -> Portfolio/Risk -> Explainability.

## 31. ADRs (Architectural Decision Records)
1. **ADR-001**: Use SQLite for the Recommendation Registry to ensure transactional consistency and relational querying, replacing `pick_history.json`.
2. **ADR-002**: Use Event Sourcing (lite) for Recommendation Lifecycles to guarantee timeline reconstruction without missing ephemeral states.
3. **ADR-003**: Fully decouple `pipeline.py` from hardcoded strategies, adopting the Strategy interface from `screener/strategies/base.py`.
4. **ADR-004**: Replace binary momentum/value mode with a continuous `StrategyAllocationEngine` driven by `MarketRegimeEngine`.
