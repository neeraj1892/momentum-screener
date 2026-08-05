"""Data-quality gate — runs before any symbol is scored.

A corrupt or partial download must never silently become a signal
(institutional review §12: highest value-per-line addition). Checks are
deterministic and cheap; a symbol failing any check is excluded with an
explicit reason instead of being scored on garbage.

`repair_unadjusted_split` (plan 11 Phase 5 step 38c) is a narrow exception
to "exclude on any problem": a >40% single-day move that also carries a
volume signature consistent with a stock split is not a data error at all
— it is `auto_adjust`'s corporate-action handling failing to catch a split
(rare, but it happens). Silently dropping that symbol is indistinguishable
from a legitimate universe exclusion; repairing it (or, if the signature
isn't confident enough, dropping it with a reason that says so explicitly)
is more honest either way.
"""
from __future__ import annotations

from fractions import Fraction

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


def _closest_nice_ratio(ratio: float, max_denominator: int = 5) -> float | None:
    """Is `ratio` close (within 3%) to a small fraction (e.g. 2/1, 3/2,
    1/2 — the ratios an actual stock split produces)? Returns the nice
    fraction's float value, or None if `ratio` isn't close to one (or is
    trivially ~1, i.e. no real move at all)."""
    try:
        frac = Fraction(ratio).limit_denominator(max_denominator)
    except (OverflowError, ValueError):
        return None
    if frac.numerator == 0 or frac.denominator == 0 or frac == 1:
        return None
    approx = frac.numerator / frac.denominator
    if ratio == 0 or abs(approx - ratio) / abs(ratio) > 0.03:
        return None
    return approx


def detect_unadjusted_split(df: pd.DataFrame) -> dict | None:
    """Look for a single-day return that reads as an unadjusted stock
    split rather than a data error: |close-to-close return| > 40%, the
    price ratio is close to a small fraction (a real split ratio, not an
    arbitrary garbage tick), AND volume around that day moves in the
    direction a split implies (a split multiplies share count — and so
    volume — roughly by the inverse of the price ratio). All three must
    hold; an ambiguous case returns None rather than guessing, so the
    caller falls through to "cannot repair, drop with a reason."

    Returns `{"idx": row position, "ratio": price ratio}` for the first
    (only) bar found — plan 10/11's `check_ohlcv` already flags multiple
    such bars as too unreliable to trust regardless.
    """
    if len(df) < 10 or "volume" not in df.columns:
        return None
    close = df["close"]
    moves = close.pct_change(fill_method=None)
    for i in range(1, len(df)):
        m = moves.iloc[i]
        if pd.isna(m) or abs(m) <= 0.40:
            continue
        ratio = float(close.iloc[i] / close.iloc[i - 1])
        nice_ratio = _closest_nice_ratio(ratio)
        if nice_ratio is None:
            continue
        vol_before = float(df["volume"].iloc[max(0, i - 5):i].mean())
        vol_after = float(df["volume"].iloc[i:i + 5].mean())
        if vol_before <= 0 or vol_after <= 0:
            continue
        vol_ratio = vol_after / vol_before
        expected_vol_ratio = 1.0 / nice_ratio  # split multiplies volume ~ inverse of the price ratio
        if not (0.4 * expected_vol_ratio <= vol_ratio <= 2.5 * expected_vol_ratio):
            continue
        return {"idx": i, "ratio": nice_ratio}
    return None


def repair_unadjusted_split(df: pd.DataFrame) -> tuple[pd.DataFrame, bool, str | None]:
    """Attempt to repair a suspected unadjusted split by retroactively
    scaling every bar BEFORE the split day — the same convention a proper
    split-adjust applies: prices multiplied by the ratio, volume divided
    by it, so the series reads as continuous again.

    Returns `(df, repaired, reason)`. `reason` is populated ONLY when
    repair was not possible, so a caller that must drop the symbol can log
    a reason that is clearly distinguishable from "excluded from the
    universe on purpose" (plan 11 Phase 5 step 38c)."""
    detected = detect_unadjusted_split(df)
    if detected is None:
        return df, False, "unadjusted-split suspected but not confidently repairable"
    idx, ratio = detected["idx"], detected["ratio"]
    out = df.copy()
    price_cols = [c for c in ("open", "high", "low", "close") if c in out.columns]
    col_idx = [out.columns.get_loc(c) for c in price_cols]
    out.iloc[:idx, col_idx] = out.iloc[:idx, col_idx] * ratio
    if "volume" in out.columns:
        vol_idx = out.columns.get_loc("volume")
        out.iloc[:idx, vol_idx] = out.iloc[:idx, vol_idx] / ratio
    return out, True, None
