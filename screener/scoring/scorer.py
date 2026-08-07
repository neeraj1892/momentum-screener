"""Multi-factor weighted scoring model.

Component scores are each 0-100; the composite is the config-weighted sum.
Every sub-score is a pure function of the indicator snapshot + price frame,
so identical inputs always produce identical scores.
"""

from __future__ import annotations

import pandas as pd

from ..filters.risk import risk_quality_score
from ..filters.trend import trend_score
from ..fundamentals.engine import fundamental_score


from ..core.utils import clamp as _clamp


def momentum_score(snapshot: dict, cfg) -> tuple[float, list[str]]:
    m = cfg.momentum
    reasons = []
    parts: list[float] = []

    # RSI: full marks inside the ideal band, taper outside.
    r = snapshot["rsi"]
    lo, hi = float(m.rsi_min), float(m.rsi_max)
    if lo <= r <= hi:
        parts.append(100)
        reasons.append(f"RSI {r:.0f} in ideal {lo:.0f}-{hi:.0f} band")
    elif r < lo:
        parts.append(_clamp(100 - (lo - r) * 6))
    else:
        parts.append(_clamp(100 - (r - hi) * 10))

    # ADX trend strength.
    a = snapshot["adx"]
    if a >= float(m.adx_min):
        parts.append(_clamp(60 + (a - float(m.adx_min)) * 2.5))
        reasons.append(f"ADX {a:.0f} confirms trend strength")
    else:
        parts.append(_clamp(a / float(m.adx_min) * 60))

    # MACD bullish alignment. Gated by momentum.use_macd (default on): the
    # narrative IC panel found macd_bullish weakly *wrong-signed* cross-sectionally
    # (IC -0.027, t=-1.97), so this is the knob to A/B-test cutting it.
    if bool(cfg.momentum.get("use_macd", True)):
        if snapshot["macd_bullish"] and snapshot["macd_hist"] > 0:
            parts.append(100)
            reasons.append("MACD above signal with positive histogram")
        elif snapshot["macd_bullish"]:
            parts.append(70)
        else:
            parts.append(20)

    # Rate of change: reward steady positive momentum, not verticality.
    roc = snapshot["roc"]
    if 3 <= roc <= 15:
        parts.append(100)
        reasons.append(f"20-day ROC {roc:.1f}% — steady, not parabolic")
    elif 0 < roc < 3:
        parts.append(60)
    elif 15 < roc <= 25:
        parts.append(70)
    else:
        parts.append(20)

    return sum(parts) / len(parts), reasons


def volume_score(
    df: pd.DataFrame,
    snapshot: dict,
    cfg,
    delivery_pct: float | None = None,
    delivery_trend: str | None = None,
) -> tuple[float, list[str]]:
    v = cfg.volume
    reasons = []
    parts: list[float] = []

    rv = snapshot["rel_volume"]
    full = float(v.rel_volume_full)
    minimum = float(v.rel_volume_min)
    if rv >= full:
        parts.append(100)
        reasons.append(f"relative volume {rv:.2f}x (expansion)")
    elif rv >= minimum:
        parts.append(60 + (rv - minimum) / (full - minimum) * 40)
        reasons.append(f"relative volume {rv:.2f}x building")
    else:
        parts.append(_clamp(rv / minimum * 60))

    # OBV, gated by volume.use_obv (default on): the narrative IC panel found
    # obv_rising had essentially zero forward-return edge (IC +0.001, t=0.07),
    # so this is the knob to A/B-test dropping it.
    if bool(cfg.volume.get("use_obv", True)):
        if snapshot["obv_rising"]:
            parts.append(100)
            reasons.append("OBV rising (accumulation)")
        else:
            parts.append(30)

    # Up/down volume ratio over last 25 sessions (accumulation pattern).
    tail = df.tail(25)
    chg = tail["close"].diff()
    up_vol = float(tail["volume"][chg > 0].sum())
    down_vol = float(tail["volume"][chg < 0].sum())
    ratio = up_vol / down_vol if down_vol else 2.0
    if ratio >= 1.3:
        parts.append(100)
        reasons.append(f"up/down volume ratio {ratio:.2f}")
    elif ratio >= 1.0:
        parts.append(70)
    else:
        parts.append(30)

    # Price vs. rolling VWAP: above it means recent buyers have paid up
    # (accumulation), below it means recent volume traded higher than now
    # (distribution) — a volume-weighted signal, distinct from the
    # price-only EMA-extension check (which already covers "too extended").
    close = snapshot["close"]
    period = int(v.vwap_period)
    if close > snapshot["vwap_upper2"]:
        parts.append(70)
        reasons.append(
            f"price is more than 2 standard deviations above its "
            f"{period}-day volume-weighted average — strong buying pressure, "
            f"though a bit stretched"
        )
    elif close >= snapshot["vwap"]:
        parts.append(100)
        reasons.append(
            f"trading above its {period}-day volume-weighted average — "
            f"buyers have been paying up"
        )
    elif close >= snapshot["vwap_lower1"]:
        parts.append(55)
    else:
        parts.append(25)
        reasons.append(
            f"trading below its {period}-day volume-weighted average — "
            f"recent volume has traded at higher prices, a sign of possible distribution"
        )

    # Delivery %: NSE-specific volume-quality signal, distinct from the
    # relative-volume/OBV/VWAP checks above — high delivery means shares are
    # actually being taken home (genuine investment demand), not just
    # churned intraday. Only scored when a provider supplies it (optional
    # capability); absent for the common case, so this is a no-op then.
    # Thresholds are directional, not backtested: >60% = strong conviction,
    # <30% = mostly speculative churn, in between = neutral.
    if delivery_pct is not None:
        if delivery_pct >= 60:
            parts.append(90)
            reasons.append(f"delivery {delivery_pct:.0f}% — genuine investment buying")
        elif delivery_pct < 30:
            parts.append(35)
            reasons.append(
                f"delivery {delivery_pct:.0f}% — mostly speculative/intraday churn"
            )
        else:
            parts.append(65)

    # Delivery TREND (plan 11 step 34): a single day's delivery % is noisy;
    # the 5d-vs-20d-average direction (`data/nse_provider.py::get_delivery_data`)
    # is a steadier read on whether genuine-investment demand is building or
    # fading. Additive to the level check above, not a replacement — "flat"
    # carries no signal either way and is deliberately skipped (a genuinely
    # unremarkable reading, not evidence of anything).
    if delivery_trend == "rising":
        parts.append(75)
        reasons.append(
            "delivery % trending up over the last month — building conviction"
        )
    elif delivery_trend == "falling":
        parts.append(35)
        reasons.append(
            "delivery % trending down over the last month — waning conviction"
        )

    return sum(parts) / len(parts), reasons


