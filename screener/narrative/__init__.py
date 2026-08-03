"""Market Narrative Engine — plans/06. Not a Strategy: like stage.py, this
partitions/annotates every scanned symbol rather than returning a
candidate-or-None. See plans/06 Phase 0 for the confirmed scope decisions:
heuristic wave labeling (not rule-validated Elliott Wave), no intraday,
independent of scoring.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..indicators.engine import compute_snapshot
from ..stage import _NEUTRAL_HORIZONS, classify_stage
from .confidence import structural_confidence
from .confluence import check_consistency
from .context import NarrativeContext
from .correction import classify_correction
from .evidence import build_evidence
from .history import summarize_history
from .rating import build_action, build_rating
from .resample import resample_ohlcv
from .scenarios import build_scenarios
from .stage_health import stage_health
from .trend import trend_status
from .compose import compose_narrative
from .waves import alternate_wave_label, label_legs, primary_wave_label, wave_read
from .zigzag import find_zigzag


@dataclass
class NarrativeResult:
    symbol: str
    stage: int | None
    primary_wave: str
    alternate_wave: str | None
    wave_confidence: float
    dominant_timeframe: str
    structural_consistency: bool
    confluence_score: float
    structural_quality: float
    narrative_score: float
    evidence_score: float
    risk_score: float
    bullish_evidence: list = field(default_factory=list)
    bearish_evidence: list = field(default_factory=list)
    weighted_evidence: list = field(default_factory=list)
    scenarios: list = field(default_factory=list)
    rating: str = ""
    rating_rationale: dict = field(default_factory=dict)
    narrative_text: str = ""
    invalidation_levels: dict = field(default_factory=dict)
    confirmation_levels: dict = field(default_factory=dict)
    current_price: float = 0.0
    as_of: str = ""
    entry: str = ""
    exit: str = ""
    timeline: str = ""
    trend_long: str = "Unknown"
    trend_intermediate: str = "Unknown"
    trend_short: str = "Unknown"
    trend_aligned: bool = False
    trend_conflict_note: str = ""
    confluence_factors: list = field(default_factory=list)
    stage_health: dict = field(default_factory=dict)
    wave_read: dict = field(default_factory=dict)
    correction: dict | None = None
    action: str = "Wait"
    action_conditions: list = field(default_factory=list)
    action_driver: str = ""
    action_calibrated: bool = False
    action_disclaimer: str = ""
    horizons: dict = field(default_factory=dict)


def _timeframe_view(df, benchmark, cfg, timeframe: str, trend_direction) -> dict:
    """{direction, stage} for one timeframe, tolerant of short history —
    weekly/monthly resampled series routinely have too few bars for a
    150-period MA (a real, common case for younger stocks), not an
    impossible scenario to guard against defensively."""
    pivots = find_zigzag(df, float(cfg.narrative.zigzag_pct))
    legs = label_legs(pivots, trend_direction)
    direction = legs[-1].direction if legs else None

    stage = None
    try:
        snap = compute_snapshot(df, benchmark, cfg)
        stage_result = classify_stage(df, snap, cfg)
        stage = stage_result["stage"] if stage_result else None
    except Exception:
        stage = None

    return {"direction": direction, "stage": stage}


def analyze_narrative(
    symbol: str, df, benchmark, snapshot: dict, cfg
) -> NarrativeResult | None:
    nc = cfg.narrative if cfg.get("narrative") else None
    if nc is None or not bool(nc.enabled):
        return None
    if len(df) < int(nc.min_daily_bars):
        return None

    slope = snapshot.get("sma150_slope_pct")
    trend_direction = None
    if slope is not None and slope == slope:  # not NaN
        trend_direction = "up" if slope > 0 else ("down" if slope < 0 else None)

    daily_pivots = find_zigzag(df, float(nc.zigzag_pct))
    daily_legs = label_legs(daily_pivots, trend_direction)
    current_leg = daily_legs[-1] if daily_legs else None

    stage_result = classify_stage(df, snapshot, cfg)
    stage_num = stage_result["stage"] if stage_result else None
    stage_label = stage_result["label"] if stage_result else "Unclassified"
    sub_stage = stage_result.get("sub_stage") if stage_result else None
    maturity_label = stage_result.get("maturity_label") if stage_result else None

    views = {
        "daily": {
            "direction": current_leg.direction if current_leg else None,
            "stage": stage_num,
        }
    }
    for timeframe in nc.timeframes:
        if timeframe == "daily":
            continue
        tf_df = resample_ohlcv(df, timeframe)
        tf_benchmark = resample_ohlcv(benchmark, timeframe)
        if len(tf_df) < 5:
            continue
        views[timeframe] = _timeframe_view(
            tf_df, tf_benchmark, cfg, timeframe, trend_direction
        )

    confluence = check_consistency(views, cfg)
    trend = trend_status(views, current_leg)

    ctx = NarrativeContext(
        stage=stage_num, snapshot=snapshot, leg=current_leg, confluence=confluence
    )
    evidence = build_evidence(ctx)
    wave_confidence = structural_confidence(
        confluence["confluence_score"], len(daily_legs), int(nc.min_pivots_for_legs)
    )
    scenarios = build_scenarios(ctx, evidence, confluence)
    rating = build_rating(ctx, evidence, confluence, cfg)
    history = summarize_history(daily_legs)
    health = stage_health(stage_num, snapshot, current_leg, history, cfg)
    wave = wave_read(daily_legs, wave_confidence)
    correction = classify_correction(current_leg, stage_num, snapshot, history, cfg)
    action = build_action(ctx, trend, correction, health, evidence, cfg)
    primary_wave = primary_wave_label(daily_legs)
    alternate_wave = alternate_wave_label(daily_legs)

    if stage_result:
        current_price = stage_result["current_price"]
        as_of = stage_result["as_of"]
        playbook = stage_result["playbook"]
    else:
        current_price = round(float(snapshot.get("close", df["close"].iloc[-1])), 2)
        as_of = str(df.index[-1].date())
        playbook = None
    entry = (
        playbook["entry"]
        if playbook
        else "No stage-specific playbook — insufficient history to classify a stage."
    )
    exit_plan = playbook["exit"] if playbook else "n/a"
    timeline = playbook["timeline"] if playbook else "n/a"
    horizons = playbook["horizons"] if playbook else dict(_NEUTRAL_HORIZONS)

    structural_quality = round(min(95.0, max(5.0, wave_confidence * 100)), 1)
    narrative_score = round(
        min(
            95.0,
            max(
                5.0,
                (
                    evidence["evidence_score"]
                    + confluence["confluence_score"]
                    + structural_quality
                )
                / 3,
            ),
        ),
        1,
    )
    risk_score = round(100 - narrative_score, 1)

    narrative_text = compose_narrative(
        symbol,
        stage_label,
        sub_stage,
        maturity_label,
        trend,
        wave,
        history,
        evidence,
        correction,
        scenarios,
        rating,
        action,
        snapshot,
    )

    return NarrativeResult(
        symbol=symbol,
        stage=stage_num,
        primary_wave=primary_wave,
        alternate_wave=alternate_wave,
        wave_confidence=wave_confidence,
        dominant_timeframe=confluence["dominant_timeframe"],
        structural_consistency=confluence["consistent"],
        confluence_score=confluence["confluence_score"],
        structural_quality=structural_quality,
        narrative_score=narrative_score,
        evidence_score=evidence["evidence_score"],
        risk_score=risk_score,
        bullish_evidence=evidence["bullish"],
        bearish_evidence=evidence["bearish"],
        weighted_evidence=evidence["weighted_evidence"],
        scenarios=scenarios,
        rating=rating["rating"],
        rating_rationale={k: v for k, v in rating.items() if k != "rating"},
        narrative_text=narrative_text,
        invalidation_levels={
            "sma150": snapshot.get("sma150"),
            "description": rating["invalidation"],
        },
        confirmation_levels={
            "high_52w": snapshot.get("high_52w"),
            "description": "sustained trade beyond the 52-week high confirms continuation",
        },
        current_price=current_price,
        as_of=as_of,
        entry=entry,
        exit=exit_plan,
        timeline=timeline,
        trend_long=trend["long_term"],
        trend_intermediate=trend["intermediate"],
        trend_short=trend["short_term"],
        trend_aligned=trend["aligned"],
        trend_conflict_note=trend["conflict_note"],
        confluence_factors=confluence["score_factors"],
        stage_health=health,
        wave_read=wave,
        correction=correction,
        action=action["action"],
        action_conditions=action["conditions_to_change"],
        action_driver=action["primary_driver"],
        action_calibrated=action["calibrated"],
        action_disclaimer=action["disclaimer"],
        horizons=horizons,
    )
