"""Market data provider abstraction.

Business logic depends only on this interface, so Yahoo Finance can be
swapped for Kite Connect / Upstox / NSE APIs without touching the engines.

Contract:
- get_ohlcv returns a DataFrame indexed by date with columns
  open, high, low, close, volume (floats, adjusted for splits/bonuses).
- get_fundamentals returns a flat dict of best-effort fields; missing
  fields are simply absent (engines treat them as neutral).
"""

from __future__ import annotations

from abc import ABC, abstractmethod

import pandas as pd

OHLCV_COLUMNS = ["open", "high", "low", "close", "volume"]


class MarketDataProvider(ABC):
    name: str = "base"
    #: Capabilities this provider supplies. Standard capability names:
    #:   eod_prices, intraday_prices, fundamentals_basic, fundamentals_detailed,
    #:   delivery_data, fii_dii_flows, order_book, options_chain, live_quotes,
    #:   market_breadth_official
    capabilities: frozenset = frozenset({"eod_prices"})

    @abstractmethod
    def get_ohlcv(self, symbol: str, lookback_days: int) -> pd.DataFrame:
        """Daily adjusted OHLCV for an NSE symbol (e.g. 'RELIANCE')."""

    @abstractmethod
    def get_benchmark_ohlcv(self, lookback_days: int) -> pd.DataFrame:
        """Daily OHLCV for the benchmark index (Nifty 50)."""

    @abstractmethod
    def get_fundamentals(self, symbol: str) -> dict:
        """Best-effort fundamental snapshot for an NSE symbol."""

    # -- optional / capability-gated -------------------------------------

    def get_quarterly_financials(self, symbol: str) -> dict | None:
        """Quarterly revenue/net-income lines, if the provider has them.

        Optional capability (`fundamentals_detailed`); providers that don't
        implement this are unaffected — the default returns None so callers
        must treat it as absent, not an error.
        """
        return None

    def get_concall_text(self, symbol: str) -> str | None:
        """Latest earnings-call transcript text.

        NOT IMPLEMENTED by any provider today. Requires a provider that
        scrapes NSE/BSE announcement PDFs (anti-bot, brittle) or a paid
        aggregator (Trendlyne/Tijori) declaring a `concall_transcripts`
        capability, plus an LLM summarization step. Scaffold only — no
        network calls, no parsing, no new dependency.
        """
        return None

    def get_annual_report_text(self, symbol: str) -> str | None:
        """Latest annual report text (or its MD&A section).

        NOT IMPLEMENTED by any provider today. Requires the same NSE/BSE
        PDF-scraping provider or paid-aggregator path as `get_concall_text`,
        plus a PDF-parsing dependency and an LLM summarization step.
        Scaffold only — no network calls, no parsing, no new dependency.
        """
        return None

    def get_delivery_data(self, symbol: str) -> dict | None:
        """Latest delivery-percentage data for an NSE symbol, if available.

        Optional capability (`delivery_data`); providers that don't
        implement this are unaffected — the default returns None so callers
        must treat it as absent, not an error.
        """
        return None

    def get_fii_dii_flows(self) -> dict | None:
        """Latest market-wide FII/DII net trading activity, if available.

        Optional capability (`fii_dii_flows`); market-wide, not per-symbol.
        Providers that don't implement this are unaffected — the default
        returns None so callers must treat it as absent, not an error.
        """
        return None


def normalize_ohlcv(df: pd.DataFrame) -> pd.DataFrame:
    """Normalize any provider frame to the canonical schema."""
    out = df.copy()
    out.columns = [str(c).lower().replace(" ", "_") for c in out.columns]
    missing = [c for c in OHLCV_COLUMNS if c not in out.columns]
    if missing:
        raise ValueError(f"OHLCV frame missing columns: {missing}")
    out = out[OHLCV_COLUMNS].astype(float)
    out.index = pd.to_datetime(out.index).tz_localize(None)
    out = out[~out.index.duplicated(keep="last")].sort_index()
    out = out.dropna(subset=["close"])
    return out
