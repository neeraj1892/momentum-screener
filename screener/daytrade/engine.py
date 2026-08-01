"""Short-horizon setup engine: 2-5% targets over 1-3 sessions.

Signals are computed on end-of-day data after the close and executed the
next morning as bracket orders (entry trigger + stop + target submitted
together). Three well-studied deterministic setups:

1. VCB  — volatility contraction breakout: NR7 (narrowest range of the last
   7 sessions, bonus for inside day) inside an uptrend. Buy-stop above the
   signal-day high; compression resolves in the trend's direction.
2. RSI2 — Connors RSI(2) pullback: deeply oversold 2-period RSI in a stock
   above its 200 EMA. Mean-reversion long at next open.
3. PWR  — power close: +2-6% day closing in the top decile of its range on
   >=1.8x volume. Continuation buy-stop above the high.

Position sizing is fixed-fractional: risk `risk_per_trade_pct` of capital
per trade; qty = risk amount / rupee distance to stop, capped by
`max_position_pct` of capital. Same determinism guarantees as the rest of
the system.
"""
from __future__ import annotations

import math

import pandas as pd

from ..indicators.engine import adx, atr, ema, relative_strength, rsi

SETUP_NAMES = {
    "VCB": "volatility contraction breakout (NR7)",
    "RSI2": "RSI(2) pullback in uptrend",
    "PWR": "power-close continuation",
}


from ..core.utils import clamp as _clamp


# ---------------------------------------------------------------------------
# Signal detection (evaluated on the latest completed bar)
# ---------------------------------------------------------------------------

def detect_setups(df: pd.DataFrame, benchmark: pd.DataFrame, cfg) -> list[dict]:
    """All setups triggered by the latest bar. Pure function of inputs."""
    d = cfg.daytrade
    if len(df) < 210:
        return []

    close = df["close"]
    c = float(close.iloc[-1])
    e20 = float(ema(close, 20).iloc[-1])
    e50 = float(ema(close, 50).iloc[-1])
    e200 = float(ema(close, 200).iloc[-1])
    atr_val = float(atr(df, 14).iloc[-1])
    atr_pct = atr_val / c * 100
    adx_val = float(adx(df, 14).iloc[-1])
    rs63 = relative_strength(close, benchmark["close"], 63)
    rel_vol = float(df["volume"].tail(5).mean()
                    / max(df["volume"].tail(50).mean(), 1))

    # liquidity gate (tighter than the positional screen)
    adtv_crore = float((close * df["volume"]).tail(20).mean() / 1e7)
    if adtv_crore < float(d.min_adtv_crore):
        return []
    # skip hyper-volatile names: a 1-ATR stop would exceed the risk cap
    if atr_pct > float(d.max_risk_pct):
        return []

    setups = []
    high, low = df["high"], df["low"]
    rng = high - low
    today_rng = float(rng.iloc[-1])
    day_high, day_low = float(high.iloc[-1]), float(low.iloc[-1])
    prev_high, prev_low = float(high.iloc[-2]), float(low.iloc[-2])
    chg_pct = float(close.pct_change().iloc[-1] * 100)
    ret20 = float((close.iloc[-1] / close.iloc[-21] - 1) * 100)

    # --- 1. VCB: NR7 in an uptrend --------------------------------------
    nr7 = today_rng <= float(rng.tail(7).min()) + 1e-12
    inside = day_high < prev_high and day_low > prev_low
    uptrend = c > e20 > e50 and adx_val >= float(d.min_adx)
    if nr7 and uptrend and ret20 < 25:
        quality = 50 + min(adx_val, 40) * 0.5 + (10 if inside else 0) \
                  + (10 if rs63 == rs63 and rs63 > 0 else 0)
        setups.append(_bracket(
            "VCB", df, cfg, quality,
            entry=day_high * (1 + float(d.trigger_buffer_bps) / 1e4),
            stop_floor=day_low, atr_val=atr_val,
            note=("NR7 inside day" if inside else "NR7") +
                 f" after compression, ADX {adx_val:.0f}"))

    # --- 2. RSI2: oversold pullback above 200 EMA ------------------------
    rsi2 = float(rsi(close, 2).iloc[-1])
    if c > e200 and rsi2 <= float(d.rsi2_threshold) and c > e50 * 0.93:
        quality = 50 + (float(d.rsi2_threshold) - rsi2) * 2 \
                  + (10 if c > e50 else 0) \
                  + (10 if rs63 == rs63 and rs63 > 0 else 0)
        setups.append(_bracket(
            "RSI2", df, cfg, quality,
            entry=c,                       # at/near next open
            stop_floor=None, atr_val=atr_val,
            note=f"RSI(2) {rsi2:.1f} — oversold snap-back above 200 EMA",
            entry_type="market-on-open / limit at close"))

    # --- 3. PWR: power close continuation --------------------------------
    close_loc = (c - day_low) / today_rng if today_rng else 0.0
    if 2.0 <= chg_pct <= 6.0 and close_loc >= 0.9 and rel_vol >= 1.8 \
       and c > e20 and ret20 < 25:
        quality = 50 + rel_vol * 8 + close_loc * 10 \
                  + (10 if rs63 == rs63 and rs63 > 0 else 0)
        setups.append(_bracket(
            "PWR", df, cfg, quality,
            entry=day_high * (1 + float(d.trigger_buffer_bps) / 1e4),
            stop_floor=None, atr_val=atr_val,
            note=f"+{chg_pct:.1f}% close at high of day on {rel_vol:.1f}x volume"))

    return [s for s in setups if s is not None]


