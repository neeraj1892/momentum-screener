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


def structural_confidence(
    confluence_score: float, leg_count: int, min_legs: int = 3
) -> float:
    """0-1."""
    leg_sufficiency = min(leg_count / min_legs, 1.0) if min_legs else 1.0
    raw = (confluence_score / 100.0) * 0.7 + leg_sufficiency * 0.3
    # cosmetic cap — wave confidence never reads a false-certain 100%
    return round(min(raw, 0.95), 3)
