import pandas as pd

from screener.config import load_config
from screener.narrative.timelines import build_timelines
from screener.narrative.waves import Pivot, WaveLeg

CFG = load_config()
_HORIZONS = {
    "expected_pullback": "2-6 weeks",
    "trend_continuation": "6-12 months",
    "reassessment": "Weekly",
}


def _index(n):
    return pd.date_range("2024-01-01", periods=n, freq="B")


def _leg(idx, i0, i1, kind, price0, price1):
    p0 = Pivot(idx[i0], price0, "low" if price1 > price0 else "high")
    p1 = Pivot(idx[i1], price1, "high" if price1 > price0 else "low")
    direction = "up" if price1 >= price0 else "down"
    return WaveLeg(p0, p1, direction, kind, (price1 - price0) / price0 * 100, None)


def test_falls_back_to_stage_prior_when_too_few_legs():
    idx = _index(30)
    legs = [_leg(idx, 0, 10, "impulse", 100, 120)]
    result = build_timelines(legs, idx, 2, _HORIZONS, CFG)
    assert result["source"] == "stage prior"
    assert result["short_term_expectation"] == "2-6 weeks"
    assert result["review_frequency"] == "Weekly"


def test_measures_from_legs_when_enough_history():
    idx = _index(200)
    legs = [
        _leg(idx, 0, 20, "impulse", 100, 130),
        _leg(idx, 20, 30, "corrective", 130, 120),
        _leg(idx, 30, 55, "impulse", 120, 150),
        _leg(idx, 55, 65, "corrective", 150, 140),
    ]
    result = build_timelines(legs, idx, 2, _HORIZONS, CFG)
    assert result["source"] == "measured"
    assert result["bars"] > 0
    assert "weeks" in result["short_term_expectation"]
    assert "weeks" in result["intermediate_duration"]
    assert result["review_frequency"] == "Weekly"
