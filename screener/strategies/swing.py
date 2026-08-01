"""Swing strategy — buy shallow pullbacks to the 20 EMA in strong trends."""
from __future__ import annotations

import pandas as pd

from ..indicators.engine import ema
from .base import Strategy, register


@register
class SwingStrategy(Strategy):
    name = "swing"
    label = "Swing (pullback to 20 EMA)"
    horizon = "5-15 sessions, 3-7% target"
    required_features = frozenset({"price_history", "snapshot",
                                   "momentum_indicators", "liquidity"})
    trend_regimes = frozenset({"Strong Bull", "Bull", "Sideways"})
    avoid_vol_regimes = frozenset({"High Volatility"})

    def evaluate(self, features: dict, ctx) -> dict | None:
        df, snap = features["price_history"], features["snapshot"]
        c = snap["close"]
        if not (c > snap["ema50"] > snap["ema200"]):
            return None

        high20 = float(df["high"].tail(20).max())
        pullback_pct = (1 - c / high20) * 100
        touched_e20 = bool((df["low"].tail(3) <= ema(df["close"], 20).tail(3) * 1.01).any())
        resuming = c > float(df["close"].iloc[-2])
        if not (2.0 <= pullback_pct <= 8.0 and touched_e20 and resuming):
            return None

        m = features["momentum_indicators"]
        rs = features["relative_strength"].get("rs_63d")
        components = {
            "trend_quality": min(m["adx"] / 30, 1.0) * 100,
            "pullback_depth": 100.0 if 3 <= pullback_pct <= 6 else 70.0,
            "resumption": 100.0 if m["macd_bullish"] else 60.0,
            "relative_strength": min(max((rs or 0) * 5 + 60, 0), 100),
        }
        weights = {"trend_quality": 0.3, "pullback_depth": 0.25,
                   "resumption": 0.25, "relative_strength": 0.2}
        total = sum(components[k] * weights[k] for k in components)

        entry = c
        swing_low = float(df["low"].tail(5).min())
        stop = max(swing_low * 0.995, entry - 1.5 * snap["atr"])
        risk_pct = (entry - stop) / entry * 100
        raw_upside = (high20 / entry - 1) * 100 + 2.0
        if raw_upside < 3.0:            # no room to the prior high: skip
            return None
        upside = min(raw_upside, 7.0)
        if risk_pct <= 0 or upside / risk_pct < 1.5:
            return None
        from ..scoring.plan import assemble_plan
        plan = assemble_plan(
            df, current_price=c, stop=stop, raw_upside=raw_upside,
            band_min=3.0, band_max=7.0, hold_min=5, hold_max=15,
            buy_zone=(entry * 0.995, entry * 1.01), entry=entry,
            entry_type="buy on strength above previous close",
            extra={"target_1": round(high20, 2)})
        why = [f"{pullback_pct:.1f}% pullback to 20 EMA inside an uptrend",
               "pullback low held, price resuming higher"]
        risks = ["a close below the swing low breaks the setup",
                 "avoid holding through scheduled results within the window"]
        return self.make_candidate(features, total, components, weights,
                                   plan, why, risks)
