"""Trend-following strategy — ride established trends with wide ATR stops."""
from __future__ import annotations

import math

import pandas as pd

from ..indicators.engine import ema, relative_strength
from .base import Strategy, register


@register
class TrendFollowingStrategy(Strategy):
    name = "trend_following"
    label = "Trend following (position trade)"
    horizon = "40-60 sessions, 10-18% target"
    required_features = frozenset({"price_history", "snapshot",
                                   "momentum_indicators", "relative_strength",
                                   "liquidity"})
    trend_regimes = frozenset({"Strong Bull", "Bull"})

    def evaluate(self, features: dict, ctx) -> dict | None:
        df, snap = features["price_history"], features["snapshot"]
        c = snap["close"]
        m = features["momentum_indicators"]
        if not (c > snap["ema50"] > snap["ema200"]) or m["adx"] < 25:
            return None
        rs126 = relative_strength(df["close"], ctx.benchmark["close"], 126)
        if rs126 != rs126 or rs126 <= 0:
            return None
        # 50 EMA must be rising for at least a month
        e50 = ema(df["close"], 50)
        if len(e50) < 22 or e50.iloc[-1] <= e50.iloc[-22]:
            return None

        components = {
            "trend_strength": min(m["adx"] / 40, 1.0) * 100,
            "persistence": min(rs126 / 15, 1.0) * 100,
            "structure": 100.0 if c > snap["ema20"] else 70.0,
            "volatility_sanity": max(0.0, 100 - snap["atr_pct"] * 22),
        }
        weights = {"trend_strength": 0.3, "persistence": 0.3,
                   "structure": 0.2, "volatility_sanity": 0.2}
        total = sum(components[k] * weights[k] for k in components)

        entry = c
        stop = max(snap["ema50"] * 0.98, entry - 3 * snap["atr"])
        risk_pct = (entry - stop) / entry * 100
        raw_upside = snap["atr"] * math.sqrt(50) / entry * 100
        if raw_upside < 10.0:           # not enough drift for the horizon: skip
            return None
        upside = min(raw_upside, 18.0)
        if risk_pct <= 0 or upside / risk_pct < 1.5:
            return None
        from ..scoring.plan import assemble_plan
        plan = assemble_plan(
            df, current_price=c, stop=stop, raw_upside=raw_upside,
            band_min=10.0, band_max=18.0, hold_min=40, hold_max=60,
            buy_zone=(entry * 0.99, entry * 1.015), entry=entry,
            entry_type="scale in over 1-3 sessions",
            extra={"trail_rule":
                   "after Target 1, trail stop to the rising 50 EMA"})
        why = [f"ADX {m['adx']:.0f} established trend, 50 EMA rising for a month",
               f"outperforming Nifty by {rs126:.1f}% over 126 sessions"]
        risks = ["wide stop by design — smaller size for the same risk budget",
                 "trend trades give back profit at turns; the trail rule is "
                 "the exit, not a prediction"]
        return self.make_candidate(features, total, components, weights,
                                   plan, why, risks)
