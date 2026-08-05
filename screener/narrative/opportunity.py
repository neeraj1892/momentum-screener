"""Current Opportunity / Execution Quality — plans/09 step 7. Splits "is
this a good trend?" (the existing structural `rating`) from "is *now* a
good time to act on it?" (new here). Pure normalization of fields already
in `health`/`risk`/`snapshot` — no new indicators. A missing input drops
out of the average rather than crashing or forcing a false-neutral 50.
"""

from __future__ import annotations

from .explain import build_explanation

OPPORTUNITY_RATINGS = ["Excellent", "Good", "Fair", "Poor", "Avoid"]
_RATING_CUTS = [(20.0, "Avoid"), (40.0, "Poor"), (60.0, "Fair"), (80.0, "Good")]


def _clamp(x: float) -> float:
    return round(max(5.0, min(95.0, x)), 1)


def _rating_from_score(score: float) -> str:
    for limit, label in _RATING_CUTS:
        if score < limit:
            return label
    return "Excellent"


def _opportunity_cfg(cfg):
    n = cfg.narrative if cfg.get("narrative") else None
    return n.opportunity if n and n.get("opportunity") else None


def _health_extended_pct(cfg) -> float:
    n = cfg.narrative if cfg.get("narrative") else None
    h = n.health if n and n.get("health") else None
    return float(h.extended_ext_pct) if h else 20.0


def build_opportunity(ctx, health: dict, risk: dict | None, trend, correction, cfg) -> dict:
    """{opportunity_score, execution_quality, opportunity_rating, why,
    what_would_improve}. Both scores clamped [5,95]."""
    o = _opportunity_cfg(cfg)
    extended_thresh = _health_extended_pct(cfg)
    chase_penalty_mult = float(o.chase_penalty_mult) if o else 2.0

    snapshot = ctx.snapshot
    close = snapshot.get("close")
    sma150 = snapshot.get("sma150")
    ext_pct = (
        (close - sma150) / sma150 * 100.0
        if (close and sma150 and sma150 == sma150)
        else None
    )

    base_quality = (health or {}).get("base_quality")
    breakout_readiness = (health or {}).get("breakout_readiness")
    pullback_quality = (health or {}).get("pullback_quality")
    risk_score = (risk or {}).get("score")

    parts = [
        v for v in (base_quality, breakout_readiness, pullback_quality) if v is not None
    ]
    opp = (sum(parts) / len(parts)) if parts else 50.0
    if risk_score is not None:
        opp = opp * 0.7 + (100.0 - risk_score) * 0.3

    chase_note = None
    if ext_pct is not None and ext_pct > extended_thresh:
        penalty = min((ext_pct - extended_thresh) * chase_penalty_mult, 60.0)
        opp -= penalty
        chase_note = f"{ext_pct:.0f}% above the 150-day MA — chase risk"
    opportunity_score = _clamp(opp)

    # Execution quality: liquidity proxy, ATR-based stop-distance friction,
    # gap risk (reuses the risk model's own gap component, not recomputed).
    adtv = snapshot.get("adtv_crore")
    atr_pct = snapshot.get("atr_pct")
    eq = 50.0
    if adtv is not None and adtv == adtv:
        eq += max(-20.0, min(20.0, (adtv - 5.0) * 2.0))
    if atr_pct is not None and atr_pct == atr_pct:
        eq -= max(0.0, min(20.0, (atr_pct - 2.0) * 5.0))
    gap_component = (risk or {}).get("components", {}).get("gap")
    if gap_component is not None:
        eq -= max(0.0, min(15.0, (gap_component - 50.0) * 0.3))
    execution_quality = _clamp(eq)

    opportunity_rating = _rating_from_score(min(opportunity_score, execution_quality))

    why_parts = []
    if parts:
        why_parts.append(f"base/breakout/pullback quality avg {sum(parts) / len(parts):.0f}")
    if risk_score is not None:
        why_parts.append(f"risk score {risk_score:.0f}")
    if chase_note:
        why_parts.append(chase_note)
    why = "; ".join(why_parts) if why_parts else "insufficient inputs for an opportunity read"

    what_would_improve = (
        "a pullback toward the 150-day MA before adding"
        if chase_note
        else "continued base/breakout health with contained risk"
    )

    supporting = [f"{name} {v:.0f}" for name, v in (
        ("base quality", base_quality),
        ("breakout readiness", breakout_readiness),
        ("pullback quality", pullback_quality),
    ) if v is not None and v >= 50]
    contradicting = [f"{name} {v:.0f}" for name, v in (
        ("base quality", base_quality),
        ("breakout readiness", breakout_readiness),
        ("pullback quality", pullback_quality),
    ) if v is not None and v < 50]
    if risk_score is not None and risk_score >= 50:
        contradicting.append(f"risk score {risk_score:.0f}")
    if chase_note:
        contradicting.append(chase_note)

    return {
        "opportunity_score": opportunity_score,
        "execution_quality": execution_quality,
        "opportunity_rating": opportunity_rating,
        "why": why,
        "what_would_improve": what_would_improve,
        "explanation": build_explanation(
            why=why,
            supporting=supporting,
            contradicting=contradicting,
            what_would_increase_confidence=what_would_improve,
            what_would_invalidate=chase_note or "a break of the base/breakout structure",
        ),
    }
