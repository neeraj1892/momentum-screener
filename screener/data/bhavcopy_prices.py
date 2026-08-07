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
