"""Self-maintaining forward-fill for the two frozen historical stores.

Both stores were one-time builds ending 2025-12-31:
  * `.cache/bhavcopy_ohlcv/{SYMBOL}.parquet` — per-symbol daily OHLCV
  * `data/universe_history/{YYYY-MM-DD}.csv`  — dated NSE EQ constituent lists

A scan (or a direct `reconcile_all(cfg)` call) brings both up to the last
completed NSE session, backfilling every session missed while the app was
idle. The daily fetch/parse (both NSE eras: old `cmDDMMMYYYYbhav.csv.zip` and
new UDiFF `BhavCopy_NSE_CM_..._F_0000.csv.zip`, EQ-only, normalized to the
canonical yfinance OHLCV shape) is ported from the scratchpad builders.

Gap detection: a `_last_reconciled` marker file holds the newest session date
already stored; missing (first run) we infer it from the newest bar across a
sample of parquets. We then fetch each NSE weekday strictly after that date up
to `up_to`. 404 = weekend/holiday/not-yet-published -> skipped, never fatal.

NSE latency caveat: today's bhavcopy is typically not published until an hour
or more after the 15:30 IST close (and can lag further). A day that 404s at
the tail is re-probed on the next run rather than marked done, so the marker
only ever advances to the newest day we actually got data for.
"""

from __future__ import annotations

import io
import logging
import time
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd

from .bhavcopy_prices import _safe_symbol
from .universe import HISTORY_DIR

log = logging.getLogger(__name__)

BHAV_SUBDIR = "bhavcopy_ohlcv"
MARKER_NAME = "_last_reconciled"
LOCK_NAME = "_reconciling"
LOCK_STALE_SEC = 2 * 3600  # a crashed run's lock is ignored after this
MIN_INTERVAL = 0.7  # polite gap between NSE requests, seconds
OHLCV = ["open", "high", "low", "close", "volume"]

MON = [
    "JAN",
    "FEB",
    "MAR",
    "APR",
    "MAY",
    "JUN",
    "JUL",
    "AUG",
    "SEP",
    "OCT",
    "NOV",
    "DEC",
]

_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0 Safari/537.36"
)
_SESSION = None
_LAST_NET = [0.0]


# --------------------------------------------------------------------------
# networking (ported from scratchpad build_prices.py)
# --------------------------------------------------------------------------
def _get_session():
    global _SESSION
    if _SESSION is None:
        import requests

        s = requests.Session()
        s.headers.update(
            {"User-Agent": _UA, "Accept": "*/*", "Accept-Language": "en-US,en;q=0.9"}
        )
        try:  # warm the cookie jar; NSE 403s bare archive hits otherwise
            s.get("https://www.nseindia.com", timeout=(10, 20))
        except Exception:
            pass
        _SESSION = s
    return _SESSION


def _polite():
    dt = time.time() - _LAST_NET[0]
    if dt < MIN_INTERVAL:
        time.sleep(MIN_INTERVAL - dt)
    _LAST_NET[0] = time.time()


def _http_get(url: str) -> bytes | None:
    s = _get_session()
    for attempt in range(3):
        _polite()
        try:
            r = s.get(url, timeout=(10, 40))
            if r.status_code == 200:
                return r.content
            if r.status_code == 404:
                return None
        except Exception:
            time.sleep(2 + attempt * 3)
    return None


def _bhav_urls(d: date) -> list[tuple[str, str]]:
    dd = f"{d.day:02d}"
    mmm = MON[d.month - 1]
    ymd = d.strftime("%Y%m%d")
    dmy = d.strftime("%d%m%Y")
    out = []
    for host in ("archives.nseindia.com", "nsearchives.nseindia.com"):
        out.append(
            (
                "old",
                f"https://{host}/content/historical/EQUITIES/"
                f"{d.year}/{mmm}/cm{dd}{mmm}{d.year}bhav.csv.zip",
            )
        )
    out.append(
        (
            "udiff",
            "https://nsearchives.nseindia.com/content/cm/"
            f"BhavCopy_NSE_CM_0_0_0_{ymd}_F_0000.csv.zip",
        )
    )
    out.append(
        (
            "secfull",
            "https://nsearchives.nseindia.com/products/content/"
            f"sec_bhavdata_full_{dmy}.csv",
        )
    )
    # UDiFF is the live format post 2024-07; try it first for recent days
    if d >= date(2024, 7, 1):
        out = out[2:3] + out[:2] + out[3:]
    return out


def _read_any(kind: str, raw: bytes) -> pd.DataFrame:
    if kind in ("old", "udiff"):
        z = zipfile.ZipFile(io.BytesIO(raw))
        return pd.read_csv(z.open(z.namelist()[0]))
    return pd.read_csv(io.BytesIO(raw))


