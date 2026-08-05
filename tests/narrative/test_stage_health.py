from screener.config import load_config
from screener.narrative.stage_health import stage_health
from screener.narrative.waves import Pivot, WaveLeg
import pandas as pd

CFG = load_config()


def _corrective_leg(pct_move):
    p0 = Pivot(pd.Timestamp("2024-01-01"), 100.0, "high")
    p1 = Pivot(pd.Timestamp("2024-01-05"), 100.0 * (1 + pct_move / 100), "low")
    return WaveLeg(p0, p1, "down" if pct_move < 0 else "up", "corrective", pct_move, None)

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
        "pullback_quality",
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


def test_pullback_quality_neutral_when_leg_not_corrective():
    h = stage_health(1, _CLEAN_STAGE2, None, _HIST, CFG)
    assert h["pullback_quality"] == 50.0


def test_pullback_quality_scores_shallow_pullback_higher_than_deep():
    shallow = stage_health(2, _CLEAN_STAGE2, _corrective_leg(-5.0), _HIST, CFG)
    deep = stage_health(2, _CLEAN_STAGE2, _corrective_leg(-25.0), _HIST, CFG)
    assert shallow["pullback_quality"] > deep["pullback_quality"]
