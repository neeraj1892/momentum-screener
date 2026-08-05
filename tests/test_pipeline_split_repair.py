"""Plan 11 Phase 5 step 38c, pipeline-level: `run_scan` repairs a suspected
unadjusted split instead of silently dropping the symbol as a generic
data-quality failure."""

from __future__ import annotations

import numpy as np
import pytest

from screener.config import load_config
from screener.data.provider import MarketDataProvider
from screener.pipeline import run_scan

from tests.conftest import make_bull_benchmark, make_healthy_uptrend


def _inject_2for1_split(df, idx: int = 100, ratio: float = 0.5):
    """Everything from `idx` onward trades at half price (an unadjusted
    2-for-1 split break) with roughly double the volume — exactly what
    `detect_unadjusted_split` looks for."""
    df = df.copy()
    price_cols = ["open", "high", "low", "close"]
    col_idx = [df.columns.get_loc(c) for c in price_cols]
    df.iloc[idx:, col_idx] = df.iloc[idx:, col_idx] * ratio
    vol_idx = df.columns.get_loc("volume")
    df.iloc[idx:, vol_idx] = df.iloc[idx:, vol_idx] / ratio
    return df


class _SplitStub(MarketDataProvider):
    name = "split-stub"

    def __init__(self, bench):
        self.bench = bench
        self.data = {"RELIANCE": _inject_2for1_split(make_healthy_uptrend(seed=7))}

    def get_ohlcv(self, s, l):
        if s not in self.data:
            raise LookupError(s)
        return self.data[s]

    def get_benchmark_ohlcv(self, l):
        return self.bench

    def get_fundamentals(self, s):
        return {
            "pe": 18.0, "roe": 0.18, "profit_margin": 0.12,
            "operating_cash_flow": 1e9, "eps_growth": 0.08,
            "revenue_growth": 0.07, "debt_to_equity_pct": 30.0,
        }


@pytest.fixture
def scan_cfg():
    return load_config(
        overrides={
            "universe": {"refresh_constituents": False},
            "providers": {"nse": {"enabled": False}},
        }
    )


def test_run_scan_repairs_a_suspected_unadjusted_split_instead_of_dropping_it(scan_cfg):
    result = run_scan(_SplitStub(make_bull_benchmark()), scan_cfg, symbols=["RELIANCE"])

    data_quality_errors = [
        e for e in result.errors if e.get("stage") == "data_quality" and e.get("symbol") == "RELIANCE"
    ]
    assert not data_quality_errors, (
        f"RELIANCE was dropped for a data-quality reason instead of being "
        f"repaired: {data_quality_errors}"
    )
