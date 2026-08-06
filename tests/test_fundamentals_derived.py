"""Plan 11 step 30: derived-fundamentals layer."""

from screener.fundamentals.derived import (
    _find_row,
    compute_derived_fundamentals,
    fundamental_coverage_pct,
    interest_coverage,
    net_debt_trend,
    ocf_pat_ratio,
    revenue_margin_trend,
    roce,
)


def _quarters(start_year=2024, start_q=2, n=8):
    """8 descending quarter-end dates, newest first."""
    dates = []
    y, q = start_year, start_q
    month_end = {1: "03-31", 2: "06-30", 3: "09-30", 4: "12-31"}
    for _ in range(n):
        dates.append(f"{y}-{month_end[q]}")
        q -= 1
        if q == 0:
            q, y = 4, y - 1
    return dates  # newest -> oldest


def test_revenue_margin_trend_rising():
    dates = _quarters(n=8)  # newest -> oldest
    # Revenue rises steadily from oldest to newest; margin also improves.
    revenue = {d: 100.0 + 10 * i for i, d in enumerate(reversed(dates))}
    profit = {d: 10.0 + 2 * i for i, d in enumerate(reversed(dates))}
    qf = {"Total Revenue": revenue, "Net Income": profit}
    trend = revenue_margin_trend(qf)
    assert trend is not None
    assert len(trend["quarters"]) == 8
    assert trend["revenue"] == sorted(trend["revenue"])  # oldest -> newest, rising
    assert trend["revenue_trend"] == "rising"
    assert trend["margin_trend"] in ("rising", "flat")  # margin also improves here


def test_revenue_margin_trend_none_with_thin_data():
    assert revenue_margin_trend(None) is None
    assert revenue_margin_trend({"Total Revenue": {"2026-06-30": 100.0}}) is None


def test_ocf_pat_ratio_trailing_four_quarters():
    dates = _quarters(n=4)
    ocf = {d: 30.0 for d in dates}
    pat = {d: 20.0 for d in dates}
    qcf = {"Operating Cash Flow": ocf}
    qf = {"Net Income": pat}
    ratio = ocf_pat_ratio(qcf, qf)
    assert ratio == 1.5


def test_ocf_pat_ratio_none_when_missing():
    assert ocf_pat_ratio(None, {"Net Income": {"2026-06-30": 1.0}}) is None
    assert ocf_pat_ratio({"Operating Cash Flow": {"2026-06-30": 1.0}}, None) is None


def test_roce_from_ebit_equity_debt():
    qf = {"EBIT": {"2026-06-30": 150.0}}
    qbs = {
        "Stockholders Equity": {"2026-06-30": 800.0},
        "Total Debt": {"2026-06-30": 200.0},
    }
    r = roce(qbs, qf)
    assert r == round(150.0 / 1000.0, 4)


def test_roce_none_without_balance_sheet():
    assert roce(None, {"EBIT": {"2026-06-30": 150.0}}) is None


def test_net_debt_trend_rising_and_falling():
    rising = {"Total Debt": {"2026-03-31": 100.0, "2026-06-30": 200.0}}
    assert net_debt_trend(rising) == "rising"
    falling = {"Total Debt": {"2026-03-31": 200.0, "2026-06-30": 100.0}}
    assert net_debt_trend(falling) == "falling"


def test_net_debt_trend_nets_out_cash():
    qbs = {
        "Total Debt": {"2026-03-31": 100.0, "2026-06-30": 100.0},
        "Cash And Cash Equivalents": {"2026-03-31": 10.0, "2026-06-30": 60.0},
    }
    # Net debt falls sharply (100-10=90 -> 100-60=40) even though gross debt is flat.
    assert net_debt_trend(qbs) == "falling"


def test_interest_coverage():
    qf = {
        "EBIT": {"2026-06-30": 100.0},
        "Interest Expense": {"2026-06-30": 25.0},
    }
    assert interest_coverage(qf) == 4.0


def test_interest_coverage_none_when_interest_zero():
    qf = {"EBIT": {"2026-06-30": 100.0}, "Interest Expense": {"2026-06-30": 0.0}}
    assert interest_coverage(qf) is None


def test_fundamental_coverage_pct_partial_and_full():
    assert fundamental_coverage_pct(None, None, None, None) == 0.0
    assert fundamental_coverage_pct({"a": {}}, None, None, None) == 25.0
    assert (
        fundamental_coverage_pct({"a": {}}, {"b": {}}, {"c": {}}, {"d": {}}) == 100.0
    )


