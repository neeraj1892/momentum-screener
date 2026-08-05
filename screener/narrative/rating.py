"""Decision support rating — one final actionable label from a fixed
vocabulary, derived from evidence_score/confluence/stage, not a new
independent judgment call.

# ponytail: literature-heuristic thresholds (config.yaml narrative.rating),
# same spirit as stage_analysis's thresholds — tunable, not backtested.
"""

from __future__ import annotations

from .context import NarrativeContext
from .explain import build_explanation

RATINGS = [
    "Very Strong Technical Structure",
    "Strong Technical Structure",
    "Constructive",
    "Neutral",
    "Weakening",
    "Distribution",
    "High Risk",
    "Avoid",
]


def build_rating(ctx: NarrativeContext, evidence: dict, confluence: dict, cfg) -> dict:
    r = cfg.narrative.rating
    score = evidence["evidence_score"]
    consistent = bool(confluence.get("consistent"))

    if ctx.stage == 2:
        if score >= float(r.stage2_min_evidence_very_strong) and consistent:
            rating = "Very Strong Technical Structure"
        elif score >= float(r.stage2_min_evidence_strong):
            rating = "Strong Technical Structure"
        elif score >= 50:
            rating = "Constructive"
        else:
            rating = "Neutral"
    elif ctx.stage == 1:
        rating = "Constructive" if score >= 50 else "Neutral"
    elif ctx.stage == 3:
        rating = (
            "Weakening" if score >= float(r.weak_evidence_high_risk) else "Distribution"
        )
    elif ctx.stage == 4:
        if score <= float(r.weak_evidence_avoid):
            rating = "Avoid"
        elif score <= float(r.weak_evidence_high_risk):
            rating = "High Risk"
        else:
            rating = "Distribution"
    else:
        rating = "Neutral"

    top_contributing = (
        evidence["bullish"][:3] if score >= 50 else evidence["bearish"][:3]
    )
    confidence_reducers = list(confluence.get("notes", []))
    if score < 50 and evidence["bullish"]:
        confidence_reducers.append(
            f"partially offset by: {', '.join(evidence['bullish'][:2])}"
        )
    if score >= 50 and evidence["bearish"]:
        confidence_reducers.append(
            f"partially offset by: {', '.join(evidence['bearish'][:2])}"
        )

    why = (
        f"stage {ctx.stage}, evidence score {score:.0f}/100, "
        f"timeframes {'aligned' if consistent else 'not aligned'}"
    )
    what_would_improve = (
        "sustained close above the 150-day MA with rising volume and timeframe alignment"
        if score < 50
        else "continued volume expansion and multi-timeframe agreement"
    )
    invalidation = (
        "a close back below the 150-day MA on rising volume"
        if score >= 50
        else "a close back above the 150-day MA on rising volume"
    )

    return {
        "rating": rating,
        "why": why,
        "top_contributing_evidence": top_contributing,
        "confidence_reducers": confidence_reducers,
        "what_would_improve": what_would_improve,
        "invalidation": invalidation,
        "explanation": build_explanation(
            why=why,
            supporting=top_contributing,
            contradicting=confidence_reducers,
            what_would_increase_confidence=what_would_improve,
            what_would_invalidate=invalidation,
        ),
    }


_ACTION_DISCLAIMER = (
    "Heuristic suggestion — not backtested. See the stage label for the raw call."
)


def _action_calibrated(cfg) -> bool:
    """Plan 10 Phase 8: the ONLY condition under which the `action`
    heuristic tag may disappear is the within-Stage-2 test (B2) clearing
    its embargoed holdout — see `backtest.gate()`. A validated stage
    classifier or evidence block does not license flipping this."""
    from .backtest import resolve_calibration

    artifact = resolve_calibration(cfg)
    return bool(artifact and artifact.get("per_component_calibrated", {}).get("action"))

PORTFOLIO_ROLES = [
    "New Position",
    "Add on Pullback",
    "Hold Existing",
    "Partial Profit Booking",
    "Watchlist",
]


def build_portfolio_role(
    stage, opportunity_rating: str | None, extension_pct: float | None, correction: dict | None, cfg
) -> str:
    """Deterministic re-presentation of (stage, opportunity_rating,
    extension, correction) for portfolio context — item 19. NOT an
    independent signal, and it never reads positions.yaml (the engine has
    no idea what you actually hold; this is generic guidance only)."""
    corr = correction.get("classification") if correction else None
    h = (
        cfg.narrative.health
        if cfg.get("narrative") and cfg.narrative.get("health")
        else None
    )
    extended_thresh = float(h.extended_ext_pct) if h else 20.0
    extended = extension_pct is not None and extension_pct > extended_thresh

    if stage == 1:
        return "Watchlist"
    if stage == 2:
        if corr in ("Distribution", "Potential Trend Failure"):
            return "Partial Profit Booking"
        if extended:
            return "Hold Existing"
        if corr in ("Healthy Pullback", "Trend Weakening"):
            return "Add on Pullback"
        if opportunity_rating in ("Excellent", "Good"):
            return "New Position"
        return "Hold Existing"
    if stage == 3:
        return "Partial Profit Booking"
    if stage == 4:
        return "Watchlist"
    return "Watchlist"


