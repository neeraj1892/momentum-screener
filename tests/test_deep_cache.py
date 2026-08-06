"""Plan 14 — shared deep-history cache.

`_ohlcv` now keys the cache on ticker+as_of only (no lookback_days), always
fetches at least `deep_lookback_days` deep on a miss/too-shallow cache, and
slices the requested last-N-day window off that one shared frame. These
tests pin the contract: same window as a direct N-day fetch would have
produced, one network call serving every depth, and a refetch only when a
caller asks deeper than what's cached.
"""

import sys

import pandas as pd

from screener.data.yfinance_provider import YFinanceProvider
from tests.conftest import make_uptrend


def _fake_yf(source: pd.DataFrame, calls: list):
    """Stands in for `yfinance` — `download` honours `start` like the real
    thing (truncates to it), so a too-shallow cache genuinely can't answer a
    deeper request and a fresh fetch genuinely can't return more than asked."""

    class _FakeYF:
        @staticmethod
        def download(ticker, start=None, **kwargs):
            calls.append(ticker)
            df = source.rename(columns={c: c.capitalize() for c in source.columns})
            if start:
                df = df.loc[pd.Timestamp(start) :]
            return df

    return _FakeYF


def _patch(monkeypatch, source, calls):
    monkeypatch.setitem(sys.modules, "yfinance", _fake_yf(source, calls))


def test_short_window_is_byte_identical_to_a_slice_of_the_deep_fetch(
    tmp_path, monkeypatch
):
    import screener.data.yfinance_provider as mod

    monkeypatch.setattr(mod, "_last_completed_session", lambda *_a, **_k: "2026-07-31")
    source = make_uptrend(days=4000, seed=3)  # ~15y of business days
    calls: list = []
    _patch(monkeypatch, source, calls)

    p = YFinanceProvider(cache_dir=tmp_path, deep_lookback_days=4200)
    short = p._ohlcv("RELIANCE.NS", 400)
    deep = p._ohlcv("RELIANCE.NS", 4050)

    as_of = pd.Timestamp("2026-07-31")
    assert short.index[-1] == as_of
    assert deep.index[-1] == as_of
    want_start = as_of - pd.Timedelta(days=400)
    assert short.equals(deep.loc[want_start:])


def test_deep_fetch_happens_once_and_serves_every_shallower_request(
    tmp_path, monkeypatch
):
    import screener.data.yfinance_provider as mod

    monkeypatch.setattr(mod, "_last_completed_session", lambda *_a, **_k: "2026-07-31")
    source = make_uptrend(days=4000, seed=3)
    calls: list = []
    _patch(monkeypatch, source, calls)

    p = YFinanceProvider(cache_dir=tmp_path, deep_lookback_days=4200)
    p.get_ohlcv("RELIANCE", 400)
    p.get_ohlcv("RELIANCE", 4050)

    assert len(calls) == 1


def test_over_deep_request_triggers_a_refetch(tmp_path, monkeypatch):
    import screener.data.yfinance_provider as mod

    monkeypatch.setattr(mod, "_last_completed_session", lambda *_a, **_k: "2026-07-31")
    source = make_uptrend(days=4000, seed=3)  # spans well past deep+500
    calls: list = []
    _patch(monkeypatch, source, calls)

    p = YFinanceProvider(cache_dir=tmp_path, deep_lookback_days=4200)
    p.get_ohlcv("RELIANCE", 400)
    p.get_ohlcv("RELIANCE", p.deep_lookback_days + 500)

    assert len(calls) == 2
