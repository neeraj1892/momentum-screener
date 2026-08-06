"""Strategy framework.

A Strategy declares:
- required_features: standardized features it cannot run without. If the
  active provider stack can't supply them, the strategy deactivates itself
  with an explanation (no code changes when providers are toggled).
- optional_features: used when present, ignored when absent.
- trend_regimes: 7-class regimes in which it trades.
- avoid_vol_regimes: volatility overlays that switch it off.

evaluate() consumes only the standardized FeatureSet, returns a candidate
dict (score, factor contributions, trade plan, explanation) or None.
All outputs are deterministic and traceable to factor contributions.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from ..config import Config
from ..core.utils import grade as _grade


class Strategy(ABC):
    name: str = "base"
    label: str = "Base"
    horizon: str = ""
    required_features: frozenset = frozenset({"price_history", "snapshot"})
    optional_features: frozenset = frozenset()
    trend_regimes: frozenset = frozenset()
    avoid_vol_regimes: frozenset = frozenset()

    def __init__(self, cfg: Config):
        self.cfg = cfg

    # -- gating --------------------------------------------------------------

    def feature_status(self, available: frozenset) -> tuple[bool, list[str]]:
        missing = sorted(self.required_features - available)
        return (not missing), missing

    def regime_status(self, regime: dict) -> tuple[bool, str]:
        trend = regime.get("trend_regime")
        vol = regime.get("vol_regime")
        if trend not in self.trend_regimes:
            return (
                False,
                f"inactive in {trend} regime "
                f"(trades in: {', '.join(sorted(self.trend_regimes))})",
            )
        if vol in self.avoid_vol_regimes:
            return False, f"switched off in {vol} conditions"
        return True, ""

    # -- evaluation ------------------------------------------------------------

    @abstractmethod
    def evaluate(self, features: dict, ctx) -> dict | None:
        """Return a candidate dict or None if no setup."""

    # -- helpers ----------------------------------------------------------------

    def make_candidate(
        self,
        features: dict,
        total: float,
        components: dict,
        weights: dict,
        trade_plan: dict,
        why: list[str],
        risks: list[str],
    ) -> dict:
        """Standard candidate shape with factor contribution tracing."""
        contributions = {
            k: round(components[k] * weights.get(k, 0), 2) for k in components
        }
        snap = features["snapshot"]
        b = snap.get("beta")
        score = {
            "total": round(total, 2),
            "grade": _grade(total),
            "components": {k: round(v, 1) for k, v in components.items()},
            "weights": weights,
            "factor_contributions": contributions,
        }

        # RankingService.rank_candidates sorts on `confidence` -- every
        # candidate needs it, not just momentum/value (which compute their
        # own via the same helper before building their dict by hand).
        from ..scoring.recommender import confidence_score

        confidence = confidence_score(score, snap, trade_plan)

        return {
            "symbol": features["symbol"],
            "industry": features.get("industry", ""),
            "status": "candidate",
            "strategy": self.name,
            "strategy_label": self.label,
            "horizon": self.horizon,
            "score": score,
            "confidence": confidence,
            "trade_plan": trade_plan,
            "explanation": {
                "why_selected": why,
                "possible_risks": risks,
                "invalidation_level": trade_plan.get("stop_loss"),
            },
            "risk_metrics": {
                "atr_pct": round(snap["atr_pct"], 2),
                "beta": round(b, 2) if b == b and b is not None else None,
                "volatility_ann_pct": round(snap["volatility_ann"], 1),
                "adtv_crore": round(snap["adtv_crore"], 1),
            },
        }


STRATEGY_REGISTRY: dict[str, type] = {}


def register(cls: type) -> type:
    STRATEGY_REGISTRY[cls.name] = cls
    return cls


def _evidence_enables(name: str, cfg: Config) -> bool:
    """Plan 11 review remediation step 33 (remedy a'): enablement stays OUT
    of config entirely -- read from the validation artifact instead, which
    lives outside `cfg.as_dict()` and so never moves `config_fingerprint`.
    A strategy this config-disabled counts as enabled anyway only if
    `auto_validate.auto_enable` is on, it's in `auto_validate.strategies`,
    and its own artifact is passing/fresh/config-hash-matched
    (`validation.py::should_auto_enable` — the same four-condition gate,
    reused rather than re-implemented)."""
    sconf = cfg.get("strategies")
    av = sconf.get("auto_validate") if sconf else None
    if av is None or not bool(av.auto_enable) or name not in list(av.strategies):
        return False
    from ..validation import should_auto_enable, validation_path

    path = validation_path(cfg, name)
    if not path.exists():
        return False
    try:
        import json

        artifact = json.loads(path.read_text())
    except Exception:
        return False
    enabled, _reason = should_auto_enable(artifact, cfg)
    return enabled


def build_strategies(cfg: Config) -> dict[str, Strategy]:
    """Instantiate strategies enabled in config -- OR evidence-enabled via
    `_evidence_enables` when config disables them but `auto_validate.
    auto_enable` says the holdout gate has passed (step 33's remedy a')."""
    # importing registers them
    from . import (
        breakout,
        compounder,
        intraday,
        mean_reversion,  # noqa: F401
        momentum,
        swing,
        trend_following,
        value,
        value_momentum,
    )

    out = {}
    sconf = cfg.get("strategies")
    for name, cls in sorted(STRATEGY_REGISTRY.items()):
        entry = sconf.get(name) if sconf else None
        if entry is not None and not bool(entry.enabled):
            if not _evidence_enables(name, cfg):
                continue
        out[name] = cls(cfg)
    return out
