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
    "dividendYield": "dividend_yield",  # fraction, e.g. 0.012 (plan 11 step 27)
}


class YFinanceProvider(MarketDataProvider):
    name = "yfinance"
    capabilities = frozenset(
        {"eod_prices", "fundamentals_basic", "fundamentals_detailed",
         "annual_financials", "sector_indices"}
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

    def get_index_ohlcv(self, ticker: str, lookback_days: int) -> pd.DataFrame:
        """Daily OHLCV for a raw Yahoo ticker (a sector index like
        `^NSEBANK`) — no `.NS` suffix appended, unlike `get_ohlcv` (NSE
        equities) or `get_benchmark_ohlcv` (fixed to `self.benchmark`).
        Cached at 4x the price TTL under its own cache key (plan 11 step
        32: sector indices are a NEW network call — a normal scan must
        not refetch ~14 of them every time)."""
        stem = self.cache_dir / "ohlcv" / f"{_safe(ticker)}_{lookback_days}_idx"
        cached = _read_cache(stem, self.cache_ttl * 4)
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


    def get_quarterly_balance_sheet(self, symbol: str) -> dict | None:
        """Quarterly balance-sheet lines (equity, debt, cash, ...), same
        {row_label: {date: value}} shape as `get_quarterly_financials` —
        plan 11 step 30's derived-fundamentals layer (ROCE, net-debt
        trend). Behind `fundamentals_detailed`, same as its sibling."""
        cache_file = self.cache_dir / "fundamentals" / f"{_safe(symbol)}_qbs.json"
        if _fresh(cache_file, self.cache_ttl * 4):
            return json.loads(cache_file.read_text())

        import yfinance as yf

        try:
            qbs = yf.Ticker(f"{symbol}.NS").quarterly_balance_sheet
        except Exception:
            qbs = None
        if qbs is None or qbs.empty:
            return None
        out = {
            str(row): {
                str(col.date()): (None if pd.isna(val) else float(val))
                for col, val in series.items()
            }
            for row, series in qbs.iterrows()
        }
        cache_file.write_text(json.dumps(out))
        if self.pause_s:
            time.sleep(self.pause_s)
        return out

    def get_quarterly_cashflow(self, symbol: str) -> dict | None:
        """Quarterly cash-flow-statement lines (operating cash flow, ...),
        same shape as `get_quarterly_financials` — plan 11 step 30's
        OCF/PAT (cash-quality-of-earnings) metric."""
        cache_file = self.cache_dir / "fundamentals" / f"{_safe(symbol)}_qcf.json"
        if _fresh(cache_file, self.cache_ttl * 4):
            return json.loads(cache_file.read_text())

        import yfinance as yf

        try:
            qcf = yf.Ticker(f"{symbol}.NS").quarterly_cashflow
        except Exception:
            qcf = None
        if qcf is None or qcf.empty:
            return None
        out = {
            str(row): {
                str(col.date()): (None if pd.isna(val) else float(val))
                for col, val in series.items()
            }
            for row, series in qcf.iterrows()
        }
        cache_file.write_text(json.dumps(out))
        if self.pause_s:
            time.sleep(self.pause_s)
        return out

    def get_cashflow(self, symbol: str) -> dict | None:
        """ANNUAL cash-flow-statement lines — the third of the three
        yfinance statements plan 11 step 30 wires up (quarterly_financials
        was already wired). Same shape as `get_quarterly_financials`."""
        cache_file = self.cache_dir / "fundamentals" / f"{_safe(symbol)}_cf.json"
        if _fresh(cache_file, self.cache_ttl * 4):
            return json.loads(cache_file.read_text())

        import yfinance as yf

        try:
            cf = yf.Ticker(f"{symbol}.NS").cashflow
        except Exception:
            cf = None
        if cf is None or cf.empty:
            return None
        out = {
            str(row): {
                str(col.date()): (None if pd.isna(val) else float(val))
                for col, val in series.items()
            }
            for row, series in cf.iterrows()
        }
        cache_file.write_text(json.dumps(out))
        if self.pause_s:
            time.sleep(self.pause_s)
        return out

    def get_dividends(self, symbol: str) -> list[dict] | None:
        """Per-share dividend history via `yf.Ticker().dividends` (plan 11
        step 27). Cached like other fundamentals — dividend calendars move
        slowly, so the 4x-TTL used for `get_fundamentals` applies here too."""
        cache_file = self.cache_dir / "fundamentals" / f"{_safe(symbol)}_dividends.json"
        if _fresh(cache_file, self.cache_ttl * 4):
            return json.loads(cache_file.read_text())

        import yfinance as yf

        try:
            div = yf.Ticker(f"{symbol}.NS").dividends
        except Exception:
            div = None
        out = (
            []
            if div is None or div.empty
            else [
                {"date": str(idx.date()), "amount": float(val)}
                for idx, val in div.items()
            ]
        )
        cache_file.write_text(json.dumps(out))
        if self.pause_s:
            time.sleep(self.pause_s)
        return out


    # Candidate row labels per metric — yfinance's exact labels have shifted
    # across versions/tickers, so match defensively (same best-effort spirit
    # as `_FUNDAMENTAL_FIELDS` above) rather than assuming one fixed name.
    _ANNUAL_ROW_CANDIDATES = {
        "revenue": ["Total Revenue"],
        "net_income": ["Net Income Common Stockholders", "Net Income"],
        "total_equity": ["Stockholders Equity", "Common Stock Equity"],
        "total_debt": ["Total Debt"],
    }

    def get_annual_financials(self, symbol: str) -> dict | None:
        """~4 years of annual revenue/net-income (via `.financials`) and
        equity/debt (via `.balance_sheet`) — plan 11 step 28's
        `compounders` quality-durability screen. Returns
        {"years": [...descending...], "revenue": {date: value}, ...} or
        None if neither statement yielded anything usable."""
        cache_file = self.cache_dir / "fundamentals" / f"{_safe(symbol)}_annual.json"
        if _fresh(cache_file, self.cache_ttl * 4):
            data = json.loads(cache_file.read_text())
            return data or None

        import yfinance as yf

        try:
            t = yf.Ticker(f"{symbol}.NS")
            fin = t.financials
            bs = t.balance_sheet
        except Exception:
            fin, bs = None, None

        out: dict = {"revenue": {}, "net_income": {}, "total_equity": {}, "total_debt": {}}

        def _extract(df, candidates: list[str], dest: dict) -> None:
            if df is None or df.empty:
                return
            for cand in candidates:
                matches = [r for r in df.index if str(r).strip().lower() == cand.lower()]
                if not matches:
                    continue
                for col, val in df.loc[matches[0]].items():
                    if pd.isna(val):
                        continue
                    dest[str(col.date())] = float(val)
                return

        _extract(fin, self._ANNUAL_ROW_CANDIDATES["revenue"], out["revenue"])
        _extract(fin, self._ANNUAL_ROW_CANDIDATES["net_income"], out["net_income"])
        _extract(bs, self._ANNUAL_ROW_CANDIDATES["total_equity"], out["total_equity"])
        _extract(bs, self._ANNUAL_ROW_CANDIDATES["total_debt"], out["total_debt"])
        out["years"] = sorted(
            set(out["revenue"]) | set(out["net_income"]), reverse=True
        )[:4]

        cache_file.write_text(json.dumps(out if out["years"] else {}))
        if self.pause_s:
            time.sleep(self.pause_s)
        return out if out["years"] else None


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
