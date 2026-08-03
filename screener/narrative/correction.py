"""Correction classifier — labels a corrective leg as one of four kinds
(requirement 6). Pure function of the already-computed leg / stage / snapshot /
history; no new indicators. Returns None when the current leg is not corrective.
"""

from __future__ import annotations


def classify_correction(leg, stage, snapshot: dict, history: dict, cfg) -> dict | None:
    """None if the current leg is not corrective. Else
    {classification, why} where classification is one of 'Healthy Pullback' |
    'Normal Consolidation' | 'Distribution' | 'Potential Trend Failure'."""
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
        return {
            "classification": "Potential Trend Failure",
            "why": f"{depth_txt} on expanding volume with price back below the 150-day MA",
        }
    if stage in (3, 4):
        if deep:
            return {
                "classification": "Potential Trend Failure",
                "why": f"deep {depth_txt} inside a Stage {stage} structure",
            }
        return {
            "classification": "Distribution",
            "why": f"corrective leg inside a Stage {stage} (topping/declining) structure",
        }
    if rising_ma and not deep:
        return {
            "classification": "Healthy Pullback",
            "why": f"shallow {depth_txt} against a rising 150-day MA",
        }
    if not deep:
        return {
            "classification": "Normal Consolidation",
            "why": f"shallow {depth_txt} with a flat trend backdrop",
        }
    if volume_expanding:
        return {
            "classification": "Distribution",
            "why": f"deep {depth_txt} on expanding volume",
        }
    return {
        "classification": "Normal Consolidation",
        "why": f"{depth_txt} on quiet volume",
    }
