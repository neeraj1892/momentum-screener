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
    rows caused by NaN aggregation (e.g. a df with gaps)."""
    rule = _RULES[timeframe]
    return df.resample(rule).agg(_AGG).dropna(how="any")
