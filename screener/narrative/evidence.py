"""Evidence Score — reuses tqs/quant/recalibrate.py::evidence_score() and the
BlockResult shape (tqs/domain.py) rather than a new weighted-sum engine.
Each check is a one-line named predicate over already-computed fields
(snapshot, stage, leg, confluence) — no new indicators are computed here.
"""

from __future__ import annotations

from ..core.utils import honest_scale as _rescale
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
    # `confirmed`, not `consistent`: alignment counts as bullish evidence only
    # when it was actually tested across >=2 timeframes (confluence.py). Keyed
    # off `consistent` this fired for every symbol whose weekly/monthly stage
    # was simply unavailable, contributing a constant +15% to every thesis.
    ("timeframes_aligned", lambda ctx: bool(ctx.confluence.get("confirmed"))),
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


def _fmt_pct(value) -> str | None:
    return None if value is None or value != value else f"{value:+.1f}%"


# Each check is a pass/fail predicate, so on its own it says only THAT a
# condition held -- which is why two unrelated Stage-2 stocks used to produce a
# byte-identical "why this stock". These render the MAGNITUDE behind a passing
# check, from fields already in the context (no new indicator). A check absent
# here simply carries no magnitude worth quoting.
_CHECK_MAGNITUDES = {
    "rising_ma_slope": lambda ctx: _fmt_pct(ctx.snapshot.get("sma150_slope_pct")),
    "falling_ma_slope": lambda ctx: _fmt_pct(ctx.snapshot.get("sma150_slope_pct")),
    "positive_relative_strength": lambda ctx: _fmt_pct(_canonical_rs(ctx.snapshot)),
    "negative_relative_strength": lambda ctx: _fmt_pct(_canonical_rs(ctx.snapshot)),
    "volume_expansion": lambda ctx: (
        f"{ctx.snapshot['rel_volume']:.2f}x"
        if ctx.snapshot.get("rel_volume") is not None
        else None
    ),
    "weak_volume_on_advance": lambda ctx: (
        f"{ctx.snapshot['rel_volume']:.2f}x"
        if ctx.snapshot.get("rel_volume") is not None
        else None
    ),
    "impulse_leg_up": lambda ctx: (
        _fmt_pct(ctx.leg.pct_move) if ctx.leg is not None else None
    ),
    "corrective_leg_down": lambda ctx: (
        _fmt_pct(ctx.leg.pct_move) if ctx.leg is not None else None
    ),
}


def _labelled(name: str, ctx: NarrativeContext) -> str:
    """The check's plain-language label, carrying its measured value when one
    is available — so the text distinguishes two symbols that merely passed
    the same checks."""
    base = _CHECK_LABELS[name]
    fn = _CHECK_MAGNITUDES.get(name)
    if fn is None:
        return base
    try:
        detail = fn(ctx)
    except Exception:
        detail = None
    return f"{base} ({detail})" if detail else base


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
    reasons = [_labelled(name, ctx) for name in passed]
    branks = {name: (1.0 if name in passed else 0.0) for name, _ in checks}
    check_weights = {name: weights.get(name, 1.0) for name, _ in checks}
    block_score = evidence_score(branks, check_weights)
    contributions = sorted(
        (
            {
                "factor": name,
                "label": _labelled(name, ctx),
                # the factor's own model weight (a literature prior, NOT a
                # share of any total -- `share_pct` below is the share)
                "weight_pct": round(weights.get(name, 1.0) * 100),
                "weight": weights.get(name, 1.0),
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
    return f"{contrib['label']} {sign}{contrib['share_pct']}%"


def _attach_shares(contributions: list[dict]) -> None:
    """`weight_pct` is each factor's raw model weight, so printing those as if
    they were percentages of one whole made the displayed list sum to 110-120%.
    `evidence_score` already divides by the weight total internally, so the
    weights themselves are right — only the display was wrong. `share_pct` is
    that factor's normalized share of the evidence that actually fired, which
    is what a reader is being shown."""
    total = sum(c["weight"] for c in contributions)
    if not contributions or not total:
        for c in contributions:
            c["share_pct"] = 0
        return
    # largest-remainder apportionment: independently rounding 8 shares leaves
    # the printed list summing to 98 or 102, which is the same "doesn't add up"
    # complaint in a smaller size
    exact = [c["weight"] / total * 100 for c in contributions]
    floors = [int(x) for x in exact]
    remainder = 100 - sum(floors)
    order = sorted(
        range(len(contributions)), key=lambda i: (exact[i] - floors[i]), reverse=True
    )
    for i in order[:remainder]:
        floors[i] += 1
    for c, share in zip(contributions, floors):
        c["share_pct"] = share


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

    contributions = bullish_contrib + bearish_contrib
    _attach_shares(contributions)
    weighted_evidence = [
        _signed(c)
        for c in sorted(contributions, key=lambda c: c["weight_pct"], reverse=True)
    ]

    return {
        "bullish": bullish_reasons,
        "bearish": bearish_reasons,
        "contributions": contributions,
        "weighted_evidence": weighted_evidence,
        "evidence_score": round(_rescale(combined), 1),
        "calibrated": weights is not CHECK_WEIGHTS,
    }
