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

STAGE_MATURITY_LABELS = {
    "1A": "Early Basing",
    "1B": "Late Basing (tightening, near breakout)",
    "2A": "Early Breakout (highest opportunity)",
    "2B": "Established Trend",
    "2C": "Mature Trend",
    "2D": "Extended / Late Trend",
    "3A": "Early Distribution",
    "3B": "Late Distribution (turning down)",
    "4A": "Early Decline",
    "4B": "Mature Decline",
    "4C": "Late Decline / Capitulation",
}

# ponytail: literature-prior timelines below (horizons blocks), same
# tunable-not-backtested spirit as the rest of this playbook.
STAGE_PLAYBOOK = {
    1: {
        "entry": "No position yet — add to watchlist, wait for a Stage 2 "
        "breakout above the flattening 150-day line on rising volume.",
        "exit": "n/a (no position recommended in Stage 1).",
        "timeline": "Basing typically runs weeks to several months; "
        "re-scan weekly for the breakout trigger.",
        "horizons": {
            "expected_pullback": "n/a (no position yet)",
            "trend_continuation": "6–12 months once a Stage 2 breakout confirms",
            "reassessment": "Weekly",
        },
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
        "horizons": {
            "expected_pullback": "2–6 weeks",
            "trend_continuation": "6–12 months",
            "reassessment": "Weekly",
        },
    },
    3: {
        "entry": "No new buys.",
        "exit": "Existing holders: tighten the stop to breakeven / last "
        "swing low and scale out into strength.",
        "timeline": "Topping/distribution phases often run 1-3 months "
        "before resolving into Stage 4.",
        "horizons": {
            "expected_pullback": "sharp, 1–3 weeks",
            "trend_continuation": "1–3 months to resolution",
            "reassessment": "Weekly",
        },
    },
    4: {
        "entry": "Avoid — this is a long-only screener, no short entries.",
        "exit": "If still holding, exit into any bounce toward the "
        "falling 150-day line.",
        "timeline": "Declines often run as long as the preceding advance; "
        "wait for Stage 1 basing to re-form before re-engaging.",
        "horizons": {
            "expected_pullback": "bounces last 1–3 weeks",
            "trend_continuation": "decline may run as long as the prior advance",
            "reassessment": "Weekly",
        },
    },
}

_NEUTRAL_HORIZONS = {
    "expected_pullback": "n/a",
    "trend_continuation": "n/a",
    "reassessment": "Weekly",
}


def classify_maturity(stage: int, snapshot: dict, cfg) -> dict | None:
    """Sub-classifies a stage into how far along it is (e.g. Stage 2A Early
    Breakout vs. 2D Extended/Late Trend) using indicators already in
    `snapshot` — no new computation. Returns {sub_stage, maturity_label} or
    None if a required field is missing.

    # ponytail: literature-priors thresholds, same spirit as the parent
    # stage classifier (assumption #4 in plans/05) — tunable, not
    # backtest-calibrated.
    """
    sc = cfg.stage_analysis if cfg.get("stage_analysis") else None
    m = sc.maturity if sc and sc.get("maturity") else None
    if m is None:
        return None

    sma150 = snapshot.get("sma150")
    close = snapshot.get("close")
    if sma150 is None or sma150 != sma150 or not sma150:
        return None
    ext_pct = (close - sma150) / sma150 * 100

    if stage == 2:
        rsi = snapshot.get("rsi")
        if rsi is not None and rsi >= float(m.stage2_rsi_extended):
            sub = "D"
        elif ext_pct <= float(m.stage2_early_max_ext_pct):
            sub = "A"
        elif ext_pct <= float(m.stage2_established_max_ext_pct):
            sub = "B"
        elif ext_pct <= float(m.stage2_mature_max_ext_pct):
            sub = "C"
        else:
            sub = "D"
    elif stage == 1:
        sub = "B" if snapshot.get("bb_squeeze") else "A"
    elif stage == 3:
        slope = snapshot.get("sma150_slope_pct")
        flat_eps = float(sc.slope_flat_eps_pct)
        sub = "B" if (slope is not None and slope < -flat_eps) else "A"
    elif stage == 4:
        low_52w = snapshot.get("low_52w")
        dist_to_low_pct = (close - low_52w) / low_52w * 100 if low_52w else float("inf")
        if ext_pct <= float(m.stage4_late_max_ext_pct) or dist_to_low_pct <= float(
            sc.near_low_pct
        ):
            sub = "C"
        elif ext_pct > float(m.stage4_early_max_ext_pct):
            sub = "A"
        else:
            sub = "B"
    else:
        return None

    sub_stage = f"{stage}{sub}"
    return {
        "sub_stage": sub_stage,
        "maturity_label": STAGE_MATURITY_LABELS[sub_stage],
    }


def classify_stage(df, snapshot: dict, cfg) -> dict | None:
    """Returns {stage, label, reasons, playbook, current_price, as_of, ...}
    or None if history is too short to compute a reliable 150-session MA +
    slope."""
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

    maturity = classify_maturity(stage, snapshot, cfg)

    return {
        "stage": stage,
        "label": STAGE_LABELS[stage],
        "reasons": reasons,
        "playbook": STAGE_PLAYBOOK[stage],
        "sma150": round(sma150, 2),
        "sma150_slope_pct": round(slope, 2),
        "sub_stage": maturity["sub_stage"] if maturity else None,
        "maturity_label": maturity["maturity_label"] if maturity else None,
        "current_price": round(close, 2),
        "as_of": str(df.index[-1].date()),
    }
