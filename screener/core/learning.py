"""Adaptive Learning Engine.

Monitors strategy performance across different market regimes and dynamically
updates strategy weights based on historical success (CAGR, Alpha, Beta, etc.).
"""

from __future__ import annotations
import logging
from dataclasses import dataclass

log = logging.getLogger(__name__)


@dataclass
class StrategyMetrics:
    cagr: float = 0.0
    alpha: float = 0.0
    beta: float = 1.0
    sharpe: float = 0.0
    sortino: float = 0.0
    win_rate: float = 0.0
    drawdown: float = 0.0
    information_ratio: float = 0.0
    hit_rate: float = 0.0
    expectancy: float = 0.0


class AdaptiveLearningEngine:
    def __init__(self, cfg):
        self.cfg = cfg
        self.performance_history: dict[str, dict[str, StrategyMetrics]] = {}
        # Format: { "Momentum": { "Strong Bull": StrategyMetrics(...) } }

    def record_performance(
        self, strategy_name: str, regime: str, metrics: StrategyMetrics
    ):
        """Record the performance of a strategy in a specific regime."""
        if strategy_name not in self.performance_history:
            self.performance_history[strategy_name] = {}
        self.performance_history[strategy_name][regime] = metrics
        log.info(f"Recorded performance for {strategy_name} in {regime}.")

    def get_adaptive_weight_multiplier(self, strategy_name: str, regime: str) -> float:
        """Calculate a weight multiplier based on historical performance in this regime."""
        if (
            strategy_name not in self.performance_history
            or regime not in self.performance_history[strategy_name]
        ):
            return 1.0  # ponytail: no-op until record_performance is called; nothing calls it yet

        metrics = self.performance_history[strategy_name][regime]

        # Penalize if win rate is terrible or drawdown is massive
        multiplier = 1.0
        if metrics.win_rate < 0.35:
            multiplier *= 0.5
        elif metrics.win_rate > 0.6:
            multiplier *= 1.2

        if metrics.expectancy > 0.5:
            multiplier *= 1.2
        elif metrics.expectancy < 0.0:
            multiplier *= 0.2

        if metrics.drawdown > 20.0:
            multiplier *= 0.8

        return max(0.0, min(2.0, multiplier))
