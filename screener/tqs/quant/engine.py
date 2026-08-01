"""CalibratedEngine — Epic B's ScoringEngine implementation.

Consumes only the Epic A contract (evidence dict + ScoreContext) plus
immutable artifacts. Auto-honest: without activated artifacts, or below
evidence thresholds, or under completeness floors, it degrades to the
appropriate non-calibrated status instead of inventing numbers.
"""
from __future__ import annotations

from ...core.utils import wilson_interval
from ..artifacts import ArtifactStore
from ..domain import (BlockResult, EngineResult, HistoricalEvidence,
                      ScoreStatus)
from ..engine import ScoreContext, ScoringEngine, register_engine
from ..explain import make_contribution
from .calibration import lookup
from .recalibrate import block_ranks, evidence_score

COMPLETENESS_FLOOR = 0.5


@register_engine
class CalibratedEngine(ScoringEngine):
    name = "calibrated"
    version = "1.0"

    def __init__(self, store: ArtifactStore | None = None):
        self.store = store or ArtifactStore()
        w_hash = self.store.latest_pointer("weights")
        c_hash = self.store.latest_pointer("calibration")
        self.w_hash, self.c_hash = w_hash or "", c_hash or ""
        self.weights_artifact = self.store.get("weights", w_hash) \
            if w_hash else None
        self.calib_artifact = self.store.get("calibration", c_hash) \
            if c_hash else None

    def score(self, evidence: dict, context: ScoreContext) -> EngineResult:
        avail_blocks = tuple(
            BlockResult(block=b, rank=None, weight=None,
                        features_present=sum(1 for v in f.values()
                                             if v is not None),
                        features_total=len(f))
            for b, f in evidence.items())

        if not self.weights_artifact or not self.calib_artifact:
            return EngineResult(
                status=ScoreStatus.INSUFFICIENT_EVIDENCE, blocks=avail_blocks,
                evidence=HistoricalEvidence(n=context.resolved_outcomes),
                notes=("no calibration artifacts activated — run "
                       "`screener tqs recalibrate` once the ledger has "
                       "resolved outcomes",))

        total = sum(b.features_total for b in avail_blocks) or 1
        present = sum(b.features_present for b in avail_blocks)
        if present / total < COMPLETENESS_FLOOR:
            return EngineResult(
                status=ScoreStatus.REFUSED, blocks=avail_blocks,
                notes=(f"evidence completeness {present}/{total} below the "
                       f"{COMPLETENESS_FLOOR:.0%} floor — refusing to score",))

        wa, ca = self.weights_artifact, self.calib_artifact
        strat = context.strategy
        wfit = wa["per_strategy"].get(strat, wa["pooled"])
        table = ca["per_strategy"].get(strat)
        cohort_label = f"{strat}"
        if table is None:
            table = ca["pooled"]
            cohort_label = f"{strat} (pooled evidence)"
        if not table.get("bins"):
            return EngineResult(
                status=ScoreStatus.INSUFFICIENT_EVIDENCE, blocks=avail_blocks,
                notes=("calibration table empty for this cohort",))

        branks = block_ranks(evidence, wa["references"])
        weights = wfit["weights"]
        e = evidence_score(branks, weights)
        hit = lookup(table, e)
        p = hit["rate"]
        lo, hi = wilson_interval(p, hit["n"])

        blocks = tuple(
            BlockResult(block=b.block, rank=round(branks[b.block], 4)
                        if b.block in branks else None,
                        weight=weights.get(b.block),
                        features_present=b.features_present,
                        features_total=b.features_total)
            for b in avail_blocks)
        contributions = tuple(
            make_contribution(b, b.replace("_", " "), branks[b],
                              weights.get(b, 0) * (branks[b] - 0.5))
            for b in sorted(branks))
        return EngineResult(
            status=ScoreStatus.CALIBRATED,
            probability=p,
            evidence_score=round(e, 4),
            blocks=blocks,
            contributions=contributions,
            evidence=HistoricalEvidence(
                n=hit["n"], success_rate_pct=round(p * 100, 1),
                interval_pct=(round(lo * 100, 1), round(hi * 100, 1)),
                base_rate_pct=round(table["base_rate"] * 100, 1)
                              if table.get("base_rate") is not None else None,
                cohort=cohort_label),
            weight_set=self.w_hash,
            calibration_table=self.c_hash)
