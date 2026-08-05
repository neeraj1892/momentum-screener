"""Daily -> weekly/monthly OHLCV resampling. Pure pandas, no new dependency.

No weekly/monthly bar-fetching exists in this codebase (only daily bars are
ever fetched, see plans/06 Phase 0) — this derives them locally from cached
daily bars instead of adding a new provider interval.
"""

from __future__ import annotations

import pandas as pd

_RULES = {"weekly": "W-FRI", "monthly": "ME"}
_AGG = {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}


def resample_ohlcv(df: pd.DataFrame, timeframe: str) -> pd.DataFrame:
    """timeframe: 'weekly' or 'monthly'. Drops any trailing incomplete-looking
    rows caused by NaN aggregation (e.g. a df with gaps), AND the trailing
    bin itself if the period isn't actually closed yet — pandas labels a
    bin by its period end (e.g. this week's Friday) even when the daily
    data only reaches mid-week, which would otherwise flip the weekly/
    monthly stage read mid-period on a bar that isn't finished forming."""
    rule = _RULES[timeframe]
    out = df.resample(rule).agg(_AGG).dropna(how="any")
    if len(out) and len(df) and df.index[-1] < out.index[-1]:
        out = out.iloc[:-1]
    return out
