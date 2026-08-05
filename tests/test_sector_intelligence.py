"""Plan 11 step 32: sector intelligence — index-based sector return series,
percentile ranking, rank-change quadrant classification, and industry_group
breadth. All fetches are stubbed (`fetch_fn`) rather than hitting yfinance."""

import pandas as pd
import pytest

from screener.sector_intelligence import (
    build_sector_table,
    classify_quadrant,
    compute_sector_index_rs,
    fetch_sector_returns,
    percentile_rank_sectors,
    sector_breadth,
)


def _series(returns_by_day: list[float], start: float = 100.0) -> pd.DataFrame:
    """Build a close-price series whose CUMULATIVE return realizes exactly
    the requested per-window fractional returns is fiddly, so instead we
    build a df long enough that `_return_pct` reads off two fixed anchor
    points: index -window-1 and index -1."""
    idx = pd.bdate_range(end="2026-07-31", periods=len(returns_by_day))
    return pd.DataFrame({"close": returns_by_day, "high": returns_by_day,
                         "low": returns_by_day, "volume": [1_000_000.0] * len(returns_by_day)},
                        index=idx)


def _flat_then_move(n: int, window: int, total_ret_pct: float) -> pd.DataFrame:
    """n-bar series where close is flat at 100 until the last `window`
    bars, over which it moves by exactly `total_ret_pct`% — so
    `_return_pct(df, window)` reads exactly `total_ret_pct`."""
    closes = [100.0] * (n - window) + [
        100.0 * (1 + total_ret_pct / 100 * (i / window)) for i in range(1, window + 1)
    ]
    return _series(closes)


def _stub_fetch(table: dict[str, pd.DataFrame]):
    def fetch(ticker, lookback_days):
        if ticker not in table:
            raise LookupError(ticker)
        return table[ticker]

    return fetch


def test_fetch_sector_returns_degrades_gracefully_on_missing_ticker():
    tickers = {"financial services": "^FAKE1", "information technology": "^FAKE2"}
    table = {"^FAKE2": _flat_then_move(200, 63, 10.0)}  # ^FAKE1 "fails"
    out = fetch_sector_returns(_stub_fetch(table), tickers=tickers)
    assert "information technology" in out
    assert "financial services" not in out


def test_percentile_rank_sectors_orders_correctly():
    returns = {
        "a": {63: -5.0},
        "b": {63: 0.0},
        "c": {63: 10.0},
    }
    pct = percentile_rank_sectors(returns, 63)
    assert pct["c"] > pct["b"] > pct["a"]


def test_classify_quadrant_all_four():
    assert classify_quadrant(pct_now=70, pct_prior=60) == "leading"
    assert classify_quadrant(pct_now=60, pct_prior=70) == "weakening"
    assert classify_quadrant(pct_now=20, pct_prior=30) == "lagging"
    assert classify_quadrant(pct_now=30, pct_prior=20) == "improving"


def test_compute_sector_index_rs_matches_sign_and_units_of_compute_sector_rs():
    from screener.regime import compute_sector_rs

    benchmark = _flat_then_move(300, 63, 0.0)  # flat benchmark
    tickers = {"financial services": "^BANKIDX"}
    table = {"^BANKIDX": _flat_then_move(300, 63, 8.0)}
    out = compute_sector_index_rs(_stub_fetch(table), benchmark, 63, tickers=tickers)
    assert out["financial services"] == pytest.approx(8.0, abs=0.5)


def test_build_sector_table_ranks_and_classifies():
    tickers = {
        "financial services": "^A",
        "information technology": "^B",
        "healthcare": "^C",
    }
    table = {
        "^A": _flat_then_move(200, 126, -10.0),   # weak over the long window
        "^B": _flat_then_move(200, 126, 15.0),    # strong over the long window
        "^C": _flat_then_move(200, 126, 2.0),
    }
    rows = build_sector_table(_stub_fetch(table), tickers=tickers)
    assert len(rows) == 3
    assert {r["sector"] for r in rows} == set(tickers)
    ranks = [r["rank"] for r in rows]
    assert ranks == sorted(ranks)  # rank 1 = highest percentile_short
    for r in rows:
        assert r["quadrant"] in ("leading", "weakening", "lagging", "improving")


