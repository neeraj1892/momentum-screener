"""Sector intelligence (plan 11 step 32).

Replaces the single 63-day equal-weight sector number
(`regime.py::compute_sector_rs`, still used as the fallback below) with a
richer picture built from the NSE sectoral indices' OWN return series (not
derived by averaging constituent returns): three lookback windows,
percentile-ranked against each other, with rank CHANGE across windows
classified into the standard sector-rotation quadrant (leading / weakening
/ lagging / improving), plus per-industry-group breadth.

Two parallel rankings, deliberately not unified:

1. INDEX-based (this module's core, `build_sector_table`/
   `compute_sector_index_rs`): a small, fixed set of ~9 major NSE
   sectoral indices with a genuine price series, keyed by the flat NSE
   `industry` string already used everywhere else in the platform
   (`SECTOR_INDEX_TICKERS`) so it's a drop-in richer replacement for
   `compute_sector_rs`'s output wherever that was consumed.
2. industry_group breadth (`sector_breadth`): FinanceDatabase's finer
   `industry_group` taxonomy (fetched by `core/features.py` and
   previously discarded — the flat NSE `industry` string puts ~101 of
   500 Nifty symbols into a single "Financial Services" bucket) has no
   matching index series to fetch, so its breadth stays
   constituent-derived, just keyed finer than `compute_sector_rs` ever
   was.

Sector-index tickers below are the commonly-documented Yahoo Finance
symbols for NSE's major sectoral indices (Yahoo publishes no official
mapping table) — verified live against Yahoo Finance's chart endpoint
(each ticker's returned `shortName` cross-checked against the sector it's
meant to represent; `^CNXFINANCE` 404ed and was replaced with the
confirmed `NIFTY_FIN_SERVICE.NS`). Every fetch still degrades gracefully: a
stale/missing ticker just drops that one sector from the table, it never
crashes a scan (same convention as `data/nse_provider.py`). New network
calls per scan —
callers MUST cache them with a long TTL (`YFinanceProvider.get_index_ohlcv`
already does, at 4x the price TTL) and must not treat a fetch failure as
fatal.
"""

from __future__ import annotations

import logging

import pandas as pd

from .indicators.engine import ema

log = logging.getLogger(__name__)

# NSE `industry` string (as used throughout this codebase, e.g.
# data/nifty500_snapshot.csv's `Industry` column) -> best-effort Yahoo
# ticker for the closest major NSE sectoral index. Industries with no
# entry here have no known matching sectoral index and fall back to the
# constituent-derived `compute_sector_rs` number wherever consumed.
SECTOR_INDEX_TICKERS: dict[str, str] = {
    "financial services": "NIFTY_FIN_SERVICE.NS",  # Nifty Financial Services
    "information technology": "^CNXIT",         # Nifty IT
    "automobile and auto components": "^CNXAUTO",  # Nifty Auto
    "healthcare": "^CNXPHARMA",                  # Nifty Pharma (closest available proxy)
    "fast moving consumer goods": "^CNXFMCG",    # Nifty FMCG
    "metals & mining": "^CNXMETAL",               # Nifty Metal
    "realty": "^CNXREALTY",                       # Nifty Realty
    "media entertainment & publication": "^CNXMEDIA",  # Nifty Media
    "oil gas & consumable fuels": "^CNXENERGY",        # Nifty Energy
}

WINDOWS: tuple[int, ...] = (21, 63, 126)


def _return_pct(df: pd.DataFrame, window: int) -> float | None:
    close = df["close"]
    if len(close) <= window:
        return None
    return float(close.iloc[-1] / close.iloc[-window - 1] - 1) * 100


def fetch_sector_returns(
    fetch_fn, lookback_days: int = 400, tickers: dict[str, str] | None = None
) -> dict[str, dict[int, float]]:
    """{sector: {window: return_pct}} for every sector whose index fetched
    successfully. `fetch_fn(ticker, lookback_days) -> DataFrame` is
    injected (rather than hard-coding a provider call) so tests can stub
    it instead of hitting real yfinance."""
    tickers = tickers if tickers is not None else SECTOR_INDEX_TICKERS
    out: dict[str, dict[int, float]] = {}
    for sector, ticker in tickers.items():
        try:
            df = fetch_fn(ticker, lookback_days)
        except Exception:
            log.warning(
                "sector index fetch failed for %s (%s)", sector, ticker, exc_info=True
            )
            continue
        if df is None or df.empty:
            continue
        rets = {w: _return_pct(df, w) for w in WINDOWS}
        rets = {w: v for w, v in rets.items() if v is not None}
        if rets:
            out[sector] = rets
    return out


def percentile_rank_sectors(
    returns_by_sector: dict[str, dict[int, float]], window: int
) -> dict[str, float]:
    """% of sectors at or below each sector's return for `window` — same
    "weak" percentile-of-score convention as `scoring/scorer.py`'s IBD-
    style RS ranking."""
    vals = {s: r[window] for s, r in returns_by_sector.items() if window in r}
    if not vals:
        return {}
    all_rets = list(vals.values())
    return {
        s: round(sum(1 for v in all_rets if v <= r) / len(all_rets) * 100, 1)
        for s, r in vals.items()
    }


def classify_quadrant(pct_now: float, pct_prior: float) -> str:
    """Standard sector-rotation quadrant: leading (high rank, still
    rising), weakening (high rank, now falling), lagging (low rank, still
    falling), improving (low rank, now rising). "High" = at/above the
    50th percentile; a tie on rank-change reads as "still rising" (>=) —
    an arbitrary but documented tie-break, not a claim of precision."""
    rising = pct_now >= pct_prior
    high = pct_now >= 50
    if high and rising:
        return "leading"
    if high and not rising:
        return "weakening"
    if not high and not rising:
        return "lagging"
    return "improving"


