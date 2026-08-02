"""Trend structure checks: EMA alignment and higher-highs / higher-lows."""

from __future__ import annotations

import pandas as pd

from ..indicators.engine import ema


def ema_alignment(snapshot: dict) -> tuple[bool, list[str]]:
    """Price above 20/50/200 EMA and 20 > 50 > 200. Returns (ok, failures)."""
    fails = []
    c, e20, e50, e200 = (
        snapshot["close"],
        snapshot["ema20"],
        snapshot["ema50"],
        snapshot["ema200"],
    )
    if c <= e20:
        fails.append("price below 20 EMA")
    if c <= e50:
        fails.append("price below 50 EMA")
    if c <= e200:
        fails.append("price below 200 EMA")
    if not (e20 > e50 > e200):
        fails.append("EMAs not aligned 20>50>200")
    return len(fails) == 0, fails


def swing_points(close: pd.Series, order: int = 5) -> tuple[list[float], list[float]]:
    """Local swing highs/lows using a symmetric window (deterministic)."""
    highs, lows = [], []
    values = close.to_numpy()
    for i in range(order, len(values) - order):
        window = values[i - order : i + order + 1]
        if values[i] == window.max() and (window.argmax() == order):
            highs.append(float(values[i]))
        if values[i] == window.min() and (window.argmin() == order):
            lows.append(float(values[i]))
    return highs, lows


def higher_highs_lows(close: pd.Series, lookback: int = 60) -> tuple[bool, bool]:
    """Whether the last two swing highs and lows are ascending."""
    seg = close.tail(lookback)
    highs, lows = swing_points(seg)
    current = float(seg.iloc[-1])
    # Higher high: last two completed swing highs ascend, OR price has broken
    # above every prior swing high (a new higher high is forming).
    hh = (len(highs) >= 2 and highs[-1] > highs[-2]) or (
        len(highs) >= 1 and current > max(highs)
    )
    hl = len(lows) >= 2 and lows[-1] > lows[-2]
    # If not enough swings formed (steady trend), fall back to halves compare.
    if len(highs) < 2:
        half = lookback // 2
        seg = close.tail(lookback)
        hh = seg.tail(half).max() > seg.head(half).max()
    if len(lows) < 2:
        half = lookback // 2
        seg = close.tail(lookback)
        hl = seg.tail(half).min() > seg.head(half).min()
    return bool(hh), bool(hl)


def trend_score(df: pd.DataFrame, snapshot: dict, cfg) -> tuple[float, list[str]]:
    """Trend component score 0-100 with reasons."""
    reasons = []
    score = 0.0
    aligned, fails = ema_alignment(snapshot)
    if aligned:
        score += 36
        reasons.append("price above rising 20/50/200 EMA stack")
    else:
        reasons.extend(fails)

    hh, hl = higher_highs_lows(df["close"], int(cfg.trend.swing_lookback))
    if hh:
        score += 18
        reasons.append("higher highs")
    if hl:
        score += 18
        reasons.append("higher lows")

    # EMA slope quality: 50 EMA rising over last 20 sessions.
    e50 = ema(df["close"], cfg.trend.ema_mid)
    if len(e50) > 21 and e50.iloc[-1] > e50.iloc[-21]:
        score += 18
        reasons.append("50 EMA rising")

    # Volatility squeeze resolving upward: a recently-contracted Bollinger
    # Band width (a quiet consolidation base) with price now pushing into
    # the upper band — the classic "coiled spring" breakout setup.
    if snapshot.get("bb_squeeze") and (snapshot.get("bb_percent_b") or 0) >= 0.8:
        score += 10
        reasons.append("breaking out of a recent volatility squeeze")
    return min(score, 100.0), reasons
