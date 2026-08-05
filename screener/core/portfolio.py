"""Portfolio analytics for tranched positions (plan 11 step 27): weighted-
average cost across tranches, XIRR on the dated tranche cashflows,
dividend income, and per-tranche LTCG (>12 months, India) vs STCG tax
treatment — replacing the flat-STCG-only assumption used elsewhere
(`config.yaml` `backtest.stcg_tax_pct`).
"""
from __future__ import annotations

from datetime import date, datetime


def _to_date(d) -> date:
    if isinstance(d, date):
        return d
    return datetime.strptime(str(d)[:10], "%Y-%m-%d").date()


def weighted_avg_cost(tranches: list[dict]) -> tuple[float, float | None]:
    """qty-weighted average cost across tranches. `qty` is optional
    (Phase 1) — falls back to a simple average of tranche prices when any
    tranche's qty is unknown, since a qty-weighted average would otherwise
    be silently wrong. Returns (avg_price, total_qty | None)."""
    if not tranches:
        return 0.0, None
    qtys = [t.get("qty") for t in tranches]
    if all(q for q in qtys):
        total_qty = float(sum(qtys))
        avg_price = sum(float(t["qty"]) * float(t["price"]) for t in tranches) / total_qty
        return round(avg_price, 4), total_qty
    prices = [float(t["price"]) for t in tranches]
    return round(sum(prices) / len(prices), 4), None


def xirr(cashflows: list[tuple], guess: float = 0.1) -> float | None:
    """Annualized IRR on dated cashflows via Newton's method.

    Hand-rolled rather than `scipy.optimize.brentq`/`newton`: scipy is only
    a TRANSITIVE dependency here (pulled in by `nselib`), not a direct
    project dependency (see `pyproject.toml`) — plan 11 step 27's own
    fallback clause calls for a dependency-free solver in that case.

    `cashflows`: list of (date-like, amount) — negative for money out
    (tranche buys), positive for money in (dividends, current market
    value on the valuation date). Returns None if it can't be solved: a
    single-sided cashflow list (all same sign) has no root, and fewer
    than 2 flows isn't a rate at all.
    """
    if len(cashflows) < 2:
        return None
    dated = [(_to_date(d), float(a)) for d, a in cashflows]
    t0 = min(d for d, _ in dated)
    days = [(d - t0).days for d, _ in dated]
    amounts = [a for _, a in dated]
    if all(a >= 0 for a in amounts) or all(a <= 0 for a in amounts):
        return None

    def npv(rate: float) -> float:
        return sum(a / (1 + rate) ** (d / 365.0) for d, a in zip(days, amounts))

    def dnpv(rate: float) -> float:
        return sum(
            -(d / 365.0) * a / (1 + rate) ** (d / 365.0 + 1)
            for d, a in zip(days, amounts)
        )

    rate = guess
    for _ in range(100):
        f = npv(rate)
        fp = dnpv(rate)
        if fp == 0:
            break
        new_rate = rate - f / fp
        if new_rate <= -0.999:  # keep (1+rate) > 0, the domain of npv()
            new_rate = (rate - 0.999) / 2
        if abs(new_rate - rate) < 1e-7:
            return round(new_rate, 6)
        rate = new_rate
    return round(rate, 6) if abs(npv(rate)) < 1.0 else None


def tax_treatment(tranche_date, as_of, qty: float, cost_price: float,
                  current_price: float, ltcg_pct: float, stcg_pct: float) -> dict:
    """Per-tranche LTCG (held > 365 days) vs STCG classification on the
    unrealized gain to date. Losses are never taxed (tax applies to
    positive gain only, mirroring `backtest/engine.py::compute_metrics`'s
    existing STCG treatment)."""
    held_days = (_to_date(as_of) - _to_date(tranche_date)).days
    long_term = held_days > 365
    gain = (current_price - cost_price) * qty
    rate = ltcg_pct if long_term else stcg_pct
    tax = max(gain, 0.0) * rate / 100
    return {
        "long_term": long_term,
        "held_days": held_days,
        "gain": round(gain, 2),
        "tax_rate_pct": rate,
        "tax": round(tax, 2),
    }


