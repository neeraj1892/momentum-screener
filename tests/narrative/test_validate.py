from screener.narrative import NarrativeResult
from screener.narrative.validate import validate_narrative


def _base_result(**overrides) -> NarrativeResult:
    defaults = dict(
        symbol="TEST",
        stage=2,
        primary_wave="Likely impulse leg, up (heuristic, not a validated Elliott count)",
        alternate_wave=None,
        wave_confidence=0.7,
        dominant_timeframe="weekly",
        structural_consistency=True,
        confluence_score=80.0,
        structural_quality=70.0,
        narrative_score=75.0,
        evidence_score=80.0,
        risk_score=40.0,
        rating="Constructive",
        rating_rationale={"why": "stage 2, evidence score 80/100"},
        narrative_text="some plain narrative text",
        trend_long="Uptrend",
        trend_intermediate="Uptrend",
        trend_short="Uptrend",
        trend_conflict_note="",
        action="Hold",
        action_calibrated=False,
        action_disclaimer="Heuristic suggestion — not backtested.",
        correction=None,
        wave_read={"primary": {"why_selected": "scored higher"}, "alternates": []},
        opportunity={"opportunity_rating": "Fair", "why": "moderate quality"},
    )
    defaults.update(overrides)
    return NarrativeResult(**defaults)


def test_clean_result_has_zero_violations():
    result = _base_result()
    assert validate_narrative(result) == []


def test_contradictory_record_returns_at_least_three_violations():
    result = _base_result(
        rating="Very Strong Technical Structure",
        trend_short="Downtrend",
        trend_conflict_note="",
        risk_score=0.0,
    )
    violations = validate_narrative(result)
    assert len(violations) >= 3
    assert "risk_score_zero_or_absent" in violations
    assert "strong_rating_hides_short_term_downtrend" in violations


def test_uncalibrated_action_without_disclaimer_flagged():
    result = _base_result(action_disclaimer="")
    assert "uncalibrated_action_missing_disclaimer" in validate_narrative(result)


def test_bare_unknown_trend_flagged():
    result = _base_result(trend_short="Unknown")
    assert "bare_unknown_trend_horizon" in validate_narrative(result)


def test_wait_with_excellent_opportunity_flagged():
    result = _base_result(
        action="Wait", opportunity={"opportunity_rating": "Excellent", "why": "x"}
    )
    assert "wait_action_with_top_tier_opportunity" in validate_narrative(result)


def test_user_facing_elliott_claim_flagged():
    result = _base_result(primary_wave="Elliott wave 3 of 5")
    assert "user_facing_elliott_claim" in validate_narrative(result)
