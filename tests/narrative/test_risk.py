from screener.config import load_config
from screener.narrative.risk import assess_risk

CFG = load_config()

_LOW_RISK_SNAP = {
    "atr_pct": 1.0,
    "adtv_crore": 30.0,
    "close": 100.0,
    "sma150": 98.0,
}
_HIGH_RISK_SNAP = {
    "atr_pct": 6.0,
    "adtv_crore": 0.5,
    "close": 130.0,
    "sma150": 100.0,
}
_HEALTH = {"distribution_risk": 30.0}
_HEALTH_STAGE4 = {"distribution_risk": 80.0}


def test_score_always_in_5_95_range():
    r = assess_risk(2, _LOW_RISK_SNAP, None, {}, _HEALTH, CFG)
    assert 5 <= r["score"] <= 95
    r2 = assess_risk(4, _HIGH_RISK_SNAP, None, {}, _HEALTH_STAGE4, CFG)
    assert 5 <= r2["score"] <= 95


def test_all_inputs_missing_yields_midrange_not_crash_not_zero():
    r = assess_risk(None, {}, None, {}, {}, CFG)
    assert 5 <= r["score"] <= 95
    assert r["components"] == {}
    assert set(r["components_missing"]) == {
        "market",
        "volatility",
        "liquidity",
        "gap",
        "event",
        "structural",
    }
    assert "missing" in r["why"] or r["why"] == "no risk inputs available"


def test_stage4_high_atr_thin_volume_scores_higher_than_stage2_low_atr_liquid():
    high = assess_risk(4, _HIGH_RISK_SNAP, None, {}, _HEALTH_STAGE4, CFG)
    low = assess_risk(2, _LOW_RISK_SNAP, None, {}, _HEALTH, CFG)
    assert high["score"] > low["score"]


def test_weights_renormalize_to_one_when_a_component_drops():
    # only 'structural' available (no snapshot fields, no regime, no earnings)
    r = assess_risk(2, {}, None, {}, _HEALTH, CFG)
    assert r["components_missing"] == ["market", "volatility", "liquidity", "gap", "event"]
    assert list(r["components"]) == ["structural"]
    # with a single surviving component, its renormalized weight is 1.0, so
    # the score is exactly that component's value (clamped)
    assert r["score"] == round(min(95.0, max(5.0, _structural_only_value(r))), 1)


def _structural_only_value(r):
    return r["components"]["structural"]
