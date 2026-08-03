"""Stage analysis (Stan Weinstein) — classifies every scanned symbol into
one of 4 chart stages using indicators the screener already computes.

Not a Strategy: this partitions the whole scanned universe into 4 buckets
rather than returning a single candidate-or-None. See plans/05 Phase 0 for
why. Thresholds are literature-standard heuristics, not backtest-calibrated
(unlike momentum's `calibration.py`) — see STAGE_ANALYSIS assumption #4.
"""

from __future__ import annotations

from .filters.trend import higher_highs_lows

STAGE_LABELS = {
    1: "Stage 1 — Basing",
    2: "Stage 2 — Advancing",
    3: "Stage 3 — Topping",
    4: "Stage 4 — Declining",
}

STAGE_PLAYBOOK = {
    1: {
        "entry": "No position yet — add to watchlist, wait for a Stage 2 "
        "breakout above the flattening 150-day line on rising volume.",
        "exit": "n/a (no position recommended in Stage 1).",
        "timeline": "Basing typically runs weeks to several months; "
        "re-scan weekly for the breakout trigger.",
    },
    2: {
        "entry": "Buy on breakout above base resistance with volume "
        "expansion (see momentum trade plan below if this symbol "
        "also cleared the momentum strategy's gates).",
        "exit": "Trail the stop below the rising 150-day line or the last "
        "swing low; exit in full once Stage 3 signs appear.",
        "timeline": "Advances typically run months to multiple years; "
        "re-check weekly, don't exit on the first pullback "
        "to the rising average.",
    },
    3: {
        "entry": "No new buys.",
        "exit": "Existing holders: tighten the stop to breakeven / last "
        "swing low and scale out into strength.",
        "timeline": "Topping/distribution phases often run 1-3 months "
        "before resolving into Stage 4.",
    },
    4: {
        "entry": "Avoid — this is a long-only screener, no short entries.",
        "exit": "If still holding, exit into any bounce toward the "
        "falling 150-day line.",
        "timeline": "Declines often run as long as the preceding advance; "
        "wait for Stage 1 basing to re-form before re-engaging.",
    },
}


def classify_stage(df, snapshot: dict, cfg) -> dict | None:
    """Returns {stage, label, reasons, playbook} or None if history is too
    short to compute a reliable 150-session MA + slope."""
    sc = cfg.stage_analysis if cfg.get("stage_analysis") else None
    if sc is None or not bool(sc.enabled):
        return None

    sma150 = snapshot.get("sma150")
    slope = snapshot.get("sma150_slope_pct")
    if sma150 is None or sma150 != sma150 or slope is None or slope != slope:
        return None

    close = snapshot["close"]
    flat_eps = float(sc.slope_flat_eps_pct)
    above_ma = close > sma150
    rising = slope > flat_eps
    falling = slope < -flat_eps

    hh, hl = higher_highs_lows(df["close"], int(cfg.trend.swing_lookback))
    structure_up = hh or hl

    reasons = [
        f"price {'above' if above_ma else 'below'} 150-session MA",
        f"MA slope {slope:+.2f}% over {int(sc.slope_lookback_days)} sessions",
    ]
    if structure_up:
        reasons.append("higher highs" if hh else "higher lows")

    # ponytail: 4-leaf decision tree, literature priors not fitted thresholds;
    # recalibrate against realized outcomes (like calibration.py does for
    # momentum) if false-classification rate turns out to matter.
    if not above_ma:
        # A falling MA slope is the primary signal here — a single noisy
        # higher-high/higher-low inside the swing lookback shouldn't flip a
        # clear decline to "basing".
        stage = 4 if falling else 1
    else:
        stage = 2 if (rising and structure_up) else 3

    dist_high = snapshot.get("dist_to_52w_high_pct")
    if dist_high is not None and dist_high <= float(sc.near_high_pct):
        reasons.append(f"within {sc.near_high_pct}% of the 52-week high")

    return {
        "stage": stage,
        "label": STAGE_LABELS[stage],
        "reasons": reasons,
        "playbook": STAGE_PLAYBOOK[stage],
        "sma150": round(sma150, 2),
        "sma150_slope_pct": round(slope, 2),
    }
