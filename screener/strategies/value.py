"""Value strategy — quality at a discount, for weak-market regimes."""

from __future__ import annotations

from ..scoring.value import build_value_trade_plan, value_score, value_vetoes
from .base import Strategy, register


@register
class ValueStrategy(Strategy):
    name = "value"
    label = "Quality value (mean reversion to fair value)"
    horizon = "45-90 sessions, 8-15% target"
    required_features = frozenset(
        {"price_history", "snapshot", "fundamental_quality", "valuation", "liquidity"}
    )
    trend_regimes = frozenset({"Sideways", "Correction", "Bear"})

    def evaluate(self, features: dict, ctx) -> dict | None:
        sym = features["symbol"]
        df = features["price_history"]
        snap = features["snapshot"]
        cfg = self.cfg

        from ..data.universe import passes_tradability

        ok, reason = passes_tradability(
            df,
            float(cfg.universe.min_price),
            float(cfg.universe.min_adtv_crore),
            int(cfg.universe.max_circuit_days),
        )
        if not ok:
            return {
                "symbol": sym,
                "status": "rejected",
                "stage": "tradability",
                "reasons": [reason],
            }

        fund = features.get("fundamentals_raw", {})

        from ..scoring.value import (
            value_vetoes,
            value_score,
            build_value_trade_plan,
            build_value_explanation,
        )

        vetoes = value_vetoes(df, snap, fund, cfg, industry=features.get("industry", ""))
        if vetoes:
            return {
                "symbol": sym,
                "status": "rejected",
                "stage": "value_veto",
                "reasons": vetoes,
            }

        score = value_score(df, snap, fund, features.get("industry", ""), cfg)
        plan = build_value_trade_plan(df, snap, cfg)
        if plan["reward_risk"] < float(cfg.value.min_rr_ratio):
            return {
                "symbol": sym,
                "status": "rejected",
                "stage": "risk_reward",
                "reasons": [
                    f"reward/risk {plan['reward_risk']:.2f} below "
                    f"{float(cfg.value.min_rr_ratio):.1f}"
                ],
            }
        if plan.get("upside_below_band"):
            return {
                "symbol": sym,
                "status": "rejected",
                "stage": "risk_reward",
                "reasons": [
                    f"structural upside {plan['expected_upside_pct']}% "
                    f"below the {float(cfg.value.min_upside_pct):.0f}% "
                    "band — not inflated to pass"
                ],
            }

        from ..scoring.recommender import confidence_score

        conf = confidence_score(score, snap, plan)
        explanation = build_value_explanation(
            sym, features.get("name", ""), score, snap, plan
        )

        from ..pipeline import _risk_metrics

        return {
            "symbol": sym,
            "name": features.get("name", ""),
            "industry": features.get("industry", ""),
            "status": "candidate",
            "mode": "value",
            "strategy": self.name,
            "horizon": self.horizon,
            "score": score,
            "confidence": conf,
            "snapshot": snap,
            "trade_plan": plan,
            "explanation": explanation,
            "risk_metrics": _risk_metrics(snap),
        }
