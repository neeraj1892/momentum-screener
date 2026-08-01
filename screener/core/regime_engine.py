"""MarketRegimeEngine — 7-class market classification.

Trend regimes:  Strong Bull, Bull, Sideways, Correction, Bear
Volatility overlay:  High Volatility, Normal, Low Volatility

Deterministic decision tree over the benchmark's EMA structure, 63-day
return, drawdown from the 63-day high, and 21-day annualized volatility.
Breadth (share of universe above 200 EMA) can downgrade the trend regime
one notch, never upgrade it. Each strategy declares which trend regimes it
trades in and which volatility overlays it must avoid.

Note: the legacy `screener.regime.assess_regime` (bull/caution/bear ->
momentum/value mode for `scan`) is retained for backwards compatibility;
this engine powers the strategy platform.

`classify()` also returns confidence / transition_probability /
expected_persistence, derived from the same breadth and volatility evidence
above, for `MarketRegimeIntelligence` (the strategy-orchestration path) to
consume rather than maintaining its own separate heuristic tree.
"""

from __future__ import annotations

import math

import pandas as pd

from ..indicators.engine import ema

TREND_REGIMES = ["Strong Bull", "Bull", "Sideways", "Correction", "Bear"]
_DOWNGRADE = {
    "Strong Bull": "Bull",
    "Bull": "Sideways",
    "Sideways": "Correction",
    "Correction": "Bear",
    "Bear": "Bear",
}


class MarketRegimeEngine:
    def __init__(self, cfg):
        self.cfg = cfg

    def classify(
        self, benchmark: pd.DataFrame, breadth_pct: float | None = None
    ) -> dict:
        p = self.cfg.regime_engine
        close = benchmark["close"]
        c = float(close.iloc[-1])
        e50 = float(ema(close, 50).iloc[-1])
        e200 = float(ema(close, 200).iloc[-1])
        ext200 = (c / e200 - 1) * 100
        ret63 = (
            float((close.iloc[-1] / close.iloc[-64] - 1) * 100)
            if len(close) > 64
            else 0.0
        )
        high63 = float(close.tail(63).max())
        dd63 = (1 - c / high63) * 100

        notes = [
            f"close {ext200:+.1f}% vs 200 EMA",
            f"63-session return {ret63:+.1f}%",
            f"drawdown from 63-session high {dd63:.1f}%",
        ]

        # --- trend regime (ordered decision tree) -------------------------
        if c > e200 and e50 > e200:
            if ext200 >= float(p.strong_bull_ext_pct) and ret63 >= float(
                p.strong_bull_ret63_pct
            ):
                trend = "Strong Bull"
            elif dd63 >= float(p.correction_dd_pct) and c < e50:
                trend = "Correction"
            elif abs(ret63) < float(p.sideways_ret63_pct):
                trend = "Sideways"
            else:
                trend = "Bull"
        elif c < e200 and e50 < e200:
            trend = "Bear"
        else:
            trend = "Correction"  # mixed EMA structure

        downgraded = False
        if breadth_pct is not None:
            notes.append(f"breadth {breadth_pct:.0f}% above 200 EMA")
            if breadth_pct < float(self.cfg.regime.breadth_downgrade_pct):
                old = trend
                trend = _DOWNGRADE[trend]
                if trend != old:
                    notes.append(f"weak breadth downgraded {old} -> {trend}")
                    downgraded = True

        # --- volatility overlay -------------------------------------------
        rets = close.pct_change().tail(21)
        ann_vol = (
            float(rets.std(ddof=1) * math.sqrt(252) * 100) if len(rets) > 2 else 0.0
        )
        if ann_vol >= float(p.high_vol_ann_pct):
            vol = "High Volatility"
        elif ann_vol <= float(p.low_vol_ann_pct):
            vol = "Low Volatility"
        else:
            vol = "Normal"
        notes.append(f"benchmark 21-session vol {ann_vol:.1f}% annualized")

        # --- confidence / transition / persistence -------------------------
        # Derived from the same evidence above (no separate heuristic tree):
        # a weak-breadth downgrade or high volatility both mean the trend
        # call is less clean and more likely to flip soon.
        confidence = 0.85
        if downgraded:
            confidence -= 0.15
        if vol == "High Volatility":
            confidence -= 0.15
        confidence = round(max(0.3, min(0.95, confidence)), 2)

        transition_probability = 0.2
        if vol == "High Volatility":
            transition_probability += 0.3
        if downgraded:
            transition_probability += 0.2
        if vol == "Low Volatility":
            transition_probability -= 0.1
        transition_probability = round(max(0.05, min(0.9, transition_probability)), 2)

        expected_persistence = round(30 * (1 - transition_probability))

        return {
            "trend_regime": trend,
            "vol_regime": vol,
            "label": f"{trend} / {vol}",
            "benchmark_close": round(c, 1),
            "ema50": round(e50, 1),
            "ema200": round(e200, 1),
            "ret63_pct": round(ret63, 2),
            "ann_vol_pct": round(ann_vol, 1),
            "breadth_pct": round(breadth_pct, 1) if breadth_pct is not None else None,
            "confidence": confidence,
            "transition_probability": transition_probability,
            "expected_persistence": expected_persistence,
            "notes": notes,
        }
