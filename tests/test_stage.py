from screener.config import load_config
from screener.indicators.engine import compute_snapshot
from screener.stage import classify_maturity, classify_stage
from tests.conftest import (
    make_basing,
    make_bull_benchmark,
    make_downtrend,
    make_topping,
    make_uptrend,
)


def _classify(df, cfg):
    snap = compute_snapshot(df, make_bull_benchmark(len(df)), cfg)
    return classify_stage(df, snap, cfg)


def test_uptrend_is_stage_2():
    cfg = load_config()
    assert _classify(make_uptrend(), cfg)["stage"] == 2


def test_downtrend_is_stage_4():
    cfg = load_config()
    assert _classify(make_downtrend(), cfg)["stage"] == 4


def test_downtrend_with_stray_higher_high_is_still_stage_4():
    # seed=9 produces a stray higher-high inside the swing lookback window
    # despite a clearly falling MA slope; a single noisy swing point must
    # not override the slope and reclassify a decline as basing.
    cfg = load_config()
    assert _classify(make_downtrend(seed=9), cfg)["stage"] == 4


def test_basing_is_stage_1():
    cfg = load_config()
    assert _classify(make_basing(), cfg)["stage"] == 1


def test_topping_is_stage_3():
    cfg = load_config()
    assert _classify(make_topping(), cfg)["stage"] == 3


def test_short_history_returns_none():
    cfg = load_config()
    assert _classify(make_uptrend(days=100), cfg) is None


def test_stage_result_includes_maturity_fields():
    cfg = load_config()
    result = _classify(make_uptrend(), cfg)
    assert result["sub_stage"] is not None
    assert result["sub_stage"].startswith("2")
    assert result["maturity_label"]


def test_stage2_maturity_early_vs_extended():
    cfg = load_config()
    snap_early = {"sma150": 100.0, "close": 104.0, "rsi": 60.0}
    snap_extended = {"sma150": 100.0, "close": 145.0, "rsi": 60.0}
    assert classify_maturity(2, snap_early, cfg)["sub_stage"] == "2A"
    assert classify_maturity(2, snap_extended, cfg)["sub_stage"] == "2D"


def test_stage2_maturity_rsi_forces_extended():
    cfg = load_config()
    snap = {"sma150": 100.0, "close": 103.0, "rsi": 80.0}
    assert classify_maturity(2, snap, cfg)["sub_stage"] == "2D"


def test_stage4_maturity_early_vs_capitulation():
    cfg = load_config()
    snap_early = {"sma150": 100.0, "close": 95.0, "low_52w": 60.0}
    snap_capitulation = {"sma150": 100.0, "close": 65.0, "low_52w": 60.0}
    assert classify_maturity(4, snap_early, cfg)["sub_stage"] == "4A"
    assert classify_maturity(4, snap_capitulation, cfg)["sub_stage"] == "4C"


def test_maturity_returns_none_without_sma150():
    cfg = load_config()
    assert classify_maturity(2, {"close": 100.0}, cfg) is None


def test_stage_result_includes_current_price_and_as_of():
    cfg = load_config()
    df = make_uptrend()
    result = _classify(df, cfg)
    assert result["current_price"] == round(float(df["close"].iloc[-1]), 2)
    assert result["as_of"] == str(df.index[-1].date())
