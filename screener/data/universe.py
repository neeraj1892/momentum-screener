"""Universe construction: Nifty Total Market (~750) constituents + tradability filters.

Constituents come from NSE's official archive CSV, with a bundled snapshot
as fallback. Tradability filters (price floor, liquidity floor, circuit
history) are applied later against actual price data in the pipeline.
"""

from __future__ import annotations

import io
import logging
from pathlib import Path

import pandas as pd

log = logging.getLogger(__name__)

NSE_UNIVERSE_URL = (
    "https://archives.nseindia.com/content/indices/ind_niftytotalmarket_list.csv"
)
SNAPSHOT_PATH = (
    Path(__file__).resolve().parent.parent.parent
    / "data"
    / "niftytotalmarket_snapshot.csv"
)

# Plan 12 Phase 1: NSE's own Microcap 250 list, live-verified 2026-08-06
# (first-try URL, no fallback variant needed). Now a subset of
# NSE_UNIVERSE_URL's Nifty Total Market list (verified by set-diff: all 252
# fetched symbols were already present in data/niftytotalmarket_snapshot.csv)
# — see screener/microcap/engine.py for the membership-first cap-tier use.
NSE_MICROCAP250_URL = (
    "https://archives.nseindia.com/content/indices/ind_niftymicrocap250_list.csv"
)
MICROCAP_SNAPSHOT_PATH = (
    Path(__file__).resolve().parent.parent.parent / "data" / "microcap250_snapshot.csv"
)


# Broad current NSE listed EQ universe — the security master (~2400 EQ
# symbols), the candidate pool for a GENUINE micro-cap screen (the Nifty
# Microcap 250 turned out to be all small-caps by real market cap). No
# industry column here (the master doesn't carry one); it's filled downstream
# as None, and cap tier is decided by real market cap, not index membership.
NSE_EQUITY_MASTER_URL = "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv"
EQUITY_MASTER_SNAPSHOT_PATH = Path(__file__).resolve().parent / "equity_l_snapshot.csv"


def load_broad_listed_universe(refresh: bool = True) -> pd.DataFrame:
    """Return DataFrame[symbol, name, industry] of the full current NSE
    listed EQ universe from NSE's security master (~2400 rows), bundled
    snapshot fallback. `industry` is None (the master carries none) — the
    micro-cap screen classifies by real market cap, not sector, so this is
    left blank rather than fabricated."""
    df = None
    if refresh:
        try:
            import requests

            resp = requests.get(
                NSE_EQUITY_MASTER_URL, timeout=20, headers={"User-Agent": "Mozilla/5.0"}
            )
            resp.raise_for_status()
            df = pd.read_csv(io.StringIO(resp.text))
            log.info("Fetched %d listed EQ symbols from NSE master", len(df))
        except Exception as exc:
            log.warning("NSE equity master fetch failed (%s); using snapshot", exc)
    if df is None:
        df = pd.read_csv(EQUITY_MASTER_SNAPSHOT_PATH)

    df.columns = [c.strip().lower().replace(" ", "_") for c in df.columns]
    df = df.rename(columns={"name_of_company": "name"})
    df = df[df["series"].str.strip() == "EQ"]
    df = df[~df["symbol"].str.upper().str.startswith("DUMMY")]
    df = df[df["isin_number"].str.startswith("INE", na=False)]
    result = df[["symbol", "name"]].reset_index(drop=True)
    result["industry"] = None
    return result


def _enrich_with_financedatabase(df: pd.DataFrame) -> None:
    """Add `sector`/`industry_group` columns in place from FinanceDatabase's
    3-tier equity taxonomy, keyed by the same `{symbol}.NS` convention used
    for NSE symbols elsewhere (see yfinance_provider.py).

    FinanceDatabase's Equities() load is a network fetch (bz2 CSV from
    GitHub raw, not bundled with the pip package), so this is best-effort:
    any failure (no network, package missing, symbol not covered) leaves
    both columns as None/NaN and never blocks the scan.
    """
    try:
        import financedatabase as fd

        fd_equities = fd.Equities().select(country="India")
    except Exception as exc:
        log.warning(
            "FinanceDatabase enrichment unavailable (%s); "
            "sector/industry_group left blank",
            exc,
        )
        return
    ns_symbols = df["symbol"] + ".NS"
    df["sector"] = ns_symbols.map(fd_equities["sector"]).values
    df["industry_group"] = ns_symbols.map(fd_equities["industry_group"]).values


