"""Structural confidence — blends confluence_score with leg-count
sufficiency (more confirmed legs = more confidence in the current label).

Deviation from plans/06 Phase 7: that phase called for registering this via
tqs/confidence.py::register_dimension(). On inspection, TQS's
register_dimension/build_confidence require an EngineResult/ScoreContext —
trade-outcome-calibration types (resolved_outcomes, required_outcomes) that
have no narrative-engine analog. Forcing a fake ScoreContext through would
be a worse abstraction than this small local function, so confidence is
computed directly here instead.
"""

from __future__ import annotations

from ..core.utils import honest_scale as _rescale


def structural_confidence(
    confluence_score: float, leg_count: int, min_legs: int = 3
) -> float:
    """0-1."""
    leg_sufficiency = min(leg_count / min_legs, 1.0) if min_legs else 1.0
    raw = (confluence_score / 100.0) * 0.7 + leg_sufficiency * 0.3
    # Rescaled onto [0.05,0.95] rather than capped at 0.95: the old
    # `min(raw, 0.95)` pinned every symbol with an aligned confluence and
    # enough legs to exactly 0.95, which then pinned wave confidence,
    # structural_quality and narrative_score to the same constant.
    return round(_rescale(raw, 0.05, 0.95), 3)
