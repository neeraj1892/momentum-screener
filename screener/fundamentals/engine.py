"""Fundamental quality scoring (best-effort from the active provider).

yfinance covers ROE, D/E, cash flow, growth, margins and institutional
holding for most NSE large/mid caps. India-specific fields (promoter
pledging, delivery %) need a dedicated source; the scorer treats any
missing field as neutral so the model degrades gracefully rather than
biasing selection.

Financial-sector note: debt/equity is not meaningful for banks/NBFCs, so
the D/E check is skipped for the Financial Services industry.
"""

from __future__ import annotations

FINANCIAL_INDUSTRIES = {"financial services"}


def fundamental_score(
    fund: dict, industry: str, cfg
) -> tuple[float, list[str], list[str]]:
    """Score 0-100 with positives and concerns lists.

    Each check contributes equally; missing data scores the configured
    neutral value for that check.
    """
    f = cfg.fundamentals
    neutral = float(f.missing_field_score)
    is_financial = (industry or "").strip().lower() in FINANCIAL_INDUSTRIES

    checks: list[float] = []
    positives: list[str] = []
    concerns: list[str] = []

    def check(value, passed_full, fail_zero, label_ok, label_bad):
        if value is None:
            checks.append(neutral)
            return
        if passed_full:
            checks.append(100.0)
            positives.append(label_ok)
        elif fail_zero:
            checks.append(0.0)
            concerns.append(label_bad)
        else:
            checks.append(50.0)

    roe = fund.get("roe")
    check(
        roe,
        roe is not None and roe >= float(f.roe_min),
        roe is not None and roe < float(f.roe_min) * 0.5,
        f"ROE {roe*100:.0f}%" if roe is not None else "",
        f"weak ROE {roe*100:.0f}%" if roe is not None else "",
    )

    de = fund.get("debt_to_equity_pct")
    if is_financial:
        checks.append(neutral)  # leverage is structural for financials
    else:
        limit = float(f.debt_to_equity_max) * 100  # yfinance uses percent
        check(
            de,
            de is not None and de <= limit,
            de is not None and de > limit * 2,
            f"low debt (D/E {de/100:.2f})" if de is not None else "",
            f"high debt (D/E {de/100:.2f})" if de is not None else "",
        )

    ocf = fund.get("operating_cash_flow")
    check(
        ocf,
        ocf is not None and ocf > 0,
        ocf is not None and ocf <= 0,
        "positive operating cash flow",
        "negative operating cash flow",
    )

    eps_g = fund.get("eps_growth")
    check(
        eps_g,
        eps_g is not None and eps_g > float(f.eps_growth_min),
        eps_g is not None and eps_g <= float(f.eps_growth_min),
        f"EPS growth {eps_g*100:.0f}%" if eps_g is not None else "",
        f"EPS declining {eps_g*100:.0f}%" if eps_g is not None else "",
    )

    rev_g = fund.get("revenue_growth")
    check(
        rev_g,
        rev_g is not None and rev_g > float(f.revenue_growth_min),
        rev_g is not None and rev_g <= float(f.revenue_growth_min),
        f"revenue growth {rev_g*100:.0f}%" if rev_g is not None else "",
        f"revenue declining {rev_g*100:.0f}%" if rev_g is not None else "",
    )

    margin = fund.get("profit_margin")
    check(
        margin,
        margin is not None and margin > 0.08,
        margin is not None and margin <= 0,
        f"healthy margin {margin*100:.0f}%" if margin is not None else "",
        "loss-making" if margin is not None else "",
    )

    inst = fund.get("institutional_holding")
    check(
        inst,
        inst is not None and inst >= 0.15,
        False,
        f"institutional holding {inst*100:.0f}%" if inst is not None else "",
        "",
    )

    score = sum(checks) / len(checks)
    return score, [p for p in positives if p], [c for c in concerns if c]


def quarterly_earnings_summary(qf: dict | None) -> dict | None:
    """Plain-language yoy comparison from a `.quarterly_financials`-shaped
    dict: {line_item: {"YYYY-MM-DD": value}}. Compares the latest quarter to
    the same quarter a year earlier when available, else the prior quarter.
    """
    if not qf:
        return None

    def find_row(*needles: str) -> dict | None:
        for key, row in qf.items():
            if any(n in key.lower() for n in needles):
                return row
        return None

    def yoy(row: dict | None) -> tuple[float, str] | None:
        if not row:
            return None
        dates = sorted((d for d, v in row.items() if v is not None), reverse=True)
        if len(dates) < 2:
            return None
        latest = dates[0]
        ly, lm = int(latest[:4]), int(latest[5:7])
        prior = next(
            (d for d in dates[1:] if int(d[:4]) == ly - 1 and int(d[5:7]) == lm),
            dates[1],
        )
        latest_val, prior_val = row[latest], row[prior]
        if not prior_val:
            return None
        return round((latest_val / prior_val - 1) * 100, 1), prior

    revenue = find_row("total revenue", "revenue")
    profit = find_row("net income")
    eps = find_row("diluted eps")
    rev_yoy, profit_yoy, eps_yoy = yoy(revenue), yoy(profit), yoy(eps)
    if rev_yoy is None and profit_yoy is None:
        return None

    parts = []
    if rev_yoy is not None:
        pct, _ = rev_yoy
        parts.append(
            f"revenue {'up' if pct >= 0 else 'down'} {abs(pct):.1f}% " f"vs a year ago"
        )
    if profit_yoy is not None:
        pct, _ = profit_yoy
        parts.append(
            f"net profit {'up' if pct >= 0 else 'down'} {abs(pct):.1f}% "
            f"vs a year ago"
        )
    return {
        "summary": "Latest quarter: " + ", ".join(parts) + ".",
        "revenue_yoy_pct": rev_yoy[0] if rev_yoy else None,
        "profit_yoy_pct": profit_yoy[0] if profit_yoy else None,
        # Computed from the same quarterly filing, not yfinance's separate
        # (and, for several NSE names, inconsistent) .info earningsGrowth
        # field — used to correct the fundamentals component's EPS reading.
        "eps_yoy_pct": eps_yoy[0] if eps_yoy else None,
    }


def corrected_eps_growth(fund: dict, qr: dict | None) -> dict:
    """Override a raw fundamentals dict's `eps_growth` with the YoY figure
    from a quarterly-earnings summary (see `quarterly_earnings_summary`),
    when available. yfinance's `.info["earningsGrowth"]` has been observed
    to diverge sharply from the same filing's own quarterly EPS trend for
    at least one NSE bank stock — this prefers the quarterly-filing figure.

    Returns `fund` unchanged when no usable EPS trend exists; otherwise a
    shallow copy with `eps_growth` overridden. Never mutates the input.
    """
    if not qr or qr.get("eps_yoy_pct") is None:
        return fund
    out = dict(fund)
    out["eps_growth"] = qr["eps_yoy_pct"] / 100
    return out
