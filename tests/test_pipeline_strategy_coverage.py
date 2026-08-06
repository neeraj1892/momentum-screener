"""Plan-11 review remediation, Phase 2 step 4 — run_scan must evaluate every
enabled scored strategy (not a hardcoded momentum/value tuple), so swing and
any frozen strategy a user flips on both surface real candidates, and the
per-mode top_n cap still applies once more modes are in play."""
from __future__ import annotations

from screener.config import load_config
from screener.data.provider import MarketDataProvider
from screener.pipeline import run_scan
from tests.conftest import make_bull_benchmark, make_healthy_uptrend, make_ohlcv
from tests.test_strategy_swing import make_pullback_reclaim_df


class _SwingStub(MarketDataProvider):
    name = "stub"

    def __init__(self, bench, swing_df):
        self.bench = bench
        self.swing_df = swing_df

    def get_ohlcv(self, symbol, lookback_days):
        if symbol != "RELIANCE":
            raise LookupError(symbol)
        return self.swing_df

    def get_benchmark_ohlcv(self, lookback_days):
        return self.bench

    def get_fundamentals(self, symbol):
        return {}


def test_swing_candidate_surfaces_when_enabled_and_not_when_disabled():
    bench = make_bull_benchmark()
    swing_df = make_pullback_reclaim_df(seed=2, dip_pct=3.0)
    stub = _SwingStub(bench, swing_df)

    cfg_on = load_config(
        overrides={
            "universe": {"refresh_constituents": False},
            "providers": {"nse": {"enabled": False}},
            "strategies": {"swing": {"enabled": True}},
        }
    )
    res_on = run_scan(stub, cfg_on, symbols=["RELIANCE"])
    swing_candidates = [c for c in res_on.candidates if c["strategy"] == "swing"]
    assert len(swing_candidates) >= 1

    cfg_off = load_config(
        overrides={
            "universe": {"refresh_constituents": False},
            "providers": {"nse": {"enabled": False}},
            "strategies": {"swing": {"enabled": False}},
        }
    )
    res_off = run_scan(stub, cfg_off, symbols=["RELIANCE"])
    assert not [c for c in res_off.candidates if c["strategy"] == "swing"]


def test_flipping_a_frozen_strategy_on_surfaces_its_candidates():
    """breakout/mean_reversion/trend_following ship `enabled: false`, but if
    a user flips one on in their own config, run_scan must no longer ignore
    it (previously hardcoded to momentum/value only)."""
    bench = make_bull_benchmark()

    class _Stub(MarketDataProvider):
        name = "stub"

        def get_ohlcv(self, symbol, lookback_days):
            return make_ohlcv(days=400, daily_drift=0.0025, daily_vol=0.010, seed=5)

        def get_benchmark_ohlcv(self, lookback_days):
            return bench

        def get_fundamentals(self, symbol):
            return {}

    cfg = load_config(
        overrides={
            "universe": {"refresh_constituents": False},
            "providers": {"nse": {"enabled": False}},
            "strategies": {"trend_following": {"enabled": True}},
        }
    )
    res = run_scan(_Stub(), cfg, symbols=["RELIANCE"])
    assert any(c["strategy"] == "trend_following" for c in res.candidates)


def test_top_n_caps_each_mode_at_ten_when_more_qualify():
    bench = make_bull_benchmark()
    symbols = [f"SYM{i}" for i in range(12)]

    class _Stub(MarketDataProvider):
        name = "stub"

        def get_ohlcv(self, symbol, lookback_days):
            seed = int(symbol.replace("SYM", "")) + 1
            return make_healthy_uptrend(seed=seed)

        def get_benchmark_ohlcv(self, lookback_days):
            return bench

        def get_fundamentals(self, symbol):
            return {}

    cfg = load_config(overrides={"universe": {"refresh_constituents": False}})
    res = run_scan(_Stub(), cfg, symbols=symbols)
    momentum = [c for c in res.candidates if c["strategy"] == "momentum"]
    assert len(momentum) <= 10
    if len(momentum) == 10:
        totals = [c["score"]["total"] for c in momentum]
        assert totals == sorted(totals, reverse=True)
