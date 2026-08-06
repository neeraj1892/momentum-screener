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

import pandas as pd

FINANCIAL_INDUSTRIES = {"financial services"}

# Sector-keyed threshold overrides (literature priors — not backtested, same
# status as the base `fundamentals.*` config knobs). Banks/NBFCs run
# structurally lower ROE than industrials because regulatory capital rules
# cap leverage (a bank posting the industrial-grade 15% ROE bar is doing
# very well; 12% is a normal "good" reading), and their profit_margin (net
# income / total revenue, where "revenue" for financials includes interest
# income rather than a industrial's product sales) sits on a different base
# — so it needs its own bar too. Extends the existing FINANCIAL_INDUSTRIES/
# D-E-skip pattern rather than inventing a new mechanism.
_SECTOR_ROE_MIN = {"financial services": 0.12}
_SECTOR_MARGIN_MIN = {"financial services": 0.15}
_DEFAULT_MARGIN_MIN = 0.08


def fundamental_score(
    fund: dict, industry: str, cfg
) -> tuple[float, list[str], list[str]]:
    """Score 0-100 with positives and concerns lists.

    Each check contributes equally; missing data scores the configured
    neutral value for that check.
    """
    f = cfg.fundamentals
    neutral = float(f.missing_field_score)
    industry_key = (industry or "").strip().lower()
    is_financial = industry_key in FINANCIAL_INDUSTRIES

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

    roe_min = _SECTOR_ROE_MIN.get(industry_key, float(f.roe_min))
    roe = fund.get("roe")
    check(
        roe,
        roe is not None and roe >= roe_min,
        roe is not None and roe < roe_min * 0.5,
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

    margin_min = _SECTOR_MARGIN_MIN.get(industry_key, _DEFAULT_MARGIN_MIN)
    margin = fund.get("profit_margin")
    check(
        margin,
        margin is not None and margin > margin_min,
        margin is not None and margin <= 0,
        f"healthy margin {margin*100:.0f}%" if margin is not None else "",
        "loss-making" if margin is not None else "",
    )

    inst = fund.get("institutional_holding")
    check(
        inst,
        inst is not None and inst >= 0.15,
        inst is not None and inst < 0.15 * 0.5,
        f"institutional holding {inst*100:.0f}%" if inst is not None else "",
        f"low institutional holding {inst*100:.0f}%" if inst is not None else "",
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
        """Needles loop outer with an exact-match pass before substring,
        matching `fundamentals/derived.py::_find_row`'s fix (plan 11 review
        remediation step 13) -- the docstring here says this was copied
        from there, so it shares the same needle-precedence bug: "revenue"
        used to resolve to a decoy cost-of-revenue row whenever it
        appeared earlier in the statement's own key order."""
        lower_to_row = {key.lower(): row for key, row in qf.items()}
        for n in needles:
            if n in lower_to_row:
                return lower_to_row[n]
        for n in needles:
            for key, row in qf.items():
                if n in key.lower():
                    return row
        return None

    def yoy(row: dict | None) -> dict | None:
        """{"pct":, "basis": "yoy"|"qoq", "compared_to": prior_date}.

        "yoy" only when a TRUE year-ago same-quarter comparable exists in
        the data; otherwise falls back to a quarter-over-quarter (QoQ)
        comparison, but labels it "qoq" explicitly — this function used to
        silently substitute the QoQ figure and call it "yoy" with no
        distinguishing flag, which is materially misleading for
        growth-rate interpretation (plan 11 step 33)."""
        if not row:
            return None
        dates = sorted((d for d, v in row.items() if v is not None), reverse=True)
        if len(dates) < 2:
            return None
        latest = dates[0]
        ly, lm = int(latest[:4]), int(latest[5:7])
        true_yoy = next(
            (d for d in dates[1:] if int(d[:4]) == ly - 1 and int(d[5:7]) == lm),
            None,
        )
        prior = true_yoy if true_yoy is not None else dates[1]
        latest_val, prior_val = row[latest], row[prior]
        if not prior_val:
            return None
        pct = round((latest_val / prior_val - 1) * 100, 1)
        return {
            "pct": pct,
            "basis": "yoy" if true_yoy is not None else "qoq",
            "compared_to": prior,
        }

    revenue = find_row("total revenue", "revenue")
    profit = find_row("net income")
    eps = find_row("diluted eps")
    rev_yoy, profit_yoy, eps_yoy = yoy(revenue), yoy(profit), yoy(eps)
    if rev_yoy is None and profit_yoy is None:
        return None

    def _label(basis: str) -> str:
        return (
            "vs a year ago"
            if basis == "yoy"
            else "vs the prior quarter (no year-ago comparable available)"
        )

    parts = []
    if rev_yoy is not None:
        pct = rev_yoy["pct"]
        parts.append(
            f"revenue {'up' if pct >= 0 else 'down'} {abs(pct):.1f}% "
            f"{_label(rev_yoy['basis'])}"
        )
    if profit_yoy is not None:
        pct = profit_yoy["pct"]
        parts.append(
            f"net profit {'up' if pct >= 0 else 'down'} {abs(pct):.1f}% "
            f"{_label(profit_yoy['basis'])}"
        )
    return {
        "summary": "Latest quarter: " + ", ".join(parts) + ".",
        "revenue_yoy_pct": rev_yoy["pct"] if rev_yoy else None,
        "revenue_basis": rev_yoy["basis"] if rev_yoy else None,
        "profit_yoy_pct": profit_yoy["pct"] if profit_yoy else None,
        "profit_basis": profit_yoy["basis"] if profit_yoy else None,
        # Computed from the same quarterly filing, not yfinance's separate
        # (and, for several NSE names, inconsistent) .info earningsGrowth
        # field — used to correct the fundamentals component's EPS reading.
        "eps_yoy_pct": eps_yoy["pct"] if eps_yoy else None,
        "eps_basis": eps_yoy["basis"] if eps_yoy else None,
    }


def _find_row(qf: dict, *needles: str) -> dict | None:
    for key, row in qf.items():
        if any(n in key.lower() for n in needles):
            return row
    return None


def earnings_surprise(qf: dict | None, trend_quarters: int = 4) -> dict | None:
    """Self-referential PROFIT surprise (plan 11 step 33): the latest
    reported quarter's actual net income vs. a simple linear-trend
    extrapolation from the prior `trend_quarters` quarters — "what would
    you have expected this quarter, given the trailing trend, and how far
    off was the actual print?" This is explicitly NOT a street-consensus
    estimate (this platform has no access to one) — every consumer must
    keep the "self-referential" framing. None if fewer than
    `trend_quarters` + 1 usable quarters of net income exist."""
    if not qf:
        return None
    row = _find_row(qf, "net income")
    if not row:
        return None
    dates = sorted((d for d, v in row.items() if v is not None), reverse=True)
    if len(dates) < trend_quarters + 1:
        return None
    latest_date = dates[0]
    actual = row[latest_date]
    trend_dates = list(reversed(dates[1 : trend_quarters + 1]))  # oldest -> newest
    trend_vals = [row[d] for d in trend_dates]
    n = len(trend_vals)
    if n < 2:
        return None
    mean_x = (n - 1) / 2
    mean_y = sum(trend_vals) / n
    num = sum((i - mean_x) * (v - mean_y) for i, v in enumerate(trend_vals))
    den = sum((i - mean_x) ** 2 for i in range(n))
    slope = num / den if den else 0.0
    expected = mean_y + slope * (n - mean_x)  # one step past the trend window
    if not expected:
        return None
    surprise_pct = round((actual - expected) / abs(expected) * 100, 1)
    return {
        "quarter": latest_date,
        "actual": round(actual, 2),
        "expected_from_trend": round(expected, 2),
        "surprise_pct": surprise_pct,
        "basis": "self-referential 4-quarter-trend extrapolation, not street consensus",
    }


def price_reaction(df: pd.DataFrame, results_date: str) -> dict | None:
    """1-day and 5-day % price change following `results_date` — the
    first trading session ON OR AFTER that date is treated as the
    reaction day (results are typically announced after market close or
    pre-market, so same-day-onward is the earliest the market could have
    reacted). None if the date isn't covered by `df` or there's no prior
    session to measure from."""
    ts = pd.Timestamp(results_date)
    after = df.loc[df.index >= ts]
    if after.empty:
        return None
    pos = df.index.get_indexer([after.index[0]])[0]
    if pos <= 0:
        return None
    pre_close = float(df["close"].iloc[pos - 1])
    if not pre_close:
        return None
    day1 = float(after["close"].iloc[0])
    day5 = float(after["close"].iloc[4]) if len(after) > 4 else None
    return {
        "reaction_1d_pct": round((day1 / pre_close - 1) * 100, 2),
        "reaction_5d_pct": (
            round((day5 / pre_close - 1) * 100, 2) if day5 is not None else None
        ),
    }


def earnings_surprise_and_reaction(qf: dict | None, df: pd.DataFrame) -> dict | None:
    """`earnings_surprise` + the price reaction that followed it, keyed
    off the reported quarter's own end-date as a proxy for "when the
    market learned this" (the filing itself typically lands a few weeks
    after quarter-end — an approximation, same honesty status as the
    PE-history proxy in `fundamentals/valuation.py`). None if there isn't
    enough quarterly history to compute a surprise at all."""
    surprise = earnings_surprise(qf)
    if surprise is None:
        return None
    out = dict(surprise)
    reaction = price_reaction(df, surprise["quarter"])
    if reaction:
        out.update(reaction)
    return out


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
