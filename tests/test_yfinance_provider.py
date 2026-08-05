from datetime import timedelta
from pathlib import Path

import pandas as pd

from screener.data.yfinance_provider import YFinanceProvider, _read_cache, _write_cache


def test_read_cache_returns_none_for_corrupt_parquet(tmp_path):
    stem = tmp_path / "RAINBOW"
    stem.with_suffix(".parquet").write_bytes(b"")  # simulates an interrupted write
    assert _read_cache(stem, timedelta(hours=12)) is None


def test_read_cache_roundtrip(tmp_path):
    stem = tmp_path / "RELIANCE"
    df = pd.DataFrame(
        {"open": [1.0], "high": [2.0], "low": [0.5], "close": [1.5], "volume": [100]}
    )
    _write_cache(df, stem)
    out = _read_cache(stem, timedelta(hours=12))
    assert out is not None
    pd.testing.assert_frame_equal(out, df)


class _FakeTicker:
    """Stands in for `yfinance.Ticker` — plan 11 step 30's three newly-
    wired statements (quarterly_balance_sheet, quarterly_cashflow, annual
    cashflow) follow the identical shape/caching as the pre-existing
    `quarterly_financials`, so these tests mirror that method's contract
    rather than hitting the network."""

    def __init__(self, qbs=None, qcf=None, cf=None):
        self.quarterly_balance_sheet = qbs
        self.quarterly_cashflow = qcf
        self.cashflow = cf


def _statement_df(row: str, values: dict[str, float]) -> pd.DataFrame:
    return pd.DataFrame(
        {pd.Timestamp(d): [v] for d, v in values.items()}, index=[row]
    )


def test_get_quarterly_balance_sheet_shapes_and_caches(tmp_path, monkeypatch):
    df = _statement_df(
        "Stockholders Equity", {"2026-06-30": 500.0, "2026-03-31": 480.0}
    )
    monkeypatch.setattr("yfinance.Ticker", lambda *_a, **_k: _FakeTicker(qbs=df))
    p = YFinanceProvider(cache_dir=tmp_path)
    out = p.get_quarterly_balance_sheet("TESTSYM")
    assert out["Stockholders Equity"]["2026-06-30"] == 500.0
    assert out["Stockholders Equity"]["2026-03-31"] == 480.0

    # Second call must hit the cache, not a (now-broken) provider.
    def _boom(*_a, **_k):
        raise RuntimeError("should not be called — cache should have served this")

    monkeypatch.setattr("yfinance.Ticker", _boom)
    assert p.get_quarterly_balance_sheet("TESTSYM") == out


def test_get_quarterly_cashflow_shapes(tmp_path, monkeypatch):
    df = _statement_df("Operating Cash Flow", {"2026-06-30": 120.0})
    monkeypatch.setattr("yfinance.Ticker", lambda *_a, **_k: _FakeTicker(qcf=df))
    p = YFinanceProvider(cache_dir=tmp_path)
    out = p.get_quarterly_cashflow("TESTSYM")
    assert out["Operating Cash Flow"]["2026-06-30"] == 120.0


def test_get_cashflow_annual_shapes(tmp_path, monkeypatch):
    df = _statement_df("Operating Cash Flow", {"2026-03-31": 400.0})
    monkeypatch.setattr("yfinance.Ticker", lambda *_a, **_k: _FakeTicker(cf=df))
    p = YFinanceProvider(cache_dir=tmp_path)
    out = p.get_cashflow("TESTSYM")
    assert out["Operating Cash Flow"]["2026-03-31"] == 400.0


def test_new_statement_fetches_degrade_gracefully_on_exception(tmp_path, monkeypatch):
    def _boom(*_a, **_k):
        raise RuntimeError("network down")

    monkeypatch.setattr("yfinance.Ticker", _boom)
    p = YFinanceProvider(cache_dir=tmp_path)
    assert p.get_quarterly_balance_sheet("TESTSYM") is None
    assert p.get_quarterly_cashflow("TESTSYM") is None
    assert p.get_cashflow("TESTSYM") is None
