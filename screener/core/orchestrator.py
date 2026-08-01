"""Strategy Orchestrator.

Selects, weights, and executes strategies dynamically based on market regimes.
Acts as the central brain of the Unified Investment Intelligence Platform.
"""

from __future__ import annotations
import logging
from ..strategies.base import Strategy
from .market_regime_intelligence import MarketRegime
from .learning import AdaptiveLearningEngine

log = logging.getLogger(__name__)


class StrategyOrchestrator:
    def __init__(
        self,
        cfg,
        strategies: dict[str, Strategy],
        learning_engine: AdaptiveLearningEngine,
    ):
        self.cfg = cfg
        self.strategies = strategies
        self.learning_engine = learning_engine

    def select_strategies(self, regime: MarketRegime) -> dict[str, float]:
        """Determine which strategies should run and their base weights based on regime."""
        active = {}

        # Example dynamic selection mapping
        # In a real system, this could be configured via YAML or learned over time.
        # Keys are MarketRegimeEngine's 5 trend classes (Strong Bull, Bull,
        # Sideways, Correction, Bear — see core/regime_engine.py), the only
        # values `regime.regime` can take now that MarketRegimeIntelligence
        # delegates classification to it instead of its own 12-class tree.
        # Values reference only strategy classes that actually exist under
        # screener/strategies/ (momentum, value, breakout, swing,
        # trend_following, mean_reversion, intraday) — not classes that were
        # never implemented (growth, defensive, quality, deep_value). Keyed
        # off what exists as a class, not what's enabled in config.yaml today,
        # so the mapping doesn't need editing every time a strategy is
        # toggled on/off — select_strategies() below already filters against
        # self.strategies (the enabled set).
        mapping = {
            "Strong Bull": {
                "momentum": 0.5,
                "breakout": 0.4,
                "trend_following": 0.4,
            },
            "Bull": {"momentum": 0.6, "breakout": 0.3},
            "Sideways": {"mean_reversion": 0.6, "value": 0.4},
            "Correction": {"value": 0.6},
            "Bear": {"value": 0.8},
        }

        regime_strategies = mapping.get(regime.regime, {"momentum": 0.5, "value": 0.5})

        for strat_name, strat_obj in self.strategies.items():
            if strat_name in regime_strategies:
                # Calculate dynamic weight
                base_weight = regime_strategies[strat_name]
                adaptive_multiplier = (
                    self.learning_engine.get_adaptive_weight_multiplier(
                        strat_name, regime.regime
                    )
                )
                final_weight = base_weight * adaptive_multiplier * regime.confidence
                active[strat_name] = final_weight
                log.info(
                    f"Orchestrator selected {strat_name} with weight {final_weight:.2f}"
                )

        return active
