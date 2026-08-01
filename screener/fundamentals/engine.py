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


def fundamental_score(fund: dict, industry: str, cfg) -> tuple[float, list[str], list[str]]:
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
    check(roe, roe is not None and roe >= float(f.roe_min),
          roe is not None and roe < float(f.roe_min) * 0.5,
          f"ROE {roe*100:.0f}%" if roe is not None else "",
          f"weak ROE {roe*100:.0f}%" if roe is not None else "")

    de = fund.get("debt_to_equity_pct")
    if is_financial:
        checks.append(neutral)  # leverage is structural for financials
    else:
        limit = float(f.debt_to_equity_max) * 100  # yfinance uses percent
        check(de, de is not None and de <= limit,
              de is not None and de > limit * 2,
              f"low debt (D/E {de/100:.2f})" if de is not None else "",
              f"high debt (D/E {de/100:.2f})" if de is not None else "")

    ocf = fund.get("operating_cash_flow")
    check(ocf, ocf is not None and ocf > 0,
          ocf is not None and ocf <= 0,
          "positive operating cash flow", "negative operating cash flow")

    eps_g = fund.get("eps_growth")
    check(eps_g, eps_g is not None and eps_g > float(f.eps_growth_min),
          eps_g is not None and eps_g <= float(f.eps_growth_min),
          f"EPS growth {eps_g*100:.0f}%" if eps_g is not None else "",
          f"EPS declining {eps_g*100:.0f}%" if eps_g is not None else "")

    rev_g = fund.get("revenue_growth")
    check(rev_g, rev_g is not None and rev_g > float(f.revenue_growth_min),
          rev_g is not None and rev_g <= float(f.revenue_growth_min),
          f"revenue growth {rev_g*100:.0f}%" if rev_g is not None else "",
          f"revenue declining {rev_g*100:.0f}%" if rev_g is not None else "")

    margin = fund.get("profit_margin")
    check(margin, margin is not None and margin > 0.08,
          margin is not None and margin <= 0,
          f"healthy margin {margin*100:.0f}%" if margin is not None else "",
          "loss-making" if margin is not None else "")

    inst = fund.get("institutional_holding")
    check(inst, inst is not None and inst >= 0.15,
          False,
          f"institutional holding {inst*100:.0f}%" if inst is not None else "", "")

    score = sum(checks) / len(checks)
    return score, [p for p in positives if p], [c for c in concerns if c]
