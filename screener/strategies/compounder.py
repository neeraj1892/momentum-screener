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
    """Returns {"passed": bool, "reasons": [...], "missed_gates": [...],
    ...metrics} or None if fewer than 2 years of annual financials are
    available — below that there is nothing to judge or rank on at all.

    Never hard-rejects on a failed durability gate: `passed` stays for
    callers that want the strict verdict, but every failed gate (and every
    thin-data caveat) is also recorded in `missed_gates` so a near-miss can
    be ranked and shown with exactly what it missed, rather than silently
    dropped. Free fundamental data is thin, so a "reject" is usually a
    data gap, not a bad business."""
    fc = cfg.compounders if cfg.get("compounders") else None
    roe_min = float(fc.roe_min) if fc else 0.15
    roe_years_min = int(fc.roe_years_min) if fc else 3
    roe_max_std = float(fc.roe_max_std) if fc else 0.08

    years = (financials or {}).get("years") or []
    if len(years) < 2:
        return None
    years = years[:4]  # most recent first

    roe = _roe_series(financials, years)
    roe_years_ok = sum(1 for y in years if roe.get(y, -1) >= roe_min)
    roe_values = list(roe.values())
    # Population std (no ddof) — a descriptive spread over the fixed set of
    # years available, not an estimate of a larger population.
    if len(roe_values) >= 2:
        mean_roe = sum(roe_values) / len(roe_values)
        roe_std = (
            sum((v - mean_roe) ** 2 for v in roe_values) / len(roe_values)
        ) ** 0.5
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
    # `debt.get(y)` truthiness (not `is not None`) dropped a debt-free
    # year (debt == 0.0 is falsy) from de_series entirely -- a genuinely
    # debt-free company (every year 0.0) ended up with an EMPTY series
    # and was rejected as "debt/equity rising", a fabricated reason for
    # exactly the population this screen exists to find (plan 11 review
    # remediation step 24a). `equity.get(y)` stays a truthy check: zero
    # equity is a divide-by-zero, not a meaningful debt-free reading.
    de_series = [
        debt[y] / equity[y] for y in years if debt.get(y) is not None and equity.get(y)
    ]
    # de_series is most-recent-first (years is descending); flat-or-falling
    # means the most recent reading isn't meaningfully above the oldest one.
    de_unknown = len(de_series) < 2
    de_flat_or_falling = not de_unknown and de_series[0] <= de_series[-1] * 1.05

    reasons: list[str] = []
    missed_gates: list[str] = []
    passed = True

    # Evaluate the ROE-consistency rule over the years actually AVAILABLE:
    # with only 2 years of data, requiring ">=3 of 4" is unmeetable and would
    # auto-fail on thinness, not on quality. Cap the requirement at the number
    # of years present and flag the thinness instead.
    n = len(years)
    if n < roe_years_min:
        missed_gates.append(
            f"ROE only {n} yrs available (rule assumes {roe_years_min} of 4)"
        )
    roe_years_required = min(roe_years_min, n)
    if roe_years_ok < roe_years_required:
        passed = False
        msg = f"ROE >={roe_min*100:.0f}% in only {roe_years_ok}/{n} years"
        reasons.append(msg)
        missed_gates.append(msg)
    else:
        reasons.append(f"ROE >={roe_min*100:.0f}% in {roe_years_ok}/{n} years")

    if roe_std is None or roe_std > roe_max_std:
        passed = False
        msg = "ROE too volatile year to year for a durable compounder"
        reasons.append(msg)
        missed_gates.append(msg)
    else:
        reasons.append(f"ROE consistent (std {roe_std*100:.1f} pts)")

    if rev_cagr is None or rev_cagr <= 0:
        passed = False
        msg = "revenue CAGR not positive"
        reasons.append(msg)
        missed_gates.append(msg)
    else:
        reasons.append(f"revenue CAGR {rev_cagr*100:+.1f}%/yr")

    if profit_cagr is None or profit_cagr <= 0 or not no_collapse_year:
        passed = False
        msg = "profit growth not clean (a collapse year, or negative CAGR)"
        reasons.append(msg)
        missed_gates.append(msg)
    else:
        reasons.append(f"profit CAGR {profit_cagr*100:+.1f}%/yr, no collapse year")

    if de_unknown:
        passed = False
        msg = "debt/equity unknown — fewer than 2 usable years of debt/equity data"
        reasons.append(msg)
        missed_gates.append(msg)
    elif not de_flat_or_falling:
        passed = False
        msg = "debt/equity rising"
        reasons.append(msg)
        missed_gates.append(msg)
    else:
        reasons.append("debt/equity flat or falling")

    return {
        "passed": passed,
        "reasons": reasons,
        "missed_gates": missed_gates,
        "roe_years_ok": roe_years_ok,
        "roe_std": round(roe_std, 4) if roe_std is not None else None,
        "revenue_cagr_pct": round(rev_cagr * 100, 1) if rev_cagr is not None else None,
        "profit_cagr_pct": (
            round(profit_cagr * 100, 1) if profit_cagr is not None else None
        ),
    }


