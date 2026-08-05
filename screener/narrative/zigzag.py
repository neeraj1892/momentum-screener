"""%-threshold zigzag pivot detector.

Distinct from filters/trend.py's swing_points (close-only, fixed-order, no
threshold — known noisy per the stage.py fix in commit 3e5410a). This walks
high/low bars and only confirms a pivot once price reverses pct_threshold %
from the running extreme, so a single noisy bar can't flip it.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd


@dataclass
class Pivot:
    date: pd.Timestamp
    price: float
    kind: str  # "high" | "low"


def find_zigzag(df: pd.DataFrame, pct_threshold: float) -> list[Pivot]:
    if len(df) < 2:
        return []

    highs, lows, dates = df["high"], df["low"], df.index
    direction: str | None = None  # "up" | "down", once seeded
    anchor_price = float(df["close"].iloc[0])
    anchor_date = dates[0]
    extreme_price = anchor_price
    extreme_date = anchor_date
    pivots: list[Pivot] = []

    for i in range(1, len(df)):
        hi, lo, d = float(highs.iloc[i]), float(lows.iloc[i]), dates[i]

        if direction is None:
            if hi >= anchor_price * (1 + pct_threshold / 100):
                direction = "up"
                extreme_price, extreme_date = hi, d
            elif lo <= anchor_price * (1 - pct_threshold / 100):
                direction = "down"
                extreme_price, extreme_date = lo, d
            continue

        if direction == "up":
            if hi > extreme_price:
                extreme_price, extreme_date = hi, d
            elif lo <= extreme_price * (1 - pct_threshold / 100):
                pivots.append(Pivot(extreme_date, extreme_price, "high"))
                direction = "down"
                extreme_price, extreme_date = lo, d
        else:
            if lo < extreme_price:
                extreme_price, extreme_date = lo, d
            elif hi >= extreme_price * (1 + pct_threshold / 100):
                pivots.append(Pivot(extreme_date, extreme_price, "low"))
                direction = "up"
                extreme_price, extreme_date = hi, d

    # the running (unconfirmed) extreme becomes the final, still-open pivot
    if direction is not None:
        pivots.append(
            Pivot(extreme_date, extreme_price, "high" if direction == "up" else "low")
        )
    return pivots


def last_swing_low(df: pd.DataFrame, pct_threshold: float) -> float | None:
    """Most recent zigzag low pivot (confirmed, or the still-open running
    low) — structure-based stop placement (plan 11 step 21), used instead
    of a flat tail(N).min() of closes. None if too little history has
    formed a pivot yet, so callers should keep their own fallback."""
    lows = [p.price for p in find_zigzag(df, pct_threshold) if p.kind == "low"]
    return lows[-1] if lows else None
