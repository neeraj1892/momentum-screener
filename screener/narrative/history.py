"""Historical wave/stage context — the spec's 'Historical Wave Context'
section. No new detection: label_legs() (waves.py) already returns every
historical leg, not just the current one, so this is pure assembly/summary
over what's already computed.
"""

from __future__ import annotations

from .waves import WaveLeg


def _dispersion(values: list[float]) -> float | None:
    """Coefficient of variation (stdev/mean) — lower means the impulse legs
    are closer in size to each other, i.e. a smoother trend. None when
    there are fewer than 2 legs to compare."""
    if len(values) < 2:
        return None
    mean = sum(values) / len(values)
    if not mean:
        return None
    variance = sum((v - mean) ** 2 for v in values) / len(values)
    return (variance**0.5) / mean


def _continuation_rate(legs: list[WaveLeg]) -> float | None:
    """Share of *resolved* corrective legs (one with a following leg) that
    were followed by a new trend-direction impulse, rather than another
    corrective leg or continued weakness."""
    resolved = [i for i, leg in enumerate(legs) if leg.kind == "corrective" and i + 1 < len(legs)]
    if not resolved:
        return None
    continued = sum(1 for i in resolved if legs[i + 1].kind == "impulse")
    return continued / len(resolved)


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

    smoothness = _dispersion([abs(leg.pct_move) for leg in impulses])
    continuation_rate = _continuation_rate(legs)

    return {
        "completed_cycles": completed_cycles,
        "longest_impulse_pct": round(longest_impulse_pct, 2),
        "longest_correction_pct": round(longest_correction_pct, 2),
        "avg_impulse_pct": round(avg_impulse, 2),
        "avg_correction_pct": round(avg_correction, 2),
        "avg_fib_ratio": round(avg_fib_ratio, 2) if avg_fib_ratio is not None else None,
        "trend_smoothness": round(smoothness, 3) if smoothness is not None else None,
        "continuation_rate": (
            round(continuation_rate, 2) if continuation_rate is not None else None
        ),
        "trend_quality_note": trend_quality_note,
    }
