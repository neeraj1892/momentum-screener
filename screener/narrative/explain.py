"""Shared five-question explainability shape — plans/09 step 9 (item 18).
Extracted from the shape `rating.py::build_rating` already answered
(why / top_contributing_evidence / confidence_reducers / what_would_improve
/ invalidation) so `action`, `correction`, `wave_read`, and `opportunity`
can answer the same five questions consistently. Pure assembly over
fields the caller already has — no new computation, no new evidence.
"""

from __future__ import annotations


def build_explanation(
    why: str,
    supporting: list[str] | None = None,
    contradicting: list[str] | None = None,
    what_would_increase_confidence: str = "",
    what_would_invalidate: str = "",
) -> dict:
    """{why, supporting, contradicting, what_would_increase_confidence,
    what_would_invalidate} — the same five questions for every narrative
    sub-result."""
    return {
        "why": why,
        "supporting": supporting or [],
        "contradicting": contradicting or [],
        "what_would_increase_confidence": what_would_increase_confidence,
        "what_would_invalidate": what_would_invalidate,
    }
