"""Value + Momentum — the hard intersection: a fundamentally cheap/quality stock
that is ALSO in a confirmed uptrend. The Buffett/Jhunjhunwala sweet spot — a sound
business the market is already rewarding. Rare by design: a name must clear BOTH the
value gates AND the trend gate, so expect few picks.

Ships enabled by explicit user request but UNVALIDATED: like `value`, it depends on
fundamentals that have no free point-in-time history, so it cannot be run through the
holdout backtest. Its picks are a judgment funnel, not a validated signal — the
dashboard flags it UNVALIDATED. Disable it if you want only backtested strategies.
"""

from __future__ import annotations

from ..core.utils import grade as _grade
from .base import Strategy, register


@register
class ValueMomentumStrategy(Strategy):
    name = "value_momentum"
    label = "Value + Momentum (cheap/quality AND trending)"
    horizon = "30-90 sessions, 8-15% target"
    required_features = frozenset(
        {
            "price_history",
            "snapshot",
            "momentum_indicators",
            "relative_strength",
            "fundamental_quality",
            "valuation",
            "liquidity",
        }
    )
    optional_features = frozenset(
        {"sector_strength", "delivery_pct", "earnings_growth"}
    )
    # cheap-and-trending is worth owning across bull AND sideways markets
    trend_regimes = frozenset({"Strong Bull", "Bull", "Sideways"})
    avoid_vol_regimes = frozenset({"High Volatility"})

    # 50/50 blend of the value and momentum composite scores; adjust here.
    VALUE_WEIGHT = 0.5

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

        industry = features.get("industry", "")
        fund = features.get("fundamentals_raw", {})

        # --- VALUE gate: a genuine quality/value buy, not junk and not overvalued ---
        from ..scoring.value import value_score, value_vetoes

        vvetoes = value_vetoes(df, snap, fund, cfg, industry=industry)
        if vvetoes:
            return {
                "symbol": sym,
                "status": "rejected",
                "stage": "value_veto",
                "reasons": vvetoes,
            }

        # --- TREND gate: must be in a confirmed uptrend ---
        aligned = features["ema_alignment"]["aligned"]
        align_fails = features["ema_alignment"]["failures"]
        if not aligned:
            return {
                "symbol": sym,
                "status": "rejected",
                "stage": "trend_gate",
                "reasons": [
                    "a value buy, but not in an uptrend: " + "; ".join(align_fails)
                ],
            }

        # --- RISK vetoes ---
        from ..filters.risk import risk_vetoes

        rvetoes = risk_vetoes(
            df, snap, cfg, shareholding_row=features.get("shareholding")
        )
        if rvetoes:
            return {
                "symbol": sym,
                "status": "rejected",
                "stage": "risk_veto",
                "reasons": rvetoes,
            }

        # --- SCORES: blend value + momentum (both return {total, grade, components}) ---
        from ..scoring.scorer import composite_score

        vscore = value_score(df, snap, fund, industry, cfg)
        delivery = features.get("delivery_pct")
        mscore = composite_score(
            df,
            snap,
            fund,
            industry,
            cfg,
            features.get("sector_strength"),
            getattr(ctx, "universe_rs_values", None),
            delivery["pct"] if delivery else None,
            delivery.get("trend") if delivery else None,
        )
        w = self.VALUE_WEIGHT
        blended = w * float(vscore["total"]) + (1 - w) * float(mscore["total"])
        score = {
            "total": round(blended, 2),
            "grade": _grade(blended),
            "components": {"value": vscore["total"], "momentum": mscore["total"]},
            "weights": {"value": round(w, 2), "momentum": round(1 - w, 2)},
        }

        # --- TRADE PLAN: ride the trend (momentum plan) ---
        from ..scoring.recommender import (
            build_explanation,
            build_trade_plan,
            confidence_score,
        )

        plan = build_trade_plan(df, snap, cfg)
        if plan["reward_risk"] < float(cfg.risk.min_rr_ratio):
            return {
                "symbol": sym,
                "status": "rejected",
                "stage": "risk_reward",
                "reasons": [
                    f"reward/risk {plan['reward_risk']:.2f} below {float(cfg.risk.min_rr_ratio):.1f}"
                ],
            }

        # confidence/explanation are momentum-shaped — feed them the momentum score,
        # then surface the value dimension explicitly.
        conf = confidence_score(mscore, snap, plan)
        explanation = build_explanation(
            sym, features.get("name", ""), mscore, snap, plan, []
        )
        explanation["mode"] = "value_momentum"
        explanation.setdefault("why_selected", []).insert(
            0,
            f"cheap/quality AND trending — clears both the value gates and the uptrend "
            f"gate (value {vscore['total']}, momentum {mscore['total']})",
        )

        from ..pipeline import _risk_metrics

        return {
            "symbol": sym,
            "name": features.get("name", ""),
            "industry": industry,
            "status": "candidate",
            "mode": "value_momentum",
            "strategy": self.name,
            "horizon": self.horizon,
            "score": score,
            "confidence": conf,
            "snapshot": snap,
            "trade_plan": plan,
            "explanation": explanation,
            "risk_metrics": _risk_metrics(snap),
        }
