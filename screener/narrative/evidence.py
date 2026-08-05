"""Evidence Score — reuses tqs/quant/recalibrate.py::evidence_score() and the
BlockResult shape (tqs/domain.py) rather than a new weighted-sum engine.
Each check is a one-line named predicate over already-computed fields
(snapshot, stage, leg, confluence) — no new indicators are computed here.
"""

from __future__ import annotations

from ..tqs.domain import BlockResult
from ..tqs.quant.recalibrate import evidence_score
from .context import NarrativeContext


def _canonical_rs(snapshot: dict) -> float | None:
    """The longest configured relative-strength period is the least noisy
    single signal — used instead of any()-over-all-periods so a mixed
    read across periods can't trigger both the bullish and bearish RS
    checks at once."""
    rs_keys = [k for k in snapshot if k.startswith("rs_") and k.endswith("d")]
    if not rs_keys:
        return None
    longest = max(rs_keys, key=lambda k: int(k[3:-1]))
    return snapshot.get(longest)


BULLISH_CHECKS = [
    ("stage_2", lambda ctx: ctx.stage == 2),
    ("rising_ma_slope", lambda ctx: (ctx.snapshot.get("sma150_slope_pct") or 0) > 0),
    ("volume_expansion", lambda ctx: (ctx.snapshot.get("rel_volume") or 1) > 1.2),
    ("obv_rising", lambda ctx: bool(ctx.snapshot.get("obv_rising"))),
    (
        "positive_relative_strength",
        lambda ctx: (_canonical_rs(ctx.snapshot) or 0) > 0,
    ),
    ("macd_bullish", lambda ctx: bool(ctx.snapshot.get("macd_bullish"))),
    ("timeframes_aligned", lambda ctx: bool(ctx.confluence.get("consistent"))),
    (
        "impulse_leg_up",
        lambda ctx: ctx.leg is not None
        and ctx.leg.kind == "impulse"
        and ctx.leg.direction == "up",
    ),
]

BEARISH_CHECKS = [
    ("stage_3_or_4", lambda ctx: ctx.stage in (3, 4)),
    ("falling_ma_slope", lambda ctx: (ctx.snapshot.get("sma150_slope_pct") or 0) < 0),
    (
        "weak_volume_on_advance",
        lambda ctx: ctx.leg is not None
        and ctx.leg.direction == "up"
        and (ctx.snapshot.get("rel_volume") or 1) < 0.8,
    ),
    (
        "negative_relative_strength",
        lambda ctx: (_canonical_rs(ctx.snapshot) or 0) < 0,
    ),
    ("timeframes_disagree", lambda ctx: not ctx.confluence.get("consistent")),
    (
        "corrective_leg_down",
        lambda ctx: ctx.leg is not None and ctx.leg.direction == "down",
    ),
]

# ponytail: literature-prior contribution weights, same spirit as rating.py's
# thresholds — a ranking/explanation device, not backtested. Bearish weights
# mirror their bullish analogue. Unlisted checks default to 1.0.
CHECK_WEIGHTS: dict[str, float] = {
    "rising_ma_slope": 0.25,
    "positive_relative_strength": 0.20,
    "timeframes_aligned": 0.15,
    "volume_expansion": 0.15,
    "stage_2": 0.15,
    "obv_rising": 0.10,
    "macd_bullish": 0.10,
    "impulse_leg_up": 0.10,
    "falling_ma_slope": 0.25,
    "negative_relative_strength": 0.20,
    "timeframes_disagree": 0.15,
    "weak_volume_on_advance": 0.15,
    "stage_3_or_4": 0.15,
    "corrective_leg_down": 0.10,
}

