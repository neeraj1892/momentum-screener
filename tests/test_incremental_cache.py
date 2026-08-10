"""Incremental cache — extend the prior day's frame instead of re-downloading
deep history every session.

`_ohlcv` first tries to reuse the newest date-keyed cache for a ticker and
fetch only the sessions since its last bar. The one hazard is corporate
actions: `auto_adjust=True` restates all history on a split/dividend, so a
blind append would splice two price scales. These tests pin both halves of the
contract — a normal day appends with one shallow fetch, and a rescale is caught
via the overlap check and forces a full refetch.
"""

import sys

import pandas as pd

from screener.data.yfinance_provider import YFinanceProvider
from tests.conftest import make_uptrend


def _fake_yf(source: pd.DataFrame, calls: list):
    """Stands in for `yfinance`, recording (ticker, start) and honouring
    `start` so an incremental fetch genuinely returns only the tail."""

    class _FakeYF:
        @staticmethod
        def download(ticker, start=None, **kwargs):
            calls.append((ticker, start))
            df = source.rename(columns={c: c.capitalize() for c in source.columns})
            if start:
                df = df.loc[pd.Timestamp(start) :]
            return df

    return _FakeYF


def _patch(monkeypatch, source, calls):
    monkeypatch.setitem(sys.modules, "yfinance", _fake_yf(source, calls))


def test_next_day_extends_with_one_shallow_fetch(tmp_path, monkeypatch):
    import screener.data.yfinance_provider as mod

    source = make_uptrend(days=1200, seed=3)  # index ends 2026-07-31
    calls: list = []
    _patch(monkeypatch, source, calls)
    p = YFinanceProvider(cache_dir=tmp_path, deep_lookback_days=800)

    # day 1: deep fetch, writes the prior-day cache
    monkeypatch.setattr(mod, "_last_completed_session", lambda *_a, **_k: "2026-07-29")
    p.get_ohlcv("RELIANCE", 400)
    deep_start = calls[-1][1]

    # day 2: must reuse day-1 cache and fetch only the gap
    calls.clear()
    monkeypatch.setattr(mod, "_last_completed_session", lambda *_a, **_k: "2026-07-31")
    out = p.get_ohlcv("RELIANCE", 400)

    assert len(calls) == 1  # one incremental fetch, no deep re-download
    # the gap fetch starts near the prior last bar, not ~800 days deep
    assert calls[0][1] > deep_start
    assert pd.Timestamp(calls[0][1]) >= pd.Timestamp("2026-07-29") - pd.Timedelta(
        days=8
    )
    assert out.index[-1] == pd.Timestamp("2026-07-31")
    # extended frame carries the new sessions and matches the source close
    assert out["close"].iloc[-1] == source["close"].loc["2026-07-31"]


def test_split_rescale_forces_full_refetch(tmp_path, monkeypatch):
    import screener.data.yfinance_provider as mod

    source = make_uptrend(days=1200, seed=3)
    calls: list = []
    _patch(monkeypatch, source, calls)
    p = YFinanceProvider(cache_dir=tmp_path, deep_lookback_days=800)

    monkeypatch.setattr(mod, "_last_completed_session", lambda *_a, **_k: "2026-07-29")
    p.get_ohlcv("RELIANCE", 400)

    # a 2:1 split restates ALL history to half price
    split = source.copy()
    for c in ("open", "high", "low", "close"):
        split[c] = split[c] / 2
    calls.clear()
    _patch(monkeypatch, split, calls)
    monkeypatch.setattr(mod, "_last_completed_session", lambda *_a, **_k: "2026-07-31")
    out = p.get_ohlcv("RELIANCE", 400)

    # overlap mismatch -> incremental bails, full refetch happens (2 calls)
    assert len(calls) == 2
    # returned frame is on the post-split scale end-to-end, not spliced
    assert out["close"].iloc[-1] == split["close"].loc["2026-07-31"]
    assert (out["close"] == source["close"].loc[out.index] / 2).all()
