"""Market Regime Intelligence.

Thin adapter over `MarketRegimeEngine` (core/regime_engine.py) — the single
regime classifier. This module used to run its own parallel 12-class
heuristic tree; that risked drift between two engines answering "what
regime are we in?" differently. It now delegates the label and its
confidence/transition/persistence fields to `MarketRegimeEngine.classify()`
and just repackages them as a `MarketRegime` for the orchestrator.

Provides:
- regime: The identified regime label (one of MarketRegimeEngine's 5 trend
  classes: Strong Bull, Bull, Sideways, Correction, Bear).
- confidence: Score 0.0 to 1.0 indicating confidence.
- transition_probability: Likelihood of transition.
- expected_persistence: Expected number of days this regime will persist.
"""

from __future__ import annotations

import pandas as pd
from dataclasses import dataclass

from .regime_engine import MarketRegimeEngine


@dataclass
class MarketRegime:
    regime: str
    confidence: float
    transition_probability: float
    expected_persistence: int
    notes: list[str]


class MarketRegimeIntelligence:
    """Adapts MarketRegimeEngine's classification into a MarketRegime."""

    def __init__(self, cfg):
        self.cfg = cfg

    def assess(
        self,
        benchmark: pd.DataFrame,
        breadth_pct: float | None = None,
        sector_rs: dict | None = None,
    ) -> MarketRegime:
        """Assess the current market regime, delegating classification to
        MarketRegimeEngine (sector_rs is accepted for interface
        compatibility but not yet used by the underlying engine)."""
        full = MarketRegimeEngine(self.cfg).classify(benchmark, breadth_pct)
        return MarketRegime(
            regime=full["trend_regime"],
            confidence=full["confidence"],
            transition_probability=full["transition_probability"],
            expected_persistence=full["expected_persistence"],
            notes=full["notes"],
        )
