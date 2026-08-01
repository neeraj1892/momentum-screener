"""Data-quality gate — runs before any symbol is scored.

A corrupt or partial download must never silently become a signal
(institutional review §12: highest value-per-line addition). Checks are
deterministic and cheap; a symbol failing any check is excluded with an
explicit reason instead of being scored on garbage.
"""
from __future__ import annotations

import pandas as pd


def check_ohlcv(df: pd.DataFrame) -> list[str]:
    """Return a list of data-quality problems (empty = clean)."""
    problems: list[str] = []
    if df is None or len(df) == 0:
        return ["empty price history"]

    close = df["close"]
    if close.isna().any():
        problems.append(f"{int(close.isna().sum())} missing closes")
    if (close <= 0).any():
        problems.append("non-positive prices present")
    if (df["high"] < df["low"]).any():
        problems.append("high < low bars present")

    # Calendar gaps: consecutive index jumps beyond a long weekend + holidays.
    if len(df) > 2:
        gaps = df.index.to_series().diff().dt.days.dropna()
        max_gap = int(gaps.max())
        if max_gap > 10:
            problems.append(f"{max_gap}-day gap in price history")

    # Absurd single-bar moves (data errors, not circuits): >40% close-to-close.
    moves = close.pct_change(fill_method=None).abs()
    wild = int((moves > 0.40).sum())
    if wild:
        problems.append(f"{wild} bar(s) with >40% close-to-close move")

    # Dead tape: mostly zero volume means the series is unreliable.
    if "volume" in df.columns and len(df) >= 20:
        zero_frac = float((df["volume"].tail(60) == 0).mean())
        if zero_frac > 0.3:
            problems.append(f"{zero_frac:.0%} zero-volume sessions recently")
    return problems
