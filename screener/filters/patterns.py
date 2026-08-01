"""Constructive base / breakout pattern detection.

Pragmatic, deterministic detectors for the setups the strategy favours:
tight consolidation (flat base / rectangle), volatility contraction (VCP),
and 52-week-high breakout zones. Each detector returns (found, detail).
"""
from __future__ import annotations

import pandas as pd

from ..indicators.engine import atr


def tight_base(df: pd.DataFrame, cfg) -> tuple[bool, str]:
    """Flat base / rectangle: narrow high-low range over the base window."""
    lookback = int(cfg.patterns.base_lookback)
    seg = df.tail(lookback)
    rng = (seg["high"].max() / seg["low"].min() - 1) * 100
    ok = rng <= float(cfg.patterns.tight_base_range_pct)
    return ok, f"{lookback}-session range {rng:.1f}%"


def volatility_contraction(df: pd.DataFrame, cfg) -> tuple[bool, str]:
    """VCP-style: recent ATR meaningfully below ATR one base-length ago."""
    period = int(cfg.volatility.atr_period)
    lookback = int(cfg.patterns.base_lookback)
    atr_s = atr(df, period)
    if len(atr_s) < lookback + period:
        return False, "insufficient history"
    recent, prior = float(atr_s.iloc[-1]), float(atr_s.iloc[-lookback])
    if not prior:
        return False, "flat ATR"
    ratio = recent / prior
    ok = ratio <= float(cfg.patterns.vcp_contraction_ratio)
    return ok, f"ATR contraction ratio {ratio:.2f}"


def breakout_zone(df: pd.DataFrame, snapshot: dict, cfg) -> tuple[bool, str]:
    """Within a small distance of the 52-week high = stage-2 breakout zone."""
    dist = snapshot["dist_to_52w_high_pct"]
    ok = dist <= float(cfg.patterns.breakout_proximity_pct)
    return ok, f"{dist:.1f}% below 52w high"


# NOTE (institutional review §15): the unweighted "pattern bonus" and the
# bull-flag detector were removed — they were computed and displayed but
# never entered any score. The three detectors above remain because the
# Breakout strategy consumes them directly.
