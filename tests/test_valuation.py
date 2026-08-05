"""Plan 11 step 31: PE percentile, implied-exit-multiple, PEG, sector-median PE."""

import pandas as pd
import pytest

from screener.fundamentals.valuation import (
    implied_exit_pe,
    peg_ratio,
    pe_history_proxy,
    pe_percentile,
    pe_vs_sector_median,
)


def _long_df(closes: list[float]) -> pd.DataFrame:
    idx = pd.bdate_range(end="2026-07-31", periods=len(closes))
    return pd.DataFrame({"close": closes}, index=idx)


def test_pe_history_proxy_scales_price_by_constant_eps():
    df = _long_df([100.0, 150.0, 200.0])
    out = pe_history_proxy(df, trailing_eps=10.0)
    assert out == [10.0, 15.0, 20.0]


def test_pe_history_proxy_none_without_eps_or_history():
    assert pe_history_proxy(None, 10.0) is None
    assert pe_history_proxy(_long_df([100.0]), None) is None
    assert pe_history_proxy(_long_df([100.0]), 0) is None


def test_pe_percentile_reports_p90_and_rank():
    # 100 sessions, prices climb linearly 100 -> 199 -> PE proxy 10 -> 19.9
    closes = [100.0 + i for i in range(100)]
    df = _long_df(closes)
    out = pe_percentile(df, trailing_eps=10.0, current_pe=19.9)
    assert out is not None
    assert out["n"] == 100
    assert out["percentile"] >= 99.0  # current PE is at/near the historical max
    assert out["p90"] < 19.9  # the 90th percentile is below the all-time high


def test_pe_percentile_none_with_thin_history():
    df = _long_df([100.0] * 10)
    assert pe_percentile(df, trailing_eps=10.0, min_history=30) is None


def test_implied_exit_pe():
    assert implied_exit_pe(600.0, 10.0) == 60.0
    assert implied_exit_pe(None, 10.0) is None
    assert implied_exit_pe(600.0, None) is None
    assert implied_exit_pe(600.0, 0) is None


def test_peg_ratio():
    assert peg_ratio(30.0, 0.15) == 2.0  # PEG = 30 / 15
    assert peg_ratio(30.0, -0.05) is None  # shrinking business: undefined, not "cheap"
    assert peg_ratio(None, 0.15) is None


def test_pe_vs_sector_median():
    out = pe_vs_sector_median(30.0, [20.0, 24.0, 28.0])
    assert out["sector_median_pe"] == 24.0
    assert out["vs_sector_pct"] == pytest.approx(25.0)
    assert out["n_peers"] == 3


def test_pe_vs_sector_median_none_when_missing():
    assert pe_vs_sector_median(None, [20.0]) is None
    assert pe_vs_sector_median(30.0, []) is None
