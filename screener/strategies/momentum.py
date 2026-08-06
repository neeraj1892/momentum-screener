"""Momentum strategy — wraps the proven positional momentum engine."""

from __future__ import annotations

from ..filters.risk import risk_vetoes
from ..scoring.recommender import build_trade_plan
from ..scoring.scorer import composite_score
from .base import Strategy, register


@register
class MomentumStrategy(Strategy):
    name = "momentum"
    label = "Momentum (positional)"
    horizon = "20-30 sessions, 5-10% target"
    required_features = frozenset(
        {
            "price_history",
            "snapshot",
            "momentum_indicators",
            "relative_strength",
            "liquidity",
        }
    )
    optional_features = frozenset(
        {"fundamental_quality", "sector_strength", "delivery_pct"}
    )
    trend_regimes = frozenset({"Strong Bull", "Bull"})
    avoid_vol_regimes = frozenset({"High Volatility"})

    def evaluate(self, features: dict, ctx) -> dict | None:
        sym = features["symbol"]
        df = features["price_history"]
        snap = features["snapshot"]
        cfg = self.cfg

        # 1. Tradability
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

        # 2. Trend Gate
        aligned = features["ema_alignment"]["aligned"]
        align_fails = features["ema_alignment"]["failures"]
        if cfg.trend.require_ema_alignment and not aligned:
            return {
                "symbol": sym,
                "status": "rejected",
                "stage": "trend_gate",
                "reasons": align_fails,
            }

        # 3. Risk Vetoes
        from ..filters.risk import risk_vetoes

        vetoes = risk_vetoes(df, snap, cfg, shareholding_row=features.get("shareholding"))
        if vetoes:
            return {
                "symbol": sym,
                "status": "rejected",
                "stage": "risk_veto",
                "reasons": vetoes,
            }

        # 4. Scoring
        fund = features.get("fundamentals_raw", {})
        from ..scoring.scorer import composite_score

        delivery = features.get("delivery_pct")
        score = composite_score(
            df,
            snap,
            fund,
            features.get("industry", ""),
            cfg,
            features.get("sector_strength"),
            getattr(ctx, "universe_rs_values", None),
            delivery["pct"] if delivery else None,
            delivery.get("trend") if delivery else None,
        )

        # 5. Trade Plan
        from ..scoring.recommender import build_trade_plan

        plan = build_trade_plan(df, snap, cfg)
        if plan["reward_risk"] < float(cfg.risk.min_rr_ratio):
            return {
                "symbol": sym,
                "status": "rejected",
                "stage": "risk_reward",
                "reasons": [
                    f"reward/risk {plan['reward_risk']:.2f} below "
                    f"{float(cfg.risk.min_rr_ratio):.1f}"
                ],
            }
        if plan.get("upside_below_band"):
            return {
                "symbol": sym,
                "status": "rejected",
                "stage": "risk_reward",
                "reasons": [
                    f"structural upside {plan['expected_upside_pct']}% "
                    f"below the {float(cfg.targets.min_upside_pct):.0f}% "
                    "target band — not inflated to pass"
                ],
            }

        # 6. Candidate
        from ..scoring.recommender import confidence_score, build_explanation

        conf = confidence_score(score, snap, plan)
        explanation = build_explanation(
            sym, features.get("name", ""), score, snap, plan, []
        )
        explanation["mode"] = "momentum"

        from ..pipeline import _risk_metrics

        return {
            "symbol": sym,
            "name": features.get("name", ""),
            "industry": features.get("industry", ""),
            "status": "candidate",
            "mode": "momentum",
            "strategy": self.name,
            "horizon": self.horizon,
            "score": score,
            "confidence": conf,
            "snapshot": snap,
            "trade_plan": plan,
            "explanation": explanation,
            "risk_metrics": _risk_metrics(snap),
        }
