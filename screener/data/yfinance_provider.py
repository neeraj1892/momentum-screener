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

# yfinance logs a per-symbol ERROR ("possibly delisted; no timezone found",
# "Invalid Crumb") for every ticker it can't serve. With a point-in-time
# universe that deliberately includes since-delisted names, that floods stderr
# with expected noise — the caller falls back to the bhavcopy store or skips.
# Silence yfinance's own logger; our LookupError/return-None path still governs.
logging.getLogger("yfinance").setLevel(logging.CRITICAL)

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


def prune_ohlcv_cache(cache_dir, keep_dates: int = 3) -> int:
    """Delete cached OHLCV parquet files older than the newest `keep_dates`
    session dates. The date-keyed cache never overwrites old days, so on a
    machine that runs scans intermittently `.cache/ohlcv/` grows without bound;
    this keeps only the most recent few sessions. Sector-index files (`_idx`,
    no date in the name) are left untouched. Returns the number removed."""
    d = Path(cache_dir) / "ohlcv"
    if not d.exists() or keep_dates <= 0:
        return 0
    date_re = re.compile(r"_(\d{4}-\d{2}-\d{2})\.parquet$")
    dated = []
    for f in d.iterdir():
        m = date_re.search(f.name)
        if m:
            dated.append((f, m.group(1)))
    keep = set(sorted({dt for _, dt in dated})[-keep_dates:])
    removed = 0
    for f, dt in dated:
        if dt not in keep:
            try:
                f.unlink()
                removed += 1
            except OSError:
                pass
    return removed


