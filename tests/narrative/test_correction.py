import pandas as pd

from screener.config import load_config
from screener.narrative.correction import classify_correction
from screener.narrative.waves import Pivot, WaveLeg

CFG = load_config()


def _leg(kind, direction, pct):
    p0 = Pivot(pd.Timestamp("2024-01-01"), 100.0, "low")
    p1 = Pivot(pd.Timestamp("2024-01-10"), 100.0 + pct, "high")
    return WaveLeg(p0, p1, direction, kind, pct, None)


def test_non_corrective_leg_returns_none():
    leg = _leg("impulse", "up", 20.0)
    assert classify_correction(leg, 2, {"sma150_slope_pct": 2.0}, {}, CFG) is None
    assert classify_correction(None, 2, {}, {}, CFG) is None


def test_shallow_pullback_on_rising_ma_is_healthy():
    leg = _leg("corrective", "down", -5.0)
    snap = {"sma150_slope_pct": 3.0, "close": 110.0, "sma150": 100.0, "rel_volume": 0.7}
    hist = {"longest_impulse_pct": 30.0}
    res = classify_correction(leg, 2, snap, hist, CFG)
    assert res["classification"] == "Healthy Pullback"
    assert res["why"]


def test_deep_down_volume_stage4_is_trend_failure():
    leg = _leg("corrective", "down", -25.0)
    snap = {"sma150_slope_pct": -4.0, "close": 80.0, "sma150": 100.0, "rel_volume": 1.6}
    hist = {"longest_impulse_pct": 30.0}
    res = classify_correction(leg, 4, snap, hist, CFG)
    assert res["classification"] == "Potential Trend Failure"


def test_deep_pullback_on_still_rising_unbroken_ma_is_trend_weakening():
    """Plan 09 step 5: deep-ish but the MA is still rising and unbroken —
    trend intact but degrading, distinct from Healthy Pullback (shallow)
    and Potential Trend Failure (broken MA / stage 3-4)."""
    leg = _leg("corrective", "down", -20.0)
    snap = {"sma150_slope_pct": 2.0, "close": 90.0, "sma150": 85.0, "rel_volume": 0.9}
    hist = {"longest_impulse_pct": 30.0}
    res = classify_correction(leg, 2, snap, hist, CFG)
    assert res["classification"] == "Trend Weakening"
    assert res["why"]
