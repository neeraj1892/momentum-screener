"""Risk model — plans/09 step 6. Replaces the former `risk_score = 100 -
narrative_score`, a pure inverse of the narrative score that carried zero
additional information (perfectly anti-correlated with it by construction).

A real multi-component score, each component a pure normalization of
fields already in `snapshot`/`regime`/`health`/`earnings.py` — no new
indicators. A missing input drops that component and renormalizes the
survivors so the score stays comparable across symbols (a screener that
ranks needs that); the omission is named in `components_missing` and `why`,
never silently absorbed.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from ..earnings import earnings_within, load_earnings

_COMPONENT_NAMES = ("market", "volatility", "liquidity", "gap", "event", "structural")
_DEFAULT_WEIGHTS = {
    "market": 0.15,
    "volatility": 0.20,
    "liquidity": 0.15,
    "gap": 0.15,
    "event": 0.10,
    "structural": 0.25,
}
_DEFAULT_CUTS = [(20.0, "Very Low"), (40.0, "Low"), (60.0, "Moderate"), (80.0, "High")]


def _risk_cfg(cfg):
    n = cfg.narrative if cfg.get("narrative") else None
    return n.risk if n and n.get("risk") else None


def _risk_weights(cfg) -> dict[str, float]:
    r = _risk_cfg(cfg)
    w = r.weights if r and r.get("weights") else None
    if w is None:
        return dict(_DEFAULT_WEIGHTS)
    return {name: float(w.get(name, _DEFAULT_WEIGHTS[name])) for name in _COMPONENT_NAMES}


def _category(score: float, cfg) -> str:
    r = _risk_cfg(cfg)
    raw_cuts = r.category_cuts if r and r.get("category_cuts") else None
    cuts = (
        list(zip([float(c) for c in raw_cuts], ("Very Low", "Low", "Moderate", "High")))
        if raw_cuts
        else _DEFAULT_CUTS
    )
    for limit, label in cuts:
        if score < limit:
            return label
    return "Very High"


def _market_component(regime: dict | None) -> float | None:
    """Backdrop risk from the already-computed 7-class regime read."""
    if not regime:
        return None
    label = regime.get("label")
    return {"bull": 25.0, "caution": 55.0, "bear": 80.0}.get(label)


def _volatility_component(snapshot: dict, cfg) -> float | None:
    atr_pct = snapshot.get("atr_pct")
    if atr_pct is None or atr_pct != atr_pct:  # NaN
        return None
    r = _risk_cfg(cfg)
    lo = float(r.atr_low_pct) if r else 1.5
    hi = float(r.atr_high_pct) if r else 5.0
    if hi <= lo:
        return 50.0
    return max(0.0, min(100.0, (atr_pct - lo) / (hi - lo) * 100.0))


def _liquidity_component(snapshot: dict, cfg) -> float | None:
    adtv = snapshot.get("adtv_crore")
    if adtv is None or adtv != adtv:  # NaN
        return None
    r = _risk_cfg(cfg)
    thin = float(r.thin_adtv_crore) if r else 1.0
    deep = float(r.deep_adtv_crore) if r else 25.0
    if deep <= thin:
        return 50.0
    frac = max(0.0, min(1.0, (adtv - thin) / (deep - thin)))
    return max(0.0, min(100.0, 90.0 - frac * 80.0))  # thin=high risk, deep=low risk


def _gap_component(snapshot: dict, cfg) -> float | None:
    """Extension above the 150-MA — the same input stage_health.py uses for
    its Stage-2 blow-off penalty."""
    close = snapshot.get("close")
    sma150 = snapshot.get("sma150")
    if close is None or sma150 is None or sma150 != sma150 or not sma150:
        return None
    ext_pct = (close - sma150) / sma150 * 100.0
    r = _risk_cfg(cfg)
    extended = float(r.extended_ext_pct) if r else 20.0
    if ext_pct <= 0:
        return 20.0
    return max(0.0, min(100.0, 20.0 + ext_pct / extended * 60.0))


def _event_component(symbol: str | None, as_of: str | None, cfg) -> float | None:
    """Earnings-date proximity via earnings.py. Dormant (missing) when no
    earnings.csv exists — never guessed."""
    if not symbol or not as_of:
        return None
    calendar = load_earnings()
    if not calendar:
        return None
    r = _risk_cfg(cfg)
    window_days = int(r.event_window_days) if r else 10
    try:
        start_dt = datetime.strptime(as_of[:10], "%Y-%m-%d")
    except (ValueError, TypeError):
        return None
    end_dt = start_dt + timedelta(days=window_days)
    hit = earnings_within(
        calendar, symbol, start_dt.strftime("%Y-%m-%d"), end_dt.strftime("%Y-%m-%d")
    )
    return 75.0 if hit else 20.0


def _structural_component(stage, health: dict | None) -> float | None:
    """Stage + distribution_risk from the already-computed health metrics."""
    dist_risk = health.get("distribution_risk") if health else None
    stage_risk = {1: 30.0, 2: 30.0, 3: 55.0, 4: 70.0}.get(stage)
    if dist_risk is None and stage_risk is None:
        return None
    if dist_risk is None:
        return stage_risk
    if stage_risk is None:
        return dist_risk
    return (dist_risk + stage_risk) / 2.0


def assess_risk(
    stage,
    snapshot: dict,
    leg,
    history: dict,
    health: dict,
    cfg,
    regime: dict | None = None,
    symbol: str | None = None,
    as_of: str | None = None,
) -> dict:
    """{score, category, components, components_missing, dominant_risk, why}.
    score is 0-100 clamped [5,95]; high = worse (unchanged direction from the
    old `100 - narrative_score`, so 'Sort: Risk' still means riskiest first)."""
    raw = {
        "market": _market_component(regime),
        "volatility": _volatility_component(snapshot, cfg),
        "liquidity": _liquidity_component(snapshot, cfg),
        "gap": _gap_component(snapshot, cfg),
        "event": _event_component(symbol, as_of, cfg),
        "structural": _structural_component(stage, health),
    }
    components = {name: v for name, v in raw.items() if v is not None}
    components_missing = [name for name in _COMPONENT_NAMES if name not in components]

    if not components:
        score = 50.0  # every input missing -> honest mid-range, not a crash
    else:
        weights = _risk_weights(cfg)
        total_weight = sum(weights[name] for name in components) or 1.0
        score = sum(
            components[name] * (weights[name] / total_weight) for name in components
        )
    score = round(min(95.0, max(5.0, score)), 1)
    category = _category(score, cfg)
    dominant_risk = max(components, key=components.get) if components else None

    why_parts = [f"{name} {components[name]:.0f}" for name in components]
    if components_missing:
        why_parts.append(f"missing: {', '.join(components_missing)} (weights renormalized)")
    why = "; ".join(why_parts) if why_parts else "no risk inputs available"

    return {
        "score": score,
        "category": category,
        "components": {k: round(v, 1) for k, v in components.items()},
        "components_missing": components_missing,
        "dominant_risk": dominant_risk,
        "why": why,
    }
