import pandas as pd

from screener.narrative.context import NarrativeContext
from screener.narrative.scenarios import build_scenarios
from screener.narrative.waves import Pivot, WaveLeg


def _leg(direction):
    p0 = Pivot(pd.Timestamp("2024-01-01"), 100.0, "low")
    p1 = Pivot(pd.Timestamp("2024-01-10"), 110.0, "high")
    return WaveLeg(p0, p1, direction, "impulse", 10.0, None)


def test_scenarios_sum_to_about_100_and_have_invalidation():
    ctx = NarrativeContext(
        stage=2,
        snapshot={},
        leg=_leg("up"),
        confluence={"consistent": True, "dominant_timeframe": "weekly"},
    )
    evidence = {"bullish": ["a", "b"], "bearish": ["c"], "evidence_score": 72.0}
    scenarios = build_scenarios(
        ctx, evidence, {"consistent": True, "dominant_timeframe": "weekly"}
    )
    assert len(scenarios) >= 2
    total = sum(s["probability"] for s in scenarios)
    assert abs(total - 100) < 1
    assert all(s["invalidation"] for s in scenarios)


def test_mixed_evidence_adds_range_bound_scenario():
    ctx = NarrativeContext(
        stage=2,
        snapshot={},
        leg=_leg("up"),
        confluence={"consistent": False, "dominant_timeframe": "daily"},
    )
    evidence = {"bullish": ["a"], "bearish": ["b"], "evidence_score": 50.0}
    scenarios = build_scenarios(
        ctx, evidence, {"consistent": False, "dominant_timeframe": "daily"}
    )
    names = [s["name"] for s in scenarios]
    assert any("Range" in n for n in names)
    assert abs(sum(s["probability"] for s in scenarios) - 100) < 1
