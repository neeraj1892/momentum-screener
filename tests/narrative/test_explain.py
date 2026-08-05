import pandas as pd

from screener.config import load_config
from screener.narrative.context import NarrativeContext
from screener.narrative.correction import classify_correction
from screener.narrative.explain import build_explanation
from screener.narrative.opportunity import build_opportunity
from screener.narrative.rating import build_action, build_rating
from screener.narrative.waves import Pivot, WaveLeg, wave_read

CFG = load_config()
_EXPECTED_KEYS = {
    "why",
    "supporting",
    "contradicting",
    "what_would_increase_confidence",
    "what_would_invalidate",
}


def test_build_explanation_shape():
    e = build_explanation("because", ["a"], ["b"], "more x", "less y")
    assert set(e) == _EXPECTED_KEYS


def _corrective_leg():
    p0 = Pivot(pd.Timestamp("2024-01-01"), 100.0, "high")
    p1 = Pivot(pd.Timestamp("2024-01-05"), 90.0, "low")
    return WaveLeg(p0, p1, "down", "corrective", -10.0, None)


def test_correction_carries_explanation():
    leg = _corrective_leg()
    snap = {"sma150_slope_pct": 3.0, "close": 92.0, "sma150": 85.0, "rel_volume": 0.8}
    res = classify_correction(leg, 2, snap, {"longest_impulse_pct": 30.0}, CFG)
    assert set(res["explanation"]) == _EXPECTED_KEYS


def test_rating_carries_explanation():
    ctx = NarrativeContext(stage=2, snapshot={}, leg=None, confluence={"consistent": True, "notes": []})
    evidence = {"bullish": ["a"], "bearish": [], "evidence_score": 80.0}
    res = build_rating(ctx, evidence, {"consistent": True, "notes": []}, CFG)
    assert set(res["explanation"]) == _EXPECTED_KEYS


def test_action_carries_explanation():
    ctx = NarrativeContext(stage=2, snapshot={"close": 100.0, "sma150": 95.0}, leg=None, confluence={"consistent": True})
    trend = {"long_term": "Uptrend", "intermediate": "Uptrend", "short_term": "Uptrend"}
    evidence = {"bullish": ["a"], "bearish": ["b"]}
    res = build_action(ctx, trend, None, {}, evidence, CFG)
    assert set(res["explanation"]) == _EXPECTED_KEYS


def test_opportunity_carries_explanation():
    ctx = NarrativeContext(stage=2, snapshot={"close": 100.0, "sma150": 95.0}, leg=None, confluence={})
    health = {"base_quality": 70.0, "breakout_readiness": 60.0, "pullback_quality": 50.0}
    risk = {"score": 40.0, "components": {}}
    res = build_opportunity(ctx, health, risk, {}, None, CFG)
    assert set(res["explanation"]) == _EXPECTED_KEYS


def test_wave_read_counts_carry_explanation():
    p0 = Pivot(pd.Timestamp("2024-01-01"), 100.0, "low")
    p1 = Pivot(pd.Timestamp("2024-01-10"), 120.0, "high")
    legs = [WaveLeg(p0, p1, "up", "impulse", 20.0, None)]
    wr = wave_read(legs, 0.7)
    assert set(wr["primary"]["explanation"]) == _EXPECTED_KEYS
    assert set(wr["alternates"][0]["explanation"]) == _EXPECTED_KEYS
