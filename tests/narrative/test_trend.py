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


def test_missing_timeframe_reads_unknown_not_error():
    views = {"daily": {"direction": "up", "stage": 2}}
    result = trend_status(views, _leg("up"))
    assert result["intermediate"] == "Unknown"
    assert result["long_term"] == "Uptrend"  # falls back to daily
    assert result["short_term"] == "Uptrend"
