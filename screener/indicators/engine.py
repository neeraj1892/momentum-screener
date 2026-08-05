"""Indicator engine — hand-rolled, dependency-light, fully deterministic.

All functions take pandas Series/DataFrames and return Series aligned to
the input index. Wilder-style smoothing is used for RSI/ATR/ADX to match
standard charting platform values.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

# --------------------------------------------------------------------------
# Moving averages / trend
# --------------------------------------------------------------------------


def ema(series: pd.Series, period: int) -> pd.Series:
    return series.ewm(span=period, adjust=False).mean()


def sma(series: pd.Series, period: int) -> pd.Series:
    return series.rolling(period).mean()


# --------------------------------------------------------------------------
# Momentum
# --------------------------------------------------------------------------


def rsi(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0.0)
    loss = -delta.clip(upper=0.0)
    avg_gain = gain.ewm(alpha=1 / period, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / period, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0.0, np.nan)
    out = 100 - 100 / (1 + rs)
    return out.fillna(100.0).where(avg_loss.ne(0) | avg_gain.ne(0), 50.0)


def macd(
    close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9
) -> pd.DataFrame:
    line = ema(close, fast) - ema(close, slow)
    sig = line.ewm(span=signal, adjust=False).mean()
    return pd.DataFrame({"macd": line, "signal": sig, "hist": line - sig})


def roc(close: pd.Series, period: int = 20) -> pd.Series:
    return close.pct_change(period) * 100


def true_range(df: pd.DataFrame) -> pd.Series:
    prev_close = df["close"].shift()
    return pd.concat(
        [
            df["high"] - df["low"],
            (df["high"] - prev_close).abs(),
            (df["low"] - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)


def atr(df: pd.DataFrame, period: int = 14) -> pd.Series:
    return true_range(df).ewm(alpha=1 / period, adjust=False).mean()


def adx(df: pd.DataFrame, period: int = 14) -> pd.Series:
    up = df["high"].diff()
    down = -df["low"].diff()
    plus_dm = pd.Series(np.where((up > down) & (up > 0), up, 0.0), index=df.index)
    minus_dm = pd.Series(np.where((down > up) & (down > 0), down, 0.0), index=df.index)
    atr_s = true_range(df).ewm(alpha=1 / period, adjust=False).mean()
    plus_di = 100 * plus_dm.ewm(alpha=1 / period, adjust=False).mean() / atr_s
    minus_di = 100 * minus_dm.ewm(alpha=1 / period, adjust=False).mean() / atr_s
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return dx.ewm(alpha=1 / period, adjust=False).mean().fillna(0.0)


# --------------------------------------------------------------------------
# Volume
# --------------------------------------------------------------------------


def obv(df: pd.DataFrame) -> pd.Series:
    direction = np.sign(df["close"].diff()).fillna(0.0)
    return (direction * df["volume"]).cumsum()


def relative_volume(df: pd.DataFrame, short: int = 5, long: int = 50) -> float:
    v = df["volume"]
    long_avg = v.tail(long).mean()
    if not long_avg:
        return 0.0
    return float(v.tail(short).mean() / long_avg)


def vwap_bands(df: pd.DataFrame, period: int = 20) -> pd.DataFrame:
    """Rolling volume-weighted average price +/- 1 and 2 standard deviations
    of the typical price around it, over `period` sessions. A daily-bar
    substitute for session VWAP — we only have EOD bars, not intraday, so
    this is a rolling window rather than a reset-each-day anchor."""
    typical = (df["high"] + df["low"] + df["close"]) / 3
    pv = typical * df["volume"]
    vol_sum = df["volume"].rolling(period).sum()
    vw = pv.rolling(period).sum() / vol_sum
    std = (typical - vw).rolling(period).std(ddof=0)
    return pd.DataFrame(
        {
            "vwap": vw,
            "vwap_upper1": vw + std,
            "vwap_lower1": vw - std,
            "vwap_upper2": vw + 2 * std,
            "vwap_lower2": vw - 2 * std,
        }
    )


def bollinger_bands(
    close: pd.Series, period: int = 20, num_std: float = 2.0
) -> pd.DataFrame:
    """Rolling SMA +/- `num_std` standard deviations, plus bandwidth (band
    width as a fraction of the middle band — contracts into a "squeeze"
    before breakouts, expands during trending/volatile moves) and %B
    (where price sits within the bands: 0 = lower band, 1 = upper band)."""
    mid = sma(close, period)
    std = close.rolling(period).std(ddof=0)
    upper = mid + num_std * std
    lower = mid - num_std * std
    return pd.DataFrame(
        {
            "bb_mid": mid,
            "bb_upper": upper,
            "bb_lower": lower,
            "bb_bandwidth": (upper - lower) / mid,
            "bb_percent_b": (close - lower) / (upper - lower),
        }
    )


# --------------------------------------------------------------------------
# Volatility / statistics
# --------------------------------------------------------------------------


def beta(close: pd.Series, benchmark_close: pd.Series, window: int = 252) -> float:
    r_s = close.pct_change().dropna()
    r_b = benchmark_close.pct_change().dropna()
    joined = pd.concat([r_s, r_b], axis=1, join="inner").tail(window).dropna()
    if len(joined) < 60:
        return float("nan")
    cov = joined.cov()
    var_b = cov.iloc[1, 1]
    return float(cov.iloc[0, 1] / var_b) if var_b else float("nan")


def annualized_volatility(close: pd.Series, window: int = 63) -> float:
    r = close.pct_change().tail(window)
    return float(r.std(ddof=1) * np.sqrt(252) * 100)


def max_drawdown(close: pd.Series) -> float:
    """Max drawdown over the series, as a negative percentage."""
    running_max = close.cummax()
    dd = close / running_max - 1
    return float(dd.min() * 100)


# --------------------------------------------------------------------------
# Relative strength vs benchmark
# --------------------------------------------------------------------------


def relative_strength(
    close: pd.Series, benchmark_close: pd.Series, period: int
) -> float:
    """Stock return minus benchmark return over `period` sessions (pct pts)."""
    joined = pd.concat([close, benchmark_close], axis=1, join="inner").dropna()
    if len(joined) <= period:
        return float("nan")
    s0, s1 = joined.iloc[-period - 1, 0], joined.iloc[-1, 0]
    b0, b1 = joined.iloc[-period - 1, 1], joined.iloc[-1, 1]
    return float(((s1 / s0) - (b1 / b0)) * 100)


def relative_strength_line(close: pd.Series, benchmark_close: pd.Series) -> pd.Series:
    """The RS *line* (plan 11 step 22): the full stock/benchmark price-ratio
    time series, not just the scalar period spread `relative_strength`
    computes above. Rebased to 100 at the first overlapping date so its
    level is comparable across symbols; only its shape/trend is meaningful."""
    joined = pd.concat([close, benchmark_close], axis=1, join="inner").dropna()
    if joined.empty:
        return pd.Series(dtype=float)
    ratio = joined.iloc[:, 0] / joined.iloc[:, 1]
    return ratio / ratio.iloc[0] * 100


def rs_new_high(
    close: pd.Series, benchmark_close: pd.Series, lookback: int = 252
) -> dict:
    """RS-at-new-high detection: the stock's RS line makes a new high over
    `lookback` sessions while price itself has NOT — a classic pre-breakout
    tell (the stock is quietly outperforming before price confirms it)."""
    line = relative_strength_line(close, benchmark_close)
    if len(line) < 2:
        return {"rs_new_high": False, "price_new_high": False, "pre_breakout_tell": False}
    tail_line = line.tail(lookback)
    aligned_close = close.reindex(line.index).tail(lookback)
    rs_high = bool(tail_line.iloc[-1] >= tail_line.max() - 1e-9)
    price_high = bool(aligned_close.iloc[-1] >= aligned_close.max() - 1e-9)
    return {
        "rs_new_high": rs_high,
        "price_new_high": price_high,
        "pre_breakout_tell": rs_high and not price_high,
    }


# --------------------------------------------------------------------------
# Composite snapshot
# --------------------------------------------------------------------------


def compute_snapshot(df: pd.DataFrame, benchmark: pd.DataFrame, cfg) -> dict:
    """Compute every indicator the screener needs, as scalar 'latest' values.

    Deterministic: same inputs -> same outputs.
    """
    close = df["close"]
    m = macd(
        close, cfg.momentum.macd.fast, cfg.momentum.macd.slow, cfg.momentum.macd.signal
    )
    atr_s = atr(df, cfg.volatility.atr_period)
    obv_s = obv(df)
    slope_days = cfg.volume.obv_slope_days

    snap = {
        "close": float(close.iloc[-1]),
        "ema20": float(ema(close, cfg.trend.ema_fast).iloc[-1]),
        "ema50": float(ema(close, cfg.trend.ema_mid).iloc[-1]),
        "ema200": float(ema(close, cfg.trend.ema_slow).iloc[-1]),
        "rsi": float(rsi(close, cfg.momentum.rsi_period).iloc[-1]),
        "adx": float(adx(df, cfg.momentum.adx_period).iloc[-1]),
        "roc": float(roc(close, cfg.momentum.roc_period).iloc[-1]),
        "macd": float(m["macd"].iloc[-1]),
        "macd_signal": float(m["signal"].iloc[-1]),
        "macd_hist": float(m["hist"].iloc[-1]),
        "macd_bullish": bool(m["macd"].iloc[-1] > m["signal"].iloc[-1]),
        "atr": float(atr_s.iloc[-1]),
        "atr_pct": float(atr_s.iloc[-1] / close.iloc[-1] * 100),
        "rel_volume": relative_volume(df),
        "obv_rising": (
            bool(obv_s.iloc[-1] > obv_s.iloc[-slope_days - 1])
            if len(obv_s) > slope_days
            else False
        ),
        "beta": beta(close, benchmark["close"]),
        "volatility_ann": annualized_volatility(close),
        "high_52w": float(df["high"].iloc[-253:-1].max()),
        "low_52w": float(df["low"].iloc[-253:-1].min()),
        "adtv_crore": float((close * df["volume"]).tail(20).mean() / 1e7),
    }
    snap["sma150"] = (
        float(sma(close, 150).iloc[-1]) if len(close) >= 150 else float("nan")
    )
    sma150_series = sma(close, 150)
    lookback = (
        cfg.stage_analysis.slope_lookback_days if cfg.get("stage_analysis") else 25
    )
    if len(sma150_series.dropna()) > lookback:
        prior = float(sma150_series.iloc[-lookback - 1])
        snap["sma150_slope_pct"] = (
            (snap["sma150"] - prior) / prior * 100 if prior else 0.0
        )
    else:
        snap["sma150_slope_pct"] = float("nan")
    vw = vwap_bands(df, cfg.volume.vwap_period)
    snap["vwap"] = float(vw["vwap"].iloc[-1])
    snap["vwap_upper1"] = float(vw["vwap_upper1"].iloc[-1])
    snap["vwap_lower1"] = float(vw["vwap_lower1"].iloc[-1])
    snap["vwap_upper2"] = float(vw["vwap_upper2"].iloc[-1])
    snap["vwap_lower2"] = float(vw["vwap_lower2"].iloc[-1])
    bb = bollinger_bands(close, cfg.trend.bb_period, float(cfg.trend.bb_std))
    snap["bb_bandwidth"] = float(bb["bb_bandwidth"].iloc[-1])
    snap["bb_percent_b"] = float(bb["bb_percent_b"].iloc[-1])
    bw_tail = bb["bb_bandwidth"].tail(int(cfg.trend.bb_squeeze_lookback)).dropna()
    snap["bb_squeeze"] = (
        bool(snap["bb_bandwidth"] <= bw_tail.quantile(0.25))
        if len(bw_tail) >= 20
        else False
    )
    for p in list(cfg.momentum.rs_periods):
        snap[f"rs_{p}d"] = relative_strength(close, benchmark["close"], p)
    snap["ext_above_ema50_pct"] = (snap["close"] / snap["ema50"] - 1) * 100
    snap["dist_to_52w_high_pct"] = (snap["high_52w"] / snap["close"] - 1) * 100
    return snap
