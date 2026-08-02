"""Yahoo Finance implementation of MarketDataProvider.

NSE symbols map to Yahoo tickers as SYMBOL.NS. Prices are auto-adjusted.
Responses are cached on disk (parquet/json) so repeated runs on the same
day are fast and fully reproducible.
"""

from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

from .provider import MarketDataProvider, normalize_ohlcv

log = logging.getLogger(__name__)

# Fundamental fields we try to extract from yfinance's info dict.
_FUNDAMENTAL_FIELDS = {
    "returnOnEquity": "roe",  # fraction, e.g. 0.18
    "debtToEquity": "debt_to_equity_pct",  # percent, e.g. 42.5
    "operatingCashflow": "operating_cash_flow",
    "earningsGrowth": "eps_growth",  # fraction yoy
    "revenueGrowth": "revenue_growth",  # fraction yoy
    "profitMargins": "profit_margin",
    "trailingPE": "pe",
    "forwardPE": "forward_pe",
    "heldPercentInstitutions": "institutional_holding",
    "trailingEps": "eps",
    "marketCap": "market_cap",
    "sector": "sector",
    "industry": "industry",
}


class YFinanceProvider(MarketDataProvider):
    name = "yfinance"
    capabilities = frozenset(
        {"eod_prices", "fundamentals_basic", "fundamentals_detailed"}
    )

    def __init__(
        self,
        cache_dir: str | Path = ".cache",
        cache_ttl_hours: float = 12,
        benchmark: str = "^NSEI",
        pause_s: float = 0.0,
    ):
        self.cache_dir = Path(cache_dir)
        (self.cache_dir / "ohlcv").mkdir(parents=True, exist_ok=True)
        (self.cache_dir / "fundamentals").mkdir(parents=True, exist_ok=True)
        self.cache_ttl = timedelta(hours=cache_ttl_hours)
        self.benchmark = benchmark
        self.pause_s = pause_s

    # -- prices ------------------------------------------------------------

    def get_ohlcv(self, symbol: str, lookback_days: int) -> pd.DataFrame:
        return self._ohlcv(f"{symbol}.NS", lookback_days)

    def get_benchmark_ohlcv(self, lookback_days: int) -> pd.DataFrame:
        return self._ohlcv(self.benchmark, lookback_days)

    def _ohlcv(self, ticker: str, lookback_days: int) -> pd.DataFrame:
        stem = self.cache_dir / "ohlcv" / f"{_safe(ticker)}_{lookback_days}"
        cached = _read_cache(stem, self.cache_ttl)
        if cached is not None:
            return cached

        import yfinance as yf

        start = datetime.now() - timedelta(days=lookback_days)
        raw = yf.download(
            ticker,
            start=start.strftime("%Y-%m-%d"),
            progress=False,
            auto_adjust=True,
            multi_level_index=False,
        )
        if raw is None or raw.empty:
            raise LookupError(f"No price data for {ticker}")
        df = normalize_ohlcv(raw)
        _write_cache(df, stem)
        if self.pause_s:
            time.sleep(self.pause_s)
        return df

    # -- fundamentals --------------------------------------------------------

    def get_fundamentals(self, symbol: str) -> dict:
        cache_file = self.cache_dir / "fundamentals" / f"{_safe(symbol)}.json"
        if _fresh(cache_file, self.cache_ttl * 4):  # fundamentals move slowly
            return json.loads(cache_file.read_text())

        import yfinance as yf

        try:
            info = yf.Ticker(f"{symbol}.NS").info or {}
        except Exception:
            info = {}
        out: dict = {}
        for src, dst in _FUNDAMENTAL_FIELDS.items():
            val = info.get(src)
            if val is not None:
                out[dst] = val
        cache_file.write_text(json.dumps(out))
        if self.pause_s:
            time.sleep(self.pause_s)
        return out

    def get_quarterly_financials(self, symbol: str) -> dict | None:
        cache_file = self.cache_dir / "fundamentals" / f"{_safe(symbol)}_quarterly.json"
        if _fresh(cache_file, self.cache_ttl * 4):  # quarterly results move slowly
            return json.loads(cache_file.read_text())

        import yfinance as yf

        try:
            qf = yf.Ticker(f"{symbol}.NS").quarterly_financials
        except Exception:
            qf = None
        if qf is None or qf.empty:
            return None
        out = {
            str(row): {
                str(col.date()): (None if pd.isna(val) else float(val))
                for col, val in series.items()
            }
            for row, series in qf.iterrows()
        }
        cache_file.write_text(json.dumps(out))
        if self.pause_s:
            time.sleep(self.pause_s)
        return out


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", name)


def _write_cache(df: pd.DataFrame, stem: Path) -> None:
    """Prefer parquet; fall back to pickle if no parquet engine installed."""
    try:
        df.to_parquet(stem.with_suffix(".parquet"))
    except ImportError:
        df.to_pickle(stem.with_suffix(".pkl"))


def _read_cache(stem: Path, ttl: timedelta) -> pd.DataFrame | None:
    pq, pkl = stem.with_suffix(".parquet"), stem.with_suffix(".pkl")
    if _fresh(pq, ttl):
        try:
            return pd.read_parquet(pq)
        except ImportError:
            pass
        except Exception as exc:
            # Truncated/corrupt cache file (e.g. an interrupted write left a
            # 0-byte parquet) — treat as a cache miss so the caller re-fetches
            # instead of crashing; the next successful write overwrites it.
            # No exc_info: this is an expected, already-handled condition,
            # not something a CLI user needs a stack trace to act on.
            log.warning("Corrupt cache file %s (%s), re-fetching", pq, exc)
    if _fresh(pkl, ttl):
        return pd.read_pickle(pkl)
    return None


def _fresh(path: Path, ttl: timedelta) -> bool:
    if not path.exists():
        return False
    age = datetime.now() - datetime.fromtimestamp(path.stat().st_mtime)
    return age < ttl
