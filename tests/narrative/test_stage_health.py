from screener.config import load_config
from screener.narrative.stage_health import stage_health

CFG = load_config()

_CLEAN_STAGE2 = {
    "sma150_slope_pct": 3.0,
    "close": 110.0,
    "sma150": 100.0,
    "rel_volume": 1.6,
    "obv_rising": True,
    "rs_252d": 8.0,
    "atr_pct": 1.2,
    "dist_to_52w_high_pct": 3.0,
    "bb_squeeze": False,
}

_STAGE4 = {
    "sma150_slope_pct": -4.0,
    "close": 70.0,
    "sma150": 100.0,
    "rel_volume": 0.6,
    "obv_rising": False,
    "rs_252d": -9.0,
    "atr_pct": 3.5,
    "dist_to_52w_high_pct": 45.0,
    "bb_squeeze": False,
}

_HIST = {
    "longest_impulse_pct": 30.0,
    "longest_correction_pct": 10.0,
    "completed_cycles": 3,
}


def test_all_metrics_in_range():
    h = stage_health(2, _CLEAN_STAGE2, None, _HIST, CFG)
    assert set(h) == {
        "stage_health",
        "trend_quality",
        "base_quality",
        "accumulation_score",
        "distribution_risk",
        "breakout_readiness",
    }
    for v in h.values():
        assert 0 <= v <= 100


def test_clean_stage2_healthy_low_distribution():
    h = stage_health(2, _CLEAN_STAGE2, None, _HIST, CFG)
    assert h["stage_health"] > 60
    assert h["accumulation_score"] > 60
    assert h["distribution_risk"] < 40


def test_stage4_inverts():
    h = stage_health(4, _STAGE4, None, _HIST, CFG)
    assert h["distribution_risk"] > 60
    assert h["accumulation_score"] < 40
    assert h["base_quality"] <= 30


def test_missing_fields_degrade_to_neutral():
    h = stage_health(None, {}, None, {}, CFG)
    assert h["stage_health"] == 50.0
    assert h["trend_quality"] == 50.0
