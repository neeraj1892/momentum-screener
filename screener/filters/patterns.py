"""Constructive base / breakout pattern detection.

Pragmatic, deterministic detectors for the setups the strategy favours:
tight consolidation (flat base / rectangle), volatility contraction (VCP),
and 52-week-high breakout zones. Each detector returns (found, detail).

Plan 11 step 22 adds a small setup library of standalone, tradeable
detectors: EMA20/50 pullback-and-reclaim, breakout-retest, and a true
multi-leg VCP (successive contractions with shrinking depth AND volume
dry-up, replacing/extending the single-ATR-ratio proxy in
`volatility_contraction` below). Each of these returns `(found, detail)`
where `detail` is a dict with `trigger`, `invalidation`, and
`measured_move_target` — richer than the plain descriptive strings the
older detectors above return, since these are meant to be acted on
directly (e.g. via a watchlist entry), not just displayed.
"""
from __future__ import annotations

import pandas as pd

from ..indicators.engine import atr, ema


def tight_base(df: pd.DataFrame, cfg) -> tuple[bool, str]:
    """Flat base / rectangle: narrow high-low range over the base window."""
    lookback = int(cfg.patterns.base_lookback)
    seg = df.tail(lookback)
    rng = (seg["high"].max() / seg["low"].min() - 1) * 100
    ok = rng <= float(cfg.patterns.tight_base_range_pct)
    return ok, f"{lookback}-session range {rng:.1f}%"


def volatility_contraction(df: pd.DataFrame, cfg) -> tuple[bool, str]:
    """VCP-style: recent ATR meaningfully below ATR one base-length ago."""
    period = int(cfg.volatility.atr_period)
    lookback = int(cfg.patterns.base_lookback)
    atr_s = atr(df, period)
    if len(atr_s) < lookback + period:
        return False, "insufficient history"
    recent, prior = float(atr_s.iloc[-1]), float(atr_s.iloc[-lookback])
    if not prior:
        return False, "flat ATR"
    ratio = recent / prior
    ok = ratio <= float(cfg.patterns.vcp_contraction_ratio)
    return ok, f"ATR contraction ratio {ratio:.2f}"


def breakout_zone(df: pd.DataFrame, snapshot: dict, cfg) -> tuple[bool, str]:
    """Within a small distance of the 52-week high = stage-2 breakout zone."""
    dist = snapshot["dist_to_52w_high_pct"]
    ok = dist <= float(cfg.patterns.breakout_proximity_pct)
    return ok, f"{dist:.1f}% below 52w high"


# NOTE (institutional review §15): the unweighted "pattern bonus" and the
# bull-flag detector were removed — they were computed and displayed but
# never entered any score. The three detectors above remain because the
# Breakout strategy consumes them directly.


def _measured_move_target(trigger_price: float, cfg, history: dict | None = None) -> float:
    """Measured-move target off a trigger price: this stock's own longest
    historical impulse leg (`history.longest_impulse_pct`, from
    `narrative/history.py::summarize_history`) when the caller has already
    computed it, else the same literature-prior fallback the narrative
    engine's breakout guidance uses."""
    default_pct = 15.0
    if cfg.get("narrative") and cfg.narrative.get("breakout"):
        default_pct = float(cfg.narrative.breakout.default_target_pct)
    pct = (history or {}).get("longest_impulse_pct") or default_pct
    return round(trigger_price * (1 + pct / 100.0), 2)


def pullback_reclaim(df: pd.DataFrame, snapshot: dict, cfg, history: dict | None = None) -> tuple[bool, dict]:
    """EMA20/50 pullback-and-reclaim: price pulled back to touch/pierce the
    20-EMA inside an established uptrend (close above the 50-EMA) and has
    now reclaimed it — a first-class, standalone screen. Previously this
    logic only lived inline inside the (disabled) swing strategy."""
    close = df["close"]
    ema20 = ema(close, 20)
    c, e20, e50 = snapshot["close"], snapshot["ema20"], snapshot["ema50"]

    p = cfg.patterns
    lookback = int(p.pullback_reclaim_touch_lookback) if p.get("pullback_reclaim_touch_lookback") else 5
    touch_tol = float(p.pullback_reclaim_touch_pct) if p.get("pullback_reclaim_touch_pct") else 1.0

    if not (c > e50):
        return False, {}
    dipped = bool((close.tail(lookback) <= ema20.tail(lookback) * (1 + touch_tol / 100)).any())
    reclaimed = c > e20
    if not (dipped and reclaimed):
        return False, {}

    trigger = round(c, 2)
    invalidation = f"a close back below the 20-EMA (~Rs {e20:.2f}) invalidates the reclaim"
    detail = {
        "description": f"pulled back to the 20-EMA (Rs {e20:.2f}) and reclaimed it, "
                       f"still above a rising 50-EMA (Rs {e50:.2f})",
        "trigger": trigger,
        "invalidation": invalidation,
        "measured_move_target": _measured_move_target(trigger, cfg, history),
    }
    return True, detail


