"""Runtime consistency validator — plans/09 step 10. A cheap set of
sanity checks over an already-built NarrativeResult, catching internal
contradictions (a false-certain score, a hidden divergence, an
uncalibrated action rendered without its disclaimer) before they reach a
user. Warn in production (pipeline.py), fail in tests — this module
itself never raises, it only reports violated rule names.
"""

from __future__ import annotations

_STRONG_RATINGS = {"Very Strong Technical Structure", "Strong Technical Structure"}

# Disclaimer phrasing that explains what the engine is *not* — legitimate
# even though it contains the word "Elliott". Only a claim outside these
# phrases counts as a violation of rule 8.
_ELLIOTT_DISCLAIMERS = (
    "not a validated Elliott count",
    "not a validated Elliott Wave count",
    "NOT a rule-validated Elliott Wave engine",
)


def _has_elliott_claim(text: str) -> bool:
    cleaned = text
    for phrase in _ELLIOTT_DISCLAIMERS:
        cleaned = cleaned.replace(phrase, "")
    return "Elliott" in cleaned


def _exposed_scores(n) -> dict:
    return {
        "confluence_score": n.confluence_score,
        "evidence_score": n.evidence_score,
        "narrative_score": n.narrative_score,
        "structural_quality": n.structural_quality,
        "wave_confidence_pct": n.wave_confidence * 100,
        "risk_score": n.risk_score,
    }


def validate_narrative(result) -> list:
    """Returns the names of violated rules — an empty list means clean."""
    violations: list = []
    n = result

    for name, score in _exposed_scores(n).items():
        if score is None or not (5 <= score <= 95):
            violations.append(f"score_out_of_range:{name}")

    if n.risk_score is None or n.risk_score == 0:
        violations.append("risk_score_zero_or_absent")

    if n.action_calibrated is False and not n.action_disclaimer:
        violations.append("uncalibrated_action_missing_disclaimer")

    if (
        n.rating in _STRONG_RATINGS
        and n.trend_short == "Downtrend"
        and not n.trend_conflict_note
    ):
        violations.append("strong_rating_hides_short_term_downtrend")

    if n.action == "Wait" and (n.opportunity or {}).get("opportunity_rating") == "Excellent":
        violations.append("wait_action_with_top_tier_opportunity")

    if "Unknown" in (n.trend_long, n.trend_intermediate, n.trend_short):
        violations.append("bare_unknown_trend_horizon")

    why_candidates = [
        (n.rating_rationale or {}).get("why"),
        (n.correction or {}).get("why") if n.correction else None,
        ((n.wave_read or {}).get("primary") or {}).get("why_selected"),
        (n.opportunity or {}).get("why"),
    ]
    if any(c is not None and not c for c in why_candidates):
        violations.append("empty_why_on_a_present_score")

    user_facing_text = " ".join(
        str(v) for v in (n.primary_wave, n.alternate_wave, n.narrative_text) if v
    )
    if _has_elliott_claim(user_facing_text):
        violations.append("user_facing_elliott_claim")

    return violations
