"""Mean-reversion strategy — oversold snap-backs in structurally healthy stocks."""
from __future__ import annotations

import pandas as pd

from ..indicators.engine import ema, rsi
from .base import Strategy, register


@register
class MeanReversionStrategy(Strategy):
    name = "mean_reversion"
    label = "Mean reversion (oversold bounce)"
    horizon = "3-10 sessions, 2-5% target"
    required_features = frozenset({"price_history", "snapshot",
                                   "momentum_indicators", "liquidity"})
    trend_regimes = frozenset({"Bull", "Sideways", "Correction"})

    def evaluate(self, features: dict, ctx) -> dict | None:
        df, snap = features["price_history"], features["snapshot"]
        close = df["close"]
        c = snap["close"]
        if c <= snap["ema200"]:                 # long-term structure intact only
            return None
        rsi2 = float(rsi(close, 2).iloc[-1])
        if rsi2 > 5.0 or snap["atr_pct"] > 3.5:
            return None
        e5 = float(ema(close, 5).iloc[-1])
        dist_e20 = (snap["ema20"] / c - 1) * 100   # how far below the mean

        components = {
            "oversold_depth": max(0.0, (5.0 - rsi2) / 5.0 * 100),
            "structure": 100.0 if c > snap["ema200"] * 1.05 else 70.0,
            "reversion_room": min(max(dist_e20, 0) / 4.0, 1.0) * 100,
            "volatility_sanity": max(0.0, 100 - snap["atr_pct"] * 20),
        }
        weights = {"oversold_depth": 0.35, "structure": 0.25,
                   "reversion_room": 0.25, "volatility_sanity": 0.15}
        total = sum(components[k] * weights[k] for k in components)

        entry = c
        stop = entry - 1.5 * snap["atr"]
        risk_pct = (entry - stop) / entry * 100
        raw_upside = (max(e5, entry) / entry - 1) * 100
        if raw_upside < 2.0:            # no room to revert: skip, don't inflate
            return None
        upside = min(raw_upside, 5.0)
        if upside / risk_pct < 1.2:
            return None
        from ..scoring.plan import assemble_plan
        plan = assemble_plan(
            df, current_price=c, stop=stop, raw_upside=raw_upside,
            band_min=2.0, band_max=5.0, hold_min=3, hold_max=10,
            buy_zone=(entry * 0.99, entry * 1.005), entry=entry,
            entry_type="market-on-open")
        why = [f"RSI(2) {rsi2:.1f} — selling exhausted above rising 200 EMA",
               f"{dist_e20:.1f}% below 20 EMA — room to revert"]
        risks = ["mean reversion fails hard in fresh downtrends — "
                 "exit immediately on a close below stop",
                 "short holding period: do not let a bounce trade become "
                 "an investment"]
        return self.make_candidate(features, total, components, weights,
                                   plan, why, risks)