def breakout_retest(df: pd.DataFrame, level: float, cfg) -> tuple[bool, dict]:
    """Breakout-retest: price already closed above `level` at some point in
    the window, has now pulled back to retest it, and is holding (not
    closed meaningfully back below it) — the classic "breakout, pull back,
    hold, continue" pattern. `level` is remembered externally (e.g. a
    watchlist entry's `trigger` once it reads TRIGGERED — see
    `watchlist.yaml`, plan 11 step 19); this function has no state of its
    own."""
    if level is None or level <= 0:
        return False, {}
    close = df["close"]
    c = float(close.iloc[-1])
    broke_out = bool((close > level).any())
    if not broke_out:
        return False, {}

    tol = float(cfg.patterns.retest_tolerance_pct) if cfg.patterns.get("retest_tolerance_pct") else 3.0
    near_level = abs(c - level) / level * 100 <= tol
    holding = c >= level * (1 - tol / 200)  # a shallow undercut still counts as "holding"
    if not (near_level and holding):
        return False, {}

    trigger = round(c, 2)
    detail = {
        "description": f"retesting the prior breakout level (Rs {level:.2f}) and holding above it",
        "trigger": trigger,
        "invalidation": f"a decisive close below Rs {level * (1 - tol / 100):.2f} invalidates the retest",
        "measured_move_target": _measured_move_target(level, cfg),
    }
    return True, detail


def vcp_multi_leg(df: pd.DataFrame, cfg, history: dict | None = None) -> tuple[bool, dict]:
    """True Volatility Contraction Pattern: N successive corrective legs
    (zigzag high-to-low swings) with BOTH shrinking depth AND volume
    drying up per leg — replacing/extending `volatility_contraction`
    above, which is a single recent-vs-prior ATR ratio proxy, not an
    actual multi-leg read."""
    from ..narrative.zigzag import find_zigzag

    p = cfg.patterns
    min_legs = int(p.vcp_min_legs) if p.get("vcp_min_legs") else 2
    zigzag_pct = float(cfg.narrative.zigzag_pct) if cfg.get("narrative") else 5.0
    pivots = find_zigzag(df, zigzag_pct)

    legs = []  # each: (depth_pct, avg_volume, low_price)
    for i in range(1, len(pivots)):
        if pivots[i].kind != "low":
            continue
        start, end = pivots[i - 1], pivots[i]
        depth = abs((end.price / start.price - 1) * 100)
        seg = df.loc[start.date:end.date, "volume"]
        avg_vol = float(seg.mean()) if len(seg) else 0.0
        legs.append((depth, avg_vol, end.price))

    if len(legs) < min_legs:
        return False, {}

    recent = legs[-min_legs:]
    depths = [d for d, _, _ in recent]
    vols = [v for _, v, _ in recent]
    shrinking_depth = all(depths[i] > depths[i + 1] for i in range(len(depths) - 1))
    vol_dryup = all(vols[i] > vols[i + 1] for i in range(len(vols) - 1))
    if not (shrinking_depth and vol_dryup):
        return False, {}

    breakout_level = float(df["high"].tail(int(cfg.patterns.base_lookback)).max())
    trigger = round(breakout_level * 1.002, 2)  # buy-stop just above the base high
    last_low = recent[-1][2]
    detail = {
        "description": (
            f"{len(recent)}-leg VCP: depths {', '.join(f'{d:.1f}%' for d in depths)} "
            f"(shrinking) on drying-up volume"
        ),
        "trigger": trigger,
        "invalidation": f"a close below the last contraction's low (Rs {last_low:.2f}) invalidates the pattern",
        "measured_move_target": _measured_move_target(trigger, cfg, history),
    }
    return True, detail
