from datetime import timedelta
from pathlib import Path

import pandas as pd

from screener.data.yfinance_provider import _read_cache, _write_cache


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