class YFinanceProvider(MarketDataProvider):
    name = "yfinance"
    capabilities = frozenset(
        {
            "eod_prices",
            "fundamentals_basic",
            "fundamentals_detailed",
            "annual_financials",
            "sector_indices",
        }
    )

    def __init__(
        self,
        cache_dir: str | Path = ".cache",
        cache_ttl_hours: float = 12,
        benchmark: str = "^NSEI",
        pause_s: float = 0.0,
        market_close: str = "15:30",
        deep_lookback_days: int = 4200,
    ):
        self.cache_dir = Path(cache_dir)
        (self.cache_dir / "ohlcv").mkdir(parents=True, exist_ok=True)
        (self.cache_dir / "fundamentals").mkdir(parents=True, exist_ok=True)
        self.cache_ttl = timedelta(hours=cache_ttl_hours)
        self.benchmark = benchmark
        self.pause_s = pause_s
        # local wall-clock time the exchange closes; today's bar only counts as
        # a completed session after it (NSE: 15:30 IST)
        self.market_close = market_close
        # plan 14: every _ohlcv fetch goes at least this deep, once per
        # ticker/day, so every shallower caller slices the same cached frame
        # instead of triggering its own fetch.
        self.deep_lookback_days = deep_lookback_days

    # -- prices ------------------------------------------------------------

    def get_ohlcv(self, symbol: str, lookback_days: int) -> pd.DataFrame:
        return self._ohlcv(f"{symbol}.NS", lookback_days)

    def get_benchmark_ohlcv(self, lookback_days: int) -> pd.DataFrame:
        return self._ohlcv(self.benchmark, lookback_days)

    def _ohlcv(self, ticker: str, lookback_days: int) -> pd.DataFrame:
        """Price history up to the last COMPLETED session.

        The cache key carries that session's date. Keyed only on
        ticker+date (plan 14 — lookback_days dropped from the key), two
        symbols fetched either side of the TTL boundary silently belonged to
        different trading days, and the window start slid with
        `datetime.now()` so a refetch returned a different-length series — a
        scan could mix both and still call itself reproducible. The date in
        the key makes a day's data immutable once fetched; the TTL is
        retained as a max-age so a bar captured moments after the close is
        still refreshed when the exchange finalises it.

        Plan 14 (deep-history shared cache): the cache is keyed on
        ticker+as_of only, always holds at least `deep_lookback_days` of
        history, and every caller — regardless of its own `lookback_days` —
        slices the tail it asked for out of that one shared fetch. This is
        the single chokepoint every price read (momentum scan, compounder,
        narrative backtest, ...) flows through, so one deep fetch per
        symbol/day now serves all of them instead of each depth fetching
        (and caching) its own copy.
        """
        as_of = _last_completed_session(self.market_close)
        want_start = pd.Timestamp(as_of) - pd.Timedelta(days=lookback_days)
        stem = self.cache_dir / "ohlcv" / f"{_safe(ticker)}_{as_of}"
        cached = _read_cache(stem, self.cache_ttl)
        if cached is not None and len(cached) and cached.index[0] <= want_start:
            return cached.loc[want_start:]

        # Incremental: extend the newest prior-day frame with only the sessions
        # since its last bar instead of re-downloading deep history every day.
        prior = _latest_prior_cache(self.cache_dir / "ohlcv", ticker, as_of)
        if prior is not None and len(prior) and prior.index[0] <= want_start:
            extended = self._extend(ticker, prior, as_of)
            if extended is not None and len(extended):
                if extended.index[-1].normalize() >= pd.Timestamp(as_of):
                    _write_cache(extended, stem)
                if self.pause_s:
                    time.sleep(self.pause_s)
                return extended.loc[want_start:]

        import yfinance as yf

        deep = max(int(lookback_days), int(self.deep_lookback_days))
        # anchored to the resolved session, not to "now"
        start = datetime.strptime(as_of, "%Y-%m-%d") - timedelta(days=deep)
        # The benchmark index is a single critical fetch with no fallback, and
        # Yahoo finalises indices late (transient empties). Retry it. Equity
        # names get no retry: in a point-in-time universe an empty frame is the
        # expected delisted/renamed case that falls back to bhavcopy, so
        # retrying only triples the wait and floods the log.
        retries = 3 if ticker == self.benchmark else 1
        raw = None
        for attempt in range(retries):
            raw = yf.download(
                ticker,
                start=start.strftime("%Y-%m-%d"),
                progress=False,
                auto_adjust=True,
                multi_level_index=False,
            )
            if raw is not None and not raw.empty:
                break
            if attempt < retries - 1:
                log.warning(
                    "Empty price data for %s, retrying (%d/%d)",
                    ticker,
                    attempt + 1,
                    retries - 1,
                )
                time.sleep(2**attempt)  # 1s, 2s
        if raw is None or raw.empty:
            raise LookupError(f"No price data for {ticker}")
        df = normalize_ohlcv(raw)
        # drop an in-progress session: an intraday partial candle otherwise
        # shifts every indicator, so the same scan run before and after the
        # close disagreed
        df = df.loc[: pd.Timestamp(as_of)]
        if df.empty:
            raise LookupError(
                f"No completed sessions at or before {as_of} for {ticker}"
            )
        # Only persist a frame that actually reaches the resolved session.
        # Yahoo posts index EOD before equity EOD, so an equity fetch can end a
        # session short of `as_of`; caching that under the as_of key would serve
        # it stale for the whole TTL. Skip the write so the next scan refetches
        # once Yahoo catches up (it self-heals same-day).
        if df.index[-1].normalize() >= pd.Timestamp(as_of):
            _write_cache(df, stem)
        if self.pause_s:
            time.sleep(self.pause_s)
        return df.loc[want_start:]

    def _extend(
        self, ticker: str, prior: pd.DataFrame, as_of: str
    ) -> pd.DataFrame | None:
        """Extend a cached frame with only the sessions after its last bar.

        Returns the combined deep frame, or None when a corporate action has
        rescaled history (an overlap mismatch) so the caller must refetch in
        full. auto_adjust=True restates every historical bar on a split or
        dividend, so a blind append would splice two price scales — we fetch a
        short overlap and bail to a full refetch if the shared bars diverge.
        """
        last = prior.index[-1].normalize()
        if last >= pd.Timestamp(as_of):
            return prior  # already current — nothing to fetch

        import yfinance as yf

        start = last - timedelta(days=7)  # overlap a few sessions for the check
        fresh = yf.download(
            ticker,
            start=start.strftime("%Y-%m-%d"),
            progress=False,
            auto_adjust=True,
            multi_level_index=False,
        )
        if fresh is None or fresh.empty:
            return prior  # no new sessions posted (weekend/holiday/late EOD)
        fresh = normalize_ohlcv(fresh).loc[: pd.Timestamp(as_of)]
        if fresh.empty:
            return prior
        shared = prior.index.intersection(fresh.index)
        if len(shared):
            a, b = prior.loc[shared, "close"], fresh.loc[shared, "close"]
            if not ((a - b).abs() <= a.abs() * 1e-3 + 1e-6).all():
                log.info(
                    "Price rescale for %s (corporate action) — full refetch",
                    ticker,
                )
                return None
        combined = pd.concat([prior[prior.index < fresh.index[0]], fresh])
        return combined[~combined.index.duplicated(keep="last")].sort_index()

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

        out: dict = {
            "revenue": {},
            "net_income": {},
            "total_equity": {},
            "total_debt": {},
        }

        def _extract(df, candidates: list[str], dest: dict) -> None:
            if df is None or df.empty:
                return
            for cand in candidates:
                matches = [
                    r for r in df.index if str(r).strip().lower() == cand.lower()
                ]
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


