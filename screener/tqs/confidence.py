"""Confidence model — Epic A.

Confidence is orthogonal to the score and independent of any specific
mathematics: it measures how much the score deserves to be believed.
Dimensions are pluggable callables over (EngineResult, ScoreContext);
adding a dimension never touches engines, explanation, or the domain.
"""
from __future__ import annotations

from .domain import Confidence, EngineResult
from .engine import ScoreContext


def _historical_evidence(result: EngineResult, ctx: ScoreContext) -> tuple[float, str]:
    n, req = ctx.resolved_outcomes, max(ctx.required_outcomes, 1)
    v = min(n / req, 1.0)
    return v, f"{n} resolved outcomes of {req} required"


def _data_completeness(result: EngineResult, ctx: ScoreContext) -> tuple[float, str]:
    total = sum(b.features_total for b in result.blocks) or 1
    present = sum(b.features_present for b in result.blocks)
    v = present / total
    return v, f"{present}/{total} evidence features available"


def _market_stability(result: EngineResult, ctx: ScoreContext) -> tuple[float, str]:
    vol = ctx.regime.get("vol_regime", "Normal")
    v = {"Low Volatility": 1.0, "Normal": 0.8,
         "High Volatility": 0.4}.get(vol, 0.7)
    return v, f"volatility regime: {vol}"


DIMENSIONS: dict[str, object] = {
    "historical_evidence": _historical_evidence,
    "data_completeness": _data_completeness,
    "market_stability": _market_stability,
}


def register_dimension(name: str, fn) -> None:
    DIMENSIONS[name] = fn


def build_confidence(result: EngineResult, ctx: ScoreContext) -> Confidence:
    dims = {}
    for name, fn in sorted(DIMENSIONS.items()):
        value, note = fn(result, ctx)
        dims[name] = {"value": round(float(value), 3), "note": note}
    overall = round(sum(d["value"] for d in dims.values()) / len(dims), 3)
    return Confidence(overall=overall, dimensions=dims)
