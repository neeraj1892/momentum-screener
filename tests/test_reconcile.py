"""Self-maintaining historical stores (reconcile.py).

No network: the single daily fetch entry point (`_fetch_day_ohlcv`) and the
universe fetch (`load_broad_listed_universe`) are monkeypatched. We assert the
three pieces of real logic — bhavcopy appends only missing days given a marker,
is idempotent on re-run, and universe history writes a new snapshot only when
stale.
"""

from __future__ import annotations

from datetime import date

import pandas as pd

from screener.data import reconcile

# Mon..Wed of a fixed week — all weekdays, no calendar dependence.
D0 = date(2026, 1, 5)  # already stored (marker anchor)
D1 = date(2026, 1, 6)
D2 = date(2026, 1, 7)


def _day_frame(sym_close):
    """Normalized-OHLCV frame as _fetch_day_ohlcv returns it (no date col)."""
    rows = [
        {"symbol": s, "open": c, "high": c, "low": c, "close": c, "volume": 1000}
        for s, c in sym_close.items()
    ]
    return pd.DataFrame(rows)


def _seed_symbol(cache, sym, thru=D0):
    idx = pd.DatetimeIndex([pd.Timestamp(thru)], name="date")
    df = pd.DataFrame(
        {
            "open": [10.0],
            "high": [10.0],
            "low": [10.0],
            "close": [10.0],
            "volume": [500.0],
        },
        index=idx,
    )
    df.to_parquet(cache / f"{sym}.parquet")


def test_appends_only_missing_days(tmp_path, monkeypatch):
    cache = tmp_path / "bhavcopy_ohlcv"
    cache.mkdir()
    _seed_symbol(cache, "AAA")
    (cache / reconcile.MARKER_NAME).write_text(D0.isoformat())

    got = {D1: _day_frame({"AAA": 11.0}), D2: _day_frame({"AAA": 12.0})}
    monkeypatch.setattr(reconcile, "_fetch_day_ohlcv", lambda d: got.get(d))

    stats = reconcile.reconcile_bhavcopy(up_to=D2, cache_dir=str(cache))

    assert stats["fetched_days"] == [D1.isoformat(), D2.isoformat()]
    assert stats["marker"] == D2.isoformat()
    df = pd.read_parquet(cache / "AAA.parquet")
    assert [d.date() for d in df.index] == [D0, D1, D2]
    assert df.loc[pd.Timestamp(D2), "close"] == 12.0


def test_idempotent_on_rerun(tmp_path, monkeypatch):
    cache = tmp_path / "bhavcopy_ohlcv"
    cache.mkdir()
    _seed_symbol(cache, "AAA")
    (cache / reconcile.MARKER_NAME).write_text(D0.isoformat())

    got = {D1: _day_frame({"AAA": 11.0}), D2: _day_frame({"AAA": 12.0})}
    monkeypatch.setattr(reconcile, "_fetch_day_ohlcv", lambda d: got.get(d))

    reconcile.reconcile_bhavcopy(up_to=D2, cache_dir=str(cache))

    calls = []
    monkeypatch.setattr(
        reconcile, "_fetch_day_ohlcv", lambda d: calls.append(d) or got.get(d)
    )
    stats = reconcile.reconcile_bhavcopy(up_to=D2, cache_dir=str(cache))

    assert calls == []  # marker == up_to -> no days to fetch
    assert stats["fetched_days"] == []
    assert len(pd.read_parquet(cache / "AAA.parquet")) == 3  # unchanged


def test_holiday_skipped_and_new_symbol_created(tmp_path, monkeypatch):
    cache = tmp_path / "bhavcopy_ohlcv"
    cache.mkdir()
    _seed_symbol(cache, "AAA")
    (cache / reconcile.MARKER_NAME).write_text(D0.isoformat())

    # D1 is a holiday (None); D2 has data plus a brand-new symbol BBB.
    got = {D1: None, D2: _day_frame({"AAA": 12.0, "BBB": 50.0})}
    monkeypatch.setattr(reconcile, "_fetch_day_ohlcv", lambda d: got.get(d))

    stats = reconcile.reconcile_bhavcopy(up_to=D2, cache_dir=str(cache))

    assert stats["holiday_or_pending_days"] == [D1.isoformat()]
    assert stats["fetched_days"] == [D2.isoformat()]
    assert stats["marker"] == D2.isoformat()  # advanced past the mid holiday
    assert (cache / "BBB.parquet").exists()  # newly-appearing symbol created
    bbb = pd.read_parquet(cache / "BBB.parquet")
    assert bbb.loc[pd.Timestamp(D2), "close"] == 50.0


def test_pending_tail_day_reprobed(tmp_path, monkeypatch):
    """A dataless tail day does not advance the marker, so it is retried."""
    cache = tmp_path / "bhavcopy_ohlcv"
    cache.mkdir()
    _seed_symbol(cache, "AAA")
    (cache / reconcile.MARKER_NAME).write_text(D0.isoformat())

    # D1 has data, D2 not yet published -> marker parks at D1.
    monkeypatch.setattr(
        reconcile,
        "_fetch_day_ohlcv",
        lambda d: _day_frame({"AAA": 11.0}) if d == D1 else None,
    )
    stats = reconcile.reconcile_bhavcopy(up_to=D2, cache_dir=str(cache))
    assert stats["marker"] == D1.isoformat()

    # Next run: D2 now published -> gets appended.
    calls = []
    monkeypatch.setattr(
        reconcile,
        "_fetch_day_ohlcv",
        lambda d: calls.append(d) or (_day_frame({"AAA": 12.0}) if d == D2 else None),
    )
    stats2 = reconcile.reconcile_bhavcopy(up_to=D2, cache_dir=str(cache))
    assert calls == [D2]
    assert stats2["marker"] == D2.isoformat()


def test_universe_writes_when_stale(tmp_path, monkeypatch):
    hist = tmp_path / "universe_history"
    hist.mkdir()
    (hist / "2025-01-01.csv").write_text("company_name,industry,symbol,series\n")

    import screener.data.universe as universe

    monkeypatch.setattr(
        universe,
        "load_broad_listed_universe",
        lambda refresh: pd.DataFrame(
            {"symbol": ["ZZZ", "AAA"], "name": ["Zed", "Ay"], "industry": [None, None]}
        ),
    )

    up_to = date(2026, 1, 7)
    stats = reconcile.reconcile_universe_history(
        history_dir=hist, max_staleness_days=30, up_to=up_to
    )

    assert stats["wrote"] is True
    fp = hist / "2026-01-07.csv"
    assert fp.exists()
    out = pd.read_csv(fp)
    assert list(out.columns) == ["company_name", "industry", "symbol", "series"]
    assert list(out["symbol"]) == ["AAA", "ZZZ"]  # sorted
    assert set(out["series"]) == {"EQ"}


def test_universe_skips_when_fresh(tmp_path, monkeypatch):
    hist = tmp_path / "universe_history"
    hist.mkdir()
    (hist / "2026-01-05.csv").write_text("company_name,industry,symbol,series\n")

    import screener.data.universe as universe

    called = []
    monkeypatch.setattr(
        universe,
        "load_broad_listed_universe",
        lambda refresh: called.append(1) or pd.DataFrame(),
    )

    up_to = date(2026, 1, 7)  # 2 days newer -> within 30-day window
    stats = reconcile.reconcile_universe_history(
        history_dir=hist, max_staleness_days=30, up_to=up_to
    )

    assert stats["wrote"] is False
    assert called == []  # no fetch, no write
    assert not (hist / "2026-01-07.csv").exists()
