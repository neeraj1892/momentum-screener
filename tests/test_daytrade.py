import numpy as np
import pandas as pd
import pytest

from screener.config import load_config
from screener.daytrade.backtest import find_signal_days, run_daytrade_backtest
from screener.daytrade.engine import detect_setups, scan_daytrades, size_position
from tests.conftest import make_bull_benchmark, make_ohlcv, make_uptrend


@pytest.fixture
def bench():
    return make_bull_benchmark()


def _force_liquidity(df):
    """Ensure ADTV clears the 50 Cr day-trade floor."""
    df = df.copy()
    df["volume"] = np.maximum(df["volume"], 6e8 / df["close"])
    return df


def make_nr7_setup(seed=41):
    """Uptrend ending in a 3-day range squeeze with an inside final bar."""
    df = _force_liquidity(make_uptrend(seed=seed))
    c = df["close"].iloc[-4]
    for k, spread in enumerate((0.012, 0.007, 0.003), start=1):
        i = -4 + k
        df.iloc[i, df.columns.get_loc("close")] = c
        df.iloc[i, df.columns.get_loc("open")] = c * (1 - spread / 4)
        df.iloc[i, df.columns.get_loc("high")] = c * (1 + spread)
        df.iloc[i, df.columns.get_loc("low")] = c * (1 - spread)
    return df


def make_rsi2_setup(seed=43):
    """Long uptrend, then 4 sharp down closes -> RSI(2) floored, above 200 EMA."""
    df = _force_liquidity(
        make_ohlcv(days=400, daily_drift=0.0014, daily_vol=0.008, seed=seed)
    )
    c = df["close"].iloc[-5]
    for k, mult in enumerate((0.99, 0.982, 0.975, 0.968), start=1):
        i = -5 + k
        px = c * mult
        df.iloc[i, df.columns.get_loc("close")] = px
        df.iloc[i, df.columns.get_loc("open")] = px * 1.005
        df.iloc[i, df.columns.get_loc("high")] = px * 1.008
        df.iloc[i, df.columns.get_loc("low")] = px * 0.995
    return df


def test_nr7_detected(cfg, bench):
    setups = detect_setups(make_nr7_setup(), bench, cfg)
    kinds = [s["setup"] for s in setups]
    assert "VCB" in kinds
    s = next(x for x in setups if x["setup"] == "VCB")
    assert s["stop_loss"] < s["entry"] < s["target"]
    assert 2.0 <= s["target_pct"] <= 5.0
    assert s["reward_risk"] >= 1.5
    assert s["trade_date"] > s["as_of"]


def test_rsi2_detected(cfg, bench):
    setups = detect_setups(make_rsi2_setup(), bench, cfg)
    assert any(s["setup"] == "RSI2" for s in setups)


def test_no_setup_on_quiet_chart(cfg, bench):
    df = _force_liquidity(
        make_ohlcv(days=400, daily_drift=0.0002, daily_vol=0.012, seed=47)
    )
    kinds = [s["setup"] for s in detect_setups(df, bench, cfg)]
    assert "VCB" not in kinds  # no squeeze manufactured, no strong trend


def test_illiquid_rejected(cfg, bench):
    df = make_nr7_setup()
    df["volume"] = 1_000  # ~nothing traded
    assert detect_setups(df, bench, cfg) == []


def test_sizing_math():
    # explicit capital override: the bare `cfg` fixture picks up the real
    # config.user.yaml on disk, whose daytrade.capital a user may have
    # changed via the dashboard Settings panel — this test asserts fixed
    # sizing math, so it must not depend on ambient personal config.
    cfg = load_config(overrides={"daytrade": {"capital": 500000.0}})
    setup = {
        "entry": 500.0,
        "stop_loss": 490.0,
        "target": 515.0,
        "risk_pct": 2.0,
        "target_pct": 3.0,
        "reward_risk": 1.5,
    }
    sized = size_position(setup, cfg)
    # capital 5L, risk 1% = Rs 5000; per-share risk Rs 10 -> 500 shares...
    # but 500*500 = 2.5L > 25% cap (1.25L) -> capped to 250 shares.
    assert sized["qty"] == 250
    assert sized["position_value"] == 125000.0
    assert sized["capital_at_risk"] == 2500.0
    assert sized["capital_at_risk_pct"] == 0.5


def test_scan_ranks_and_sizes(cfg, bench):
    hist = {
        "AAA": make_nr7_setup(seed=41),
        "BBB": make_rsi2_setup(seed=43),
        "CCC": make_ohlcv(seed=45),
    }
    meta = {k: (k, "Test") for k in hist}
    out = scan_daytrades(hist, meta, bench, cfg)
    assert 0 < len(out) <= int(cfg.daytrade.max_setups)
    assert all("qty" in s and s["qty"] > 0 for s in out)
    qualities = [s["quality"] for s in out]
    assert qualities == sorted(qualities, reverse=True)
    # determinism
    out2 = scan_daytrades({k: v.copy() for k, v in hist.items()}, meta, bench, cfg)
    assert out == out2


def test_signal_days_vectorized_matches_latest(cfg, bench):
    df = make_nr7_setup()
    sig = find_signal_days(df, cfg)
    assert bool(sig["vcb"].iloc[-1])  # same bar the live detector fires on


def test_daytrade_backtest_runs(cfg):
    hist = {
        "AAA": _force_liquidity(make_uptrend(days=500, seed=61)),
        "BBB": _force_liquidity(
            make_ohlcv(days=500, daily_drift=0.0012, daily_vol=0.009, seed=62)
        ),
    }
    m = run_daytrade_backtest(hist, cfg)
    assert isinstance(m["trades"], int)
    assert "by_setup" in m
    m2 = run_daytrade_backtest({k: v.copy() for k, v in hist.items()}, cfg)
    assert m["trade_log"] == m2["trade_log"]  # deterministic
