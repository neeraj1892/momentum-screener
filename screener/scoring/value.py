"""Value mode — the complementary strategy for bear regimes.

When the market is in a downtrend, chasing momentum is fighting the tape.
Instead this module hunts quality companies trading well below their highs
that have stopped falling: solid fundamentals, sane valuation, and early
price stabilization. Same determinism rules as momentum mode.

Verdict shape mirrors the momentum path (same trade-plan keys) so the CLI
and dashboard render both modes identically.
"""

from __future__ import annotations

import math

import pandas as pd

from ..fundamentals.engine import fundamental_score
from ..indicators.engine import ema


from ..core.utils import clamp as _clamp


def sector_pe_max(industry: str, cfg) -> float:
    """Sector-relative PE cap (plan 11 step 31) — `value.pe_max` used to be
    a single 35x ceiling for every industry, which either let expensive
    growth sectors run further than the value strategy should tolerate, or
    unfairly excluded structurally lower-multiple sectors (banks/NBFCs).
    `value.pe_max_by_sector` in config.yaml overrides the base `pe_max` per
    industry (case-insensitive, matching the NSE `industry` string already
    in hand); industries with no override keep the base cap."""
    v = cfg.value
    overrides = v.get("pe_max_by_sector", {})
    industry_key = (industry or "").strip().lower()
    override = overrides.get(industry_key) if hasattr(overrides, "get") else None
    return float(override) if override is not None else float(v.pe_max)


def value_vetoes(
    df: pd.DataFrame, snapshot: dict, fund: dict, cfg, industry: str = ""
) -> list[str]:
    """Hard rejections for the value path."""
    v = cfg.value
    pe_max = sector_pe_max(industry, cfg)
    vetoes: list[str] = []
    dd = snapshot["dist_to_52w_high_pct"]

    if dd < float(v.min_drawdown_pct):
        vetoes.append(f"only {dd:.0f}% below 52w high — not a value setup")
    if dd > float(v.max_drawdown_pct):
        vetoes.append(f"{dd:.0f}% below 52w high — distressed, not value")

    # Falling knife protection: require early stabilization.
    if snapshot["close"] <= snapshot["ema20"]:
        vetoes.append("still below 20 EMA — knife not done falling")
    if snapshot["rsi"] < float(v.rsi_min):
        vetoes.append(f"RSI {snapshot['rsi']:.0f} — selling pressure not exhausted")
    if snapshot["rsi"] > float(v.rsi_max):
        vetoes.append(f"RSI {snapshot['rsi']:.0f} — already bounced, chase risk")

    if snapshot["atr_pct"] > float(cfg.volatility.atr_pct_max) + 0.5:
        vetoes.append(f"ATR {snapshot['atr_pct']:.1f}% — too volatile")

    pe = fund.get("pe")
    if pe is not None and pe > pe_max:
        vetoes.append(f"PE {pe:.0f} above cap {pe_max:.0f}")
    margin = fund.get("profit_margin")
    if margin is not None and margin <= 0:
        vetoes.append("loss-making")
    ocf = fund.get("operating_cash_flow")
    if ocf is not None and ocf <= 0:
        vetoes.append("negative operating cash flow")
    return vetoes


