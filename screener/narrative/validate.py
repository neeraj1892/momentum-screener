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


# Fields measured byte-identical across 6 unrelated stocks (pharma, 2x NBFC,
# sugar, EV, diversified financials) while health/trend-quality/base/
# accumulation varied. Per-symbol validation cannot catch that: each value was
# individually legal. A field that never varies across a cohort is not a score.
#
# STRICT fields are built from continuous magnitudes, so they must genuinely
# discriminate: no single value may dominate the cohort.
_COHORT_STRICT_FIELDS = (
    "evidence_score",
    "narrative_score",
    "risk_score",
    "why_this_stock",
    "primary_thesis",
)
# WEAK fields legitimately have coarse resolution and must only avoid being
# perfectly constant. Confluence measures cross-timeframe agreement, and at the
# live-scan lookback weekly/monthly stages are unavailable for EVERY symbol
# (`timeframes_effective` == 1 across the board), so the information is missing
# equally — a near-constant confluence is then the honest reading, and forcing
# variance into it would just restore the fake precision this check exists to
# catch. `timeframes_effective` is exposed per symbol so that weakness is
# visible rather than implied.
_COHORT_WEAK_FIELDS = (
    "confluence_score",
    "structural_quality",
    "wave_confidence",
    "trend_intermediate",
)
_COHORT_MIN_SYMBOLS = 20
_COHORT_MAX_MODE_SHARE = 0.6


def _cohort_value(result, field: str):
    if field == "why_this_stock":
        return " | ".join(result.why_this_stock or [])
    if field == "primary_thesis":
        return (result.thesis_summary or {}).get("primary_thesis")
    if field == "wave_confidence":
        return round((result.wave_confidence or 0) * 100, 1)
    return getattr(result, field, None)


def validate_narrative_cohort(results: list) -> list:
    """Cross-symbol degeneracy check over a whole scan's NarrativeResults.

    Returns violated rule names (empty = clean), same contract as
    `validate_narrative`: warn in production, fail in tests, never raise.
    Only meaningful on a real cohort — below `_COHORT_MIN_SYMBOLS` a constant
    field is unremarkable, so it reports nothing.
    """
    violations: list = []
    results = [r for r in results if r is not None]
    if len(results) < _COHORT_MIN_SYMBOLS:
        return violations

    for field in _COHORT_STRICT_FIELDS + _COHORT_WEAK_FIELDS:
        present = [
            v for v in (_cohort_value(r, field) for r in results) if v is not None
        ]
        if not present:
            continue
        distinct = {str(v) for v in present}
        if len(distinct) == 1:
            violations.append(f"cohort_field_constant:{field}")
            continue
        if field in _COHORT_WEAK_FIELDS:
            continue
        mode_share = max(
            sum(1 for v in present if str(v) == d) for d in distinct
        ) / len(present)
        if mode_share > _COHORT_MAX_MODE_SHARE:
            violations.append(f"cohort_field_degenerate:{field}")
    return violations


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