def durability_score(quality: dict) -> float:
    """Single ranking scalar (0-100, higher better) from
    quality_durability_score's already-computed components -- only ever
    called on a candidate that already passed every gate, so this ranks
    among winners rather than re-deciding pass/fail (plan 11 review
    remediation step 7 -- the dashboard panel needs a real sort key; the
    README's "ranked list" claim was previously alphabetical only)."""
    roe_consistency = 100 - min((quality.get("roe_std") or 0) * 1000, 100)
    revenue_growth = min(max(quality.get("revenue_cagr_pct") or 0, 0), 40) / 40 * 100
    profit_growth = min(max(quality.get("profit_cagr_pct") or 0, 0), 40) / 40 * 100
    score = 0.4 * roe_consistency + 0.3 * revenue_growth + 0.3 * profit_growth
    return round(score, 1)


def screen_compounders(
    provider, cfg, symbols: list[str] | None = None, years: float = 5.0
) -> list[dict]:
    """Full quality-durability screen, shared by `screener compounders`
    (cli.py::cmd_compounders, --years default 5) and the web app's
    post-scan deep-data stage (plan 11 review remediation step 6) so the
    two surfaces can never drift. Fetches long_lookback_days-deep history
    per shortlisted candidate to verify a genuine weekly Stage 2 read --
    callers must run this out of band, never inline in a fast scan."""
    from ..cli import _universe_asof
    from ..core.features import FeatureContext, FeatureEngine
    from ..data.providers import build_provider_stack
    from ..regime import compute_sector_rs

    uni = _universe_asof(cfg, years)
    if symbols:
        uni = uni[uni["symbol"].isin([s.upper() for s in symbols])]

    benchmark = provider.get_benchmark_ohlcv(int(cfg.data.lookback_days))
    histories, meta = {}, {}
    for row in uni.itertuples(index=False):
        try:
            histories[row.symbol] = provider.get_ohlcv(
                row.symbol, int(cfg.data.lookback_days)
            )
            meta[row.symbol] = (row.name, row.industry)
        except Exception:
            continue

    sector_rs = compute_sector_rs(
        histories,
        {s: meta[s][1] for s in histories},
        benchmark,
        int(cfg.sector.rs_period),
    )
    from ..shareholding import load_shareholding

    ctx = FeatureContext(
        benchmark=benchmark, sector_rs=sector_rs, shareholding=load_shareholding()
    )
    stack = build_provider_stack(cfg, override_primary=provider)
    engine = FeatureEngine(stack, cfg)
    strat = CompounderStrategy(cfg)
    # This is the SCREEN: keep flagged near-misses in the ranked shortlist
    # rather than dropping a name on a single gate it missed (free fundamental
    # data is too thin to hard-gate on). The fast scan leaves this unset and
    # keeps the strict gate.
    strat.include_near_misses = True

    candidates = []
    for sym, df in histories.items():
        name, industry = meta[sym]
        try:
            features = engine.compute_symbol(sym, df, ctx, industry=industry)
            features["name"] = name
        except Exception:
            continue
        res = strat.evaluate(features, ctx=ctx)
        if res:
            res["name"] = name
            candidates.append(res)

    # Gate the shortlist on a GENUINE weekly Stage 2 classification (plan 11
    # step 29) -- the daily-only stage gate above uses the ordinary
    # scan-depth history, nowhere near the 150+ weekly bars classify_stage
    # needs on its own timeframe. Only fetched for the (already cheap-gated)
    # shortlist, not the whole scanned universe.
    if candidates:
        from ..indicators.engine import compute_snapshot
        from ..narrative import analyze_narrative

        long_days = int(cfg.data.get("long_lookback_days", 2500))
        long_benchmark = provider.get_benchmark_ohlcv(long_days)
        verified = []
        for c in candidates:
            sym = c["symbol"]
            try:
                long_df = provider.get_ohlcv(sym, long_days)
                snap = compute_snapshot(histories[sym], benchmark, cfg)
                result = analyze_narrative(
                    sym,
                    histories[sym],
                    benchmark,
                    snap,
                    cfg,
                    long_df=long_df,
                    long_benchmark=long_benchmark,
                )
            except Exception:
                continue
            weekly_stage = (
                (result.timeframe_views.get("weekly") or {}).get("stage")
                if result
                else None
            )
            if weekly_stage == 2:
                c["weekly_stage_verified"] = True
                verified.append(c)
        candidates = verified

    for c in candidates:
        c["durability_score"] = durability_score(c["quality"])
    return candidates