def _percentile_rank(value: float, universe: list[float]) -> float:
    """% of the universe at or below `value` (scipy's "weak" percentileofscore),
    scaled 0-100 — IBD RS Rating style: self-calibrating to whatever the whole
    scanned universe is doing this run, instead of a fixed absolute curve."""
    n = len(universe)
    if n == 0:
        return 50.0
    return sum(1 for v in universe if v <= value) / n * 100


def relative_strength_score(
    snapshot: dict,
    cfg,
    sector_rs_pct: float | None = None,
    universe_rs_values: dict[int, list[float]] | None = None,
) -> tuple[float, list[str]]:
    reasons = []
    parts: list[float] = []
    for p in list(cfg.momentum.rs_periods):
        rs = snapshot.get(f"rs_{p}d")
        if rs is None or rs != rs:
            parts.append(50)
            continue
        period_universe = universe_rs_values.get(p) if universe_rs_values else None
        if period_universe:
            pct = _percentile_rank(rs, period_universe)
            parts.append(pct)
            reasons.append(
                f"RS percentile {pct:.0f}/100 over {p} sessions "
                f"(vs {len(period_universe)} scanned symbols)"
            )
        elif rs > 0:
            parts.append(_clamp(60 + rs * 4))
            reasons.append(f"outperforming Nifty by {rs:.1f}% over {p} sessions")
        else:
            parts.append(_clamp(60 + rs * 6))
    stock_score = sum(parts) / len(parts)

    # Blend in sector relative strength: leaders in leading sectors rank higher.
    if sector_rs_pct is not None:
        blend = float(cfg.sector.blend)
        sector_score = _clamp(60 + sector_rs_pct * 5)
        if sector_rs_pct > 0:
            reasons.append(
                f"sector outperforming Nifty by {sector_rs_pct:.1f}% "
                f"over {int(cfg.sector.rs_period)} sessions"
            )
        else:
            reasons.append(f"sector lagging Nifty by {abs(sector_rs_pct):.1f}%")
        return stock_score * (1 - blend) + sector_score * blend, reasons
    return stock_score, reasons


def composite_score(
    df: pd.DataFrame,
    snapshot: dict,
    fund: dict,
    industry: str,
    cfg,
    sector_rs_pct: float | None = None,
    universe_rs_values: dict[int, list[float]] | None = None,
    delivery_pct: float | None = None,
    delivery_trend: str | None = None,
) -> dict:
    """Full weighted score with per-component breakdown and reasons."""
    t_score, t_reasons = trend_score(df, snapshot, cfg)
    m_score, m_reasons = momentum_score(snapshot, cfg)
    v_score, v_reasons = volume_score(df, snapshot, cfg, delivery_pct, delivery_trend)
    rs_score, rs_reasons = relative_strength_score(
        snapshot, cfg, sector_rs_pct, universe_rs_values
    )
    f_score, f_pos, f_neg = fundamental_score(fund, industry, cfg)
    r_score, r_reasons = risk_quality_score(df, snapshot, cfg)

    w = cfg.scoring.weights
    components = {
        "trend": round(t_score, 1),
        "momentum": round(m_score, 1),
        "volume": round(v_score, 1),
        "relative_strength": round(rs_score, 1),
        "fundamentals": round(f_score, 1),
        "risk": round(r_score, 1),
    }
    weights = {k: float(w.get(k, 0)) for k in components}

    # Fundamentals unavailable (fund={}: backtest/calibration simulations —
    # point-in-time fundamentals aren't fetchable from free sources) would
    # otherwise silently plug a constant neutral score in at full weight,
    # landing on a different scale than a live scan's real-fundamentals
    # score. Redistribute its weight pro-rata across the other components
    # instead, and record which component set produced this score so
    # attach_evidence can refuse to compare across scales.
    fundamentals_available = bool(fund)
    if not fundamentals_available:
        fund_w = weights.pop("fundamentals")
        remaining = sum(weights.values())
        if remaining > 0:
            weights = {k: v + v / remaining * fund_w for k, v in weights.items()}
        weights["fundamentals"] = 0.0

    total = sum(components[k] * weights[k] for k in components)

    from ..core.utils import grade

    return {
        "total": round(total, 2),
        "grade": grade(total),
        "components": components,
        "weights": weights,
        "fundamentals_available": fundamentals_available,
        "factor_contributions": {
            k: round(components[k] * weights[k], 2) for k in components
        },
        "reasons": {
            "trend": t_reasons,
            "momentum": m_reasons,
            "volume": v_reasons,
            "relative_strength": rs_reasons,
            "fundamental_positives": f_pos,
            "fundamental_concerns": f_neg,
            "risk": r_reasons,
        },
    }
