"""TQS domain model — Epic A.

Frozen, math-free entities. The quantitative engine, APIs, UI, and
persistence all speak THIS vocabulary and nothing else; replacing the
scoring mathematics must never change these types (primary architectural
objective). Everything serializes to plain dicts for stable transport.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum


class ScoreStatus(str, Enum):
    CALIBRATED = "CALIBRATED"              # probability backed by evidence
    UNCALIBRATED = "UNCALIBRATED"          # infrastructure live, no model yet
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
    REFUSED = "REFUSED"                    # data quality / completeness floor
    STALE_CALIBRATION = "STALE_CALIBRATION"


@dataclass(frozen=True)
class VersionStamp:
    """Everything needed to reproduce this exact score, years later."""
    algorithm: str = "tqs-0"               # engine name + semver
    feature_schema: str = ""               # hash of the feature registry file
    weight_set: str = ""                   # artifact hash ("" = none)
    calibration_table: str = ""            # artifact hash ("" = none)
    config_hash: str = ""
    ledger_as_of: str = ""                 # outcome dataset cut date


@dataclass(frozen=True)
class BlockResult:
    """One evidence block's standing, engine-agnostic."""
    block: str
    rank: float | None                     # 0-1 within cohort; None = unavailable
    weight: float | None                   # None until a weight set exists
    features_present: int = 0
    features_total: int = 0


@dataclass(frozen=True)
class Contribution:
    """Signed, human-nameable driver of the score."""
    block: str
    direction: str                         # "positive" | "negative"
    magnitude: float                       # engine-defined scale, display-ranked
    sentence: str                          # ready-to-render explanation


@dataclass(frozen=True)
class Confidence:
    """Multi-dimensional confidence, independent of scoring math."""
    overall: float                         # 0-1
    dimensions: dict = field(default_factory=dict)  # name -> {value, note}


@dataclass(frozen=True)
class HistoricalEvidence:
    """The empirical backing of a calibrated score."""
    n: int = 0
    success_rate_pct: float | None = None
    interval_pct: tuple | None = None      # (lo, hi) Wilson 95%
    base_rate_pct: float | None = None
    cohort: str = ""                       # e.g. "momentum / Bull-ish"


@dataclass(frozen=True)
class ScoreExplanation:
    headline: str
    contributions: tuple = ()              # ordered Contribution tuple
    missing: tuple = ()                    # names of unavailable blocks
    contradictions: str = ""               # "" = evidence agrees
    warnings: tuple = ()


@dataclass(frozen=True)
class TradeQualityScore:
    """The single object every consumer (API/UI/persistence) receives."""
    status: ScoreStatus
    score: float | None                    # 0-100 iff CALIBRATED
    evidence: HistoricalEvidence
    blocks: tuple                          # BlockResult tuple
    explanation: ScoreExplanation
    confidence: Confidence
    version: VersionStamp
    completeness: float = 1.0              # share of evidence weight available

    def to_dict(self) -> dict:
        d = asdict(self)
        d["status"] = self.status.value
        return d


@dataclass(frozen=True)
class OutcomeSpec:
    """What 'success' means for one recorded pick — supplied by strategies
    through their plan schema, never assumed by the scoring engine."""
    definition: str                        # OutcomeDefinition name
    parameters: dict = field(default_factory=dict)


@dataclass(frozen=True)
class EngineResult:
    """What a ScoringEngine returns — the ONLY contract between the
    quantitative layer and everything else."""
    status: ScoreStatus
    probability: float | None = None       # 0-1 iff CALIBRATED
    evidence_score: float | None = None    # engine-internal scalar, optional
    blocks: tuple = ()                     # BlockResult tuple
    contributions: tuple = ()              # Contribution tuple
    evidence: HistoricalEvidence = HistoricalEvidence()
    weight_set: str = ""                   # artifact hashes for the stamp
    calibration_table: str = ""
    notes: tuple = ()                      # engine warnings, plain strings
