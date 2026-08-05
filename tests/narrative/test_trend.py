from screener.narrative.trend import trend_status
from screener.narrative.waves import Pivot, WaveLeg
import pandas as pd


def _leg(direction):
    p0 = Pivot(pd.Timestamp("2024-01-01"), 100.0, "low")
    p1 = Pivot(pd.Timestamp("2024-01-10"), 110.0, "high")
    return WaveLeg(p0, p1, direction, "corrective", -10.0, None)


def test_long_up_short_down_yields_divergence_and_note():
    views = {
        "monthly": {"direction": "up", "stage": 2},
        "weekly": {"direction": "up", "stage": 2},
        "daily": {"direction": "down", "stage": 2},
    }
    result = trend_status(views, _leg("down"))
    assert result["long_term"] == "Uptrend"
    assert result["short_term"] == "Downtrend"
    assert result["aligned"] is False
    assert result["conflict_note"]


def test_missing_timeframe_falls_back_to_daily_stage():
    """Plan 09 step 4: intermediate now falls back weekly -> monthly -> daily,
    same chain as long_term, so this used to read 'Unknown' and no longer does."""
    views = {"daily": {"direction": "up", "stage": 2}}
    result = trend_status(views, _leg("up"))
    assert result["intermediate"] == "Uptrend"  # falls back to daily (was "Unknown")
    assert result["long_term"] == "Uptrend"  # falls back to daily
    assert result["short_term"] == "Uptrend"


def test_intermediate_falls_back_to_slope_when_no_stage_views_at_all():
    """No weekly/monthly/daily stage anywhere, but a positive-slope snapshot
    -> intermediate resolves via the SMA-150 slope, never 'Unknown'."""
    result = trend_status({}, None, snapshot={"sma150_slope_pct": 2.0})
    assert result["intermediate"] == "Uptrend"
    assert result["long_term"] == "Uptrend"
    assert result["short_term"] == "Uptrend"


def test_unknown_only_reachable_when_slope_itself_is_absent():
    result = trend_status({}, None, snapshot={})
    assert result["intermediate"] == "Unknown"
    assert result["long_term"] == "Unknown"
    assert result["short_term"] == "Unknown"
