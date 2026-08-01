"""Scoring-engine contract + the math-free Uncalibrated engine — Epic A.

`ScoringEngine.score()` is the ONLY seam between quantitative logic and
the rest of the platform. Engines receive extracted evidence + a cohort +
resolved-outcome counts and return an EngineResult in domain vocabulary.
Swapping the entire methodology = registering a different engine name in
config. Engines must never import web/persistence/UI modules (enforced by
an architecture test).
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from .domain import BlockResult, EngineResult, HistoricalEvidence, ScoreStatus


@dataclass(frozen=True)
class ScoreContext:
    """Everything an engine may know. Deliberately free of any web/DB types."""
    strategy: str
    regime: dict = field(default_factory=dict)
    cohort: tuple = ()          # tuple of {block: {feature: value}} peers
    resolved_outcomes: int = 0  # joined evidence+outcome rows available
    required_outcomes: int = 300


class ScoringEngine(ABC):
    name: str = "base"
    version: str = "0.0"

    @abstractmethod
    def score(self, evidence: dict, context: ScoreContext) -> EngineResult:
        """evidence = {block: {feature: oriented value | None}}."""


class UncalibratedEngine(ScoringEngine):
    """Epic A placeholder: reports evidence availability, claims nothing.

    Returns UNCALIBRATED with per-block availability so the UI, API,
    persistence, explanation, and versioning paths all run end-to-end
    before a single line of statistics exists.
    """
    name = "uncalibrated"
    version = "0.1"

    def score(self, evidence: dict, context: ScoreContext) -> EngineResult:
        blocks = tuple(
            BlockResult(block=b, rank=None, weight=None,
                        features_present=sum(1 for v in feats.values()
                                             if v is not None),
                        features_total=len(feats))
            for b, feats in evidence.items())
        return EngineResult(
            status=ScoreStatus.UNCALIBRATED,
            probability=None,
            blocks=blocks,
            evidence=HistoricalEvidence(n=context.resolved_outcomes),
            notes=(f"calibration pending: {context.resolved_outcomes} of "
                   f"{context.required_outcomes} resolved outcomes recorded "
                   f"for '{context.strategy}'",))


_ENGINES: dict[str, type[ScoringEngine]] = {"uncalibrated": UncalibratedEngine}


def register_engine(cls: type[ScoringEngine]) -> type[ScoringEngine]:
    _ENGINES[cls.name] = cls
    return cls


def get_engine(name: str) -> ScoringEngine:
    if name == "calibrated":                 # Epic B registers lazily
        from .quant.engine import CalibratedEngine  # noqa: F401
    if name not in _ENGINES:
        raise KeyError(f"unknown TQS engine '{name}' "
                       f"(available: {sorted(_ENGINES)})")
    return _ENGINES[name]()