# source column names -> canonical, matched after strip+upper (both eras)
_COLMAP = {
    "symbol": ["SYMBOL", "TCKRSYMB"],
    "series": ["SERIES", "SCTYSRS"],
    "open": ["OPEN", "OPNPRIC", "OPEN_PRICE"],
    "high": ["HIGH", "HGHPRIC", "HIGH_PRICE"],
    "low": ["LOW", "LWPRIC", "LOW_PRICE"],
    "close": ["CLOSE", "CLSPRIC", "CLOSE_PRICE"],
    "volume": ["TOTTRDQTY", "TTLTRADGVOL", "TTL_TRD_QNTY"],
}


def _normalize_prices(df: pd.DataFrame) -> pd.DataFrame | None:
    cols = {c.strip().upper(): c for c in df.columns}

    def pick(cands):
        for c in cands:
            if c in cols:
                return cols[c]
        return None

    src = {k: pick(v) for k, v in _COLMAP.items()}
    if any(src[k] is None for k in src):
        return None
    out = pd.DataFrame(
        {
            "symbol": df[src["symbol"]].astype(str).str.strip().str.upper(),
            "series": df[src["series"]].astype(str).str.strip(),
        }
    )
    for k in OHLCV:
        out[k] = pd.to_numeric(df[src[k]], errors="coerce")
    out = out[out["series"] == "EQ"].drop(columns="series")
    out = out.dropna(subset=["close"]).drop_duplicates("symbol")
    return out


def _fetch_day_ohlcv(d: date) -> pd.DataFrame | None:
    """Normalized EQ OHLCV for a single session, or None (holiday / not yet
    published / fetch failure). The single network entry point — tests mock it."""
    for kind, url in _bhav_urls(d):
        raw = _http_get(url)
        if raw is None:
            continue
        try:
            norm = _normalize_prices(_read_any(kind, raw))
        except Exception:
            continue
        if norm is not None and not norm.empty:
            return norm
    return None


# --------------------------------------------------------------------------
# session / gap helpers
# --------------------------------------------------------------------------
def _last_completed_session(now: datetime | None = None) -> date:
    """Most recent NSE weekday whose 15:30 IST close has passed. Holidays are
    not modelled here (unknowable without the calendar) — a holiday just 404s
    when fetched and is skipped."""
    if now is None:
        now = datetime.now(ZoneInfo("Asia/Kolkata"))
    d = now.date()
    close = now.replace(hour=15, minute=30, second=0, microsecond=0)
    if now < close:  # today's session not yet complete
        d -= timedelta(days=1)
    while d.weekday() >= 5:  # back off weekends
        d -= timedelta(days=1)
    return d


def _weekdays(start: date, end: date) -> list[date]:
    days, d = [], start
    while d <= end:
        if d.weekday() < 5:
            days.append(d)
        d += timedelta(days=1)
    return days


def _have_through(cache: Path) -> date | None:
    """Newest session already stored: the marker if present, else inferred
    from the newest bar across a sample of parquets (first-run bootstrap)."""
    marker = cache / MARKER_NAME
    if marker.exists():
        try:
            return date.fromisoformat(marker.read_text().strip())
        except ValueError:
            pass
    files = [p for p in cache.glob("*.parquet")]
    if not files:
        return None
    import random

    mx = None
    for f in random.sample(files, min(40, len(files))):
        try:
            m = pd.read_parquet(f).index.max()
        except Exception:
            continue
        if pd.notna(m) and (mx is None or m > mx):
            mx = m
    return mx.date() if mx is not None else None


# --------------------------------------------------------------------------
# public API
# --------------------------------------------------------------------------
def reconcile_bhavcopy(
    up_to: date | None = None, cache_dir: str = f".cache/{BHAV_SUBDIR}"
) -> dict:
    """Append every NSE session missing since the marker up to `up_to`
    (default: last completed session) into the per-symbol OHLCV parquets.

    Idempotent (a fully caught-up store fetches nothing), resumable, and never
    fatal per day. The marker advances only to the newest day we actually got
    data for, so a not-yet-published tail day is re-probed next run instead of
    being skipped forever.
    """
    cache = Path(cache_dir)
    cache.mkdir(parents=True, exist_ok=True)
    up_to = up_to or _last_completed_session()
    have = _have_through(cache)
    if have is None:
        # An empty store has no anchor; the one-time builder owns cold builds.
        return {
            "skipped": "empty store — nothing to anchor to",
            "up_to": up_to.isoformat(),
        }

    days = _weekdays(have + timedelta(days=1), up_to)
    fetched, holidays, frames = [], [], []
    for d in days:
        df = _fetch_day_ohlcv(d)
        if df is None:
            holidays.append(d.isoformat())
            continue
        fetched.append(d.isoformat())
        df = df.copy()
        df["date"] = pd.Timestamp(d)
        frames.append(df)

    appended = 0
    if frames:
        allnew = pd.concat(frames, ignore_index=True)
        for sym, g in allnew.groupby("symbol"):
            new = g.set_index("date")[OHLCV].astype(float)
            new.index = pd.to_datetime(new.index).tz_localize(None)
            new.index.name = "date"
            fp = cache / f"{_safe_symbol(sym)}.parquet"
            comb = pd.concat([pd.read_parquet(fp), new]) if fp.exists() else new
            comb = comb[~comb.index.duplicated(keep="last")].sort_index()
            comb.to_parquet(fp)
            appended += 1

    new_through = max([date.fromisoformat(x) for x in fetched], default=have)
    new_through = max(new_through, have)
    (cache / MARKER_NAME).write_text(new_through.isoformat())

    return {
        "have_through_before": have.isoformat(),
        "up_to": up_to.isoformat(),
        "fetched_days": fetched,
        "holiday_or_pending_days": holidays,
        "symbols_appended": appended,
        "marker": new_through.isoformat(),
    }


