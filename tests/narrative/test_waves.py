from screener.narrative.waves import (
    Pivot,
    WaveLeg,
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


def test_label_legs_uses_the_slope_as_of_each_legs_own_end_date():
    """An early leg that runs counter to the *early* slope but happens to
    align with the *final* (today's) slope must be labelled corrective —
    using the slope as of its own end date, not a look-ahead scalar from
    the final bar (which would wrongly call it impulse)."""
    slope = pd.Series(
        [-1.0, -1.0, -1.0, -1.0, -1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0],
        index=[pd.Timestamp("2024-01-01") + pd.Timedelta(days=i) for i in range(11)],
    )
    # leg ends day 4 (slope still negative there) with an up-move — counter
    # to the early trend, even though the final slope (day 10) is positive.
    pivots = [_p(0, 100, "low"), _p(4, 130, "high")]
    legs = label_legs(pivots, slope)
    assert legs[0].kind == "corrective"
    # the old look-ahead bug (a single scalar from the final slope) would
    # have called this leg impulse, since day-10's slope is positive
    legs_old_buggy = label_legs(pivots, trend_direction="up")
    assert legs_old_buggy[0].kind == "impulse"


def test_label_legs_unchanged_when_slope_is_constant():
    """When the slope series never changes sign, per-leg lookup must give
    the same labels as the old scalar comparison — the fix is scoped to
    the varying case only."""
    slope = pd.Series(
        [1.0] * 11,
        index=[pd.Timestamp("2024-01-01") + pd.Timedelta(days=i) for i in range(11)],
    )
    pivots = [_p(0, 100, "low"), _p(4, 130, "high"), _p(10, 90, "low")]
    legs_series = label_legs(pivots, slope)
    legs_scalar = label_legs(pivots, trend_direction="up")
    assert [leg.kind for leg in legs_series] == [leg.kind for leg in legs_scalar]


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


def test_wave_read_counts_carry_invalidation_and_why():
    pivots = [_p(0, 100, "low"), _p(10, 120, "high"), _p(15, 110, "low")]
    legs = label_legs(pivots, trend_direction="up")
    wr = wave_read(legs, 0.71)
    assert wr["primary"]["invalidation"]
    assert wr["primary"]["why_selected"]
    assert wr["alternates"][0]["invalidation"]
    assert wr["alternates"][0]["why_not_primary"]


def test_alternate_can_outscore_the_labeled_kind_and_become_primary():
    """A tiny leg after a huge opposite-direction prior leg, with a fib
    ratio near a corrective retracement level, should score higher as
    'corrective' than as the 'impulse' label_legs originally assigned —
    proving the ranking can overturn the naive label, not just decorate it."""
    p0 = Pivot(pd.Timestamp("2024-01-01"), 100.0, "low")
    p1 = Pivot(pd.Timestamp("2024-01-10"), 50.0, "high")
    p2 = Pivot(pd.Timestamp("2024-01-15"), 55.0, "low")
    prior_leg = WaveLeg(p0, p1, "down", "corrective", -50.0, None)
    last_leg = WaveLeg(p1, p2, "up", "impulse", 10.0, 0.2)
    legs = [prior_leg, last_leg]

    assert "corrective" in primary_wave_label(legs)
    assert "impulse" in alternate_wave_label(legs)

    wr = wave_read(legs, 0.7)
    assert "corrective" in wr["primary"]["label"]
    assert "impulse" in wr["alternates"][0]["label"]
    assert 0 < wr["alternates"][0]["confidence_pct"] < wr["primary"]["confidence_pct"]
