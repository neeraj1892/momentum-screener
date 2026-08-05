"""Plan 11 step 27: tranches, XIRR, dividends, tax lots."""

from screener.config import load_config
from screener.core.portfolio import (
    position_summary,
    tax_treatment,
    weighted_avg_cost,
    xirr,
)


def test_weighted_avg_cost_qty_weighted():
    tranches = [
        {"qty": 10, "price": 100.0, "date": "2026-01-01"},
        {"qty": 30, "price": 120.0, "date": "2026-03-01"},
    ]
    avg, qty = weighted_avg_cost(tranches)
    assert qty == 40.0
    assert avg == (10 * 100.0 + 30 * 120.0) / 40  # 115.0


def test_weighted_avg_cost_falls_back_to_simple_average_without_qty():
    tranches = [{"qty": None, "price": 100.0, "date": "2026-01-01"},
                {"qty": None, "price": 200.0, "date": "2026-03-01"}]
    avg, qty = weighted_avg_cost(tranches)
    assert qty is None
    assert avg == 150.0


def test_xirr_matches_hand_computed_reference():
    """Two tranches (buys) + a final valuation cashflow. Reference value
    computed independently with numpy-free bisection over the same NPV
    equation the solver itself uses, to a much finer tolerance, as a cross
    check that the Newton solver converges to the true root rather than to
    an artifact of its own iteration."""
    cashflows = [
        ("2024-01-01", -100_000.0),
        ("2024-07-01", -50_000.0),
        ("2026-01-01", 200_000.0),
    ]
    rate = xirr(cashflows)
    assert rate is not None

    # Independent bisection cross-check on the identical NPV definition.
    from datetime import datetime

    def to_days(d):
        return (datetime.strptime(d, "%Y-%m-%d") - datetime(2024, 1, 1)).days

    days = [to_days(d) for d, _ in cashflows]
    amounts = [a for _, a in cashflows]

    def npv(r):
        return sum(a / (1 + r) ** (d / 365.0) for d, a in zip(days, amounts))

    lo, hi = -0.9, 5.0
    for _ in range(200):
        mid = (lo + hi) / 2
        if npv(lo) * npv(mid) <= 0:
            hi = mid
        else:
            lo = mid
    reference = (lo + hi) / 2
    assert abs(rate - reference) < 1e-4


def test_xirr_none_for_single_sided_cashflows():
    assert xirr([("2024-01-01", -100.0), ("2024-06-01", -50.0)]) is None


def test_xirr_none_for_fewer_than_two_flows():
    assert xirr([("2024-01-01", -100.0)]) is None


def test_tax_treatment_ltcg_vs_stcg():
    stcg = tax_treatment("2026-01-01", "2026-06-01", qty=10, cost_price=100.0,
                         current_price=150.0, ltcg_pct=12.5, stcg_pct=20.0)
    assert stcg["long_term"] is False
    assert stcg["tax_rate_pct"] == 20.0
    assert stcg["gain"] == 500.0
    assert stcg["tax"] == 100.0  # 20% of 500

    ltcg = tax_treatment("2024-01-01", "2026-06-01", qty=10, cost_price=100.0,
                        current_price=150.0, ltcg_pct=12.5, stcg_pct=20.0)
    assert ltcg["long_term"] is True
    assert ltcg["tax_rate_pct"] == 12.5
    assert ltcg["tax"] == 62.5  # 12.5% of 500


def test_tax_treatment_never_taxes_a_loss():
    loss = tax_treatment("2026-01-01", "2026-06-01", qty=10, cost_price=100.0,
                         current_price=80.0, ltcg_pct=12.5, stcg_pct=20.0)
    assert loss["gain"] == -200.0
    assert loss["tax"] == 0.0


def test_position_summary_multi_tranche_cost_and_dividends():
    cfg = load_config(overrides={"providers": {"nse": {"enabled": False}}})
    pos = {
        "symbol": "AAA",
        "entry_price": 115.0,
        "entry_date": "2026-01-01",
        "tranches": [
            {"qty": 10, "price": 100.0, "date": "2026-01-01"},
            {"qty": 30, "price": 120.0, "date": "2026-03-01"},
        ],
    }
    dividends = [{"date": "2026-02-01", "amount": 2.0},
                {"date": "2025-01-01", "amount": 5.0}]  # before first tranche: excluded
    s = position_summary(pos, current_price=150.0, dividends=dividends, cfg=cfg,
                         as_of="2026-08-01")
    assert s["qty"] == 40.0
    assert s["avg_cost"] == 115.0
    assert s["cost_basis"] == 4600.0
    assert s["market_value"] == 6000.0
    assert s["unrealized_pnl"] == 1400.0
    assert s["dividend_income"] == 80.0  # 2.0 * 40 qty; pre-tranche dividend excluded
    assert len(s["tax_lots"]) == 2
    assert s["xirr_pct"] is not None
