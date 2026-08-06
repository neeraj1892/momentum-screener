"""Heuristic wave-leg labeling — NOT a rule-validated Elliott Wave engine
(confirmed scope decision, plans/06 Phase 0). Labels each zigzag leg as
'impulse' (larger, trend-aligned move) or 'corrective' (smaller countertrend
move) using relative leg-size and the prevailing trend direction, and
reports each leg's Fibonacci ratio to the prior leg purely as a descriptive
evidence field — not as a rule the count must satisfy.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

from .explain import build_explanation
from .zigzag import Pivot


@dataclass
class WaveLeg:
    start: Pivot
    end: Pivot
    direction: str  # "up" | "down"
    kind: str  # "impulse" | "corrective"  (heuristic label)
    pct_move: float
    fib_ratio_to_prior: float | None


def _direction_asof(slope_series: pd.Series, date: pd.Timestamp) -> str | None:
    """Resolve up/down from a slope-pct series as of `date` — the last
    known value at-or-before that date, never a later one. This is what
    keeps label_legs from labelling a historical leg with a trend it
    couldn't have known about yet."""
    pos = slope_series.index.searchsorted(date, side="right") - 1
    if pos < 0:
        return None
    val = slope_series.iloc[pos]
    if val != val:  # NaN
        return None
    if val > 0:
        return "up"
    if val < 0:
        return "down"
    return None


def label_legs(
    pivots: list[Pivot], trend_direction: str | pd.Series | None = None
) -> list[WaveLeg]:
    """trend_direction: 'up'/'down' applies the same direction to every leg
    (legacy scalar usage). A pd.Series of SMA-slope-pct values keyed by date
    instead resolves, for each leg, the direction as of that leg's own
    end date — so a leg from N sessions ago is never labelled using a
    slope computed from today's bar (the look-ahead this replaces)."""
    legs: list[WaveLeg] = []
    prior_abs_move: float | None = None
    for i in range(1, len(pivots)):
        start, end = pivots[i - 1], pivots[i]
        direction = "up" if end.price >= start.price else "down"
        pct_move = (end.price - start.price) / start.price * 100
        abs_move = abs(pct_move)

        if isinstance(trend_direction, pd.Series):
            leg_trend = _direction_asof(trend_direction, end.date)
        else:
            leg_trend = trend_direction

        if leg_trend is not None:
            kind = "impulse" if direction == leg_trend else "corrective"
        else:
            # no known trend direction: the larger of the two most recent
            # legs is the heuristic "impulse"
            kind = (
                "impulse"
                if prior_abs_move is None or abs_move >= prior_abs_move
                else "corrective"
            )

        fib_ratio = abs_move / prior_abs_move if prior_abs_move else None
        legs.append(WaveLeg(start, end, direction, kind, pct_move, fib_ratio))
        prior_abs_move = abs_move
    return legs


_FIB_TARGETS = {
    "corrective": (0.382, 0.5, 0.618),
    "impulse": (1.0, 1.618, 2.618),
}


def _size_ratio(leg: WaveLeg, prior: WaveLeg | None) -> float | None:
    if prior is None:
        return None
    prior_abs = abs(prior.pct_move)
    return abs(leg.pct_move) / prior_abs if prior_abs else None


def _fib_proximity_bonus(leg: WaveLeg, kind: str) -> float:
    if leg.fib_ratio_to_prior is None:
        return 0.0
    nearest = min(abs(leg.fib_ratio_to_prior - t) for t in _FIB_TARGETS[kind])
    return max(0.0, 15.0 - nearest * 15.0)


def _count_score(leg: WaveLeg, kind: str, prior: WaveLeg | None) -> float:
    """Independent 0-100 score for reading `leg` as `kind`, over three named
    criteria: trend alignment (does `kind` match how label_legs actually
    classified this leg against the trend), size vs. the prior leg (impulses
    should be larger, corrections smaller), and Fibonacci-ratio proximity to
    canonical levels — descriptive, not a rule the count must satisfy. Both
    the primary and alternate are scored by this same function, so neither
    confidence is a decorative function of the other."""
    score = 40.0
    score += 20.0 if kind == leg.kind else -10.0
    ratio = _size_ratio(leg, prior)
    if ratio is not None:
        if kind == "impulse":
            score += 20.0 if ratio >= 1.0 else -10.0
        else:
            score += 20.0 if ratio <= 1.0 else -10.0
    score += _fib_proximity_bonus(leg, kind)
    return max(5.0, min(95.0, score))


def _resolve_counts(
    legs: list[WaveLeg],
) -> tuple[str, str, float, float, WaveLeg | None] | None:
    """Score both possible kinds for the current (last) leg independently
    and return (primary_kind, alt_kind, primary_score, alt_score, prior) —
    whichever kind scores higher becomes primary, even if that means
    overturning label_legs's own classification of the last leg."""
    if not legs:
        return None
    last = legs[-1]
    prior = legs[-2] if len(legs) >= 2 else None
    other_kind = "corrective" if last.kind == "impulse" else "impulse"
    score_labeled = _count_score(last, last.kind, prior)
    score_other = _count_score(last, other_kind, prior)
    if score_other > score_labeled:
        return other_kind, last.kind, score_other, score_labeled, prior
    return last.kind, other_kind, score_labeled, score_other, prior


