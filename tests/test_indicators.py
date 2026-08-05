import numpy as np
import pandas as pd
import pytest

from screener.indicators import engine as ind
from tests.conftest import make_ohlcv


def test_ema_converges_to_constant():
    s = pd.Series([100.0] * 300)
    assert abs(ind.ema(s, 20).iloc[-1] - 100.0) < 1e-9


def test_rsi_bounds_and_direction():
    up = pd.Series(np.linspace(100, 200, 100))
    down = pd.Series(np.linspace(200, 100, 100))
    assert ind.rsi(up).iloc[-1] > 70
    assert ind.rsi(down).iloc[-1] < 30
    r = ind.rsi(make_ohlcv()["close"])
    assert ((r.dropna() >= 0) & (r.dropna() <= 100)).all()


def test_macd_bullish_in_uptrend():
    up = pd.Series(np.linspace(100, 180, 200))
    m = ind.macd(up)
    assert m["macd"].iloc[-1] > 0


def test_atr_positive_and_scales_with_vol():
    calm = make_ohlcv(daily_vol=0.005, seed=3)
    wild = make_ohlcv(daily_vol=0.03, seed=3)
    assert ind.atr(calm).iloc[-1] > 0
    assert ind.atr(wild).iloc[-1] > ind.atr(calm).iloc[-1]


def test_adx_higher_in_trend_than_chop():
    trend = make_ohlcv(daily_drift=0.004, daily_vol=0.008, seed=5)
    chop = make_ohlcv(daily_drift=0.0, daily_vol=0.02, seed=5)
    assert ind.adx(trend).iloc[-1] > ind.adx(chop).iloc[-1]


def test_beta_of_benchmark_is_one():
    df = make_ohlcv(seed=11)
    assert abs(ind.beta(df["close"], df["close"]) - 1.0) < 1e-9


def test_relative_strength_sign():
    strong = pd.Series(np.linspace(100, 130, 100))
    weak = pd.Series(np.linspace(100, 105, 100))
    strong.index = weak.index = pd.bdate_range(end="2026-07-31", periods=100)
    assert ind.relative_strength(strong, weak, 63) > 0
    assert ind.relative_strength(weak, strong, 63) < 0


def test_obv_rises_on_up_moves():
    df = make_ohlcv(daily_drift=0.005, daily_vol=0.004, seed=13)
    obv = ind.obv(df)
    assert obv.iloc[-1] > obv.iloc[50]


def test_vwap_bands_ordering_and_shape():
    df = make_ohlcv(daily_vol=0.01, seed=21)
    bands = ind.vwap_bands(df, period=20)
    tail = bands.dropna()
    assert len(tail) > 0
    assert (tail["vwap_lower2"] <= tail["vwap_lower1"]).all()
    assert (tail["vwap_lower1"] <= tail["vwap"]).all()
    assert (tail["vwap"] <= tail["vwap_upper1"]).all()
    assert (tail["vwap_upper1"] <= tail["vwap_upper2"]).all()


def test_vwap_bands_deterministic():
    df = make_ohlcv(daily_vol=0.01, seed=22)
    a = ind.vwap_bands(df, period=20)
    b = ind.vwap_bands(df.copy(), period=20)
    pd.testing.assert_frame_equal(a, b)


def test_bollinger_bands_ordering_and_shape():
    df = make_ohlcv(daily_vol=0.01, seed=23)
    bb = ind.bollinger_bands(df["close"], period=20, num_std=2.0)
    tail = bb.dropna()
    assert len(tail) > 0
    assert (tail["bb_lower"] <= tail["bb_mid"]).all()
    assert (tail["bb_mid"] <= tail["bb_upper"]).all()
    assert (tail["bb_bandwidth"] >= 0).all()


def test_bollinger_bands_widens_with_volatility():
    calm = make_ohlcv(daily_vol=0.005, seed=24)
    wild = make_ohlcv(daily_vol=0.03, seed=24)
    calm_bw = ind.bollinger_bands(calm["close"], period=20)["bb_bandwidth"].iloc[-1]
    wild_bw = ind.bollinger_bands(wild["close"], period=20)["bb_bandwidth"].iloc[-1]
    assert wild_bw > calm_bw


def test_bollinger_bands_deterministic():
    df = make_ohlcv(daily_vol=0.01, seed=25)
    a = ind.bollinger_bands(df["close"], period=20)
    b = ind.bollinger_bands(df["close"].copy(), period=20)
    pd.testing.assert_frame_equal(a, b)


def test_snapshot_deterministic(cfg, uptrend, benchmark):
    a = ind.compute_snapshot(uptrend, benchmark, cfg)
    b = ind.compute_snapshot(uptrend.copy(), benchmark.copy(), cfg)
    assert a == b


def test_high_52w_low_52w_use_intraday_extremes_excluding_todays_bar(cfg, benchmark):
    df = make_ohlcv(days=300, seed=5)
    col = df.columns.get_loc
    # A prior bar's HIGH clears every close in the series -- proves high_52w
    # reads the high column, not close.
    spike_high = float(df["close"].max()) + 50.0
    df.iloc[-50, col("high")] = spike_high
    # Today's (last) bar has an even bigger high, which must be EXCLUDED --
    # "prior 252 bars" means the bar being evaluated for a breakout is not
    # part of its own 52-week high.
    df.iloc[-1, col("high")] = spike_high + 100.0
    snap = ind.compute_snapshot(df, benchmark, cfg)
    assert snap["high_52w"] == pytest.approx(spike_high)

    spike_low = float(df["close"].min()) - 50.0
    df.iloc[-45, col("low")] = spike_low
    df.iloc[-1, col("low")] = spike_low - 100.0
    snap2 = ind.compute_snapshot(df, benchmark, cfg)
    assert snap2["low_52w"] == pytest.approx(spike_low)
