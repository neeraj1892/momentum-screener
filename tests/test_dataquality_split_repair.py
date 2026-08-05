"""Plan 11 Phase 5 step 38c: a suspected unadjusted stock split is REPAIRED
(retroactive price/volume adjustment) rather than silently dropped, and
only dropped — with a reason distinguishable from a plain universe
exclusion — when repair isn't confidently possible."""

from __future__ import annotations

import numpy as np
import pandas as pd

from screener.core.dataquality import (
    check_ohlcv,
    detect_unadjusted_split,
    repair_unadjusted_split,
)


def _scripted_2for1_split(n=60, split_idx=40, seed=1):
    """A 2-for-1 split at `split_idx`: price roughly halves overnight (an
    unadjusted feed would show this as a huge single-day drop instead of a
    smooth adjusted series), and post-split volume roughly doubles (same
    rupee turnover, twice the shares)."""
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2023-01-02", periods=n)
    pre_price = 1000.0
    closes = [pre_price]
    for _ in range(1, split_idx):
        closes.append(closes[-1] * (1 + rng.normal(0.0005, 0.01)))
    post_price = closes[-1] * 0.5
    closes.append(post_price)
    for _ in range(split_idx + 1, n):
        closes.append(closes[-1] * (1 + rng.normal(0.0005, 0.01)))

    closes = np.array(closes)
    opens = closes * (1 - 0.001)
    highs = closes * 1.005
    lows = closes * 0.995
    volumes = np.full(n, 100_000.0)
    volumes[split_idx:] *= 2.2  # post-split volume roughly doubles

    return pd.DataFrame(
        {"open": opens, "high": highs, "low": lows, "close": closes, "volume": volumes},
        index=dates,
    )


def test_detect_unadjusted_split_finds_the_scripted_split_day():
    df = _scripted_2for1_split()
    detected = detect_unadjusted_split(df)
    assert detected is not None
    assert detected["idx"] == 40
    assert abs(detected["ratio"] - 0.5) < 1e-9


def test_repair_unadjusted_split_removes_the_wild_move_and_keeps_the_symbol():
    df = _scripted_2for1_split()
    assert any("close-to-close move" in p for p in check_ohlcv(df))

    repaired, was_repaired, reason = repair_unadjusted_split(df)

    assert was_repaired is True
    assert reason is None
    problems_after = check_ohlcv(repaired)
    assert not any("close-to-close move" in p for p in problems_after)
    # pre-split closes should now be on the same (post-split) price scale
    assert repaired["close"].iloc[39] == df["close"].iloc[39] * 0.5


def test_repair_returns_a_distinguishable_reason_when_not_confidently_repairable():
    """A genuine data error (garbage tick, no split-like volume signature)
    must NOT be repaired — and the reason must say so, distinguishably
    from "excluded from the universe on purpose"."""
    rng = np.random.default_rng(2)
    dates = pd.bdate_range("2023-01-02", periods=60)
    closes = 100 * np.cumprod(1 + rng.normal(0.0005, 0.01, 60))
    closes[40] = closes[39] * 1.9  # a wild move with NO matching volume signature
    volumes = np.full(60, 50_000.0)  # volume completely flat across the "split" day

    df = pd.DataFrame(
        {
            "open": closes * 0.999, "high": closes * 1.005,
            "low": closes * 0.995, "close": closes, "volume": volumes,
        },
        index=dates,
    )
    assert detect_unadjusted_split(df) is None

    repaired, was_repaired, reason = repair_unadjusted_split(df)
    assert was_repaired is False
    assert reason is not None and "not confidently repairable" in reason
    pd.testing.assert_frame_equal(repaired, df)
