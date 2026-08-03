from screener.narrative.resample import resample_ohlcv
from tests.conftest import make_uptrend


def test_weekly_resample_row_count_approx():
    df = make_uptrend(days=400)
    weekly = resample_ohlcv(df, "weekly")
    assert 70 <= len(weekly) <= 90


def test_monthly_resample_row_count_approx():
    df = make_uptrend(days=400)
    monthly = resample_ohlcv(df, "monthly")
    assert 15 <= len(monthly) <= 22


def test_resampled_bars_preserve_ohlcv_semantics():
    df = make_uptrend(days=400)
    weekly = resample_ohlcv(df, "weekly")
    assert (weekly["high"] >= weekly["low"]).all()
    assert (weekly["high"] >= weekly["close"]).all()
    assert (weekly["low"] <= weekly["close"]).all()