def test_build_sector_table_empty_when_all_fetches_fail():
    def _boom(ticker, lookback_days):
        raise RuntimeError("network down")

    assert build_sector_table(_boom) == []


def test_momentum_rs_blend_consumes_index_based_sector_rs(benchmark):
    """Plan 11 step 32 acceptance: the momentum RS blend must demonstrably
    use the new index-based sector series — holding the stock's own price
    action fixed, a stronger/weaker sector INDEX return changes both
    `ctx.sector_rs` and the resulting `relative_strength_score`."""
    from screener.config import load_config
    from screener.core.features import FeatureEngine
    from screener.data.provider import MarketDataProvider
    from screener.data.providers import ProviderStack
    from screener.indicators.engine import compute_snapshot
    from screener.scoring.scorer import relative_strength_score
    from tests.conftest import make_healthy_uptrend

    class _SectorIndexStub(MarketDataProvider):
        name = "stub"
        capabilities = frozenset({"eod_prices", "sector_indices"})

        def __init__(self, bench, sector_return_pct: float):
            self.bench = bench
            self.sector_return_pct = sector_return_pct

        def get_ohlcv(self, s, l):
            raise NotImplementedError

        def get_benchmark_ohlcv(self, l):
            return self.bench

        def get_fundamentals(self, s):
            return {}

        def get_index_ohlcv(self, ticker, lookback_days):
            n = max(lookback_days, 100)
            closes = [100.0] * (n - 63) + [
                100.0 * (1 + self.sector_return_pct / 100 * i / 63) for i in range(1, 64)
            ]
            idx = pd.bdate_range(end="2026-07-31", periods=n)
            return pd.DataFrame({"close": closes}, index=idx)

    cfg = load_config(overrides={"providers": {"nse": {"enabled": False}}})
    df = make_healthy_uptrend()

    def _sector_rs_for(sector_return_pct: float) -> float:
        stub = _SectorIndexStub(benchmark, sector_return_pct)
        stack = ProviderStack(primary=stub, providers={"stub": stub}, capabilities=stub.capabilities)
        engine = FeatureEngine(stack, cfg)
        ctx = engine.build_context({"X": df}, {"X": "Financial Services"})
        return ctx.sector_rs["Financial Services"]

    sector_rs_strong = _sector_rs_for(20.0)
    sector_rs_weak = _sector_rs_for(-20.0)
    assert sector_rs_strong > sector_rs_weak

    snap = compute_snapshot(df, benchmark, cfg)
    score_strong, _ = relative_strength_score(snap, cfg, sector_rs_pct=sector_rs_strong)
    score_weak, _ = relative_strength_score(snap, cfg, sector_rs_pct=sector_rs_weak)
    assert score_strong > score_weak


def test_sector_breadth_by_industry_group():
    import numpy as np

    up = pd.DataFrame(
        {
            "close": np.linspace(100, 200, 260),
            "high": np.linspace(101, 202, 260),
            "low": np.linspace(99, 198, 260),
        },
        index=pd.bdate_range(end="2026-07-31", periods=260),
    )
    down = pd.DataFrame(
        {
            "close": np.linspace(200, 100, 260),
            "high": np.linspace(202, 101, 260),
            "low": np.linspace(198, 99, 260),
        },
        index=pd.bdate_range(end="2026-07-31", periods=260),
    )
    histories = {"UP1": up, "UP2": up, "DOWN1": down}
    groups = {"UP1": "Banks", "UP2": "Banks", "DOWN1": "Steel"}
    out = sector_breadth(histories, groups)
    assert out["Banks"]["pct_above_200ema"] == 100.0
    assert out["Steel"]["pct_above_200ema"] == 0.0
    assert out["Banks"]["n"] == 2