def build_action(ctx, trend_status, correction, stage_health, evidence, cfg) -> dict:
    """Reconciles the three trend horizons into ONE action verb from a fixed
    six-value vocabulary. Derived from stage/trend/correction — NOT a validated
    trade signal (calibrated is a hard False; see plan 07 Honesty Contract and
    plan 08 Calibration Gate). Every surface that shows `action` must also show
    the qualifier keyed off `calibrated`."""
    stage = ctx.stage
    short = trend_status.get("short_term")
    corr = correction.get("classification") if correction else None

    snapshot = ctx.snapshot
    close = snapshot.get("close")
    sma150 = snapshot.get("sma150")
    high_52w = snapshot.get("high_52w")
    ext_pct = (
        (close - sma150) / sma150 * 100
        if (close and sma150 and sma150 == sma150)
        else None
    )
    h = (
        cfg.narrative.health
        if cfg.get("narrative") and cfg.narrative.get("health")
        else None
    )
    extended = ext_pct is not None and ext_pct > (
        float(h.extended_ext_pct) if h else 20.0
    )

    vol_mult = float(h.vol_expansion) if h else 1.2

    if stage == 1:
        action = "Watchlist"
        driver = "Basing structure — no trend to buy into yet."
        conditions = (
            [
                f"close above the flattening 150-day MA (₹{sma150:.2f}) on "
                f">{vol_mult:.1f}× volume → Buy"
            ]
            if sma150 is not None and sma150 == sma150
            else ["breakout above base resistance on rising volume → Buy"]
        )
    elif stage == 2:
        if short == "Uptrend":
            if extended:
                action = "Hold"
                driver = (
                    "Stage 2 uptrend but extended above the 150-day MA — chase risk."
                )
                conditions = [
                    "a pullback toward the rising 150-day MA → Buy",
                    "weekly close below the 150-day MA → Reduce",
                ]
            else:
                action = "Buy"
                driver = (
                    "Stage 2 advance, short-term trend up, room above the 150-day MA."
                )
                conditions = [
                    "close above the 52-week high on >1.5× volume → add",
                    "weekly close below the 150-day MA → Reduce",
                ]
        elif corr in ("Distribution", "Potential Trend Failure"):
            action = "Reduce"
            driver = f"Long-term uptrend but the pullback reads as {corr}."
            conditions = ["reclaim of the 150-day MA on rising volume → Hold"]
        else:
            action = "Hold"
            driver = (
                "Long-term uptrend intact; short-term pullback looks orderly "
                "(buy-the-dip candidate)."
            )
            conditions = [
                "hold above the 150-day MA then a higher high → Buy",
                "weekly close below the 150-day MA → Reduce",
            ]
    elif stage == 3:
        action = "Reduce"
        driver = "Stage 3 topping — distribution risk rising."
        conditions = ["a decisive reclaim of the highs on expanding volume → Hold"]
    elif stage == 4:
        action = "Avoid"
        driver = "Stage 4 decline — long-only screener, no entries here."
        conditions = [
            "Stage 1 basing re-forms above a flattening 150-day MA → Watchlist"
        ]
    else:
        action = "Wait"
        driver = "Stage unresolved or timeframes mixed — no clear call."
        if sma150 is not None and high_52w is not None and sma150 == sma150:
            conditions = [
                f"sustained close above ₹{sma150:.2f} (150-day MA) or a new high "
                f"above ₹{high_52w:.2f}, on >{vol_mult:.1f}× volume → reassess"
            ]
        else:
            conditions = ["a clear stage classification emerges → reassess"]

    constructive = {"Buy", "Hold", "Watchlist"}
    supporting, contradicting = (
        (evidence.get("bullish", [])[:3], evidence.get("bearish", [])[:3])
        if action in constructive
        else (evidence.get("bearish", [])[:3], evidence.get("bullish", [])[:3])
    )

    return {
        "action": action,
        "conditions_to_change": conditions,
        "primary_driver": driver,
        "calibrated": _action_calibrated(cfg),  # plan 10 Phase 8 — B2 holdout gate
        "disclaimer": _ACTION_DISCLAIMER,
        "extension_pct": ext_pct,
        "explanation": build_explanation(
            why=driver,
            supporting=supporting,
            contradicting=contradicting,
            what_would_increase_confidence=conditions[0] if conditions else "",
            what_would_invalidate=conditions[-1] if conditions else "",
        ),
    }
