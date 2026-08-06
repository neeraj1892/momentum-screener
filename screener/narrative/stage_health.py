"""Stage-health metrics — seven 0-100 scores comparable across symbols, each a
pure normalization of fields already in `snapshot`/`stage`/`history`. No new
indicators (same discipline as stage.py::classify_maturity). A missing/NaN
input degrades that metric to a neutral 50, never a crash.
"""

from __future__ import annotations

from .evidence import _canonical_rs


def _clamp(x: float) -> float:
    # 5..95, matching evidence.py/opportunity.py/risk.py/waves.py -- caps
    # cosmetic to keep a false-certain 100/0 off screen (plan 11 review
    # remediation step 21; index.html's legend already promises this).
    return round(max(5.0, min(95.0, x)), 1)


def _num(snapshot: dict, key: str):
    v = snapshot.get(key)
    return v if (v is not None and v == v) else None  # v==v filters NaN


def _health_cfg(cfg):
    n = cfg.narrative if cfg.get("narrative") else None
    return n.health if n and n.get("health") else None


def stage_health(stage, snapshot: dict, leg, history: dict, cfg) -> dict:
    """All values 0-100 (clamped). Comparable across symbols."""
    h = _health_cfg(cfg)
    vol_exp = float(h.vol_expansion) if h else 1.2
    tight_atr = float(h.tight_atr_pct) if h else 2.0
    near_high = float(h.near_high_pct) if h else 20.0
    extended = float(h.extended_ext_pct) if h else 20.0

    slope = _num(snapshot, "sma150_slope_pct")
    close = _num(snapshot, "close")
    sma150 = _num(snapshot, "sma150")
    ext_pct = ((close - sma150) / sma150 * 100) if (close and sma150) else None
    rel_vol = _num(snapshot, "rel_volume")
    obv = bool(snapshot.get("obv_rising"))
    rs = _canonical_rs(snapshot)
    atr_pct = _num(snapshot, "atr_pct")
    dist_high = _num(snapshot, "dist_to_52w_high_pct")
    squeeze = bool(snapshot.get("bb_squeeze"))

    # stage_health: does the MA slope agree with the stage, and is the move sane?
    if stage is None or slope is None:
        sh = 50.0
    else:
        up_stage = stage in (1, 2)
        agree = (slope >= 0) if up_stage else (slope <= 0)
        sh = 50.0 + (min(abs(slope), 5.0) / 5.0 * 40.0) * (1 if agree else -1)
        if stage == 2 and ext_pct is not None and ext_pct > extended:
            sh -= min(ext_pct - extended, 30.0)  # blow-off penalty
    stage_health_v = _clamp(sh)

    # trend_quality: impulse-vs-correction dominance + slope magnitude
    li = history.get("longest_impulse_pct") or 0.0
    lc = history.get("longest_correction_pct") or 0.0
    if not history.get("completed_cycles"):
        tq = 50.0
    else:
        dominance = li / (li + lc) if (li + lc) else 0.5
        slope_mag = min(abs(slope or 0.0), 5.0) / 5.0
        tq = (dominance * 0.6 + slope_mag * 0.4) * 100
    trend_quality_v = _clamp(tq)

    # base_quality: tight, coiled, near a breakout — meaningless mid-decline
    if stage == 4:
        bq = 20.0
    else:
        bq = 50.0
        if squeeze:
            bq += 20.0
        if atr_pct is not None:
            bq += max(-15.0, min(15.0, (tight_atr - atr_pct) * 7.5))
        if dist_high is not None:
            bq += max(-15.0, min(15.0, (near_high - dist_high) * 0.75))
    base_quality_v = _clamp(bq)

    # accumulation_score: mirrors compose.py::_institutional_read thresholds
    acc = 50.0
    if rel_vol is not None:
        acc += max(-20.0, min(20.0, (rel_vol - 1.0) * 40.0))
    acc += 15.0 if obv else -15.0
    if rs is not None:
        acc += 15.0 if rs > 0 else -15.0
    accumulation_score_v = _clamp(acc)

    # distribution_risk: inverse of accumulation, raised in Stage 3/4
    dr = 50.0
    if rel_vol is not None and rel_vol < 0.8:
        dr += 15.0
    if not obv:
        dr += 15.0
    if rs is not None and rs < 0:
        dr += 15.0
    if stage in (3, 4):
        dr += 15.0
    if rel_vol is not None and rel_vol > vol_exp and obv:
        dr -= 20.0
    distribution_risk_v = _clamp(dr)

    # breakout_readiness: coiled near highs on rising volume
    br = 40.0
    if squeeze:
        br += 25.0
    if dist_high is not None:
        br += max(0.0, min(25.0, (near_high * 0.75 - dist_high) * 2.0))
    if rel_vol is not None and rel_vol > vol_exp:
        br += 15.0
    if stage == 4:
        br = min(br, 30.0)
    breakout_readiness_v = _clamp(br)

    # pullback_quality: a corrective leg's health — shallow vs. the prior
    # impulse, MA still rising and unbroken, volume contracting on the dip.
    # Neutral 50 when the current leg isn't corrective (a base isn't a
    # pullback) — mirrors base_quality's own Stage-4 special case above.
    if leg is None or leg.kind != "corrective":
        pq = 50.0
    else:
        depth = abs(leg.pct_move)
        depth_ratio = depth / li if li else 0.5
        pq = 50.0 + max(-25.0, min(25.0, (0.382 - depth_ratio) * 65.0))
        if slope is not None:
            pq += 15.0 if slope > 0 else -15.0
        if close is not None and sma150 is not None:
            pq += 10.0 if close >= sma150 else -10.0
        if rel_vol is not None:
            pq += 10.0 if rel_vol < 1.0 else -10.0
    pullback_quality_v = _clamp(pq)

    return {
        "stage_health": stage_health_v,
        "trend_quality": trend_quality_v,
        "base_quality": base_quality_v,
        "accumulation_score": accumulation_score_v,
        "distribution_risk": distribution_risk_v,
        "breakout_readiness": breakout_readiness_v,
        "pullback_quality": pullback_quality_v,
    }
