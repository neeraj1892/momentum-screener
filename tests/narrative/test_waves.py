from screener.narrative.waves import (
    Pivot,
    alternate_wave_label,
    label_legs,
    primary_wave_label,
    wave_read,
)
import pandas as pd


def _p(i, price, kind):
    return Pivot(pd.Timestamp("2024-01-01") + pd.Timedelta(days=i), price, kind)


def test_uptrend_aligned_leg_is_impulse():
    pivots = [_p(0, 100, "low"), _p(10, 130, "high")]
    legs = label_legs(pivots, trend_direction="up")
    assert legs[0].kind == "impulse"
    assert legs[0].direction == "up"
    assert "impulse" in primary_wave_label(legs)


def test_countertrend_leg_is_corrective():
    pivots = [_p(0, 130, "high"), _p(5, 120, "low")]
    legs = label_legs(pivots, trend_direction="up")
    assert legs[0].kind == "corrective"


def test_fib_ratio_computed_between_consecutive_legs():
    pivots = [_p(0, 100, "low"), _p(10, 120, "high"), _p(15, 110, "low")]
    legs = label_legs(pivots, trend_direction="up")
    assert legs[0].fib_ratio_to_prior is None
    assert legs[1].fib_ratio_to_prior is not None
    assert legs[1].fib_ratio_to_prior > 0


def test_empty_pivots_yields_no_legs_and_safe_labels():
    assert label_legs([]) == []
    assert "insufficient" in primary_wave_label([])
    assert alternate_wave_label([]) is None


def test_wave_read_has_primary_and_lower_alternate_with_evidence():
    pivots = [_p(0, 100, "low"), _p(10, 120, "high"), _p(15, 110, "low")]
    legs = label_legs(pivots, trend_direction="up")
    wr = wave_read(legs, 0.71)
    assert wr["primary"]["confidence_pct"] == 71
    assert wr["primary"]["confidence_pct"] <= 95
    assert wr["primary"]["evidence"]
    assert len(wr["alternates"]) >= 1
    alt = wr["alternates"][0]
    assert 0 < alt["confidence_pct"] < wr["primary"]["confidence_pct"]
    assert alt["evidence"]
    assert "not a validated" in wr["note"]
