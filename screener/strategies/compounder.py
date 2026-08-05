"""Quality-durability screen for the long-term "core" book (plan 11 step
28): ROE consistency, clean multi-year EPS/revenue growth, flat-or-falling
leverage, and cash-quality-of-earnings (OCF/PAT), gated on a genuine Stage
2A/2B classification and positive sector relative strength.

Deliberately SKIPS `filters/risk.py::risk_vetoes` entirely (parabolic move,
RSI-overbought, beta caps): those vetoes exist to reject fast, unstable
momentum blow-offs, and would incorrectly disqualify genuine long-term
compounders by construction — a multi-year compounder can look "extended"
or "overbought" by momentum standards for years at a stretch without that
being the red flag it would be for a swing trade. This is a SCREEN, not a
scored/ranked scan strategy (`horizon = "multi-year"`, no numeric target);
see `screener/cli.py::cmd_compounders`.
"""
from __future__ import annotations

from .base import Strategy, register


def _cagr(first: float | None, last: float | None, years: float) -> float | None:
    if first is None or last is None or first <= 0 or last <= 0 or years <= 0:
        return None
    return (last / first) ** (1 / years) - 1


def _roe_series(financials: dict, years: list[str]) -> dict[str, float]:
    ni, eq = financials.get("net_income", {}), financials.get("total_equity", {})
    return {y: ni[y] / eq[y] for y in years if ni.get(y) and eq.get(y)}


def quality_durability_score(financials: dict | None, cfg) -> dict | None:
    """Returns {"passed": bool, "reasons": [...], ...metrics} or None if
    fewer than 3 years of annual financials are available — too thin to
    judge multi-year durability at all."""
    fc = cfg.compounders if cfg.get("compounders") else None
    roe_min = float(fc.roe_min) if fc else 0.15
    roe_years_min = int(fc.roe_years_min) if fc else 3
    roe_max_std = float(fc.roe_max_std) if fc else 0.08

    years = (financials or {}).get("years") or []
    if len(years) < 3:
        return None
    years = years[:4]  # most recent first

    roe = _roe_series(financials, years)
    roe_years_ok = sum(1 for y in years if roe.get(y, -1) >= roe_min)
    roe_values = list(roe.values())
    # Population std (no ddof) — a descriptive spread over the fixed set of
    # years available, not an estimate of a larger population.
    if len(roe_values) >= 2:
        mean_roe = sum(roe_values) / len(roe_values)
        roe_std = (sum((v - mean_roe) ** 2 for v in roe_values) / len(roe_values)) ** 0.5
    else:
        roe_std = None

    rev, ni = financials.get("revenue", {}), financials.get("net_income", {})
    n_years = len(years) - 1  # oldest -> newest span
    rev_cagr = _cagr(rev.get(years[-1]), rev.get(years[0]), n_years)
    # Net-income CAGR as a profit-growth proxy (share count isn't tracked,
    # so this isn't a true EPS CAGR — documented, not silently assumed).
    profit_cagr = _cagr(ni.get(years[-1]), ni.get(years[0]), n_years)
    no_collapse_year = all(ni.get(y, -1) > 0 for y in years)

    debt, equity = financials.get("total_debt", {}), financials.get("total_equity", {})
    de_series = [debt[y] / equity[y] for y in years if debt.get(y) and equity.get(y)]
    # de_series is most-recent-first (years is descending); flat-or-falling
    # means the most recent reading isn't meaningfully above the oldest one.
    de_flat_or_falling = len(de_series) >= 2 and de_series[0] <= de_series[-1] * 1.05

    reasons: list[str] = []
    passed = True

    if roe_years_ok < roe_years_min:
        passed = False
        reasons.append(f"ROE >={roe_min*100:.0f}% in only {roe_years_ok}/{len(years)} years")
    else:
        reasons.append(f"ROE >={roe_min*100:.0f}% in {roe_years_ok}/{len(years)} years")

    if roe_std is None or roe_std > roe_max_std:
        passed = False
        reasons.append("ROE too volatile year to year for a durable compounder")
    else:
        reasons.append(f"ROE consistent (std {roe_std*100:.1f} pts)")

    if rev_cagr is None or rev_cagr <= 0:
        passed = False
        reasons.append("revenue CAGR not positive")
    else:
        reasons.append(f"revenue CAGR {rev_cagr*100:+.1f}%/yr")

    if profit_cagr is None or profit_cagr <= 0 or not no_collapse_year:
        passed = False
        reasons.append("profit growth not clean (a collapse year, or negative CAGR)")
    else:
        reasons.append(f"profit CAGR {profit_cagr*100:+.1f}%/yr, no collapse year")

    if not de_flat_or_falling:
        passed = False
        reasons.append("debt/equity rising")
    else:
        reasons.append("debt/equity flat or falling")

    return {
        "passed": passed,
        "reasons": reasons,
        "roe_years_ok": roe_years_ok,
        "roe_std": round(roe_std, 4) if roe_std is not None else None,
        "revenue_cagr_pct": round(rev_cagr * 100, 1) if rev_cagr is not None else None,
        "profit_cagr_pct": round(profit_cagr * 100, 1) if profit_cagr is not None else None,
    }