def _bracket(kind: str, df: pd.DataFrame, cfg, quality: float,
             entry: float, stop_floor: float | None, atr_val: float,
             note: str, entry_type: str = "buy-stop above trigger") -> dict | None:
    """Build a full bracket order; returns None if risk/RR constraints fail."""
    d = cfg.daytrade
    stop = entry - float(d.stop_atr_mult) * atr_val
    if stop_floor is not None:
        stop = max(stop, stop_floor * 0.999)
    risk_pct = (entry - stop) / entry * 100
    if risk_pct <= 0 or risk_pct > float(d.max_risk_pct):
        return None

    atr_pct = atr_val / entry * 100
    raw_target = 1.5 * atr_pct
    if raw_target < float(d.target_min_pct):
        return None                     # can't reach the band: skip, not inflate
    target_pct = min(raw_target, float(d.target_max_pct))
    rr = target_pct / risk_pct
    if rr < float(d.min_rr_ratio) - 1e-9:
        return None

    as_of = df.index[-1]
    return {
        "setup": kind,
        "setup_name": SETUP_NAMES[kind],
        "note": note,
        "quality": round(quality, 1),
        "as_of": str(as_of.date()),
        "trade_date": str((as_of + pd.tseries.offsets.BDay(1)).date()),
        "entry_type": entry_type,
        "entry": round(entry, 2),
        "stop_loss": round(stop, 2),
        "target": round(entry * (1 + target_pct / 100), 2),
        "risk_pct": round(risk_pct, 2),
        "target_pct": round(target_pct, 2),
        "reward_risk": round(rr, 2),
        "max_hold_days": int(d.max_hold_days),
        "invalidation": f"cancel order if not triggered on {str((as_of + pd.tseries.offsets.BDay(1)).date())}; "
                        f"exit at close of day {int(d.max_hold_days)} if neither stop nor target hits",
    }


# ---------------------------------------------------------------------------
# Position sizing
# ---------------------------------------------------------------------------

def size_position(setup: dict, cfg, risk_multiplier: float = 1.0) -> dict:
    """Fixed-fractional sizing — delegates to the shared risk engine so
    day-trade and portfolio sizing can never drift apart."""
    from ..core.risk import size_position as _size
    d = cfg.daytrade
    sizing = _size(setup["entry"], setup["stop_loss"], float(d.capital),
                   float(d.risk_per_trade_pct) * risk_multiplier,
                   float(d.max_position_pct))
    out = dict(setup)
    out.update(sizing)
    out["potential_profit"] = round(
        sizing["qty"] * (setup["target"] - setup["entry"]), 2)
    return out


# ---------------------------------------------------------------------------
# Scan
# ---------------------------------------------------------------------------

def scan_daytrades(histories: dict[str, pd.DataFrame],
                   meta: dict[str, tuple[str, str]],
                   benchmark: pd.DataFrame, cfg) -> list[dict]:
    """Rank all triggered setups; return the top `max_setups`, sized."""
    found = []
    for sym in sorted(histories):
        for s in detect_setups(histories[sym], benchmark, cfg):
            s["symbol"] = sym
            s["name"], s["industry"] = meta.get(sym, (sym, ""))
            found.append(s)
    # Deterministic ranking: quality desc, R:R desc, symbol asc.
    found.sort(key=lambda s: (-s["quality"], -s["reward_risk"], s["symbol"]))

    # Circuit breaker: shrink size after a losing streak of recorded picks.
    mult, breaker_reason = 1.0, ""
    try:
        from ..core.risk import circuit_breaker_status
        from ..history import PickHistory
        breaker = circuit_breaker_status(cfg.risk_engine,
                                         PickHistory().closed_returns())
        mult, breaker_reason = breaker["multiplier"], breaker["reason"]
    except Exception:
        pass
    top = [size_position(s, cfg, risk_multiplier=mult)
           for s in found[: int(cfg.daytrade.max_setups)]]
    for s in top:
        if mult < 1.0:
            s["circuit_breaker"] = breaker_reason

    # Attach historical per-setup evidence from calibration, if available.
    from ..calibration import load_calibration
    cal = load_calibration(cfg)
    dt_stats = (cal or {}).get("daytrade", {})
    for s in top:
        st = dt_stats.get(s["setup"].lower())
        if st and st.get("trades", 0) >= 20:
            s["evidence"] = {
                "calibrated": True,
                "n": st["trades"],
                "win_rate_pct": st["win_rate_pct"],
                "avg_win_pct": st.get("avg_win_pct"),
                "avg_loss_pct": st.get("avg_loss_pct"),
                "ev_pct": st["expectancy_pct"],
                "note": f"from {st['trades']} historical {s['setup']} trades",
            }
        else:
            s["evidence"] = {"calibrated": False,
                             "note": "run `screener calibrate` for historical "
                                     "win rate and EV"}
    return top