def reconcile_universe_history(
    refresh: bool = True,
    history_dir: str | Path = HISTORY_DIR,
    max_staleness_days: int = 30,
    up_to: date | None = None,
) -> dict:
    """Write a fresh dated constituent snapshot when the newest one is older
    than `max_staleness_days`, so the point-in-time universe keeps growing
    forward. Snapshot = the current broad listed NSE EQ universe, written in
    the schema `load_constituents_asof` consumes."""
    hist = Path(history_dir)
    up_to = up_to or _last_completed_session()
    existing = sorted(hist.glob("*.csv"))
    newest = None
    for p in reversed(existing):  # tolerate a stray non-date stem
        try:
            newest = date.fromisoformat(p.stem)
            break
        except ValueError:
            continue
    stale_days = (up_to - newest).days if newest else 10**9
    if newest and stale_days <= max_staleness_days:
        return {
            "wrote": False,
            "newest": newest.isoformat(),
            "staleness_days": stale_days,
        }

    from .universe import load_constituents

    # The main universe_history tracks the SCAN universe (Nifty Total Market),
    # not the broad EQUITY_L list: backtests test the scan universe point-in-time,
    # and the broad list drags in ETFs/tiny junk that flood the price fetch with
    # 404s. (The broad list stays the microcap screen's own concern.)
    df = load_constituents(refresh)
    out = (
        pd.DataFrame(
            {
                "company_name": df["name"],
                "industry": df["industry"].fillna("") if "industry" in df else "",
                "symbol": df["symbol"],
                "series": "EQ",
            }
        )
        .drop_duplicates("symbol")
        .sort_values("symbol")
    )
    hist.mkdir(parents=True, exist_ok=True)
    fp = hist / f"{up_to.isoformat()}.csv"
    out.to_csv(fp, index=False)
    return {
        "wrote": True,
        "path": str(fp),
        "rows": int(len(out)),
        "newest_before": newest.isoformat() if newest else None,
        "staleness_days": stale_days,
    }


def _lock_path(cfg) -> Path:
    cache_dir = ".cache"
    data = cfg.get("data") if hasattr(cfg, "get") else None
    if data is not None:
        cache_dir = data.get("cache_dir", ".cache")
    return Path(cache_dir) / LOCK_NAME


def reconcile_in_progress(cfg) -> bool:
    """True if a fresh reconcile lock is held (a crashed run's lock goes stale
    after LOCK_STALE_SEC and reports False)."""
    p = _lock_path(cfg)
    return p.exists() and (time.time() - p.stat().st_mtime) < LOCK_STALE_SEC


def reconcile_all(cfg) -> dict:
    """Run both reconcilers up to the last completed session, guarded by a
    lock marker so two scans never reconcile concurrently. Returns a summary."""
    lock = _lock_path(cfg)
    if reconcile_in_progress(cfg):
        return {"skipped": "reconcile already in progress"}
    lock.parent.mkdir(parents=True, exist_ok=True)
    # ponytail: file lock, not atomic — fine for one machine scanned intermittently.
    lock.write_text(str(time.time()))
    try:
        up_to = _last_completed_session()
        data = cfg.get("data") if hasattr(cfg, "get") else None
        max_stale = (
            int(data.get("universe_history_max_staleness_days", 30)) if data else 30
        )
        cache_root = data.get("cache_dir", ".cache") if data else ".cache"
        bhav_dir = str(Path(cache_root) / BHAV_SUBDIR)

        summary = {}
        try:
            summary["bhavcopy"] = reconcile_bhavcopy(up_to=up_to, cache_dir=bhav_dir)
        except Exception as exc:
            log.warning("bhavcopy reconcile failed", exc_info=True)
            summary["bhavcopy"] = {"error": str(exc)[:200]}
        try:
            summary["universe"] = reconcile_universe_history(
                refresh=True, max_staleness_days=max_stale, up_to=up_to
            )
        except Exception as exc:
            log.warning("universe reconcile failed", exc_info=True)
            summary["universe"] = {"error": str(exc)[:200]}
        return summary
    finally:
        try:
            lock.unlink()
        except OSError:
            pass
