"""Phase 3 tests for `screener.mf.rating`: monotonicity, sector dominance,
and factor-breakdown sum-consistency."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from screener.mf import rating as r

_ORDER = ["Weak", "Neutral", "Improving", "Steady", "Strong"]


def _grow(rate: float, years: int = 6) -> pd.Series:
    idx = pd.date_range("2018-01-01", periods=365 * years + 1, freq="D")
    nav = 100.0 * (1 + rate) ** (np.arange(len(idx)) / 365)
    return pd.Series(nav, index=idx, name="nav")


def test_short_term_monotonic_in_momentum():
    hot = r.short_term_rating(_grow(0.40))
    cold = r.short_term_rating(_grow(-0.10))
    assert hot["score"] > cold["score"]
    assert _ORDER.index(hot["label"]) >= _ORDER.index(cold["label"])


def test_long_term_monotonic_in_risk_adjusted_return():
    good = r.long_term_rating(_grow(0.18))
    poor = r.long_term_rating(_grow(0.02))
    assert good["score"] > poor["score"]
    assert _ORDER.index(good["label"]) >= _ORDER.index(poor["label"])


def test_sector_dominant_category_ranks_top():
    panel = {"Technology": 25.0, "Pharma & Healthcare": 5.0, "Energy": -3.0}
    top = r.sector_rotation_rating("Technology", panel)
    bottom = r.sector_rotation_rating("Energy", panel)
    assert top["factors"]["rank"] == 1
    assert top["label"] == "Leading"
    assert top["score"] > bottom["score"]
    assert top["factors"]["leaders"][0] == "Technology"


def test_factor_contributions_sum_to_score():
    for rating in (
        r.short_term_rating(_grow(0.20)),
        r.long_term_rating(_grow(0.15)),
        r.sector_rotation_rating("Technology", {"Technology": 10.0, "Energy": 1.0}),
    ):
        assert set(rating["factors"])  # non-empty breakdown
        assert sum(rating["contributions"].values()) == pytest.approx(
            rating["score"], abs=0.05
        )