def ocf_pat_check(fundamentals_raw: dict, financials: dict, cfg) -> tuple[bool, float | None]:
    """Operating cash flow / profit-after-tax — cash-quality-of-earnings.
    `operating_cash_flow` is yfinance's single latest (TTM-ish) figure
    (`get_fundamentals`); PAT is the most recent annual net income from
    `get_annual_financials` — not a perfectly matched period pair, but the
    two most-recent figures this provider actually has."""
    fc = cfg.compounders if cfg.get("compounders") else None
    thresh = float(fc.ocf_pat_min) if fc else 0.7
    ocf = fundamentals_raw.get("operating_cash_flow")
    years = (financials or {}).get("years") or []
    pat = financials["net_income"].get(years[0]) if years else None
    if ocf is None or not pat or pat <= 0:
        return False, None
    ratio = ocf / pat
    return ratio > thresh, round(ratio, 2)


@register
class CompounderStrategy(Strategy):
    name = "compounder"
    label = "Quality Compounder (multi-year screen)"
    horizon = "multi-year"
    required_features = frozenset(
        {"price_history", "snapshot", "stage", "narrative", "fundamental_quality",
         "annual_financials", "sector_strength"}
    )
    # Long-horizon by design: a genuine compounder is held across every
    # regime, not switched off in a correction — this screen doesn't gate
    # on trend_regimes/avoid_vol_regimes the way the tactical strategies do.
    trend_regimes = frozenset()
    avoid_vol_regimes = frozenset()

    def regime_status(self, regime: dict) -> tuple[bool, str]:
        return True, ""  # regime-agnostic by design (see class docstring)

    def evaluate(self, features: dict, ctx) -> dict | None:
        cfg = self.cfg
        fc = cfg.compounders if cfg.get("compounders") else None

        # Tradability: decision 4 (plan 11 step 28) keeps the SAME ₹100 /
        # ₹20 Cr ADTV floors as the main universe, deliberately — data
        # quality below those floors would undermine a durability screen
        # (a config note flags the floors as the knob to relax later).
        from ..data.universe import passes_tradability

        ok, _ = passes_tradability(
            features["price_history"],
            float(fc.min_price) if fc else float(cfg.universe.min_price),
            float(fc.min_adtv_crore) if fc else float(cfg.universe.min_adtv_crore),
            int(cfg.universe.max_circuit_days),
        )
        if not ok:
            return None

        stage_info = features.get("stage")
        sub_stage = stage_info.get("sub_stage") if stage_info else None
        if sub_stage not in ("2A", "2B"):
            return None

        financials = features.get("annual_financials")
        quality = quality_durability_score(financials, self.cfg)
        if quality is None or not quality["passed"]:
            return None

        ocf_ok, ocf_ratio = ocf_pat_check(
            features.get("fundamentals_raw") or {}, financials, self.cfg
        )
        if not ocf_ok:
            return None

        sector_rs = features.get("sector_strength")
        if sector_rs is not None and sector_rs <= 0:
            return None

        narrative = features.get("narrative")
        conf_levels = narrative.confirmation_levels if narrative else {}
        pullback_level = conf_levels.get("pullback_entry_level")
        breakout_level = conf_levels.get("breakout_level")

        snap = features["snapshot"]
        current_price = round(float(snap["close"]), 2)
        as_of = str(features["price_history"].index[-1].date())

        # No fixed price target: long-term compounders don't get a numeric
        # upside cap (plan 11 step 28) — exits are stage_trail's business
        # (step 26), not this screen's.
        trade_plan = {
            "as_of": as_of,
            "current_price": current_price,
            "stop_loss": None,
            "target": None,
            "tranche_plan": [
                {"label": "initial entry", "level": current_price,
                 "note": "enter now at market"},
                {"label": "add on 150-MA pullback",
                 "level": round(pullback_level, 2) if pullback_level else None,
                 "note": "add if price pulls back to the rising 150-day MA"},
                {"label": "add on 52-week-high breakout",
                 "level": round(breakout_level, 2) if breakout_level else None,
                 "note": "add on a sustained breakout above the 52-week high, "
                         "on rising volume"},
            ],
        }

        why = list(quality["reasons"]) + [
            f"OCF/PAT {ocf_ratio}",
            f"stage {sub_stage} ({stage_info.get('maturity_label')})",
        ]
        if sector_rs is not None:
            why.append(f"sector relative strength {sector_rs:+.1f}%")
        risks = [
            "quality metrics are trailing/historical, not forward-looking",
            "screen, not backtested advice — no walk-forward evidence for "
            "this screen yet (see plan 11 step 28)",
        ]

        return {
            "symbol": features["symbol"],
            "industry": features.get("industry", ""),
            "status": "candidate",
            "strategy": self.name,
            "strategy_label": self.label,
            "horizon": self.horizon,
            "trade_plan": trade_plan,
            "quality": quality,
            "explanation": {
                "why_selected": why,
                "possible_risks": risks,
                "invalidation_level": None,
            },
            "honesty_label": "screen, not backtested advice",
        }
