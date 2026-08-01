"""Backtest for the day-trade setups.

Vectorized signal detection per symbol, then honest bar-by-bar fill
simulation on the following sessions:

- VCB / PWR: enter only if the next session trades through the trigger
  (buy-stop); fill at max(trigger, open) to model gaps against us.
- RSI2: enter at next session's open.
- Exits: stop first if both stop and target are inside one bar (pessimistic),
  gap-throughs fill at the open, time exit at the close of `max_hold_days`.
- Costs applied per round trip.

Reuses the positional backtester's metric computation.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from ..backtest.engine import Trade, compute_metrics
from ..indicators.engine import adx, atr, ema, rsi


def find_signal_days(df: pd.DataFrame, cfg) -> pd.DataFrame:
    """Boolean columns vcb/rsi2/pwr per session (vectorized, deterministic)."""
    d = cfg.daytrade
    close, high, low, vol = df["close"], df["high"], df["low"], df["volume"]
    e20, e50, e200 = ema(close, 20), ema(close, 50), ema(close, 200)
    atr14 = atr(df, 14)
    adx14 = adx(df, 14)
    rng = high - low
    rel_vol = vol.rolling(5).mean() / vol.rolling(50).mean()
    chg = close.pct_change() * 100
    ret20 = close.pct_change(20) * 100
    atr_pct = atr14 / close * 100
    liquid = (close * vol).rolling(20).mean() >= float(d.min_adtv_crore) * 1e7
    sane_vol = atr_pct <= float(d.max_risk_pct)

    nr7 = rng <= rng.rolling(7).min() + 1e-12
    uptrend = (close > e20) & (e20 > e50) & (adx14 >= float(d.min_adx))
    vcb = nr7 & uptrend & (ret20 < 25) & liquid & sane_vol

    rsi2 = rsi(close, 2)
    rsi2_sig = (close > e200) & (rsi2 <= float(d.rsi2_threshold)) \
        & (close > e50 * 0.93) & liquid & sane_vol

    close_loc = (close - low) / rng.replace(0, np.nan)
    pwr = chg.between(2.0, 6.0) & (close_loc >= 0.9) & (rel_vol >= 1.8) \
        & (close > e20) & (ret20 < 25) & liquid & sane_vol

    return pd.DataFrame({"vcb": vcb.fillna(False), "rsi2": rsi2_sig.fillna(False),
                         "pwr": pwr.fillna(False), "atr": atr14,
                         "high": high, "low": low}, index=df.index)


def run_daytrade_backtest(histories: dict[str, pd.DataFrame], cfg,
                          start: str | None = None,
                          end: str | None = None) -> dict:
    d = cfg.daytrade
    cost = float(cfg.backtest.cost_bps) / 1e4
    buffer = float(d.trigger_buffer_bps) / 1e4
    hold = int(d.max_hold_days)
    trades: list[Trade] = []

    for sym in sorted(histories):
        df = histories[sym]
        sig = find_signal_days(df, cfg)
        idx = df.index
        for i in range(210, len(df) - 1):
            day = idx[i]
            if start and day < pd.Timestamp(start):
                continue
            if end and day > pd.Timestamp(end):
                break
            row = sig.iloc[i]
            kinds = [k for k in ("vcb", "rsi2", "pwr") if row[k]]
            if not kinds:
                continue
            kind = kinds[0]  # deterministic priority: VCB > RSI2 > PWR
            atr_val = float(row["atr"])
            nxt = df.iloc[i + 1]

            if kind == "rsi2":
                entry = float(nxt["open"])
            else:
                trigger = float(row["high"]) * (1 + buffer)
                if float(nxt["high"]) < trigger:
                    continue                      # never triggered
                entry = max(trigger, float(nxt["open"]))

            stop = entry - float(d.stop_atr_mult) * atr_val
            if kind == "vcb":
                stop = max(stop, float(row["low"]) * 0.999)
            risk_pct = (entry - stop) / entry * 100
            if risk_pct <= 0 or risk_pct > float(d.max_risk_pct):
                continue
            raw_target = 1.5 * atr_val / entry * 100
            if raw_target < float(d.target_min_pct):
                continue                # mirror live rule: skip, never inflate
            target_pct = min(raw_target, float(d.target_max_pct))
            if target_pct / risk_pct < float(d.min_rr_ratio) - 1e-9:
                continue
            target = entry * (1 + target_pct / 100)

            exit_price = None
            exit_day = None
            reason = ""
            for j in range(i + 1, min(i + 1 + hold, len(df))):
                bar = df.iloc[j]
                if float(bar["low"]) <= stop:       # stop first: pessimistic
                    exit_price = min(stop, float(bar["open"]))
                    exit_day, reason = idx[j], "stop"
                    break
                if float(bar["high"]) >= target:
                    exit_price = max(target, float(bar["open"]))
                    exit_day, reason = idx[j], "target"
                    break
            if exit_price is None:
                j = min(i + hold, len(df) - 1)
                exit_price, exit_day, reason = float(df.iloc[j]["close"]), idx[j], "time"

            trades.append(Trade(sym, idx[i + 1], entry * (1 + cost),
                                exit_day, exit_price * (1 - cost),
                                f"{kind}:{reason}"))

    trades.sort(key=lambda t: (t.entry_date, t.symbol))
    # Equity curve: sequential compounding, each trade at 1/max_setups weight.
    weight = 1.0 / int(d.max_setups)
    eq_vals, eq = [], 1.0
    for t in trades:
        eq *= 1 + (t.ret_pct / 100) * weight
        eq_vals.append(eq)
    equity = pd.Series(eq_vals,
                       index=[t.exit_date for t in trades]) if trades else \
        pd.Series([1.0], index=[pd.Timestamp("2020-01-01")])
    equity = equity[~equity.index.duplicated(keep="last")]

    metrics = compute_metrics(
        trades, equity,
        stcg_tax_pct=float(cfg.backtest.get("stcg_tax_pct", 0.0) or 0.0))
    # Sharpe/Sortino from a pseudo-equity of overlapping short trades are
    # not meaningful — remove rather than mislead (design review).
    for k in ("sharpe", "sortino", "cagr_pct", "monthly_returns_pct"):
        metrics.pop(k, None)
    metrics["note"] = ("risk-adjusted ratios omitted: overlapping 1-3 day "
                       "trades do not form a valid equity curve")
    by_setup = {}
    for t in trades:
        k = t.reason.split(":")[0]
        by_setup.setdefault(k, []).append(t.ret_pct)
    def _setup_stats(v: list[float]) -> dict:
        wins = [x for x in v if x > 0]
        losses = [x for x in v if x <= 0]
        return {
            "trades": len(v),
            "win_rate_pct": round(len(wins) / len(v) * 100, 1),
            "avg_win_pct": round(sum(wins) / len(wins), 2) if wins else 0.0,
            "avg_loss_pct": round(sum(losses) / len(losses), 2) if losses else 0.0,
            "expectancy_pct": round(sum(v) / len(v), 2),
        }

    metrics["by_setup"] = {k: _setup_stats(v) for k, v in sorted(by_setup.items())}
    return metrics
