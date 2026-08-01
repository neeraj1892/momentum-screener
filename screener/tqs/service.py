"""TQSService — Epic A orchestrator and the ONLY entry point consumers use.

APIs, UI, and pipelines call `score_candidate` / `status` and receive
domain objects. The service wires registry → engine → explanation →
confidence → version stamp, records evidence immutably, and never leaks
which mathematics (if any) produced the number.
"""
from __future__ import annotations

from ..config import Config
from ..core.utils import config_fingerprint
from .artifacts import ArtifactStore, EvidenceLog
from .confidence import build_confidence
from .domain import ScoreStatus, TradeQualityScore, VersionStamp
from .engine import ScoreContext, get_engine
from .explain import build_explanation
from .registry import FeatureRegistry


class TQSService:
    def __init__(self, cfg: Config, registry: FeatureRegistry | None = None,
                 store: ArtifactStore | None = None,
                 evidence_log: EvidenceLog | None = None):
        self.cfg = cfg
        tqs_cfg = cfg.get("tqs")
        self.engine_name = str(tqs_cfg.engine) if tqs_cfg else "uncalibrated"
        self.required_outcomes = int(tqs_cfg.min_outcomes_per_strategy) \
            if tqs_cfg else 300
        self.registry = registry or FeatureRegistry(
            str(tqs_cfg.features_file) if tqs_cfg
            and tqs_cfg.get("features_file") else None)
        self.store = store or ArtifactStore()
        self.evidence_log = evidence_log or EvidenceLog()
        self.engine = get_engine(self.engine_name)
        self._config_hash = config_fingerprint(cfg)

    # ------------------------------------------------------------------ score

    def score_candidate(self, candidate: dict, regime: dict | None = None,
                        cohort: list[dict] | None = None,
                        pick_id: str | None = None) -> TradeQualityScore:
        strategy = candidate.get("strategy", candidate.get("mode", "unknown"))
        evidence = self.registry.extract(candidate)
        n_resolved = self._resolved_outcomes(strategy)
        ctx = ScoreContext(
            strategy=strategy, regime=regime or {},
            cohort=tuple(self.registry.extract(c) for c in (cohort or [])),
            resolved_outcomes=n_resolved,
            required_outcomes=self.required_outcomes)

        result = self.engine.score(evidence, ctx)

        total = sum(b.features_total for b in result.blocks) or 1
        present = sum(b.features_present for b in result.blocks)
        score = TradeQualityScore(
            status=result.status,
            score=round(result.probability * 100, 1)
                  if result.probability is not None else None,
            evidence=result.evidence,
            blocks=result.blocks,
            explanation=build_explanation(result, self.registry),
            confidence=build_confidence(result, ctx),
            version=VersionStamp(
                algorithm=f"{self.engine.name}-{self.engine.version}",
                feature_schema=self.registry.fingerprint,
                weight_set=result.weight_set,
                calibration_table=result.calibration_table,
                config_hash=self._config_hash),
            completeness=round(present / total, 3),
        )
        if pick_id:
            self.evidence_log.record(
                pick_id, strategy, evidence,
                outcome_spec={"definition": "target1_before_stop"},
                feature_schema=self.registry.fingerprint)
        return score

    # ------------------------------------------------------------------ meta

    def status(self) -> dict:
        """Stable API payload for the UI/status endpoint."""
        per_strategy = {}
        for row in self.evidence_log.rows().values():
            per_strategy[row["strategy"]] = \
                per_strategy.get(row["strategy"], 0) + 1
        return {
            "engine": self.engine.name,
            "engine_version": self.engine.version,
            "feature_schema": self.registry.fingerprint,
            "blocks": self.registry.block_names(),
            "evidence_rows": self.evidence_log.count_for(),
            "evidence_by_strategy": per_strategy,
            "required_outcomes_per_strategy": self.required_outcomes,
            "active_weight_set": self.store.latest_pointer("weights"),
            "active_calibration": self.store.latest_pointer("calibration"),
        }

    def _resolved_outcomes(self, strategy: str) -> int:
        """Evidence rows joined to RESOLVED ledger outcomes for a strategy.
        Epic A counts conservatively; Epic B performs the real join."""
        try:
            from ..history import CLOSED_STATUSES, PickHistory
            resolved_ids = {p["id"] for p in PickHistory().all()
                            if p["status"] in CLOSED_STATUSES}
        except Exception:
            return 0
        return sum(1 for pid, row in self.evidence_log.rows().items()
                   if pid in resolved_ids and row["strategy"] == strategy)