_CHECK_LABELS = {
    "stage_2": "Stage 2 (Advancing)",
    "rising_ma_slope": "150-day MA slope is rising",
    "volume_expansion": "relative volume expansion (>1.2x)",
    "obv_rising": "On-Balance Volume rising",
    "positive_relative_strength": "positive relative strength vs. benchmark",
    "macd_bullish": "MACD bullish crossover",
    "timeframes_aligned": "monthly/weekly/daily timeframes aligned",
    "impulse_leg_up": "current leg reads as an up impulse",
    "stage_3_or_4": "Stage 3 (Topping) or Stage 4 (Declining)",
    "falling_ma_slope": "150-day MA slope is falling",
    "weak_volume_on_advance": "weak volume on the current advance",
    "negative_relative_strength": "negative relative strength vs. benchmark",
    "timeframes_disagree": "timeframes disagree",
    "corrective_leg_down": "current leg reads as a down move",
}


def _effective_check_weights(cfg) -> dict[str, float]:
    """Plan 10 Phase 8: prefer the narrative-backtest artifact's fitted
    per-factor weights when the `evidence` component cleared its holdout
    gate; else the literature-prior `CHECK_WEIGHTS` above. `cfg=None`
    (e.g. calls with no config in scope) also falls back to the prior."""
    if cfg is None:
        return CHECK_WEIGHTS
    from .backtest import resolve_calibration

    artifact = resolve_calibration(cfg)
    if not artifact or not artifact.get("per_component_calibrated", {}).get("evidence"):
        return CHECK_WEIGHTS
    fitted = artifact.get("fit", {}).get("evidence", {}).get("weights")
    if not fitted:
        return CHECK_WEIGHTS
    return {name: fitted.get(name, 0.0) for name in _CHECK_LABELS}


def _run_checks(
    checks, ctx: NarrativeContext, direction: str, weights: dict[str, float]
) -> tuple[list[str], list[dict], BlockResult]:
    passed = [name for name, fn in checks if fn(ctx)]
    reasons = [_CHECK_LABELS[name] for name in passed]
    branks = {name: (1.0 if name in passed else 0.0) for name, _ in checks}
    check_weights = {name: weights.get(name, 1.0) for name, _ in checks}
    block_score = evidence_score(branks, check_weights)
    contributions = sorted(
        (
            {
                "factor": name,
                "label": _CHECK_LABELS[name],
                "weight_pct": round(weights.get(name, 1.0) * 100),
                "direction": direction,
            }
            for name in passed
        ),
        key=lambda c: c["weight_pct"],
        reverse=True,
    )
    block = BlockResult(
        block="evidence",
        rank=block_score,
        weight=1.0,
        features_present=len(passed),
        features_total=len(checks),
    )
    return reasons, contributions, block


def _signed(contrib: dict) -> str:
    sign = "+" if contrib["direction"] == "bullish" else "−"
    return f"{contrib['label']} {sign}{contrib['weight_pct']}%"


def build_evidence(ctx: NarrativeContext, cfg=None) -> dict:
    weights = _effective_check_weights(cfg)
    bullish_reasons, bullish_contrib, bullish_block = _run_checks(
        BULLISH_CHECKS, ctx, "bullish", weights
    )
    bearish_reasons, bearish_contrib, bearish_block = _run_checks(
        BEARISH_CHECKS, ctx, "bearish", weights
    )

    branks = {"bullish": bullish_block.rank, "bearish": 1.0 - bearish_block.rank}
    combined_weights = {"bullish": 1.0, "bearish": 1.0}
    combined = evidence_score(branks, combined_weights)

    weighted_evidence = [
        _signed(c)
        for c in sorted(
            bullish_contrib + bearish_contrib,
            key=lambda c: c["weight_pct"],
            reverse=True,
        )
    ]

    return {
        "bullish": bullish_reasons,
        "bearish": bearish_reasons,
        "contributions": bullish_contrib + bearish_contrib,
        "weighted_evidence": weighted_evidence,
        # clamped [5,95] — never a false-certain 0/100 (Phase 2 honesty cap)
        "evidence_score": round(min(95.0, max(5.0, combined * 100)), 1),
        "calibrated": weights is not CHECK_WEIGHTS,
    }
