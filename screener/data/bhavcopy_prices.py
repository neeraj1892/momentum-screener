"""Read cached per-symbol daily OHLCV built from NSE bhavcopy archives.

Companion to the yfinance provider: it can price delisted NSE names
(JETAIRWAYS, DHFL, RCOM, ...) that yfinance has no history for. Frames are
the same shape yfinance_provider.get_ohlcv returns — a DatetimeIndex and
lowercase open/high/low/close/volume float columns, sorted ascending — so a
backtest can consume either interchangeably.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd


def _safe_symbol(symbol: str) -> str:
    return symbol.upper().replace("/", "_").replace("&", "_")


def get_bhavcopy_ohlcv(
    symbol: str, cache_dir: str = ".cache/bhavcopy_ohlcv"
) -> pd.DataFrame | None:
    """Return the cached daily OHLCV frame for `symbol`, or None if absent."""
    fp = Path(cache_dir) / f"{_safe_symbol(symbol)}.parquet"
    if not fp.exists():
        return None
    return pd.read_parquet(fp)


def get_ohlcv_or_bhavcopy(
    provider, symbol: str, lookback_days: int, cache_dir: str = ".cache/bhavcopy_ohlcv"
) -> pd.DataFrame | None:
    """yfinance first (split-adjusted, current), then the bhavcopy store for
    names yfinance can't serve — delisted/renamed/ETF. Lets a backtest price the
    point-in-time universe (incl. names that have since delisted) instead of
    flooding 404s.

    Caveat: bhavcopy prices are RAW (unadjusted for splits) while yfinance is
    auto-adjusted, so a name that split mid-window shows a level jump. Acceptable
    for the delisted losers this exists to capture (they rarely split near death);
    a full split-adjustment of the bhavcopy store is the follow-up refinement.
    """
    try:
        df = provider.get_ohlcv(symbol, lookback_days)
        if df is not None and not df.empty:
            return df
    except Exception:
        pass
    df = get_bhavcopy_ohlcv(symbol, cache_dir)
    if df is None or df.empty:
        # Raise (not return None) so it's a drop-in for provider.get_ohlcv in the
        # backtest fetch loops' try/except — a name with neither source is skipped.
        raise LookupError(f"no yfinance or bhavcopy price data for {symbol}")
    cutoff = df.index.max() - pd.Timedelta(days=lookback_days)
    return df.loc[cutoff:]
