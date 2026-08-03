"""Historical wave/stage context — the spec's 'Historical Wave Context'
section. No new detection: label_legs() (waves.py) already returns every
historical leg, not just the current one, so this is pure assembly/summary
over what's already computed.
"""

from __future__ import annotations

from .waves import WaveLeg


def summarize_history(legs: list[WaveLeg]) -> dict:
    impulses = [leg for leg in legs if leg.kind == "impulse"]
    corrections = [leg for leg in legs if leg.kind == "corrective"]

    completed_cycles = min(len(impulses), len(corrections))
    longest_impulse_pct = max((abs(leg.pct_move) for leg in impulses), default=0.0)
    longest_correction_pct = max(
        (abs(leg.pct_move) for leg in corrections), default=0.0
    )
    fib_ratios = [leg.fib_ratio_to_prior for leg in legs if leg.fib_ratio_to_prior]
    avg_fib_ratio = sum(fib_ratios) / len(fib_ratios) if fib_ratios else None

    avg_impulse = (
        sum(abs(leg.pct_move) for leg in impulses) / len(impulses) if impulses else 0.0
    )
    avg_correction = (
        sum(abs(leg.pct_move) for leg in corrections) / len(corrections)
        if corrections
        else 0.0
    )
    # A conclusion, not raw counts (requirement 7) — derived from cycle count
    # and the impulse-vs-correction size ratio.
    if not legs:
        trend_quality_note = "insufficient history for a trend-quality read"
    elif completed_cycles >= 2 and avg_impulse and avg_correction:
        ratio = avg_impulse / avg_correction
        if ratio >= 1.5:
            trend_quality_note = (
                f"Trend persistence above average — impulse legs outrun corrections "
                f"~{ratio:.1f}:1."
            )
        elif ratio >= 1.0:
            trend_quality_note = (
                "Frequent shallow corrections — consistent with steady "
                "institutional demand."
            )
        else:
            trend_quality_note = (
                "Corrections rival the impulses — trend quality is deteriorating."
            )
    else:
        trend_quality_note = (
            "Choppy, no dominant direction over the lookback — low trend quality."
        )

    return {
        "completed_cycles": completed_cycles,
        "longest_impulse_pct": round(longest_impulse_pct, 2),
        "longest_correction_pct": round(longest_correction_pct, 2),
        "avg_fib_ratio": round(avg_fib_ratio, 2) if avg_fib_ratio is not None else None,
        "trend_quality_note": trend_quality_note,
    }
