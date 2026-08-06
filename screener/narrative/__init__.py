"""Market Narrative Engine — plans/06. Not a Strategy: like stage.py, this
partitions/annotates every scanned symbol rather than returning a
candidate-or-None. See plans/06 Phase 0 for the confirmed scope decisions:
heuristic wave labeling (not rule-validated Elliott Wave), no intraday,
independent of scoring.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..indicators.engine import compute_snapshot, sma
from ..regime import assess_regime
from ..stage import _NEUTRAL_HORIZONS, classify_stage
from .confidence import structural_confidence
from .confluence import check_consistency
from .context import NarrativeContext
from .correction import classify_correction
from .evidence import build_evidence
from .history import summarize_history
from .opportunity import build_opportunity
from .rating import build_action, build_portfolio_role, build_rating
from .resample import resample_ohlcv
from .risk import assess_risk
from .scenarios import build_scenarios
from .stage_health import stage_health
from .timelines import build_timelines
from .trend import trend_status
from .compose import build_thesis_summary, build_why_this_stock, compose_narrative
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
    # how many timeframes actually supplied a stage, and whether alignment was
    # therefore TESTED rather than merely uncontradicted (confluence.py)
    timeframes_effective: int = 0
    structural_confirmed: bool = False
    # False when too little of the risk model's weight was available to score
    # (risk.py) — the reading is a neutral placeholder, not a low-risk finding
    risk_sufficient: bool = True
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
    # "monthly" when a genuine long_df/long_benchmark backed the monthly
    # resample, "daily-derived" when it fell back to the ordinary
    # ~400-day df (plan 11 review remediation step 27) -- so a thin,
    # daily-chart-in-costume read can never again masquerade as a real
    # long-term one.
    trend_long_basis: str = "daily-derived"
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
    risk_category: str = ""
    risk_components: dict = field(default_factory=dict)
    risk_components_missing: list = field(default_factory=list)
    opportunity: dict = field(default_factory=dict)
    timeframe_views: dict = field(default_factory=dict)
    timelines: dict = field(default_factory=dict)
    portfolio_role: str = ""
    why_this_stock: list = field(default_factory=list)
    thesis_summary: dict = field(default_factory=dict)
    calibration: dict = field(default_factory=dict)


def _sma150_slope_series(df, cfg):
    """Per-date SMA-150 slope-pct, mirroring compute_snapshot's scalar
    formula (indicators/engine.py) but evaluated at every date instead of
    only the final bar — so label_legs can resolve each historical leg's
    trend as of that leg's own end date, not today's. Retrieves the same
    `sma()` the snapshot already uses; not a new indicator."""
    sma150 = sma(df["close"], 150)
    lookback = (
        cfg.stage_analysis.slope_lookback_days if cfg.get("stage_analysis") else 25
    )
    prior = sma150.shift(lookback)
    return (sma150 - prior) / prior * 100


def _breakout_cfg(cfg):
    n = cfg.narrative if cfg.get("narrative") else None
    return n.breakout if n and n.get("breakout") else None


def _breakout_guidance(snapshot: dict, history: dict, cfg) -> dict:
    """Concrete breakout numbers from fields already in snapshot/history —
    no new stop model: the stop distance reuses the same 2x-ATR convention
    already applied in filters/risk.py, and the target reuses this stock's
    own measured longest_impulse_pct rather than an arbitrary number."""
    b = _breakout_cfg(cfg)
    vol_mult = (
        float(cfg.narrative.health.vol_expansion)
        if cfg.narrative.get("health")
        else 1.2
    )
    max_chase_pct = float(b.max_chase_pct) if b else 5.0
    stop_atr_mult = float(b.stop_atr_mult) if b else 2.0
    default_target_pct = float(b.default_target_pct) if b else 15.0

    close = snapshot.get("close")
    high_52w = snapshot.get("high_52w")
    sma150 = snapshot.get("sma150")
    atr = snapshot.get("atr")
    target_pct = history.get("longest_impulse_pct") or default_target_pct

    def _rr(entry, target):
        if entry is None or atr is None or atr != atr or target is None:
            return None
        risk = stop_atr_mult * atr
        if risk <= 0:
            return None
        return round((target - entry) / risk, 2)

    target = close * (1 + target_pct / 100.0) if close is not None else None
    rr_at_current = _rr(close, target)
    rr_at_breakout = _rr(high_52w, target)

    return {
        "breakout_level": high_52w,
        "required_volume_multiple": vol_mult,
        "max_chase_pct": max_chase_pct,
        "pullback_entry_level": sma150,
        "rr_at_current": rr_at_current,
        "rr_at_breakout": rr_at_breakout,
        "description": "sustained trade beyond the 52-week high on rising volume confirms continuation",
    }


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
    symbol: str,
    df,
    benchmark,
    snapshot: dict,
    cfg,
    long_df=None,
    long_benchmark=None,
) -> NarrativeResult | None:
    """`long_df`/`long_benchmark` (plan 11 step 29): an OPTIONAL deeper daily
    history (`data.long_lookback_days`, ~10 years) used ONLY to resample the
    weekly/monthly timeframe views below. Without them (the default — every
    ordinary scan call site, unchanged), weekly/monthly stage classification
    routinely returns None at the live-scan's `data.lookback_days` (~400
    days: not enough for classify_stage's own 150-bar requirement on its
    OWN resampled timeframe), and `trend.py` silently falls back to the
    daily read — every "Long-term Uptrend" label was actually just the
    daily chart's read wearing a costume. Passing a genuine long history
    (the `compounders` screen, step 28, does this) makes weekly/monthly
    stage real."""
    nc = cfg.narrative if cfg.get("narrative") else None
    if nc is None or not bool(nc.enabled):
        return None
    if len(df) < int(nc.min_daily_bars):
        return None

    slope = snapshot.get("sma150_slope_pct")
    trend_direction = None
    if slope is not None and slope == slope:  # not NaN
        trend_direction = "up" if slope > 0 else ("down" if slope < 0 else None)

    slope_series = _sma150_slope_series(df, cfg)
    daily_pivots = find_zigzag(df, float(nc.zigzag_pct))
    daily_legs = label_legs(daily_pivots, slope_series)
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
    src_df = long_df if long_df is not None else df
    src_benchmark = long_benchmark if long_benchmark is not None else benchmark
    for timeframe in nc.timeframes:
        if timeframe == "daily":
            continue
        tf_df = resample_ohlcv(src_df, timeframe)
        tf_benchmark = resample_ohlcv(src_benchmark, timeframe)
        if len(tf_df) < 5:
            continue
        views[timeframe] = _timeframe_view(
            tf_df, tf_benchmark, cfg, timeframe, trend_direction
        )

    confluence = check_consistency(views, cfg)
    trend = trend_status(views, current_leg, snapshot, cfg)

    ctx = NarrativeContext(
        stage=stage_num, snapshot=snapshot, leg=current_leg, confluence=confluence
    )
    evidence = build_evidence(ctx, cfg)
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
    timelines = build_timelines(daily_legs, df.index, stage_num, horizons, cfg)

    # Each input is already inside the [5,95] honesty band by construction
    # (`honest_scale` rescales rather than clamps, so the band no longer eats
    # cross-sectional resolution at the top). The bounds below are retained as
    # a cheap guard that validate.py's range rule can rely on, not as the
    # mechanism producing them.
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
    try:
        regime = assess_regime(benchmark, cfg)
    except Exception:
        regime = None
    risk = assess_risk(
        stage_num,
        snapshot,
        current_leg,
        history,
        health,
        cfg,
        regime=regime,
        symbol=symbol,
        as_of=as_of,
    )
    risk_score = risk["score"]
    opportunity = build_opportunity(ctx, health, risk, trend, correction, cfg)
    portfolio_role = build_portfolio_role(
        stage_num,
        opportunity["opportunity_rating"],
        action["extension_pct"],
        correction,
        cfg,
    )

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

    why_this_stock = build_why_this_stock(evidence)
    thesis_summary = build_thesis_summary(
        rating,
        action,
        opportunity,
        risk,
        health,
        wave,
        entry,
        narrative_score,
        stage_num,
    )

    from .backtest import resolve_calibration

    artifact = resolve_calibration(cfg)
    if artifact:
        # The action verb's own out-of-sample number, so a surface can say
        # "tested — no edge (holdout X%)" instead of the misleading "not
        # backtested" when an artifact exists but `action` failed its gate.
        _hd = (artifact.get("gate") or {}).get("holdout_diagnostics") or {}
        _action_spread = (_hd.get("action_within_stage2") or {}).get("mean")
        calibration = {
            "per_component": artifact.get("per_component_calibrated", {}),
            "n_train": artifact.get("n_train"),
            "n_independent_dates": artifact.get("n_independent_dates"),
            "horizon": artifact.get("primary_horizon"),
            "as_of": artifact.get("train_window_end"),
            "action_holdout_spread_pct": _action_spread,
            "note": "validated on an embargoed holdout; see narrative_backtest.json",
        }
    else:
        calibration = {
            "per_component": {},
            "n_train": None,
            "horizon": None,
            "as_of": None,
            "note": "literature prior — not yet backtested",
        }

    return NarrativeResult(
        symbol=symbol,
        stage=stage_num,
        primary_wave=primary_wave,
        alternate_wave=alternate_wave,
        wave_confidence=wave_confidence,
        dominant_timeframe=confluence["dominant_timeframe"],
        structural_consistency=confluence["consistent"],
        confluence_score=confluence["confluence_score"],
        timeframes_effective=confluence.get("timeframes_effective", 0),
        structural_confirmed=bool(confluence.get("confirmed")),
        risk_sufficient=bool(risk.get("sufficient", True)),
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
        confirmation_levels=_breakout_guidance(snapshot, history, cfg),
        current_price=current_price,
        as_of=as_of,
        entry=entry,
        exit=exit_plan,
        timeline=timeline,
        trend_long=trend["long_term"],
        trend_long_basis="monthly" if long_df is not None else "daily-derived",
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
        risk_category=risk["category"],
        risk_components=risk["components"],
        risk_components_missing=risk["components_missing"],
        opportunity=opportunity,
        timeframe_views=views,
        timelines=timelines,
        portfolio_role=portfolio_role,
        why_this_stock=why_this_stock,
        thesis_summary=thesis_summary,
        calibration=calibration,
    )
