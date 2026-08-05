import pandas as pd

from screener.narrative.resample import resample_ohlcv
from tests.conftest import make_ohlcv, make_uptrend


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


def test_mid_week_final_day_excludes_the_partial_week():
    """Regression: pandas labels a weekly bin by its period end (this
    week's Friday) even when daily data only reaches mid-week -- flipping
    the weekly stage read on a bar that isn't finished forming."""
    df = make_ohlcv(days=400, seed=3)  # ends Fri 2026-07-31 (bdate_range default)
    full_weekly = resample_ohlcv(df, "weekly")
    assert df.index[-1].day_name() == "Friday"
    assert full_weekly.index[-1] == df.index[-1]  # last week is genuinely closed

    mid_week = df.iloc[:-2]  # drop Thu+Fri -> last day is now a Wednesday
    assert mid_week.index[-1].day_name() == "Wednesday"
    partial_weekly = resample_ohlcv(mid_week, "weekly")

    assert partial_weekly.index[-1] < full_weekly.index[-1]
    assert len(partial_weekly) == len(full_weekly) - 1
    # the surviving bars must be identical to the closed-week read -- only
    # the still-forming trailing bin was dropped, nothing else changed
    pd.testing.assert_frame_equal(partial_weekly, full_weekly.iloc[:-1])


def test_mid_month_final_day_excludes_the_partial_month():
    df = make_ohlcv(days=400, seed=3)  # ends Fri 2026-07-31, a month-end
    full_monthly = resample_ohlcv(df, "monthly")
    assert full_monthly.index[-1] == df.index[-1]  # last month is genuinely closed

    mid_month = df.iloc[:-10]  # well before July's close
    partial_monthly = resample_ohlcv(mid_month, "monthly")

    assert partial_monthly.index[-1] < full_monthly.index[-1]
    assert len(partial_monthly) == len(full_monthly) - 1