def value_score(
    df: pd.DataFrame, snapshot: dict, fund: dict, industry: str, cfg
) -> dict:
    v = cfg.value
    pe_max = sector_pe_max(industry, cfg)

    # Quality: reuse the fundamental engine (0-100, neutral on missing).
    q_score, q_pos, q_neg = fundamental_score(fund, industry, cfg)

    # Cheapness: PE level + drawdown depth in the sweet spot.
    cheap_parts: list[float] = []
    cheap_reasons: list[str] = []
    pe = fund.get("pe")
    if pe is None:
        cheap_parts.append(50)
    elif pe <= 20:
        cheap_parts.append(100)
        cheap_reasons.append(f"PE {pe:.1f}")
    else:
        cheap_parts.append(_clamp(100 - (pe - 20) * (100 / (pe_max * 1.5 - 20))))
    dd = snapshot["dist_to_52w_high_pct"]
    lo, hi = float(v.min_drawdown_pct), float(v.max_drawdown_pct)
    sweet_lo, sweet_hi = lo + 5, hi - 15  # e.g. 25-45%
    if sweet_lo <= dd <= sweet_hi:
        cheap_parts.append(100)
        cheap_reasons.append(f"{dd:.0f}% below 52w high — meaningful discount")
    else:
        cheap_parts.append(60)
    c_score = sum(cheap_parts) / len(cheap_parts)

    # Stabilization: price has stopped going down.
    s_parts: list[float] = []
    s_reasons: list[str] = []
    if snapshot["close"] > snapshot["ema20"]:
        s_parts.append(100)
        s_reasons.append("reclaimed 20 EMA")
    else:
        s_parts.append(0)
    if float(v.rsi_min) + 5 <= snapshot["rsi"] <= float(v.rsi_max):
        s_parts.append(100)
        s_reasons.append(f"RSI {snapshot['rsi']:.0f} basing")
    else:
        s_parts.append(50)
    if snapshot["obv_rising"]:
        s_parts.append(100)
        s_reasons.append("OBV rising — accumulation into weakness")
    else:
        s_parts.append(40)
    e20 = ema(df["close"], int(cfg.trend.ema_fast))
    if len(e20) > 11 and e20.iloc[-1] > e20.iloc[-11]:
        s_parts.append(100)
        s_reasons.append("20 EMA curling up")
    else:
        s_parts.append(30)
    s_score = sum(s_parts) / len(s_parts)

    # Risk: beta, volatility, liquidity.
    r_score = 100.0
    r_reasons: list[str] = []
    b = snapshot.get("beta")
    if b == b and b is not None:
        if b <= float(cfg.volatility.beta_preferred):
            r_reasons.append(f"low beta {b:.2f}")
        else:
            r_score -= min((b - float(cfg.volatility.beta_preferred)) / 0.6, 1.0) * 40
    else:
        r_score -= 20
    r_score -= min(snapshot["atr_pct"] / float(cfg.volatility.atr_pct_max), 1.0) * 30
    r_score = max(r_score, 0.0)

    w = v.weights
    total = (
        q_score * float(w.quality)
        + c_score * float(w.cheapness)
        + s_score * float(w.stabilization)
        + r_score * float(w.risk)
    )
    from ..core.utils import grade

    components = {
        "quality": round(q_score, 1),
        "cheapness": round(c_score, 1),
        "stabilization": round(s_score, 1),
        "risk": round(r_score, 1),
    }
    weights = {k: float(getattr(w, k)) for k in components}

    return {
        "total": round(total, 2),
        "grade": grade(total),
        "components": components,
        "weights": weights,
        "factor_contributions": {
            k: round(components[k] * weights[k], 2) for k in components
        },
        "reasons": {
            "quality": q_pos,
            "cheapness": cheap_reasons,
            "stabilization": s_reasons,
            "risk": r_reasons,
            "fundamental_concerns": q_neg,
        },
    }


def build_value_trade_plan(df: pd.DataFrame, snapshot: dict, cfg) -> dict:
    """Mean-reversion plan: accumulate near current, target the 200 EMA /
    partial retrace, wider stop and longer horizon than momentum mode."""
    v = cfg.value
    close = snapshot["close"]
    atr_val = snapshot["atr"]

    # Stop below the stabilization base: 2.5x ATR, floored at 4% so noise
    # can't shake us out, capped at the configured maximum.
    risk_pct = min(max(2.5 * snapshot["atr_pct"], 4.0), float(v.stop_pct))
    stop = close * (1 - risk_pct / 100)

    e200 = snapshot["ema200"]
    horizon = (int(v.holding_days_min) + int(v.holding_days_max)) / 2
    atr_proj = (atr_val * math.sqrt(horizon) * 0.6) / close * 100
    if e200 > close:
        raw_upside = max((e200 / close - 1) * 100, atr_proj)  # retrace or drift
    else:
        raw_upside = atr_proj
    from .plan import assemble_plan

    return assemble_plan(
        df,
        current_price=close,
        stop=stop,
        raw_upside=raw_upside,
        band_min=float(v.min_upside_pct),
        band_max=float(v.max_upside_pct),
        hold_min=int(v.holding_days_min),
        hold_max=int(v.holding_days_max),
        buy_zone=(close - 0.75 * atr_val, close + 0.25 * atr_val),
        extra={"breakout_confirmation": round(float(df["high"].tail(20).max()), 2)},
    )


def build_value_explanation(
    symbol: str, name: str, score: dict, snapshot: dict, plan: dict
) -> dict:
    r = score["reasons"]
    risks = list(r["fundamental_concerns"])
    risks.append(
        "value setups can stay cheap longer than expected — "
        "stop discipline matters more than conviction"
    )
    risks.append("a fresh market leg down would delay any mean reversion")
    return {
        "symbol": symbol,
        "name": name,
        "mode": "value",
        "why_selected": (r["quality"] + r["cheapness"])[:6],
        "why_now": r["stabilization"][:4],
        "indicators_aligned": {
            "rsi": round(snapshot["rsi"], 1),
            "drawdown_from_52w_high_pct": round(snapshot["dist_to_52w_high_pct"], 1),
            "beta": (
                round(snapshot["beta"], 2)
                if snapshot["beta"] == snapshot["beta"]
                else None
            ),
            "obv_rising": snapshot["obv_rising"],
        },
        "possible_risks": risks,
        "invalidation_level": plan["stop_loss"],
    }
