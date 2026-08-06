"""prune_ohlcv_cache keeps only the newest N session-dates (plan: intermittent-machine
cache hygiene). Sector-index files (no date in the name) are never touched."""

from screener.data.yfinance_provider import prune_ohlcv_cache


def _mk(d, name):
    (d / name).write_bytes(b"x")


def test_prune_keeps_newest_dates(tmp_path):
    d = tmp_path / "ohlcv"
    d.mkdir()
    for dt in ["2026-08-01", "2026-08-02", "2026-08-03", "2026-08-04"]:
        _mk(d, f"RELIANCE.NS_{dt}.parquet")
        _mk(d, f"TCS.NS_{dt}.parquet")
    _mk(d, "OLDSCHEME.NS_400_2026-08-01.parquet")  # old-scheme file also gets pruned
    _mk(d, "NSEBANK_2500_idx.parquet")  # no date -> always kept

    removed = prune_ohlcv_cache(tmp_path, keep_dates=2)

    names = sorted(f.name for f in d.iterdir())
    assert removed == 5  # 2 oldest dates x 2 tickers + the old-scheme 08-01 file
    assert all("2026-08-01" not in n and "2026-08-02" not in n for n in names)
    assert sum(("2026-08-03" in n or "2026-08-04" in n) for n in names) == 4
    assert any("_idx" in n for n in names)  # sector file untouched


def test_prune_noop_when_within_keep(tmp_path):
    d = tmp_path / "ohlcv"
    d.mkdir()
    _mk(d, "RELIANCE.NS_2026-08-04.parquet")
    assert prune_ohlcv_cache(tmp_path, keep_dates=3) == 0


def test_prune_missing_dir(tmp_path):
    assert prune_ohlcv_cache(tmp_path, keep_dates=3) == 0


def test_prune_disabled_when_keep_zero(tmp_path):
    d = tmp_path / "ohlcv"
    d.mkdir()
    _mk(d, "RELIANCE.NS_2020-01-01.parquet")
    assert prune_ohlcv_cache(tmp_path, keep_dates=0) == 0
