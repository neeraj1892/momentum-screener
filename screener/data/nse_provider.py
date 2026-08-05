"""NSE (nselib) implementation of MarketDataProvider — secondary provider.

Supplies delivery_data and fii_dii_flows only. It is never the primary
provider (yfinance stays primary for prices/fundamentals), so get_ohlcv /
get_benchmark_ohlcv / get_fundamentals are unreachable stubs.

nselib scrapes NSE's own endpoints directly and has shown fragility in
practice (malformed rows crash a bare call). Every nselib call here is
wrapped in try/except: a broken fetch logs a warning and returns None,
it must never crash a scan.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

from .provider import MarketDataProvider

log = logging.getLogger(__name__)


class NSEProvider(MarketDataProvider):
    name = "nse"
    capabilities = frozenset({"delivery_data", "fii_dii_flows", "earnings_calendar"})

    def __init__(self, cache_dir: str | Path = ".cache", cache_ttl_hours: float = 12):
        self.cache_dir = Path(cache_dir)
        (self.cache_dir / "delivery").mkdir(parents=True, exist_ok=True)
        (self.cache_dir / "fii_dii").mkdir(parents=True, exist_ok=True)
        (self.cache_dir / "earnings").mkdir(parents=True, exist_ok=True)
        self.cache_ttl = timedelta(hours=cache_ttl_hours)

    # -- unimplemented (never called: NSEProvider is never primary) --------

    def get_ohlcv(self, symbol: str, lookback_days: int):
        raise NotImplementedError(
            "NSEProvider is a secondary provider; it does not supply eod_prices"
        )

    def get_benchmark_ohlcv(self, lookback_days: int):
        raise NotImplementedError(
            "NSEProvider is a secondary provider; it does not supply eod_prices"
        )

    def get_fundamentals(self, symbol: str) -> dict:
        raise NotImplementedError(
            "NSEProvider is a secondary provider; it does not supply fundamentals"
        )

    # -- delivery data -------------------------------------------------------

    def get_delivery_data(self, symbol: str) -> dict | None:
        """Latest day's delivery % plus a 5-session/20-session TREND
        (plan 11 step 34 — replaces the single-day-only reading). Fetches
        a ~30-calendar-day window (comfortably >= 20 trading sessions)
        instead of the prior 10-day window."""
        cache_file = self.cache_dir / "delivery" / f"{_safe(symbol)}.json"
        if _fresh(cache_file, self.cache_ttl):
            return json.loads(cache_file.read_text())

        try:
            from nselib import capital_market

            to_date = datetime.now()
            from_date = to_date - timedelta(days=30)
            df = capital_market.deliverable_position_data(
                symbol=symbol,
                from_date=from_date.strftime("%d-%m-%Y"),
                to_date=to_date.strftime("%d-%m-%Y"),
            )
        except Exception:
            log.warning(
                "nselib delivery data fetch failed for %s", symbol, exc_info=True
            )
            return None
        if df is None or df.empty:
            return None

        try:
            df = df.copy()
            df["_date"] = pd.to_datetime(df["Date"], format="%d-%b-%Y")
            df = df.sort_values("_date")
            pct_series = df["%DlyQttoTradedQty"].astype(float)
            latest = df.iloc[-1]
            out = {
                "date": latest["_date"].date().isoformat(),
                "pct": float(latest["%DlyQttoTradedQty"]),
                "traded_qty": _to_float(latest["TradedQty"]),
                "deliverable_qty": _to_float(latest["DeliverableQty"]),
                **_delivery_trend(pct_series),
            }
        except Exception:
            log.warning(
                "nselib delivery data parse failed for %s", symbol, exc_info=True
            )
            return None

        cache_file.write_text(json.dumps(out))
        return out

    # -- FII/DII flows (market-wide) -----------------------------------------

    def get_fii_dii_flows(self) -> dict | None:
        cache_file = self.cache_dir / "fii_dii" / "latest.json"
        if _fresh(cache_file, self.cache_ttl):
            return json.loads(cache_file.read_text())

        try:
            from nselib.capital_market.capital_market_data import (
                fii_dii_trading_activity,
            )

            df = fii_dii_trading_activity()
        except Exception:
            log.warning("nselib fii/dii flows fetch failed", exc_info=True)
            return None
        if df is None or df.empty:
            return None

        try:
            latest_date = df["date"].iloc[-1]
            rows = df[df["date"] == latest_date]
            out = {"date": latest_date}
            for _, row in rows.iterrows():
                key = "fii" if row["category"].upper().startswith("FII") else "dii"
                out[key] = {
                    "buy": _to_float(row["buyValue"]),
                    "sell": _to_float(row["sellValue"]),
                    "net": _to_float(row["netValue"]),
                }
        except Exception:
            log.warning("nselib fii/dii flows parse failed", exc_info=True)
            return None

        cache_file.write_text(json.dumps(out))
        return out

    # -- earnings calendar ----------------------------------------------------

    def get_earnings_calendar(self) -> list[dict] | None:
        """Results dates from NSE's event-calendar endpoint (plan 11 step
        33) — same accepted fragility class as delivery_data/fii_dii_flows
        above: anti-bot, brittle, degrade-gracefully. Cached for a full
        day (calendars move slowly and this is a market-wide, not
        per-symbol, fetch). Returns [{"symbol":, "date": "YYYY-MM-DD"},
        ...] filtered to results-purpose events, or None on any failure —
        callers must treat that as "couldn't fetch", never crash."""
        cache_file = self.cache_dir / "earnings" / "calendar.json"
        if _fresh(cache_file, timedelta(hours=24)):
            return json.loads(cache_file.read_text())

        try:
            from nselib import capital_market

            df = capital_market.event_calendar_for_equity(period="1M")
        except Exception:
            log.warning("nselib earnings-calendar fetch failed", exc_info=True)
            return None
        if df is None or df.empty:
            return None

        try:
            cols = {c.lower(): c for c in df.columns}
            symbol_col = cols.get("symbol")
            date_col = next(
                (cols[c] for c in cols if "date" in c), None
            )
            purpose_col = next(
                (cols[c] for c in cols if "purpose" in c), None
            )
            if not symbol_col or not date_col:
                return None
            out = []
            for _, row in df.iterrows():
                purpose = str(row.get(purpose_col, "")) if purpose_col else ""
                if purpose_col and not any(
                    n in purpose.lower() for n in ("financial result", "result")
                ):
                    continue
                sym = str(row.get(symbol_col, "")).strip().upper()
                date = _parse_nse_date(str(row.get(date_col, "")))
                if sym and date:
                    out.append({"symbol": sym, "date": date})
        except Exception:
            log.warning("nselib earnings-calendar parse failed", exc_info=True)
            return None

        cache_file.write_text(json.dumps(out))
        return out


def _parse_nse_date(raw: str) -> str | None:
    """NSE's event-calendar date format has been observed to vary
    ('17-Mar-2026', '17-03-2026', ISO); try the common candidates
    defensively (same best-effort spirit as `_FUNDAMENTAL_FIELDS`
    elsewhere) rather than assuming one fixed format."""
    raw = (raw or "").strip()
    if not raw:
        return None
    for fmt in ("%d-%b-%Y", "%d-%m-%Y", "%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(raw, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _delivery_trend(pct_series: pd.Series) -> dict:
    """5-session/20-session average delivery % + a rising/falling/flat
    classification (plan 11 step 34) from a chronologically-sorted daily
    delivery-% series. Falls back gracefully (fewer sessions available
    than the window asks for -> average over however many exist; a
    single session -> "flat", not a fabricated trend)."""
    avg_5d = float(pct_series.tail(5).mean())
    avg_20d = float(pct_series.tail(20).mean())
    if len(pct_series) < 2:
        trend = "flat"
    else:
        # A tie-break threshold, not a significance test — 2 points of
        # delivery-% is small relative to typical day-to-day noise.
        diff = avg_5d - avg_20d
        trend = "flat" if abs(diff) < 2.0 else ("rising" if diff > 0 else "falling")
    return {
        "avg_5d_pct": round(avg_5d, 1),
        "avg_20d_pct": round(avg_20d, 1),
        "trend": trend,
    }


def _to_float(val) -> float:
    """Parse nselib's comma-formatted numeric strings (e.g. '86,24,996')."""
    return float(str(val).replace(",", ""))


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", name)


def _fresh(path: Path, ttl: timedelta) -> bool:
    if not path.exists():
        return False
    age = datetime.now() - datetime.fromtimestamp(path.stat().st_mtime)
    return age < ttl
