"""Derived-fundamentals layer (plan 11 step 30).

Combines the yfinance statements wired in `data/yfinance_provider.py` —
quarterly_financials (already wired pre-Phase-4), quarterly_balance_sheet,
quarterly_cashflow, and the annual cashflow statement — into a handful of
metrics a fundamentals-focused consumer actually wants: an 8-quarter
revenue/margin trend, cash-quality-of-earnings (OCF/PAT), ROCE, net-debt
direction, and interest coverage.

`fundamental_coverage_pct` is NOT a quality score — it says how much of the
data we *tried* to fetch actually came back, so a neutral/undefined metric
reads as "we don't actually know" rather than "we know and it's average"
(the same honesty distinction `missing_field_score` already makes for the
basic fundamentals check, extended to the detailed layer).

OCF/PAT note: `strategies/compounder.py::ocf_pat_check` already computes a
compounder-local OCF/PAT ratio from a single TTM-ish `operating_cash_flow`
figure (`get_fundamentals`) paired with the latest ANNUAL net income
(`get_annual_financials`). This module adds a separate, general
`ocf_pat_ratio` built from the newly-wired QUARTERLY cash flow and
QUARTERLY net income (trailing 4 quarters, summed) — available to any
consumer, not just the compounder screen. Left as two parallel
implementations rather than unified into one helper: the compounder
screen's version is deliberately paired with its own annual ROE/CAGR
series (same vintage, same fetch), and making it depend on the quarterly
statements here would mean the compounder screen inherits this module's
quarterly-availability failure mode for no benefit. Lower risk to keep them
independent; both degrade to None on missing data, never fabricated.
"""

from __future__ import annotations


def _find_row(stmt: dict | None, *needles: str) -> dict | None:
    """Needle-precedence match against yfinance's row labels (which have
    shifted across versions/tickers, hence matching by substring at all).
    Needles loop OUTER so the caller's priority order actually wins, and
    each needle is tried as an EXACT (lowercased) label match before any
    needle falls back to substring -- the previous keys-outer/needles-
    inner loop returned the first key matching ANY needle regardless of
    priority, so on real yfinance statements revenue resolved to
    'Reconciled Cost Of Revenue' (not 'Total Revenue') and ebit resolved to
    'Normalized Ebitda' (not 'Ebit', since "ebit" is a literal substring of
    "ebitda") -- silently wrong on every real symbol (plan 11 review
    remediation step 13). Order needles from most-specific to a bare
    fallback last."""
    if not stmt:
        return None
    lower_to_row = {key.lower(): row for key, row in stmt.items()}
    for n in needles:
        if n in lower_to_row:
            return lower_to_row[n]
    for n in needles:
        for key, row in stmt.items():
            if n in key.lower():
                return row
    return None


def _sorted_dates(row: dict) -> list[str]:
    return sorted((d for d, v in row.items() if v is not None), reverse=True)


def _slope_direction(values: list[float | None]) -> str:
    """Sign of a simple least-squares slope over the index position ->
    "rising" / "falling" / "flat" / "unknown" (fewer than 2 usable points).
    A slope under 0.5% of the series' mean level per quarter reads as flat
    — a plain, documented threshold, not a statistical significance test."""
    pts = [(i, v) for i, v in enumerate(values) if v is not None]
    if len(pts) < 2:
        return "unknown"
    n = len(pts)
    mean_x = sum(i for i, _ in pts) / n
    mean_y = sum(v for _, v in pts) / n
    num = sum((i - mean_x) * (v - mean_y) for i, v in pts)
    den = sum((i - mean_x) ** 2 for i, _ in pts)
    if den == 0:
        return "flat"
    slope = num / den
    scale = abs(mean_y) if mean_y else 1.0
    if abs(slope) / scale < 0.005:
        return "flat"
    return "rising" if slope > 0 else "falling"


def revenue_margin_trend(qf: dict | None, n_quarters: int = 8) -> dict | None:
    """Last `n_quarters` of revenue + net margin (level, oldest-first) plus
    a slope-direction classification for each series. None if
    quarterly_financials is unavailable or has fewer than 2 usable
    quarters — too thin to call a trend at all."""
    revenue = _find_row(qf, "total revenue", "revenue")
    profit = _find_row(qf, "net income")
    if not revenue:
        return None
    dates = list(reversed(_sorted_dates(revenue)[:n_quarters]))  # oldest -> newest
    if len(dates) < 2:
        return None
    rev_series = [round(revenue[d], 2) for d in dates]
    margin_series = [
        round(profit[d] / revenue[d] * 100, 2)
        if profit and profit.get(d) is not None and revenue[d]
        else None
        for d in dates
    ]
    return {
        "quarters": dates,
        "revenue": rev_series,
        "margin_pct": margin_series,
        "revenue_trend": _slope_direction(rev_series),
        "margin_trend": _slope_direction(margin_series),
    }