def _last_completed_session(
    market_close: str = "15:30", now: datetime | None = None
) -> str:
    """`YYYY-MM-DD` of the most recent session that has finished.

    Weekends roll back to Friday; before the close, back to the previous
    weekday. Exchange holidays are NOT modelled — on a holiday this returns a
    date the provider simply has no bar for, which is harmless: the pipeline
    pins the scan to the benchmark's actual last bar and every symbol is
    aligned to that.
    # ponytail: no holiday calendar, add one only if holiday-day scans matter.
    """
    now = now or datetime.now()
    hh, _, mm = market_close.partition(":")
    close = now.replace(hour=int(hh), minute=int(mm or 0), second=0, microsecond=0)
    day = now.date() if now >= close else (now - timedelta(days=1)).date()
    while day.weekday() >= 5:  # Sat/Sun -> back to Friday
        day = day - timedelta(days=1)
    return day.isoformat()


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", name)


def _latest_prior_cache(dirpath: Path, ticker: str, as_of: str) -> pd.DataFrame | None:
    """Newest date-keyed cache for `ticker` strictly before `as_of`.

    TTL is ignored on purpose: historical bars are immutable, so a file from
    days ago is a valid base to extend — only the tail past its last bar needs
    fetching. Returns None if no usable prior frame exists.
    """
    safe = _safe(ticker)
    pat = re.compile(rf"{re.escape(safe)}_(\d{{4}}-\d{{2}}-\d{{2}})$")
    best_date, best_path = None, None
    for p in dirpath.glob(f"{safe}_*"):
        if p.suffix not in (".parquet", ".pkl"):
            continue
        m = pat.match(p.stem)
        if not m or m.group(1) >= as_of:
            continue
        if best_date is None or m.group(1) > best_date:
            best_date, best_path = m.group(1), p
    if best_path is None:
        return None
    try:
        if best_path.suffix == ".parquet":
            return pd.read_parquet(best_path)
        return pd.read_pickle(best_path)
    except Exception as exc:  # corrupt/truncated — treat as no prior
        log.warning("Could not read prior cache %s (%s)", best_path, exc)
        return None


def _ext(stem: Path, ext: str) -> Path:
    """Append an extension instead of `Path.with_suffix`.

    `_safe` keeps '.', so an equity stem like `RELIANCE.NS_400_2026-07-31` has
    a Path "suffix" of `.NS_400_2026-07-31` — `with_suffix('.parquet')` replaced
    all of it, collapsing every key to `RELIANCE.parquet`. The lookback window
    was therefore never part of the cache key either, so the 400-day scan fetch
    and the ~2500-day `long_lookback_days` fetch shared one file and overwrote
    each other within the TTL.
    """
    return stem.with_name(stem.name + ext)


def _write_cache(df: pd.DataFrame, stem: Path) -> None:
    """Prefer parquet; fall back to pickle if no parquet engine installed."""
    try:
        df.to_parquet(_ext(stem, ".parquet"))
    except ImportError:
        df.to_pickle(_ext(stem, ".pkl"))


def _read_cache(stem: Path, ttl: timedelta) -> pd.DataFrame | None:
    pq, pkl = _ext(stem, ".parquet"), _ext(stem, ".pkl")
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
