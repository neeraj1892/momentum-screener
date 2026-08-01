"""System-generated trading levels with full provenance.

Reuses the EXISTING plan engine (`scoring.recommender.build_trade_plan`) —
no duplicated level math. Every suggestion carries value, confidence,
reason, and method, and is stored alongside (never instead of) advisory
values.
"""
from __future__ import annotations

from ...core.utils import clamp
from ...filters.trend import ema_alignment
from ...indicators.engine import compute_snapshot
from ...scoring.recommender import build_trade_plan


def suggest_levels(df, benchmark, cfg) -> dict:
    """-> {"entry": {...}, "target": {...}, "stop_loss": {...}} suggestions."""
    snap = compute_snapshot(df, benchmark, cfg)
    plan = build_trade_plan(df, snap, cfg)
    aligned, _ = ema_alignment(snap)

    base_conf = clamp(50 + plan["reward_risk"] * 10 + (10 if aligned else 0)
                      + (5 if snap["adx"] >= 25 else 0), 0, 95)
    ema20_dist = (snap["close"] / snap["ema20"] - 1) * 100

    entry = round(sum(plan["buy_zone"]) / 2, 2)
    return {
        "entry": {
            "value": entry,
            "confidence": round(base_conf, 0),
            "reason": f"middle of the pullback buy zone, {ema20_dist:+.1f}% "
                      f"vs 20 EMA with ATR {snap['atr_pct']:.1f}% of price",
            "method": "20 EMA buy zone + ATR (recommender plan engine)",
            "source": "System Generated",
        },
        "target": {
            "value": plan["target_2"],
            "confidence": round(clamp(base_conf - 3, 0, 95), 0),
            "reason": f"{plan['expected_upside_pct']}% structural upside from "
                      f"resistance distance ({snap['dist_to_52w_high_pct']:.1f}% "
                      "to 52w high) and ATR projection",
            "method": "Resistance + ATR projection (recommender plan engine)",
            "source": "System Generated",
        },
        "stop_loss": {
            "value": plan["stop_loss"],
            "confidence": round(clamp(base_conf + 2, 0, 95), 0),
            "reason": f"below the {int(cfg.patterns.base_lookback)}-session "
                      f"base low / {float(cfg.targets.stop_atr_multiple):.0f}x "
                      f"ATR ({plan['risk_pct']}% risk)",
            "method": "Swing low + ATR buffer (recommender plan engine)",
            "source": "System Generated",
        },
    }


def build_level_provenance(advisory: dict, suggestions: dict | None) -> dict:
    """Merge advisory values (never overwritten) with system suggestions.

    -> {field: {"advisory": float|None, "system": {...}|None,
                "used": "advisory"|"system"|None, "difference_pct": float|None}}
    """
    out = {}
    for field in ("entry", "target", "stop_loss"):
        adv = advisory.get(field)
        sys_s = (suggestions or {}).get(field)
        diff = None
        if adv is not None and sys_s is not None and adv:
            diff = round((sys_s["value"] / float(adv) - 1) * 100, 2)
        out[field] = {
            "advisory": float(adv) if adv is not None else None,
            "system": sys_s,
            "used": "advisory" if adv is not None
                    else ("system" if sys_s is not None else None),
            "difference_pct": diff,
        }
    return out
