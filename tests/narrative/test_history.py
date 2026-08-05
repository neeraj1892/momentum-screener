import pandas as pd

from screener.narrative.history import summarize_history
from screener.narrative.waves import Pivot, WaveLeg


def _leg(i, start, end, kind, fib=None):
    p0 = Pivot(pd.Timestamp("2024-01-01") + pd.Timedelta(days=i), start, "low")
    p1 = Pivot(pd.Timestamp("2024-01-01") + pd.Timedelta(days=i + 5), end, "high")
    direction = "up" if end >= start else "down"
    return WaveLeg(p0, p1, direction, kind, (end - start) / start * 100, fib)


def test_multi_cycle_summary_counts_completed_cycles():
    legs = [
        _leg(0, 100, 118, "impulse"),
        _leg(5, 118, 112, "corrective", fib=0.33),
        _leg(10, 112, 134, "impulse", fib=3.7),
        _leg(15, 134, 124, "corrective", fib=0.45),
    ]
    summary = summarize_history(legs)
    assert summary["completed_cycles"] == 2
    assert summary["longest_impulse_pct"] > summary["longest_correction_pct"]
    assert summary["avg_fib_ratio"] is not None
    assert "impulse" in summary["trend_quality_note"]


def test_empty_history_is_safe():
    summary = summarize_history([])
    assert summary["completed_cycles"] == 0
    assert "insufficient" in summary["trend_quality_note"]


def test_new_history_keys_present_and_continuation_rate_in_range():
    legs = [
        _leg(0, 100, 118, "impulse"),
        _leg(5, 118, 112, "corrective", fib=0.33),
        _leg(10, 112, 134, "impulse", fib=3.7),
        _leg(15, 134, 124, "corrective", fib=0.45),
    ]
    summary = summarize_history(legs)
    assert summary["avg_impulse_pct"] > 0
    assert summary["avg_correction_pct"] > 0
    assert summary["trend_smoothness"] is not None
    assert 0 <= summary["continuation_rate"] <= 1
    # both correctives here are followed by an impulse -> full continuation
    assert summary["continuation_rate"] == 1.0


def test_continuation_rate_and_smoothness_none_when_insufficient_legs():
    summary = summarize_history([_leg(0, 100, 118, "impulse")])
    assert summary["trend_smoothness"] is None  # only 1 impulse leg
    assert summary["continuation_rate"] is None  # no resolved corrective legs
