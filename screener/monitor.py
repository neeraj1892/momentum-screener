"""Open-position monitoring.

Re-evaluates positions you actually hold against fresh data and produces a
deterministic verdict per position:

    EXIT   — stop hit, trend structure broken, or holding period expired
    BOOK   — target reached
    REDUCE — target window closing with weak momentum
    WARN   — position fine on price, but 'fishy' signals appeared
             (distribution days, exhausted gaps, parabolic extension,
             overbought RSI, volume drying up on a stall)
    HOLD   — thesis intact

Positions live in a simple YAML file you maintain (see positions.example.yaml).
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import yaml

from .config import Config
from .data.provider import MarketDataProvider
from .filters.risk import risk_vetoes
from .filters.trend import ema_alignment
from .indicators.engine import compute_snapshot


def load_positions(path: str | Path) -> list[dict]:
    with open(path) as fh:
        data = yaml.safe_load(fh) or {}
    out = []
    for p in data.get("positions", []):
        out.append({
            "symbol": str(p["symbol"]).upper(),
            "entry_price": float(p["entry_price"]),
            "entry_date": pd.Timestamp(p["entry_date"]),
            "stop_loss": float(p["stop_loss"]) if p.get("stop_loss") else None,
            "target": float(p["target"]) if p.get("target") else None,
        })
    return out


def evaluate_position(pos: dict, provider: MarketDataProvider,
                      benchmark: pd.DataFrame, cfg: Config) -> dict:
    df = provider.get_ohlcv(pos["symbol"], int(cfg.data.lookback_days))
    snapshot = compute_snapshot(df, benchmark, cfg)
    close = snapshot["close"]
    as_of = df.index[-1]

    entry = pos["entry_price"]
    stop = pos["stop_loss"] if pos["stop_loss"] else \
        entry * (1 - float(cfg.backtest.stop_pct) / 100)
    target = pos["target"] if pos["target"] else \
        entry * (1 + float(cfg.backtest.target_pct) / 100)

    since = df.loc[df.index > pos["entry_date"]]
    sessions_held = int(len(since))
    max_days = int(cfg.targets.holding_days_max)
    pnl_pct = (close / entry - 1) * 100

    aligned, align_fails = ema_alignment(snapshot)
    vetoes = risk_vetoes(df, snapshot, cfg)

    # Level crossings via the shared walker (same engine as pick history).
    from .core.outcomes import walk_levels
    walk = walk_levels(since, stop, target, target)

    reasons: list[str] = []
    if walk["status"] in ("stop", "stop_after_t1"):
        verdict = "EXIT"
        reasons.append(f"stop loss {stop:.2f} breached on "
                       f"{walk['exit_date']} (close now {close:.2f})")
    elif not aligned:
        verdict = "EXIT"
        reasons.append("trend structure broken: " + "; ".join(align_fails))
    elif sessions_held >= max_days:
        verdict = "EXIT" if pnl_pct < float(cfg.targets.min_upside_pct) else "BOOK"
        reasons.append(f"holding period expired ({sessions_held} sessions, "
                       f"max {max_days})")
    elif walk["status"] == "t2" or close >= target:
        verdict = "BOOK"
        reasons.append(f"target {target:.2f} reached"
                       + (f" on {walk['exit_date']}" if walk["exit_date"]
                          else ""))
    elif vetoes:
        verdict = "WARN"
        reasons.extend(vetoes)
    elif sessions_held >= max_days - 5 and pnl_pct < 2 and not snapshot["macd_bullish"]:
        verdict = "REDUCE"
        reasons.append(f"only {pnl_pct:+.1f}% after {sessions_held} sessions "
                       "with momentum fading — exit window closing")
    else:
        verdict = "HOLD"
        reasons.append("thesis intact: trend, momentum and risk checks all pass")

    # Earnings warning for open positions (user-supplied calendar).
    if verdict in ("HOLD", "WARN", "REDUCE"):
        from .earnings import earnings_within, load_earnings
        calendar = load_earnings()
        if calendar:
            horizon_end = str((as_of + pd.tseries.offsets.BDay(10)).date())
            hit = earnings_within(calendar, pos["symbol"],
                                  str(as_of.date()), horizon_end)
            if hit:
                if verdict == "HOLD":
                    verdict = "WARN"
                reasons.append(f"earnings on {hit} within ~10 sessions — "
                               "gap risk; consider reducing before results")

    return {
        "symbol": pos["symbol"],
        "as_of": str(as_of.date()),
        "verdict": verdict,
        "entry_price": round(entry, 2),
        "entry_date": str(pos["entry_date"].date()),
        "current_price": round(close, 2),
        "pnl_pct": round(pnl_pct, 2),
        "sessions_held": sessions_held,
        "sessions_remaining": max(max_days - sessions_held, 0),
        "stop_loss": round(stop, 2),
        "target": round(target, 2),
        "reasons": reasons,
    }


def monitor_positions(path: str | Path, provider: MarketDataProvider,
                      cfg: Config) -> list[dict]:
    positions = load_positions(path)
    benchmark = provider.get_benchmark_ohlcv(int(cfg.data.lookback_days))
    results = []
    for pos in positions:
        try:
            results.append(evaluate_position(pos, provider, benchmark, cfg))
        except Exception as exc:  # data errors must never kill the cycle
            results.append({"symbol": pos["symbol"], "verdict": "ERROR",
                            "reasons": [f"data fetch failed: {exc}"]})
    return results
