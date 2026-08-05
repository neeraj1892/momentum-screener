"""Plan 11 step 24 — the "Trade today?" panel and the scan pipeline
actually honoring `new_entries_allowed`."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from screener.config import load_config
from screener.data.provider import MarketDataProvider
from screener.pipeline import run_scan
from screener.regime import assess_regime
from screener.trade_today import build_trade_today
from tests.conftest import make_bull_benchmark, make_healthy_uptrend


def _bars(closes, volume):
    idx = pd.bdate_range(end="2026-07-31", periods=len(closes))
    closes = np.array(closes, dtype=float)
    return pd.DataFrame(
        {"open": closes, "high": closes * 1.001, "low": closes * 0.999,
         "close": closes, "volume": volume},
        index=idx,
    )


def _extreme_distribution_benchmark():
    flat = 100.0 * (1 + 0.0002 * np.arange(300))
    level = flat[-1]
    extra = [level]
    for _ in range(12):
        extra.append(extra[-1] * 0.995)
    closes = np.concatenate([flat, extra[1:]])
    volume = np.concatenate([np.full(300, 1_000_000.0), np.full(12, 3_000_000.0)])
    return _bars(closes, volume)


@pytest.fixture
def scan_cfg():
    return load_config(
        overrides={
            "universe": {"refresh_constituents": False},
            "providers": {"nse": {"enabled": False}},
        }
    )


class ModeStub(MarketDataProvider):
    name = "stub"

    def __init__(self, bench, data=None):
        self.bench = bench
        self.data = data or {}

    def get_ohlcv(self, symbol, lookback_days):
        return self.data.get(symbol, make_healthy_uptrend(seed=hash(symbol) % 50 + 1))

    def get_benchmark_ohlcv(self, lookback_days):
        return self.bench

    def get_fundamentals(self, symbol):
        return {}


def test_build_trade_today_allows_entries_on_a_normal_benchmark(cfg):
    bench = make_bull_benchmark()
    regime = assess_regime(bench, cfg)
    tt = build_trade_today(bench, cfg, regime, breadth_pct=60.0)
    assert tt["new_entries_allowed"] is True
    assert "distribution_days" in tt and "follow_through_day" in tt


def test_build_trade_today_blocks_on_extreme_distribution_days(cfg):
    bench = _extreme_distribution_benchmark()
    regime = assess_regime(bench, cfg)
    tt = build_trade_today(bench, cfg, regime, breadth_pct=30.0)
    assert tt["new_entries_allowed"] is False
    assert any("distribution days" in r for r in tt["reasons"])


def test_build_trade_today_blocks_when_circuit_breaker_active(cfg):
    bench = make_bull_benchmark()
    regime = assess_regime(bench, cfg)
    # 4 consecutive losing closed picks -> circuit breaker trips
    tt = build_trade_today(bench, cfg, regime, breadth_pct=60.0,
                           closed_returns=[-3.0, -2.0, -1.5, -1.0])
    assert tt["new_entries_allowed"] is False
    assert tt["circuit_breaker"]["active"] is True


def test_run_scan_produces_normal_candidates_when_unblocked(scan_cfg):
    stub = ModeStub(make_bull_benchmark())
    stub.data["RELIANCE"] = make_healthy_uptrend(seed=7)
    res = run_scan(stub, scan_cfg, symbols=["RELIANCE", "WIPRO", "TCS", "INFY"])
    assert res.new_entries_allowed is True
    assert res.candidates  # normal case: not vacuous


def test_run_scan_produces_zero_new_candidates_when_blocked(scan_cfg):
    stub = ModeStub(make_bull_benchmark())
    stub.data["RELIANCE"] = make_healthy_uptrend(seed=7)
    res = run_scan(
        stub, scan_cfg, symbols=["RELIANCE", "WIPRO", "TCS", "INFY"],
        closed_returns=[-3.0, -2.0, -1.5, -1.0],  # trips the circuit breaker
    )
    assert res.new_entries_allowed is False
    assert res.candidates == []
