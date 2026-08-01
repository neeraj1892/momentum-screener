"""Breakout strategy — tight bases near 52-week highs, bought on strength."""
from __future__ import annotations

import pandas as pd

from ..filters.patterns import breakout_zone, tight_base, volatility_contraction
from .base import Strategy, register


@register
class BreakoutStrategy(Strategy):
    name = "breakout"
    label = "Base breakout (52w-high zone)"
    horizon = "10-30 sessions, 5-10% target"
    required_features = frozenset({"price_history", "snapshot",
                                   "momentum_indicators", "patterns",
                                   "liquidity"})
    trend_regimes = frozenset({"Strong Bull", "Bull"})
    avoid_vol_regimes = frozenset({"High Volatility"})

    def evaluate(self, features: dict, ctx) -> dict | None:
        df, snap = features["price_history"], features["snapshot"]
        if not features["ema_alignment"]["aligned"]:
            return None

        tight, tight_detail = tight_base(df, self.cfg)
        vcp, vcp_detail = volatility_contraction(df, self.cfg)
        zone, zone_detail = breakout_zone(df, snap, self.cfg)
        if not zone or not (tight or vcp):
            return None

        m = features["momentum_indicators"]
        components = {
            "base_quality": 100.0 if (tight and vcp) else 70.0,
            "proximity": max(0.0, 100 - snap["dist_to_52w_high_pct"] * 15),
            "volume": min(m["rel_volume"] / 1.5, 1.0) * 100,
            "trend_strength": min(m["adx"] / 35, 1.0) * 100,
        }
        weights = {"base_quality": 0.35, "proximity": 0.25,
                   "volume": 0.2, "trend_strength": 0.2}
        total = sum(components[k] * weights[k] for k in components)

        base_high = float(df["high"].tail(int(self.cfg.patterns.base_lookback)).max())
        base_low = float(df["low"].tail(int(self.cfg.patterns.base_lookback)).min())
        entry = base_high * 1.002               # buy-stop above the base
        stop = max(base_low * 0.99, entry - 2 * snap["atr"])
        risk_pct = (entry - stop) / entry * 100
        raw_upside = 1.5 * snap["atr_pct"] * 3
        if raw_upside < 5.0:            # structure can't reach the band: skip
            return None
        upside = min(raw_upside, 10.0)
        if risk_pct <= 0 or upside / risk_pct < 1.5:
            return None
        from ..scoring.plan import assemble_plan
        plan = assemble_plan(
            df, current_price=snap["close"], stop=stop, raw_upside=raw_upside,
            band_min=5.0, band_max=10.0, hold_min=10, hold_max=30,
            buy_zone=(base_high, entry * 1.01), entry=entry,
            entry_type="buy-stop above base high")
        why = [f"constructive base: {tight_detail}" if tight else
               f"volatility contraction: {vcp_detail}",
               f"breakout zone: {zone_detail}",
               f"relative volume {m['rel_volume']:.2f}x"]
        risks = ["failed breakouts reverse quickly — honor the stop",
                 "do not chase if price gaps far above the trigger"]
        return self.make_candidate(features, total, components, weights,
                                   plan, why, risks)