def position_summary(pos: dict, current_price: float,
                     dividends: list[dict] | None, cfg, as_of=None) -> dict:
    """Cost basis / market value / unrealized P&L / XIRR / dividend income
    / per-tranche tax treatment for ONE position. `dividends`: this
    provider's full per-share dividend history for the symbol
    (`get_dividends`); only ex-dates on/after the first tranche are
    counted, at the position's CURRENT total qty (an approximation — the
    screener doesn't track point-in-time qty held on each historical
    ex-date, only what you hold today)."""
    as_of = as_of or date.today()
    tranches = list(pos.get("tranches") or [
        {"qty": pos.get("qty"), "price": pos["entry_price"], "date": pos["entry_date"]}
    ])
    avg_price, total_qty = weighted_avg_cost(tranches)
    qty = total_qty if total_qty is not None else 0.0

    pt = cfg.portfolio_tax if cfg.get("portfolio_tax") else None
    ltcg_pct = float(pt.ltcg_pct) if pt else 12.5
    stcg_pct = float(pt.stcg_pct) if pt else 20.0

    lots = [
        tax_treatment(
            t["date"], as_of, float(t["qty"]) if t.get("qty") else 0.0,
            float(t["price"]), current_price, ltcg_pct, stcg_pct,
        )
        for t in tranches
        if t.get("qty")
    ]

    first_date = min(t["date"] for t in tranches)
    div_income = 0.0
    div_events = []
    if dividends and qty:
        for d in dividends:
            if _to_date(d["date"]) >= _to_date(first_date):
                amt = round(float(d["amount"]) * qty, 2)
                div_income += amt
                div_events.append({"date": d["date"], "amount": amt})

    cost_basis = round(avg_price * qty, 2) if qty else round(avg_price, 2)
    market_value = round(current_price * qty, 2) if qty else round(current_price, 2)
    unrealized = round(market_value - cost_basis, 2)
    unrealized_pct = round((current_price / avg_price - 1) * 100, 2) if avg_price else 0.0

    cashflows = [(t["date"], -float(t["qty"]) * float(t["price"]))
                for t in tranches if t.get("qty")]
    cashflows += [(d["date"], d["amount"]) for d in div_events]
    if qty:
        cashflows.append((as_of, market_value))
    xirr_pct = xirr(cashflows)

    return {
        "symbol": pos["symbol"],
        "qty": total_qty,
        "avg_cost": avg_price,
        "cost_basis": cost_basis,
        "current_price": round(current_price, 2),
        "market_value": market_value,
        "unrealized_pnl": unrealized,
        "unrealized_pnl_pct": unrealized_pct,
        "xirr_pct": round(xirr_pct * 100, 2) if xirr_pct is not None else None,
        "dividend_income": round(div_income, 2),
        "tax_lots": lots,
        "tranches": tranches,
    }


def portfolio_summary(positions: list[dict], prices: dict[str, float],
                      dividends: dict[str, list[dict]], cfg, as_of=None) -> dict:
    """Per-position summaries plus aggregate cost basis / market value /
    unrealized P&L / dividend income / allocation % — the "portfolio panel"
    (plan 11 step 27)."""
    rows = []
    for pos in positions:
        sym = pos["symbol"]
        price = prices.get(sym)
        if price is None:
            continue
        rows.append(position_summary(pos, price, dividends.get(sym), cfg, as_of))

    total_mv = sum(r["market_value"] for r in rows)
    for r in rows:
        r["allocation_pct"] = (
            round(r["market_value"] / total_mv * 100, 2) if total_mv else 0.0
        )

    return {
        "positions": rows,
        "totals": {
            "cost_basis": round(sum(r["cost_basis"] for r in rows), 2),
            "market_value": round(total_mv, 2),
            "unrealized_pnl": round(sum(r["unrealized_pnl"] for r in rows), 2),
            "dividend_income": round(sum(r["dividend_income"] for r in rows), 2),
        },
    }