def ocf_pat_ratio(qcf: dict | None, qf: dict | None, trailing: int = 4) -> float | None:
    """Trailing-`trailing`-quarter OCF / PAT — general (non-compounder-
    specific) cash-quality-of-earnings. See module docstring for why this
    is separate from `strategies/compounder.py::ocf_pat_check`."""
    ocf_row = _find_row(
        qcf, "operating cash flow", "total cash from operating",
        "cash flow from continuing operating",
    )
    pat_row = _find_row(qf, "net income")
    if not ocf_row or not pat_row:
        return None
    dates = _sorted_dates(ocf_row)[:trailing]
    if not dates:
        return None
    ocf_sum = sum(ocf_row[d] for d in dates)
    pat_sum = sum(pat_row[d] for d in dates if d in pat_row and pat_row[d] is not None)
    if not pat_sum:
        return None
    return round(ocf_sum / pat_sum, 2)


def roce(qbs: dict | None, qf: dict | None) -> float | None:
    """Return on Capital Employed = EBIT / (Total Equity + Total Debt),
    latest quarter. Textbook ROCE uses (Total Assets - Current
    Liabilities) as capital employed; Equity + Debt is the standard
    equivalent when a full balance sheet isn't parsed, and matches the row
    labels this provider already extracts elsewhere
    (`yfinance_provider._ANNUAL_ROW_CANDIDATES`)."""
    ebit_row = _find_row(qf, "ebit", "operating income")
    equity_row = _find_row(qbs, "stockholders equity", "common stock equity")
    debt_row = _find_row(qbs, "total debt")
    if not ebit_row or not equity_row:
        return None
    dates = _sorted_dates(ebit_row)
    if not dates:
        return None
    latest = dates[0]
    equity = equity_row.get(latest)
    debt = (debt_row or {}).get(latest) or 0.0
    ebit = ebit_row.get(latest)
    capital_employed = (equity or 0.0) + debt
    if ebit is None or not capital_employed:
        return None
    return round(ebit / capital_employed, 4)


def net_debt_trend(qbs: dict | None) -> str | None:
    """Direction of (Total Debt - Cash) across the available quarters:
    "rising" / "falling" / "flat", or None if the balance sheet is
    unavailable or has fewer than 2 usable quarters."""
    debt_row = _find_row(qbs, "total debt")
    if not debt_row:
        return None
    cash_row = _find_row(qbs, "cash and cash equivalents", "cash cash equivalents")
    dates = sorted(d for d in debt_row if debt_row.get(d) is not None)
    net_debt = [debt_row[d] - ((cash_row or {}).get(d) or 0.0) for d in dates]
    if len(net_debt) < 2:
        return None
    first, last = net_debt[0], net_debt[-1]
    scale = max(abs(first), abs(last), 1.0)
    if abs(last - first) / scale < 0.05:
        return "flat"
    return "rising" if last > first else "falling"


def interest_coverage(qf: dict | None) -> float | None:
    """EBIT / Interest Expense, latest quarter. None if either row is
    missing or interest expense is zero (undefined ratio, not treated as
    "infinite" coverage)."""
    ebit_row = _find_row(qf, "ebit", "operating income")
    interest_row = _find_row(qf, "interest expense")
    if not ebit_row or not interest_row:
        return None
    dates = _sorted_dates(ebit_row)
    if not dates:
        return None
    latest = dates[0]
    ebit = ebit_row.get(latest)
    interest = interest_row.get(latest)
    if ebit is None or not interest:
        return None
    return round(ebit / abs(interest), 2)


def fundamental_coverage_pct(
    qf: dict | None, qbs: dict | None, qcf: dict | None, annual_cf: dict | None
) -> float:
    """% of the 4 detailed statements attempted (quarterly_financials,
    quarterly_balance_sheet, quarterly_cashflow, annual cashflow) that
    actually came back non-empty. Not a quality score — lets a consumer
    distinguish "neutral 50, and we have full data" from "neutral 50
    because we don't actually know"."""
    fetched = [qf, qbs, qcf, annual_cf]
    ok = sum(1 for s in fetched if s)
    return round(ok / len(fetched) * 100, 1)


def compute_derived_fundamentals(provider, symbol: str, qf: dict | None = None) -> dict:
    """Fetch the three newly-wired statements (+ reuse quarterly_financials)
    and compute the derived metrics. Degrades gracefully: any fetch
    exception surfaces as that statement being absent, never a crash —
    same convention as every other provider call site in this codebase.

    `qf` may be passed in already-fetched (features.py does this when the
    quarterly-EPS-correction path has already fetched it this run) to
    avoid a redundant `get_quarterly_financials` call; otherwise it's
    fetched here."""

    def _safe(fn):
        try:
            return fn(symbol)
        except Exception:
            return None

    if qf is None:
        qf = _safe(provider.get_quarterly_financials)
    qbs = _safe(provider.get_quarterly_balance_sheet)
    qcf = _safe(provider.get_quarterly_cashflow)
    annual_cf = _safe(provider.get_cashflow)

    return {
        "revenue_margin_trend": revenue_margin_trend(qf),
        "ocf_pat_ratio": ocf_pat_ratio(qcf, qf),
        "roce": roce(qbs, qf),
        "net_debt_trend": net_debt_trend(qbs),
        "interest_coverage": interest_coverage(qf),
        "fundamental_coverage_pct": fundamental_coverage_pct(qf, qbs, qcf, annual_cf),
    }