def primary_wave_label(legs: list[WaveLeg]) -> str:
    if not legs:
        return "insufficient history for a wave read"
    primary_kind, _, _, _, _ = _resolve_counts(legs)
    last = legs[-1]
    return f"Likely {primary_kind} leg, {last.direction} (heuristic, not a validated Elliott count)"


def alternate_wave_label(legs: list[WaveLeg]) -> str | None:
    """The alternate read: whichever kind the independent scoring didn't
    pick as primary — the single most plausible competing interpretation,
    not an exhaustive enumeration."""
    if not legs:
        return None
    _, alt_kind, _, _, _ = _resolve_counts(legs)
    last = legs[-1]
    return f"Alternate: current leg could still be {alt_kind}, {last.direction} (heuristic)"


def _count_evidence(leg: WaveLeg, kind: str, prior: WaveLeg | None) -> list[str]:
    ev = [f"leg reads {kind}, {leg.direction} ({abs(leg.pct_move):.1f}% move)"]
    ratio = _size_ratio(leg, prior)
    if ratio is not None:
        ev.append(f"{ratio:.2f}x the size of the prior leg")
    if leg.fib_ratio_to_prior is not None:
        ev.append(f"Fibonacci ratio to the prior leg ≈ {leg.fib_ratio_to_prior:.2f}")
    return ev


def _invalidation(leg: WaveLeg) -> str:
    """The level that kills this specific count: a break back through the
    price this leg started from (a prior swing low for an up-impulse read,
    a prior swing high for a corrective read down from a high)."""
    return (
        f"a close back through {leg.start.price:.2f} "
        "(the level this leg started from) invalidates this read"
    )


def wave_read(legs: list[WaveLeg], wave_confidence: float) -> dict:
    """Structured wave read (still heuristic — NOT a validated Elliott count).
    Primary confidence comes from `wave_confidence` (structural confidence in
    the current label). The alternate reports its OWN `_count_score` on the
    same named criteria, bounded to the [5,95] honesty band.

    The two are deliberately NOT a probability pair and do not sum to 100:
    they answer "how well does each reading fit this leg?", not "which will
    happen?" — `not_a_probability_pair` says so in the payload. The previous
    version squeezed the alternate into `max(1, min(conf - 1, 95 - conf))`
    headroom, which made it a pure function of the primary (at conf=95 the
    alternate could only ever be 1%) — exactly what this docstring used to
    claim it was not."""
    note = "heuristic, not a validated Elliott count"
    conf = round(wave_confidence * 100)
    if not legs:
        return {
            "primary": {
                "label": primary_wave_label(legs),
                "confidence_pct": conf,
                "evidence": ["insufficient history for a wave read"],
                "invalidation": "n/a — insufficient history for an invalidation level",
            },
            "alternates": [],
            "note": note,
            "not_a_probability_pair": True,
        }

    last = legs[-1]
    primary_kind, alt_kind, primary_score, alt_score, prior = _resolve_counts(legs)

    # `_count_score` is already bounded [5,95] by its own clamp; the alternate
    # reports it directly instead of being derived from the primary's headroom.
    alt_conf = int(round(max(5.0, min(95.0, alt_score))))

    primary_evidence = _count_evidence(last, primary_kind, prior)
    alt_evidence = _count_evidence(last, alt_kind, prior)
    why_selected = (
        f"scored {primary_score:.0f}/100 vs {alt_score:.0f}/100 for the "
        "alternate on trend-alignment, size-vs-prior-leg, and "
        "fib-ratio proximity"
    )
    why_not_primary = (
        f"scored {alt_score:.0f}/100 vs {primary_score:.0f}/100 for the "
        "primary on the same criteria"
    )
    invalidation = _invalidation(last)

    primary = {
        "label": primary_wave_label(legs),
        "confidence_pct": conf,
        "evidence": primary_evidence,
        "invalidation": invalidation,
        "why_selected": why_selected,
        "explanation": build_explanation(
            why=why_selected,
            supporting=primary_evidence,
            contradicting=alt_evidence,
            what_would_increase_confidence="continued price action aligned with this read",
            what_would_invalidate=invalidation,
        ),
    }
    alternates = [
        {
            "label": alternate_wave_label(legs),
            "confidence_pct": alt_conf,
            "evidence": alt_evidence,
            "invalidation": invalidation,
            "why_not_primary": why_not_primary,
            "explanation": build_explanation(
                why=why_not_primary,
                supporting=alt_evidence,
                contradicting=primary_evidence,
                what_would_increase_confidence="a break beyond the primary's invalidation level",
                what_would_invalidate=invalidation,
            ),
        }
    ]
    return {
        "primary": primary,
        "alternates": alternates,
        "note": note,
        "not_a_probability_pair": True,
    }
