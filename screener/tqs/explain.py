"""Explanation framework — Epic A.

Consumes generic EngineResult + registry metadata; knows NOTHING about
how numbers were produced. A different scoring methodology plugs in and
explanations keep working, because they are built from the stable domain
vocabulary (blocks, ranks, contributions, evidence counts).
"""
from __future__ import annotations

from .domain import (Contribution, EngineResult, ScoreExplanation,
                     ScoreStatus)
from .registry import FeatureRegistry


def build_explanation(result: EngineResult,
                      registry: FeatureRegistry) -> ScoreExplanation:
    missing = tuple(registry.block_label(b.block) for b in result.blocks
                    if b.features_present == 0)
    warnings = tuple(result.notes)

    if result.status is ScoreStatus.UNCALIBRATED:
        return ScoreExplanation(
            headline="Not calibrated yet — no probability is claimed. The "
                     "evidence ledger is still accumulating outcomes.",
            contributions=(), missing=missing, warnings=warnings)
    if result.status in (ScoreStatus.INSUFFICIENT_EVIDENCE,
                         ScoreStatus.REFUSED):
        return ScoreExplanation(
            headline="Score withheld: " + (result.notes[0] if result.notes
                                           else "insufficient evidence."),
            contributions=(), missing=missing, warnings=warnings)

    # CALIBRATED (or stale): rank contributions, describe agreement.
    contributions = tuple(sorted(result.contributions,
                                 key=lambda c: -abs(c.magnitude)))
    ranks = [b.rank for b in result.blocks if b.rank is not None]
    contradictions = ""
    if len(ranks) >= 2:
        spread = max(ranks) - min(ranks)
        if spread > 0.6:
            hi = max(result.blocks, key=lambda b: b.rank or 0)
            lo = min(result.blocks,
                     key=lambda b: b.rank if b.rank is not None else 1)
            contradictions = (f"evidence is split: "
                              f"{registry.block_label(hi.block)} is strong "
                              f"while {registry.block_label(lo.block)} is weak")
    ev = result.evidence
    headline = (f"Historically, {ev.n} comparable setups ({ev.cohort}) "
                f"succeeded {ev.success_rate_pct:.0f}% of the time"
                + (f" [{ev.interval_pct[0]:.0f}–{ev.interval_pct[1]:.0f}%]"
                   if ev.interval_pct else "")
                + (f", vs a {ev.base_rate_pct:.0f}% base rate."
                   if ev.base_rate_pct is not None else "."))
    return ScoreExplanation(headline=headline, contributions=contributions,
                            missing=missing, contradictions=contradictions,
                            warnings=warnings)


def contribution_sentence(block_label: str, rank: float,
                          weighted_delta: float) -> str:
    """Standard wording for a block contribution (used by engines)."""
    pct = round(rank * 100)
    direction = "supports" if weighted_delta >= 0 else "weighs against"
    return (f"{block_label} is at the {pct}th percentile of comparable "
            f"setups and {direction} this trade")


def make_contribution(block: str, label: str, rank: float,
                      weighted_delta: float) -> Contribution:
    return Contribution(
        block=block,
        direction="positive" if weighted_delta >= 0 else "negative",
        magnitude=round(abs(weighted_delta), 4),
        sentence=contribution_sentence(label, rank, weighted_delta))
