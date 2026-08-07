"""Phase 2 tests for `screener.mf.metrics`.

Synthetic NAV series with known properties (calendar-daily so a 1y offset is
exactly 365 days) pin the return and drawdown math.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from screener.mf import metrics as m


def _grow(rate: float, years: int) -> pd.Series:
    """Daily NAV compounding at a fixed annual `rate` over `years`."""
    idx = pd.date_range("2018-01-01", periods=365 * years + 1, freq="D")
    daily_factor = (1 + rate) ** (1 / 365)
    nav = 100.0 * daily_factor ** np.arange(len(idx))
    return pd.Series(nav, index=idx, name="nav")


def test_fixed_growth_returns_and_no_drawdown():
    nav = _grow(0.12, 6)
    tr = m.trailing_returns(nav)
    # 1y trailing ~ 12%, 3y CAGR ~ 12% (leap-year day counts give tiny slack)
    assert tr["ret_1y_pct"] == pytest.approx(12.0, abs=0.2)
    assert tr["cagr_3y_pct"] == pytest.approx(12.0, abs=0.2)
    assert tr["cagr_5y_pct"] == pytest.approx(12.0, abs=0.2)
    # monotonic increasing -> essentially no drawdown, tiny vol
    risk = m.risk_metrics(nav)
    assert risk["max_drawdown_pct"] == pytest.approx(0.0, abs=0.01)
    assert risk["vol_pct"] == pytest.approx(0.0, abs=0.01)


def test_known_dip_drawdown():
    # rise to 120, drop 20% to 96, then flat -> max drawdown = -20%
    up = np.linspace(100, 120, 200)
    down = np.full(50, 120 * 0.8)
    nav = pd.Series(
        np.concatenate([up, down]),
        index=pd.date_range("2020-01-01", periods=250, freq="D"),
        name="nav",
    )
    assert m.risk_metrics(nav)["max_drawdown_pct"] == pytest.approx(-20.0, abs=0.1)


def test_insufficient_history_is_none_not_zero():
    nav = _grow(0.12, 1)  # ~1y of history
    tr = m.trailing_returns(nav)
    assert tr["ret_3m_pct"] is not None
    assert tr["cagr_5y_pct"] is None  # can't have a 5y CAGR from 1y of data
    assert m.rolling_consistency(_grow(0.10, 3))["rolling_1y_consistency_pct"] == 100.0


def test_sip_xirr_matches_cagr_for_fixed_growth():
    # A fund compounding at a constant 12%/yr: a SIP into it earns ~12% XIRR too.
    nav = _grow(0.12, 6)
    assert m.sip_xirr(nav, 5) == pytest.approx(12.0, abs=0.5)
    assert m.sip_xirr(nav, 10) is None  # younger than the window


def test_calendar_year_and_lumpsum_growth():
    nav = _grow(0.10, 4)  # 2018..2021-ish, ~10%/yr
    cal = m.calendar_year_returns(nav)
    # full interior years land near 10%
    interior = [v for k, v in cal.items() if k in ("2019", "2020")]
    assert interior and all(abs(v - 10.0) < 1.5 for v in interior)
    grow = m.lumpsum_growth(nav, amount=10000)
    assert grow["grow_1y"] == pytest.approx(11000, abs=100)  # +10% in a year
    assert grow["grow_5y"] is None  # only 4y of history
