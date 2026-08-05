"""Correction classifier — labels a corrective leg as one of five kinds
(requirement 6, plus 'Trend Weakening' from plan 09 step 5). Pure function of
the already-computed leg / stage / snapshot / history; no new indicators.
Returns None when the current leg is not corrective.
"""

from __future__ import annotations

from .explain import build_explanation


def classify_correction(leg, stage, snapshot: dict, history: dict, cfg) -> dict | None:
    """None if the current leg is not corrective. Else
    {classification, why, explanation} where classification is one of
    'Healthy Pullback' | 'Trend Weakening' | 'Normal Consolidation' |
    'Distribution' | 'Potential Trend Failure'."""
    if leg is None or leg.kind != "corrective":
        return None

    h = (
        cfg.narrative.health
        if cfg.get("narrative") and cfg.narrative.get("health")
        else None
    )
    vol_exp = float(h.vol_expansion) if h else 1.2

    depth = abs(leg.pct_move)
    longest_impulse = history.get("longest_impulse_pct") or 0.0
    deep = depth > 0.618 * longest_impulse if longest_impulse else depth > 15.0

    slope = snapshot.get("sma150_slope_pct")
    rising_ma = slope is not None and slope == slope and slope > 0

    rel_vol = snapshot.get("rel_volume")
    volume_expanding = rel_vol is not None and rel_vol > vol_exp

    close = snapshot.get("close")
    sma150 = snapshot.get("sma150")
    broken_ma = (
        close is not None and sma150 is not None and sma150 == sma150 and close < sma150
    )

    depth_txt = f"{depth:.1f}% pullback"
    if deep and volume_expanding and broken_ma:
        classification = "Potential Trend Failure"
        why = f"{depth_txt} on expanding volume with price back below the 150-day MA"
    elif stage in (3, 4) and deep:
        classification = "Potential Trend Failure"
        why = f"deep {depth_txt} inside a Stage {stage} structure"
    elif stage in (3, 4):
        classification = "Distribution"
        why = f"corrective leg inside a Stage {stage} (topping/declining) structure"
    elif deep and rising_ma and not broken_ma:
        classification = "Trend Weakening"
        why = (
            f"deep {depth_txt} against a still-rising but tested 150-day MA "
            "— trend intact but degrading"
        )
    elif rising_ma and not deep:
        classification = "Healthy Pullback"
        why = f"shallow {depth_txt} against a rising 150-day MA"
    elif not deep:
        classification = "Normal Consolidation"
        why = f"shallow {depth_txt} with a flat trend backdrop"
    elif volume_expanding:
        classification = "Distribution"
        why = f"deep {depth_txt} on expanding volume"
    else:
        classification = "Normal Consolidation"
        why = f"{depth_txt} on quiet volume"

    supporting, contradicting = [], []
    (supporting if rising_ma else contradicting).append(
        "150-day MA rising" if rising_ma else "150-day MA not rising"
    )
    (contradicting if broken_ma else supporting).append(
        "price broke below the 150-day MA" if broken_ma else "price holding above the 150-day MA"
    )
    (contradicting if volume_expanding else supporting).append(
        "volume expanding on the dip" if volume_expanding else "volume not expanding on the dip"
    )

    return {
        "classification": classification,
        "why": why,
        "explanation": build_explanation(
            why=why,
            supporting=supporting,
            contradicting=contradicting,
            what_would_increase_confidence="a bounce off the 150-day MA on contracting volume",
            what_would_invalidate="a decisive close below the 150-day MA on expanding volume",
        ),
    }
