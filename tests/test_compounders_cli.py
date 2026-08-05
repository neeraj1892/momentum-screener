"""Plan 11 step 29 (compounders integration): `screener compounders` must
gate its shortlist on a GENUINE weekly Stage 2 classification, fetched
separately (`data.long_lookback_days`) from the ordinary scan-depth
history — not the daily-fallback fake one. This exercises `cmd_compounders`
end-to-end with a stub provider that returns DIFFERENT price histories for
the short (scan-depth) vs. long (weekly-verification) fetch per symbol, so
the test can prove the post-filter step actually drops a symbol whose real
weekly trend disagrees with its daily read."""

from __future__ import annotations

import argparse

import numpy as np
import pandas as pd
import pytest

from screener import cli
from screener.config import load_config
from screener.data.provider import MarketDataProvider
from tests.conftest import make_healthy_uptrend


def _make_plain(days, drift, vol, seed):
    rng = np.random.default_rng(seed)
    rets = rng.normal(drift, vol, days)
    close = 500 * np.exp(np.cumsum(rets))
    spread = np.abs(rng.normal(0.005, 0.002, days))
    idx = pd.bdate_range(end="2026-07-31", periods=days)
    return pd.DataFrame(
        {
            "open": np.concatenate([[500], close[:-1]]),
            "high": close * (1 + spread),
            "low": close * (1 - spread),
            "close": close,
            "volume": 1_000_000 * np.exp(rng.normal(0, 0.3, days)),
        },
        index=idx,
    )


def _good_financials() -> dict:
    years = ["2025-03-31", "2024-03-31", "2023-03-31", "2022-03-31"]
    return {
        "years": years,
        "revenue": dict(zip(years, [4000.0, 3400.0, 3000.0, 2600.0])),
        "net_income": dict(zip(years, [760.0, 640.0, 560.0, 480.0])),
        "total_equity": dict(zip(years, [4200.0, 3600.0, 3100.0, 2650.0])),
        "total_debt": dict(zip(years, [800.0, 850.0, 900.0, 950.0])),
    }


class _StubProvider(MarketDataProvider):
    name = "stub"
    capabilities = frozenset(
        {"eod_prices", "fundamentals_basic", "fundamentals_detailed",
         "annual_financials"}
    )

    def __init__(self, short_data: dict, long_data: dict, benchmark_short, benchmark_long):
        self.short_data = short_data
        self.long_data = long_data
        self.benchmark_short = benchmark_short
        self.benchmark_long = benchmark_long

    def get_ohlcv(self, symbol, lookback_days):
        return (self.long_data if lookback_days >= 2000 else self.short_data)[symbol]

    def get_benchmark_ohlcv(self, lookback_days):
        return self.benchmark_long if lookback_days >= 2000 else self.benchmark_short

    def get_fundamentals(self, symbol):
        return {"operating_cash_flow": 650.0}

    def get_quarterly_financials(self, symbol):
        return None

    def get_annual_financials(self, symbol):
        return _good_financials()


@pytest.fixture
def stub_universe(monkeypatch):
    uni = pd.DataFrame(
        {"symbol": ["GOODWK", "BADWK"], "name": ["Good Ltd", "Bad Ltd"],
         "industry": ["IT", "IT"]}
    )
    monkeypatch.setattr(cli, "_universe_asof", lambda cfg, years: uni)
    monkeypatch.setattr(
        "screener.regime.compute_sector_rs", lambda *a, **k: {"IT": 5.0}
    )
    return uni


def test_cmd_compounders_drops_symbols_failing_genuine_weekly_stage_gate(
    stub_universe, monkeypatch, capsys, tmp_path
):
    short_up = make_healthy_uptrend(seed=7)  # daily Stage 2B at ordinary scan depth
    long_up = _make_plain(900, 0.0016, 0.011, seed=7)  # genuinely weekly Stage 2
    long_down = _make_plain(900, -0.0015, 0.016, seed=9)  # genuinely NOT weekly Stage 2
    bench_short = make_healthy_uptrend(seed=1)
    bench_long = _make_plain(900, 0.0006, 0.008, seed=1)

    provider = _StubProvider(
        short_data={"GOODWK": short_up, "BADWK": short_up},
        long_data={"GOODWK": long_up, "BADWK": long_down},
        benchmark_short=bench_short,
        benchmark_long=bench_long,
    )
    monkeypatch.setattr(cli, "_provider", lambda cfg, refresh=False: provider)

    cfg_path = tmp_path / "unused.yaml"
    args = argparse.Namespace(
        config=None, refresh=False, years=5.0, symbols=None, json=None
    )
    rc = cli.cmd_compounders(args)
    assert rc == 0

    out = capsys.readouterr().out
    assert "GOODWK" in out
    assert "BADWK" not in out  # filtered by the genuine weekly Stage 2 gate
