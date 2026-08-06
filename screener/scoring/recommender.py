"""Trade plan construction: entry zone, stop, targets, expected return,
confidence, and full explainability — all quantitative, no guessing.

Expected upside = min(distance to overhead resistance, ATR-projected move
over the holding horizon), clamped to the configured 5-10% band. Stops are
placed below structural support (base low) or 2x ATR, whichever is nearer
but still structural.
"""
from __future__ import annotations

import math

import pandas as pd

from ..indicators.engine import atr


def build_trade_plan(df: pd.DataFrame, snapshot: dict, cfg) -> dict:
    close = snapshot["close"]
    atr_val = snapshot["atr"]
    t = cfg.targets

    # --- Real buy-stop entry trigger (plan 11 step 21): computed FIRST so
    # stop/upside/entry-zone all derive from ONE basis (step 14 — see
    # below). If price hasn't cleared the breakout level yet, the actual
    # entry is a pending buy-stop AT that level with a cancel-by date, the
    # same pattern daytrade/engine.py already uses for its next-day
    # brackets.
    breakout_level = float(df["high"].tail(20).max())
    already_triggered = close >= breakout_level
    entry = close if already_triggered else breakout_level

    # --- Stop loss: structural support (zigzag pivot low) vs ATR multiple,
    # floored by a configurable minimum room-to-breathe (plan 11 step 21:
    # was a flat tail(30) close-min and a hardcoded 3% floor). Falls back to
    # the old close-min if too little history has formed a pivot yet.
    # Measured from `entry`, not `close` (step 14) — risk_pct below is
    # measured from entry, so the floor guaranteeing it must share that
    # basis, or a pending breakout's real risk could land under the floor
    # it was supposed to guarantee.
    from ..narrative.zigzag import last_swing_low

    zigzag_pct = float(cfg.narrative.zigzag_pct) if cfg.get("narrative") else 5.0
    pivot_low = last_swing_low(df, zigzag_pct)
    base_low = (
        pivot_low
        if pivot_low is not None
        else float(df["close"].tail(int(cfg.patterns.base_lookback)).min())
    )
    atr_stop = entry - float(t.stop_atr_multiple) * atr_val
    stop = max(atr_stop, base_low * 0.99)     # never below support shelf
    min_stop_floor_pct = float(cfg.risk.min_stop_floor_pct) if cfg.get("risk") else 3.0
    stop = min(stop, entry * (1 - min_stop_floor_pct / 100))

    # --- Expected upside: resistance distance vs ATR projection, from
    # `entry` (step 14) — the old close-basis let target_2 = entry *
    # high_52w / close, mathematically guaranteed ABOVE the very
    # resistance level that was supposed to cap it, whenever entry (a
    # pending buy-stop) sits above today's close.
    high_52w = snapshot["high_52w"]
    resistance_dist_pct = (high_52w / entry - 1) * 100
    horizon = (int(t.holding_days_min) + int(t.holding_days_max)) / 2
    # ATR random-walk projection with momentum drift factor sqrt(h)
    atr_proj_pct = (atr_val * math.sqrt(horizon) * 0.8) / entry * 100

    if resistance_dist_pct < 1.0:
        # At/near all-time or 52w high: open sky, use ATR projection alone.
        raw_upside = atr_proj_pct
    else:
        raw_upside = min(resistance_dist_pct, atr_proj_pct)
    # --- Entry zone: around the actual entry, not today's close (step 14)
    # -- for an already-triggered stock entry == close so this is
    # unchanged; for a pending breakout it centers the zone on the
    # buy-stop instead, so buy_zone always contains entry.
    buy_low = max(entry - 0.5 * atr_val, stop * 1.02)
    buy_high = entry + 0.25 * atr_val

    trigger_valid_days = int(t.trigger_valid_days) if t.get("trigger_valid_days") else 5
    as_of = df.index[-1]
    trigger_valid_until = str((as_of + pd.tseries.offsets.BDay(trigger_valid_days)).date())
    entry_type = (
        "immediate — already trading above the breakout level"
        if already_triggered
        else f"buy-stop: enter only on a confirmed close above Rs {breakout_level:.2f}"
    )

    from .plan import assemble_plan
    return assemble_plan(
        df, current_price=close, stop=stop, raw_upside=raw_upside,
        band_min=float(t.min_upside_pct), band_max=float(t.max_upside_pct),
        hold_min=int(t.holding_days_min), hold_max=int(t.holding_days_max),
        buy_zone=(buy_low, buy_high),
        entry=entry, entry_type=entry_type,
        extra={
            "breakout_confirmation": round(breakout_level, 2),
            "already_triggered": already_triggered,
            "trigger_valid_until": trigger_valid_until,
        })


def confidence_score(score: dict, snapshot: dict, plan: dict) -> float:
    """0-100 confidence from indicator agreement, score quality, liquidity
    and risk profile. Deterministic function of already-computed values."""
    comp = score["components"]

    # Indicator agreement: fraction of weighted components >= 60.
    # Works for both momentum and value component sets.
    keys = [k for k in comp if k != "pattern_bonus"]
    agreement = sum(1 for k in keys if comp[k] >= 60) / len(keys)

    liquidity = min(snapshot["adtv_crore"] / 100, 1.0)  # saturates at Rs 100 Cr
    rr_quality = min(plan.get("reward_risk", 0.0) / 3.0, 1.0)
    score_quality = score["total"] / 100

    conf = (agreement * 35 + score_quality * 35 + rr_quality * 20 + liquidity * 10)
    return round(conf, 1)


def build_explanation(symbol: str, name: str, score: dict, snapshot: dict,
                      plan: dict, vetoes_beaten: list[str]) -> dict:
    """Structured explainability block for a recommendation."""
    r = score["reasons"]
    why_selected = (r["trend"] + r["momentum"])[:6]
    why_now = []
    if snapshot["dist_to_52w_high_pct"] <= 5:
        why_now.append(f"trading {snapshot['dist_to_52w_high_pct']:.1f}% below its "
                       "52-week high with momentum intact")
    if r["volume"]:
        why_now.append(r["volume"][0])
    if snapshot["macd_bullish"]:
        why_now.append("MACD freshly aligned bullish")

    risks = list(r["fundamental_concerns"])
    if snapshot["atr_pct"] > 2.5:
        risks.append(f"daily range ~{snapshot['atr_pct']:.1f}% — size position accordingly")
    risks.append("general market pullback would invalidate most momentum setups")

    return {
        "symbol": symbol,
        "name": name,
        "why_selected": why_selected,
        "why_now": why_now,
        "indicators_aligned": {
            "rsi": round(snapshot["rsi"], 1),
            "adx": round(snapshot["adx"], 1),
            "macd_bullish": snapshot["macd_bullish"],
            "rel_volume": round(snapshot["rel_volume"], 2),
            "beta": round(snapshot["beta"], 2) if snapshot["beta"] == snapshot["beta"] else None,
            "rs_vs_nifty_63d": round(snapshot.get("rs_63d", float("nan")), 1)
                                if snapshot.get("rs_63d", float("nan")) == snapshot.get("rs_63d") else None,
        },
        "possible_risks": risks,
        "invalidation_level": plan["stop_loss"],
    }