def ocf_pat_check(
    fundamentals_raw: dict, financials: dict, cfg
) -> tuple[bool, float | None]:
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
        {
            "price_history",
            "snapshot",
            "stage",
            "narrative",
            "fundamental_quality",
            "annual_financials",
            "sector_strength",
        }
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

        # Promoter pledge veto (plan 11 review remediation step 22e,
        # decision 5): this screen deliberately skips filters/risk.py::
        # risk_vetoes entirely (see class docstring -- those vetoes target
        # momentum blow-offs, which would wrongly disqualify a real
        # compounder), so wiring risk_vetoes wouldn't reach this screen.
        # Pledge risk is orthogonal to that rationale and arguably matters
        # MORE for a multi-year hold -- checked directly instead.
        from ..shareholding import DEFAULT_PLEDGE_VETO_THRESHOLD_PCT, pledge_veto

        pledge_threshold = float(
            cfg.get("shareholding", {}).get(
                "pledge_veto_threshold_pct", DEFAULT_PLEDGE_VETO_THRESHOLD_PCT
            )
        )
        if pledge_veto(features.get("shareholding"), pledge_threshold):
            return None

        stage_info = features.get("stage")
        sub_stage = stage_info.get("sub_stage") if stage_info else None
        if sub_stage not in ("2A", "2B"):
            return None

        # Durability gates: when run as the SCREEN (screen_compounders sets
        # `include_near_misses`), a candidate is kept and RANKED even when it
        # misses a gate, with `missed_gates` naming exactly what it missed —
        # so a near-miss on thin free data is shown flagged rather than
        # silently dropped. In the ordinary fast scan the strict gate stands
        # (a main-scan compounder pick must clear every gate), so this change
        # does not alter fast-scan output. Only < 2 years of annual data
        # (quality is None) drops a name outright — nothing to rank on.
        include_near_misses = getattr(self, "include_near_misses", False)
        financials = features.get("annual_financials")
        quality = quality_durability_score(financials, self.cfg)
        if quality is None:
            return None
        missed_gates = list(quality["missed_gates"])

        ocf_ok, ocf_ratio = ocf_pat_check(
            features.get("fundamentals_raw") or {}, financials, self.cfg
        )
        ocf_thresh = float(fc.ocf_pat_min) if fc else 0.7
        if not ocf_ok:
            missed_gates.append(
                "no cash-flow data"
                if ocf_ratio is None
                else f"OCF/PAT {ocf_ratio} < {ocf_thresh}"
            )

        sector_rs = features.get("sector_strength")
        if sector_rs is not None and sector_rs <= 0:
            missed_gates.append(f"sector RS {sector_rs:+.1f}% (not outperforming)")

        if missed_gates and not include_near_misses:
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
                {
                    "label": "initial entry",
                    "level": current_price,
                    "note": "enter now at market",
                },
                {
                    "label": "add on 150-MA pullback",
                    "level": round(pullback_level, 2) if pullback_level else None,
                    "note": "add if price pulls back to the rising 150-day MA",
                },
                {
                    "label": "add on 52-week-high breakout",
                    "level": round(breakout_level, 2) if breakout_level else None,
                    "note": "add on a sustained breakout above the 52-week high, "
                    "on rising volume",
                },
            ],
        }

        why = list(quality["reasons"])
        if ocf_ok:
            why.append(f"OCF/PAT {ocf_ratio}")
        why.append(f"stage {sub_stage} ({stage_info.get('maturity_label')})")
        if sector_rs is not None and sector_rs > 0:
            why.append(f"sector relative strength {sector_rs:+.1f}%")
        risks = [
            "quality metrics are trailing/historical, not forward-looking",
            "screen, not backtested advice — no walk-forward evidence for "
            "this screen yet (see plan 11 step 28)",
        ]

        # durability_score is the single ranking scalar for this screen (no
        # numeric price target by design). Exposed as score.total too so the
        # candidate sorts wherever generic strategy candidates are ranked by
        # score (e.g. platform.run); screen_compounders re-derives the same
        # value into durability_score for its own ranked panel.
        dscore = durability_score(quality)

        return {
            "symbol": features["symbol"],
            "industry": features.get("industry", ""),
            "status": "candidate",
            "strategy": self.name,
            "strategy_label": self.label,
            "horizon": self.horizon,
            "trade_plan": trade_plan,
            "quality": quality,
            "score": {"total": dscore},
            "durability_score": dscore,
            "full_match": not missed_gates,
            "missed_gates": missed_gates,
            "explanation": {
                "why_selected": why,
                "missed_gates": missed_gates,
                "possible_risks": risks,
                "invalidation_level": None,
            },
            "honesty_label": "screen, not backtested advice",
        }