def load_constituents(refresh: bool = True) -> pd.DataFrame:
    """Return DataFrame[symbol, name, industry, sector, industry_group] of
    the Nifty Total Market (~750).

    Excludes non-EQ series and NSE 'dummy' placeholder entries. ETFs are
    not index constituents, so no separate ETF filter is needed here.

    `sector`/`industry_group` are FinanceDatabase's richer 3-tier taxonomy,
    added as optional enrichment columns alongside the existing flat
    `industry` string (unchanged, still the field fundamentals/regime/
    recoanalyzer consumers key off). Enrichment is attempted only when
    refresh=True (live mode) — same as offline/test runs already skip the
    live NSE fetch — and any failure leaves both columns null rather than
    raising.
    """
    df = None
    if refresh:
        try:
            import requests

            resp = requests.get(
                NSE_UNIVERSE_URL, timeout=15, headers={"User-Agent": "Mozilla/5.0"}
            )
            resp.raise_for_status()
            df = pd.read_csv(io.StringIO(resp.text))
            log.info("Fetched %d universe constituents from NSE", len(df))
        except Exception as exc:
            log.warning("NSE constituent fetch failed (%s); using snapshot", exc)
    if df is None:
        df = pd.read_csv(SNAPSHOT_PATH)

    df.columns = [c.strip().lower().replace(" ", "_") for c in df.columns]
    df = df.rename(columns={"company_name": "name"})
    df = df[df["series"].str.strip() == "EQ"]
    df = df[~df["symbol"].str.upper().str.startswith("DUMMY")]
    df = df[df["isin_code"].str.startswith("INE", na=False)]
    result = df[["symbol", "name", "industry"]].reset_index(drop=True)
    result["sector"] = None
    result["industry_group"] = None
    if refresh:
        _enrich_with_financedatabase(result)
    return result


def load_microcap_constituents(refresh: bool = True) -> pd.DataFrame:
    """Return DataFrame[symbol, name, industry, sector, industry_group] of
    the NSE Nifty Microcap 250 — plan 12 Phase 1's membership-first cap-tier
    basis. Same shape and filters as `load_constituents` (EQ series only,
    no DUMMY placeholders, ISIN starts with INE), just a different NSE
    index list and a separate bundled snapshot fallback.

    Do NOT derive this list by diffing `data/nifty500_snapshot.csv` against
    the Total Market snapshot — that file is orphaned (no code reads it) and
    would drift silently at the next NSE rebalance.
    """
    df = None
    if refresh:
        try:
            import requests

            resp = requests.get(
                NSE_MICROCAP250_URL, timeout=15, headers={"User-Agent": "Mozilla/5.0"}
            )
            resp.raise_for_status()
            df = pd.read_csv(io.StringIO(resp.text))
            log.info("Fetched %d microcap constituents from NSE", len(df))
        except Exception as exc:
            log.warning(
                "NSE microcap constituent fetch failed (%s); using snapshot", exc
            )
    if df is None:
        df = pd.read_csv(MICROCAP_SNAPSHOT_PATH)

    df.columns = [c.strip().lower().replace(" ", "_") for c in df.columns]
    df = df.rename(columns={"company_name": "name"})
    df = df[df["series"].str.strip() == "EQ"]
    df = df[~df["symbol"].str.upper().str.startswith("DUMMY")]
    df = df[df["isin_code"].str.startswith("INE", na=False)]
    result = df[["symbol", "name", "industry"]].reset_index(drop=True)
    result["sector"] = None
    result["industry_group"] = None
    if refresh:
        _enrich_with_financedatabase(result)
    return result


HISTORY_DIR = SNAPSHOT_PATH.parent / "universe_history"


def load_constituents_asof(date: str, refresh: bool = False):
    """Point-in-time constituents if dated lists exist.

    Drop NSE constituent CSVs named YYYY-MM-DD.csv into
    data/universe_history/ and this returns the latest list dated on or
    before `date`. Without them it falls back to the current list and
    flags survivorship bias so downstream reports can warn honestly.

    Returns (DataFrame[symbol, name, industry], survivorship_biased: bool).
    """
    if HISTORY_DIR.exists():
        dated = sorted(p for p in HISTORY_DIR.glob("*.csv") if p.stem <= str(date)[:10])
        if dated:
            df = pd.read_csv(dated[-1])
            df.columns = [c.strip().lower().replace(" ", "_") for c in df.columns]
            df = df.rename(columns={"company_name": "name"})
            if "series" in df.columns:
                df = df[df["series"].str.strip() == "EQ"]
            df = df[~df["symbol"].str.upper().str.startswith("DUMMY")]
            return df[["symbol", "name", "industry"]].reset_index(drop=True), False
    return load_constituents(refresh), True


def passes_tradability(
    ohlcv: pd.DataFrame, min_price: float, min_adtv_crore: float, max_circuit_days: int
) -> tuple[bool, str]:
    """Deterministic tradability screen applied to a price history frame.

    Returns (passed, reason_if_failed).
    """
    if len(ohlcv) < 260:
        return False, "insufficient history (<260 sessions)"
    close = ohlcv["close"]
    price = float(close.iloc[-1])
    if price < min_price:
        return False, f"price {price:.1f} below floor {min_price:.0f}"

    adtv = float((close * ohlcv["volume"]).tail(20).mean())  # rupees
    if adtv < min_adtv_crore * 1e7:
        return False, f"ADTV Rs {adtv/1e7:.1f} Cr below {min_adtv_crore:.0f} Cr"

    # Abnormal circuit history proxy: near-circuit absolute daily moves.
    daily = close.pct_change().abs().tail(120)
    circuit_days = int((daily >= 0.095).sum())
    if circuit_days > max_circuit_days:
        return False, f"{circuit_days} near-circuit days in last 120 sessions"
    return True, ""