def compute_sector_index_rs(
    fetch_fn, benchmark: pd.DataFrame, period: int, tickers: dict[str, str] | None = None
) -> dict[str, float]:
    """{industry: sector_rs_pct} sourced from REAL NSE sectoral index
    price series (not constituent averaging), for industries with a known
    index. Same sign/units as `regime.py::compute_sector_rs` (sector
    return minus benchmark return over `period` sessions, in percentage
    points) — a drop-in richer replacement wherever that function's
    output was consumed, for the industries it covers."""
    tickers = tickers if tickers is not None else SECTOR_INDEX_TICKERS
    bench_close = benchmark["close"]
    if len(bench_close) <= period:
        return {}
    bench_ret = float(bench_close.iloc[-1] / bench_close.iloc[-period - 1] - 1)

    # `period` is trading SESSIONS (it indexes bench_close by session
    # count below); `fetch_fn`'s second arg is CALENDAR days. A flat +30
    # buffer was calendar days against a session count, so a holiday-heavy
    # quarter could land short of `period` sessions returned and silently
    # return {} for every sector (plan 11 review remediation step 24d).
    # 7/5 converts sessions -> calendar days (weekends); +30 is the same
    # holiday margin `nse_provider.py::get_delivery_data` uses.
    lookback_days = int(period * 7 / 5) + 30

    out: dict[str, float] = {}
    for industry, ticker in tickers.items():
        try:
            df = fetch_fn(ticker, lookback_days)
        except Exception:
            log.warning(
                "sector index fetch failed for %s (%s)", industry, ticker, exc_info=True
            )
            continue
        if df is None or df.empty or len(df["close"]) <= period:
            continue
        sec_ret = float(df["close"].iloc[-1] / df["close"].iloc[-period - 1] - 1)
        out[industry] = round((sec_ret - bench_ret) * 100, 2)
    return out


def build_sector_table(
    fetch_fn,
    lookback_days: int = 400,
    tickers: dict[str, str] | None = None,
    windows: tuple[int, ...] = WINDOWS,
) -> list[dict]:
    """Rank + rank-change + quadrant per sector, for the dashboard sector
    table. Rank change is gauged between the SHORTEST and LONGEST
    configured window (default 21d vs 126d) — the plan's "rank change
    across windows" rotation signal.

    Deliberately does NOT merge in `sector_breadth`'s output: this table
    is keyed by the flat NSE `industry` string (`SECTOR_INDEX_TICKERS`'
    vocabulary), while breadth is keyed by the finer FinanceDatabase
    `industry_group` taxonomy — the two vocabularies don't line up by
    name, so a merge would silently mismatch far more often than it
    matched. Callers wanting both render them as two separate tables."""
    returns = fetch_sector_returns(fetch_fn, lookback_days, tickers)
    if not returns:
        return []
    short_w, long_w = min(windows), max(windows)
    # Restrict to sectors with BOTH windows before ranking (plan 11 review
    # remediation step 24d): percentile_rank_sectors ranks each sector
    # relative to whichever OTHER sectors happen to have that window's
    # data. If the short-window and long-window cohorts differ (e.g. one
    # short-history index has enough bars for the 21d window but not the
    # 126d one), adding that single sector shifts every OTHER sector's
    # percentile rank in the window it's present in -- their quadrant can
    # flip even though nothing about their own returns changed.
    both = {s: r for s, r in returns.items() if short_w in r and long_w in r}
    pct_short = percentile_rank_sectors(both, short_w)
    pct_long = percentile_rank_sectors(both, long_w)

    rows = []
    for sector in sorted(both):
        now = pct_short.get(sector, pct_long[sector])
        prior = pct_long[sector]
        rows.append(
            {
                "sector": sector,
                "returns_pct": returns[sector],
                "percentile_short": now,
                "percentile_long": prior,
                "rank_change": round(now - prior, 1),
                "quadrant": classify_quadrant(now, prior),
            }
        )
    rows.sort(key=lambda r: -r["percentile_short"])
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    return rows


def sector_breadth(
    histories: dict[str, pd.DataFrame], industry_groups: dict[str, str]
) -> dict[str, dict]:
    """% of each industry_group's constituents above their 200-EMA and
    within 10% of their 52-week high — keyed by the FINER FinanceDatabase
    `industry_group` taxonomy (`core/features.py` fetches it and
    previously discarded it entirely; this is its first consumer)."""
    groups: dict[str, list[str]] = {}
    for sym, grp in industry_groups.items():
        if grp:
            groups.setdefault(grp, []).append(sym)

    out: dict[str, dict] = {}
    for grp, syms in groups.items():
        above_ema = near_high = total = 0
        for sym in syms:
            df = histories.get(sym)
            if df is None or len(df) < 200:
                continue
            total += 1
            close = float(df["close"].iloc[-1])
            if close > float(ema(df["close"], 200).iloc[-1]):
                above_ema += 1
            highs = df["high"]
            high_52w = (
                float(highs.iloc[-253:-1].max()) if len(highs) > 253 else float(highs.max())
            )
            if high_52w and close >= high_52w * 0.9:
                near_high += 1
        if total:
            out[grp] = {
                "pct_above_200ema": round(above_ema / total * 100, 1),
                "pct_near_52w_high": round(near_high / total * 100, 1),
                "n": total,
            }
    return out
