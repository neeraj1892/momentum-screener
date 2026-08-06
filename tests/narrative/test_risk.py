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


def test_weights_renormalize_when_coverage_is_still_sufficient():
    """A single dropped component still renormalizes over the survivors —
    that behaviour is unchanged, and `event` is absent whenever no earnings
    calendar is loaded, which is the common case."""
    r = assess_risk(
        2, _LOW_RISK_SNAP, None, {}, _HEALTH, CFG, regime={"label": "bull"}
    )
    assert r["components_missing"] == ["event"]
    assert r["sufficient"] is True
    assert r["category"] != "Insufficient data"
    weights = {"market": 0.15, "volatility": 0.20, "liquidity": 0.15,
               "gap": 0.15, "structural": 0.25}
    total = sum(weights.values())
    expected = sum(r["components"][k] * (w / total) for k, w in weights.items())
    assert r["score"] == round(min(95.0, max(5.0, expected)), 1)


def test_mostly_missing_inputs_report_insufficient_not_a_confident_low_score():
    """Only 'structural' available = 25% of the model's weight. Renormalizing
    that to a confident number is how a deep-liquid, low-ATR large cap with no
    stage and no SMA-150 used to score 5.9 -> "Very Low": missing data
    presented as the safest possible reading."""
    r = assess_risk(2, {}, None, {}, _HEALTH, CFG)
    assert r["components_missing"] == ["market", "volatility", "liquidity", "gap", "event"]
    assert list(r["components"]) == ["structural"]
    assert r["sufficient"] is False
    assert r["category"] == "Insufficient data"
    assert r["score"] == 50.0
    assert "too little to score" in r["why"]


def test_thin_evidence_never_reads_as_very_low_risk():
    """The exact measured regression: volatility + liquidity only (35% of the
    weight) on a liquid, low-volatility large cap."""
    r = assess_risk(
        None,
        {"atr_pct": 1.6, "adtv_crore": 400.0, "close": 1500.0, "sma150": float("nan")},
        None, {}, {}, CFG, regime=None,
    )
    assert r["category"] == "Insufficient data"
    assert r["score"] == 50.0
    assert r["category"] != "Very Low"


def test_seven_class_regime_label_still_scores_market_risk():
    """A 7-class trend label used to miss the legacy {bull,caution,bear} map
    entirely and silently drop market risk from the model."""
    r = assess_risk(
        2, _LOW_RISK_SNAP, None, {}, _HEALTH, CFG, regime={"label": "Strong Bull"}
    )
    assert "market" in r["components"]
    assert "market" not in r["components_missing"]
