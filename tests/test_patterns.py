"""Plan 11 step 22 — setup library detectors + RS line, each on a
constructed fixture that deterministically produces (or withholds) the
pattern."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from screener.filters.patterns import breakout_retest, pullback_reclaim, vcp_multi_leg
from screener.indicators.engine import compute_snapshot, rs_new_high


def _idx(n):
    return pd.bdate_range(end="2026-07-31", periods=n)


def _df(closes, volume=None):
    n = len(closes)
    spread = np.full(n, 0.003)
    vol = volume if volume is not None else np.full(n, 1_000_000.0)
    return pd.DataFrame(
        {
            "open": np.concatenate([[closes[0]], closes[:-1]]),
            "high": closes * (1 + spread),
            "low": closes * (1 - spread),
            "close": closes,
            "volume": vol,
        },
        index=_idx(n),
    )


def make_pullback_reclaim_fixture(seed=1, dip_pct=4.0, dip_days=6, reclaim_days=2):
    rng = np.random.default_rng(seed)
    days = 200
    rets = rng.normal(0.0018, 0.008, days)
    close = 500 * np.exp(np.cumsum(rets))
    peak_idx = days - dip_days - reclaim_days - 1
    peak = close[peak_idx]
    dip = peak * (1 - dip_pct / 100 * np.linspace(0.2, 1.0, dip_days))
    bottom = dip[-1]
    reclaim = bottom * (1 + 0.01 * np.arange(1, reclaim_days + 1))
    close[peak_idx + 1 : peak_idx + 1 + dip_days] = dip
    close[peak_idx + 1 + dip_days :] = reclaim
    volume = 1_000_000 * np.exp(rng.normal(0, 0.15, days))
    return _df(close, volume)


def test_pullback_reclaim_detected(cfg, benchmark):
    df = make_pullback_reclaim_fixture(seed=1)
    snap = compute_snapshot(df, benchmark, cfg)
    found, detail = pullback_reclaim(df, snap, cfg)
    assert found is True
    assert detail["trigger"] == round(float(df["close"].iloc[-1]), 2)
    assert "20-EMA" in detail["invalidation"]
    assert detail["measured_move_target"] > detail["trigger"]


def test_pullback_reclaim_absent_in_plain_uptrend_no_dip(cfg, benchmark):
    rng = np.random.default_rng(2)
    close = 500 * np.exp(np.cumsum(rng.normal(0.0018, 0.006, 200)))
    df = _df(close)
    snap = compute_snapshot(df, benchmark, cfg)
    found, detail = pullback_reclaim(df, snap, cfg)
    assert found is False
    assert detail == {}


def make_breakout_retest_fixture():
    base = np.linspace(100, 101, 30)
    breakout = np.linspace(101, 112, 15)
    pullback = np.linspace(112, 103.5, 10)
    closes = np.concatenate([base, breakout, pullback])
    return _df(closes)


def test_breakout_retest_holding_above_level(cfg):
    df = make_breakout_retest_fixture()
    found, detail = breakout_retest(df, 103.0, cfg)
    assert found is True
    assert detail["trigger"] == round(float(df["close"].iloc[-1]), 2)
    assert detail["measured_move_target"] > 103.0


def test_breakout_retest_false_without_a_prior_breakout(cfg):
    df = make_breakout_retest_fixture()
    found, detail = breakout_retest(df, 500.0, cfg)  # never traded anywhere near this
    assert found is False
    assert detail == {}


def test_breakout_retest_false_with_no_remembered_level(cfg):
    df = make_breakout_retest_fixture()
    found, detail = breakout_retest(df, None, cfg)
    assert found is False


def make_vcp_fixture():
    def up(a, b, n):
        return np.linspace(a, b, n)

    def down(a, b, n):
        return np.linspace(a, b, n)

    p0 = 100.0
    p1 = 130.0
    leg1_lo = p1 * 0.88  # -12%
    p2 = leg1_lo * 1.35
    leg2_lo = p2 * 0.92  # -8%
    p3 = leg2_lo * 1.35
    leg3_lo = p3 * 0.95  # -5%
    p4 = leg3_lo * 1.30
    closes = np.concatenate(
        [
            up(p0, p1, 20), down(p1, leg1_lo, 10),
            up(leg1_lo, p2, 20), down(p2, leg2_lo, 10),
            up(leg2_lo, p3, 20), down(p3, leg3_lo, 10),
            up(leg3_lo, p4, 15),
        ]
    )
    n = len(closes)
    vol = np.full(n, 1_000_000.0)
    vol[20:30] = 2_000_000.0   # leg 1: heavy volume on the decline
    vol[50:60] = 1_200_000.0   # leg 2: lighter
    vol[80:90] = 700_000.0     # leg 3: lightest — volume drying up
    return _df(closes, vol)


def test_vcp_multi_leg_detects_shrinking_depth_and_volume_dryup(cfg):
    df = make_vcp_fixture()
    found, detail = vcp_multi_leg(df, cfg)
    assert found is True
    assert "shrinking" in detail["description"]
    assert detail["trigger"] > 0
    assert detail["measured_move_target"] > detail["trigger"]


def test_vcp_multi_leg_false_when_depth_not_shrinking(cfg):
    # same shape but legs get DEEPER, not shrinking
    def up(a, b, n):
        return np.linspace(a, b, n)

    def down(a, b, n):
        return np.linspace(a, b, n)

    p0, p1 = 100.0, 130.0
    leg1_lo = p1 * 0.95   # -5%
    p2 = leg1_lo * 1.35
    leg2_lo = p2 * 0.88   # -12% (deeper, not shrinking)
    p3 = leg2_lo * 1.3
    closes = np.concatenate(
        [up(p0, p1, 20), down(p1, leg1_lo, 10), up(leg1_lo, p2, 20), down(p2, leg2_lo, 10), up(leg2_lo, p3, 15)]
    )
    df = _df(closes)
    found, detail = vcp_multi_leg(df, cfg)
    assert found is False


def make_rs_new_high_fixture():
    n = 260
    stock_up = np.linspace(100, 200, n - 20)
    stock_pull = np.linspace(200, 190, 20)  # stock itself pulls back ~5%
    stock = pd.Series(np.concatenate([stock_up, stock_pull]), index=_idx(n))

    bench_up = np.linspace(100, 150, n - 20)
    bench_decline = np.linspace(150, 120, 20)  # benchmark falls harder
    bench = pd.Series(np.concatenate([bench_up, bench_decline]), index=_idx(n))
    return stock, bench


def test_rs_new_high_is_the_pre_breakout_tell_when_price_lags(cfg):
    stock, bench = make_rs_new_high_fixture()
    r = rs_new_high(stock, bench, lookback=252)
    assert r["rs_new_high"] is True
    assert r["price_new_high"] is False
    assert r["pre_breakout_tell"] is True


def test_rs_new_high_false_when_both_confirm_together(cfg):
    n = 260
    stock = pd.Series(np.linspace(100, 200, n), index=_idx(n))  # monotonic new high every day
    bench = pd.Series(np.linspace(100, 120, n), index=_idx(n))
    r = rs_new_high(stock, bench, lookback=252)
    assert r["price_new_high"] is True
    assert r["pre_breakout_tell"] is False