class _StubProvider:
    """Minimal provider stub — exercises `compute_derived_fundamentals`'s
    degrade-gracefully behaviour without touching the real yfinance path."""

    def __init__(self, qf=None, qbs=None, qcf=None, cf=None, raise_on=()):
        self._qf, self._qbs, self._qcf, self._cf = qf, qbs, qcf, cf
        self._raise_on = raise_on

    def get_quarterly_financials(self, symbol):
        if "qf" in self._raise_on:
            raise RuntimeError("boom")
        return self._qf

    def get_quarterly_balance_sheet(self, symbol):
        if "qbs" in self._raise_on:
            raise RuntimeError("boom")
        return self._qbs

    def get_quarterly_cashflow(self, symbol):
        if "qcf" in self._raise_on:
            raise RuntimeError("boom")
        return self._qcf

    def get_cashflow(self, symbol):
        if "cf" in self._raise_on:
            raise RuntimeError("boom")
        return self._cf


def test_compute_derived_fundamentals_full_coverage():
    dates = _quarters(n=8)
    revenue = {d: 100.0 + 5 * i for i, d in enumerate(reversed(dates))}
    profit = {d: 10.0 + i for i, d in enumerate(reversed(dates))}
    qf = {"Total Revenue": revenue, "Net Income": profit, "EBIT": {dates[0]: 50.0}}
    qbs = {
        "Stockholders Equity": {dates[0]: 500.0},
        "Total Debt": {dates[0]: 100.0},
    }
    qcf = {"Operating Cash Flow": {d: 20.0 for d in dates[:4]}}
    cf = {"Operating Cash Flow": {dates[0]: 80.0}}
    provider = _StubProvider(qf=qf, qbs=qbs, qcf=qcf, cf=cf)
    out = compute_derived_fundamentals(provider, "TESTSYM")
    assert out["fundamental_coverage_pct"] == 100.0
    assert out["revenue_margin_trend"] is not None
    assert out["roce"] is not None


# ------------------------------------------------- needle precedence ---
# Plan 11 review remediation step 13: real yfinance statements co-occur
# with a decoy row that shares a needle substring -- these fixtures
# reproduce the two specific measured collisions (revenue, ebit) plus the
# analogous cash-row case, each containing BOTH the decoy and the correct
# label so a keys-outer/needles-inner match would silently pick the wrong
# one depending on dict iteration order alone.


def test_find_row_prefers_total_revenue_over_cost_of_revenue_decoy():
    stmt = {
        "Reconciled Cost Of Revenue": {"2026-06-30": 999.0},
        "Total Revenue": {"2026-06-30": 100.0},
    }
    row = _find_row(stmt, "total revenue", "revenue")
    assert row == {"2026-06-30": 100.0}


def test_find_row_prefers_ebit_over_ebitda_decoy():
    # "ebit" is a literal substring of "ebitda" -- the exact-match pass
    # must resolve this, not needle order alone.
    stmt = {
        "Normalized Ebitda": {"2026-06-30": 999.0},
        "Ebit": {"2026-06-30": 100.0},
    }
    row = _find_row(stmt, "ebit", "operating income")
    assert row == {"2026-06-30": 100.0}


def test_find_row_prefers_cash_and_equivalents_over_decoy():
    stmt = {
        "Cash Flow From Financing Activities": {"2026-06-30": 999.0},
        "Cash And Cash Equivalents": {"2026-06-30": 100.0},
    }
    row = _find_row(stmt, "cash and cash equivalents", "cash cash equivalents")
    assert row == {"2026-06-30": 100.0}


def test_revenue_margin_trend_selects_correct_row_with_decoy_present():
    dates = _quarters(n=2)
    revenue = {d: 100.0 for d in dates}
    decoy = {d: 999.0 for d in dates}
    qf = {"Reconciled Cost Of Revenue": decoy, "Total Revenue": revenue}
    trend = revenue_margin_trend(qf)
    assert trend is not None
    assert all(v == 100.0 for v in trend["revenue"])


def test_roce_selects_ebit_row_with_ebitda_decoy_present():
    qf = {"Normalized Ebitda": {"2026-06-30": 999.0}, "Ebit": {"2026-06-30": 150.0}}
    qbs = {
        "Stockholders Equity": {"2026-06-30": 800.0},
        "Total Debt": {"2026-06-30": 200.0},
    }
    r = roce(qbs, qf)
    assert r == round(150.0 / 1000.0, 4)


def test_compute_derived_fundamentals_degrades_gracefully_on_fetch_failure():
    """A crashing provider call must never propagate — same convention as
    every other external fetch in this codebase; coverage just drops."""
    provider = _StubProvider(raise_on=("qf", "qbs", "qcf", "cf"))
    out = compute_derived_fundamentals(provider, "TESTSYM")
    assert out["fundamental_coverage_pct"] == 0.0
    assert out["revenue_margin_trend"] is None
    assert out["roce"] is None
