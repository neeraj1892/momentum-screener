"""Swing strategy — buy the reclaim of the 20-EMA after a shallow,
ATR-normalized pullback in an established uptrend.

Rewritten (plan 11 step 23) after the strategy-agnostic validation harness
landed (`screener/validation.py`):
- pullback depth is now ATR-normalized (a multiple of the stock's own
  ATR%), not a fixed 2-8% price band — a 3% pullback is shallow on a
  4%-ATR stock and deep on a 1%-ATR one;
- the reclaim confirmation reuses `filters/patterns.py::pullback_reclaim`
  (a genuine 20-EMA touch-then-reclaim), not "one up-close";
- `relative_strength` is now a declared dependency (it was used without
  being declared, which broke the provider-capability gating pattern);
- thresholds are config-driven (`config.yaml` -> `strategies.swing`);
- the target is a measured move (the size of the swing's own most recent
  impulse leg, projected forward), not a "+2.0" fudge factor.

UNVALIDATED — see `screener validate-strategy swing`. Stays disabled in
config.yaml regardless of that command's outcome; a human decides.
"""
from __future__ import annotations

from ..filters.patterns import pullback_reclaim
from .base import Strategy, register


@register
class SwingStrategy(Strategy):
    name = "swing"
    label = "Swing (pullback to 20 EMA)"
    horizon = "5-15 sessions, 3-7% target"
    required_features = frozenset({"price_history", "snapshot",
                                   "momentum_indicators", "relative_strength",
                                   "liquidity"})
    trend_regimes = frozenset({"Strong Bull", "Bull", "Sideways"})
    avoid_vol_regimes = frozenset({"High Volatility"})

    def _cfg(self):
        s = self.cfg.get("strategies")
        return s.swing if s and s.get("swing") else None

    def evaluate(self, features: dict, ctx) -> dict | None:
        df, snap = features["price_history"], features["snapshot"]
        c = snap["close"]
        if not (c > snap["ema50"] > snap["ema200"]):
            return None

        found, detail = pullback_reclaim(df, snap, self.cfg)
        if not found:
            return None

        sc = self._cfg()
        min_mult = float(sc.min_pullback_atr_mult) if sc and sc.get("min_pullback_atr_mult") else 0.5
        max_mult = float(sc.max_pullback_atr_mult) if sc and sc.get("max_pullback_atr_mult") else 3.0
        impulse_lookback = int(sc.impulse_lookback) if sc and sc.get("impulse_lookback") else 40

        high20 = float(df["high"].tail(20).max())
        pullback_pct = (1 - c / high20) * 100
        atr_pct = snap["atr_pct"] or 1e-9
        pullback_atr_mult = pullback_pct / atr_pct
        if not (min_mult <= pullback_atr_mult <= max_mult):
            return None

        m = features["momentum_indicators"]
        rs = features["relative_strength"].get("rs_63d")
        mid_band = (min_mult + max_mult) / 2
        components = {
            "trend_quality": min(m["adx"] / 30, 1.0) * 100,
            "pullback_depth": 100.0 if abs(pullback_atr_mult - mid_band) <= (max_mult - min_mult) / 4 else 70.0,
            "resumption": 100.0 if m["macd_bullish"] else 60.0,
            "relative_strength": min(max((rs or 0) * 5 + 60, 0), 100),
        }
        weights = {"trend_quality": 0.3, "pullback_depth": 0.25,
                   "resumption": 0.25, "relative_strength": 0.2}
        total = sum(components[k] * weights[k] for k in components)

        entry = detail["trigger"]  # == c: pullback_reclaim only fires once already reclaimed

        # Structure-based stop (plan 11 step 21): the last zigzag swing low
        # rather than a flat tail(5).min() of closes.
        from ..narrative.zigzag import last_swing_low

        nc = self.cfg.narrative if self.cfg.get("narrative") else None
        zigzag_pct = float(nc.zigzag_pct) if nc else 5.0
        pivot_low = last_swing_low(df, zigzag_pct)
        swing_low = pivot_low if pivot_low is not None else float(df["low"].tail(5).min())
        stop = max(swing_low * 0.995, entry - 1.5 * snap["atr"])
        risk_pct = (entry - stop) / entry * 100

        # Measured-move target (plan 11 step 23): the size of the swing's
        # own most recent impulse leg (base low -> the high just
        # reclaimed), projected forward — not an arbitrary fudge factor.
        base_low = float(df["low"].tail(impulse_lookback).min())
        impulse_pct = (high20 / base_low - 1) * 100 if base_low else 0.0
        raw_upside = impulse_pct
        if raw_upside < 3.0:            # no room to the measured move: skip
            return None
        upside = min(raw_upside, 7.0)
        if risk_pct <= 0 or upside / risk_pct < 1.5:
            return None

        from ..scoring.plan import assemble_plan
        plan = assemble_plan(
            df, current_price=c, stop=stop, raw_upside=raw_upside,
            band_min=3.0, band_max=7.0, hold_min=5, hold_max=15,
            buy_zone=(entry * 0.995, entry * 1.01), entry=entry,
            entry_type="buy on strength — 20-EMA reclaim confirmed",
            extra={"target_1": round(high20, 2)})
        why = [detail["description"],
               f"pullback depth {pullback_atr_mult:.2f}x ATR (band {min_mult:.1f}-{max_mult:.1f}x)"]
        risks = [detail["invalidation"],
                 "avoid holding through scheduled results within the window"]
        return self.make_candidate(features, total, components, weights,
                                   plan, why, risks)
