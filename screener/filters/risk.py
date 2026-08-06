"""Risk rejection rules — hard vetoes that protect capital.

A stock failing any of these is excluded regardless of its score.
Each check returns a human-readable reason so rejections are explainable.
"""
from __future__ import annotations

import pandas as pd

from ..indicators.engine import atr


def risk_vetoes(
    df: pd.DataFrame, snapshot: dict, cfg,
    shareholding_row: dict | None = None,
) -> list[str]:
    """Return list of veto reasons (empty list = passes).

    `shareholding_row` is this symbol's `{"promoter_pct":, "pledged_pct":,
    "as_of":}` row from `shareholding.csv` (`shareholding.py::
    load_shareholding`), or None if the file doesn't cover it -- optional
    and defaults to None so every existing caller is unaffected. Before
    this (plan 11 review remediation step 22e, decision 5), the pledge
    veto reached only the Reco Analyzer; a 40%-pledged promoter stock
    could still be a top momentum pick, since this — the actual scan
    gate — never consulted `shareholding.csv` at all."""
    vetoes: list[str] = []
    close = df["close"]
    r = cfg.risk

    if shareholding_row is not None:
        from ..shareholding import DEFAULT_PLEDGE_VETO_THRESHOLD_PCT, pledge_veto

        threshold = float(
            cfg.get("shareholding", {}).get(
                "pledge_veto_threshold_pct", DEFAULT_PLEDGE_VETO_THRESHOLD_PCT
            )
        )
        reason = pledge_veto(shareholding_row, threshold)
        if reason:
            as_of = shareholding_row.get("as_of") or "unknown date"
            vetoes.append(f"{reason} (as of {as_of})")

    # 1. Extended above 50 EMA
    if snapshot["ext_above_ema50_pct"] > float(r.max_ext_above_ema50_pct):
        vetoes.append(
            f"extended {snapshot['ext_above_ema50_pct']:.1f}% above 50 EMA "
            f"(max {float(r.max_ext_above_ema50_pct):.0f}%)")

    # 2. Parabolic / vertical move
    if len(close) > 21:
        ret20 = (close.iloc[-1] / close.iloc[-21] - 1) * 100
        if ret20 > float(r.parabolic_20d_return_pct):
            vetoes.append(f"parabolic: +{ret20:.0f}% in 20 sessions")

    # 3. Exhausted gap-up: big gap in the last 5 sessions that then faded
    opens, closes = df["open"].tail(6), close.tail(6)
    prev_closes = close.shift().tail(6)
    gaps = (opens / prev_closes - 1) * 100
    for i in range(1, len(gaps)):
        if gaps.iloc[i] >= float(r.gap_exhaustion_pct) and closes.iloc[-1] < opens.iloc[i]:
            vetoes.append(f"exhausted gap-up of {gaps.iloc[i]:.1f}% not held")
            break

    # 4. Distribution days: down >=0.2% on above-average volume, last 25 sessions
    tail = df.tail(26)
    chg = tail["close"].pct_change()
    vol_avg = df["volume"].rolling(50).mean().tail(26)
    dist_days = int(((chg < -0.002) & (tail["volume"] > vol_avg)).sum())
    if dist_days > int(r.distribution_days_max):
        vetoes.append(f"{dist_days} distribution days in last 25 sessions")

    # 5. Excessively overbought
    if snapshot["rsi"] > float(cfg.momentum.rsi_hard_max):
        vetoes.append(f"RSI {snapshot['rsi']:.0f} above hard cap "
                      f"{float(cfg.momentum.rsi_hard_max):.0f}")

    # 6. High beta / unstable volatility
    b = snapshot.get("beta")
    if b == b and b is not None and b > float(cfg.volatility.beta_max):  # b==b filters NaN
        vetoes.append(f"beta {b:.2f} above cap {float(cfg.volatility.beta_max):.1f}")
    if snapshot["atr_pct"] > float(cfg.volatility.atr_pct_max):
        vetoes.append(f"ATR {snapshot['atr_pct']:.1f}% of price too volatile")

    # 7. Weak support: price below recent base low
    base = close.tail(int(cfg.patterns.base_lookback))
    support = float(base.min())
    stop_dist = 2 * float(atr(df, cfg.volatility.atr_period).iloc[-1])
    if snapshot["close"] - stop_dist < support * 0.98 and \
       (snapshot["close"] / support - 1) * 100 < 2:
        vetoes.append("sitting on weak/undefined support")

    return vetoes


def risk_quality_score(df: pd.DataFrame, snapshot: dict, cfg) -> tuple[float, list[str]]:
    """Soft risk score 0-100 (higher = safer), for the weighted model."""
    reasons = []
    score = 100.0
    b = snapshot.get("beta")
    if b == b and b is not None:
        if b <= float(cfg.volatility.beta_preferred):
            reasons.append(f"low beta {b:.2f}")
        else:
            over = min(b - float(cfg.volatility.beta_preferred), 0.6)
            score -= over / 0.6 * 30
    else:
        score -= 15  # unknown beta

    # Extension penalty (linear up to the veto threshold)
    ext = max(snapshot["ext_above_ema50_pct"], 0)
    score -= min(ext / float(cfg.risk.max_ext_above_ema50_pct), 1.0) * 30

    # Drawdown control over last 6 months
    from ..indicators.engine import max_drawdown
    dd = max_drawdown(df["close"].tail(126))
    if dd > -15:
        reasons.append(f"controlled 6-month drawdown ({dd:.1f}%)")
    else:
        score -= min((-dd - 15) / 15, 1.0) * 25

    # Volatility of ATR% (stability): compare recent vs prior ATR
    atr_series = atr(df, cfg.volatility.atr_period)
    if len(atr_series) > 40:
        recent, prior = atr_series.iloc[-1], atr_series.iloc[-21]
        if prior and recent / prior < 1.15:
            reasons.append("stable ATR")
        else:
            score -= 15
    return max(score, 0.0), reasons
