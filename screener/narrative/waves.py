"""Heuristic wave-leg labeling — NOT a rule-validated Elliott Wave engine
(confirmed scope decision, plans/06 Phase 0). Labels each zigzag leg as
'impulse' (larger, trend-aligned move) or 'corrective' (smaller countertrend
move) using relative leg-size and the prevailing trend direction, and
reports each leg's Fibonacci ratio to the prior leg purely as a descriptive
evidence field — not as a rule the count must satisfy.
"""

from __future__ import annotations

from dataclasses import dataclass

from .zigzag import Pivot


@dataclass
class WaveLeg:
    start: Pivot
    end: Pivot
    direction: str  # "up" | "down"
    kind: str  # "impulse" | "corrective"  (heuristic label)
    pct_move: float
    fib_ratio_to_prior: float | None


def label_legs(
    pivots: list[Pivot], trend_direction: str | None = None
) -> list[WaveLeg]:
    """trend_direction: 'up'/'down'/None — the prevailing (e.g. SMA-slope
    implied) direction; a leg aligned with it is more likely 'impulse'."""
    legs: list[WaveLeg] = []
    prior_abs_move: float | None = None
    for i in range(1, len(pivots)):
        start, end = pivots[i - 1], pivots[i]
        direction = "up" if end.price >= start.price else "down"
        pct_move = (end.price - start.price) / start.price * 100
        abs_move = abs(pct_move)

        if trend_direction is not None:
            kind = "impulse" if direction == trend_direction else "corrective"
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


def primary_wave_label(legs: list[WaveLeg]) -> str:
    if not legs:
        return "insufficient history for a wave read"
    last = legs[-1]
    return f"Likely {last.kind} leg, {last.direction} (heuristic, not a validated Elliott count)"


def alternate_wave_label(legs: list[WaveLeg]) -> str | None:
    """The alternate read: if the current leg is impulse, the alternate
    treats it as still-corrective (and vice versa) — the single most
    plausible competing interpretation, not an exhaustive enumeration."""
    if not legs:
        return None
    last = legs[-1]
    other = "corrective" if last.kind == "impulse" else "impulse"
    return (
        f"Alternate: current leg could still be {other}, {last.direction} (heuristic)"
    )


def _leg_evidence(leg: WaveLeg) -> list[str]:
    ev = [
        f"current leg reads {leg.kind}, {leg.direction} ({abs(leg.pct_move):.1f}% move)"
    ]
    if leg.fib_ratio_to_prior is not None:
        ev.append(f"Fibonacci ratio to the prior leg ≈ {leg.fib_ratio_to_prior:.2f}")
    return ev


def wave_read(legs: list[WaveLeg], wave_confidence: float) -> dict:
    """Structured wave read (still heuristic — NOT a validated Elliott count).
    primary confidence comes straight from `wave_confidence` (already capped
    ≤0.95 by Phase 2); the alternate always carries a strictly lower confidence
    and its own leg-based evidence, so no single interpretation is forced."""
    note = "heuristic, not a validated Elliott count"
    conf = round(wave_confidence * 100)
    if not legs:
        return {
            "primary": {
                "label": primary_wave_label(legs),
                "confidence_pct": conf,
                "evidence": ["insufficient history for a wave read"],
            },
            "alternates": [],
            "note": note,
        }
    last = legs[-1]
    primary = {
        "label": primary_wave_label(legs),
        "confidence_pct": conf,
        "evidence": _leg_evidence(last),
    }
    other = "corrective" if last.kind == "impulse" else "impulse"
    alt_conf = min(max(100 - conf, 5), max(conf - 5, 5))  # strictly below primary
    alternates = [
        {
            "label": alternate_wave_label(legs),
            "confidence_pct": alt_conf,
            "evidence": [
                f"the same {abs(last.pct_move):.1f}% leg admits an {other} read"
            ],
        }
    ]
    return {"primary": primary, "alternates": alternates, "note": note}
