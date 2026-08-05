import pandas as pd

from screener.config import load_config
from screener.narrative.context import NarrativeContext
from screener.narrative.opportunity import build_opportunity
from screener.narrative.rating import build_action, build_rating
from screener.narrative.waves import Pivot, WaveLeg

CFG = load_config()


def _impulse_leg():
    p0 = Pivot(pd.Timestamp("2024-01-01"), 100.0, "low")
    p1 = Pivot(pd.Timestamp("2024-02-01"), 140.0, "high")
    return WaveLeg(p0, p1, "up", "impulse", 40.0, None)


def test_strong_structure_but_extended_yields_poor_opportunity_and_non_buy_action():
    """The item-5 split: a Stage-2, high-evidence, 40%-extended case must
    keep 'Very Strong Technical Structure' (is this a good trend?) while
    opportunity_rating degrades to Poor-or-worse and action is not Buy
    (is now a good time to act?) — proving the split is real, not cosmetic."""
    snapshot = {"close": 140.0, "sma150": 100.0, "adtv_crore": 10.0, "atr_pct": 2.0}
    leg = _impulse_leg()
    confluence = {
        "consistent": True,
        "confluence_score": 90.0,
        "notes": [],
        "score_factors": [],
    }
    ctx = NarrativeContext(stage=2, snapshot=snapshot, leg=leg, confluence=confluence)
    evidence = {"evidence_score": 90.0, "bullish": ["a", "b", "c"], "bearish": []}

    rating = build_rating(ctx, evidence, confluence, CFG)
    assert rating["rating"] == "Very Strong Technical Structure"

    trend = {
        "short_term": "Uptrend",
        "long_term": "Uptrend",
        "intermediate": "Uptrend",
        "aligned": True,
        "conflict_note": "",
    }
    health = {"base_quality": 70.0, "breakout_readiness": 70.0, "pullback_quality": 50.0}
    risk = {
        "score": 50.0,
        "category": "Moderate",
        "components": {},
        "components_missing": [],
        "dominant_risk": None,
    }
    correction = None

    action = build_action(ctx, trend, correction, health, evidence, CFG)
    assert action["action"] != "Buy"

    opp = build_opportunity(ctx, health, risk, trend, correction, CFG)
    assert opp["opportunity_rating"] in ("Poor", "Avoid")
    assert 5 <= opp["opportunity_score"] <= 95
    assert 5 <= opp["execution_quality"] <= 95


def test_missing_inputs_degrade_gracefully_not_crash():
    ctx = NarrativeContext(stage=None, snapshot={}, leg=None, confluence={})
    opp = build_opportunity(ctx, {}, None, {}, None, CFG)
    assert 5 <= opp["opportunity_score"] <= 95
    assert 5 <= opp["execution_quality"] <= 95
    assert opp["opportunity_rating"] in (
        "Excellent",
        "Good",
        "Fair",
        "Poor",
        "Avoid",
    )
