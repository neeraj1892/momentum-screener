"""Recommendation analysis engine.

Independent due diligence on externally-recommended stocks. The service
name never enters any calculation — identical quantitative standards for
every source. All components reuse the platform's deterministic engines
(features, regime, risk, calibration), so every number is reproducible
and traceable.
"""

from __future__ import annotations

import re
from datetime import datetime

import pandas as pd

from ..calibration import attach_evidence, load_calibration
from ..config import Config
from ..core.features import FeatureEngine
from ..data.providers import build_provider_stack
from ..data.universe import load_constituents
from ..filters.risk import risk_quality_score, risk_vetoes
from ..filters.trend import trend_score
from ..fundamentals.engine import fundamental_score
from ..scoring.scorer import momentum_score, relative_strength_score, volume_score
from .models import TYPE_STYLE, Recommendation
from .repository import RecommendationRepository

# Regime-fit matrix: recommendation style x trend regime -> 0-100.
_COMPAT = {
    "momentum": {
        "Strong Bull": 95,
        "Bull": 90,
        "Sideways": 55,
        "Correction": 40,
        "Bear": 20,
    },
    "value": {
        "Strong Bull": 65,
        "Bull": 75,
        "Sideways": 80,
        "Correction": 95,
        "Bear": 88,
    },
    "neutral": {
        "Strong Bull": 70,
        "Bull": 70,
        "Sideways": 70,
        "Correction": 70,
        "Bear": 70,
    },
}

HEALTH_ORDER = [
    "Already achieved target",
    "Expired",
    "Too extended",
    "Deteriorated",
    "Improved",
    "Still attractive",
    "Neutral",
]


from ..core.utils import clamp as _clamp
from ..core.utils import grade as _grade_fn


class RecommendationAnalyzer:
    def __init__(self, cfg: Config, provider_override=None):
        self.cfg = cfg
        self.stack = build_provider_stack(cfg, override_primary=provider_override)
        self.features = FeatureEngine(self.stack, cfg)

    # ------------------------------------------------------------------ run

    def analyze(self, repo: RecommendationRepository) -> dict:
        cfg = self.cfg
        recos = repo.all()
        symbols = sorted({r.symbol for r in recos})

        universe = load_constituents(bool(cfg.universe.refresh_constituents))
        industry_map = dict(zip(universe["symbol"], universe["industry"]))

        histories, errors = {}, []
        for sym in symbols:
            try:
                histories[sym] = self.stack.primary.get_ohlcv(
                    sym, int(cfg.data.lookback_days)
                )
            except Exception as exc:
                errors.append({"symbol": sym, "error": str(exc)})

        ctx = self.features.build_context(
            histories, {s: industry_map.get(s, "") for s in histories}
        )
        regime = ctx.regime
        calibration = (
            load_calibration(cfg)
            if bool(cfg.reco_analyzer.flags.tracking_backtest)
            else None
        )

        dims = self._active_dimensions()

        results = []
        for rec in recos:
            if rec.symbol not in histories:
                results.append(
                    {
                        "id": rec.id,
                        "service": rec.service,
                        "symbol": rec.symbol,
                        "status": "error",
                        "error": "no market data",
                    }
                )
                continue
            res = self._analyze_one(
                rec,
                histories[rec.symbol],
                industry_map.get(rec.symbol, ""),
                ctx,
                calibration,
                repo,
                dims,
            )
            results.append(res)

        ok = [r for r in results if r.get("status") != "error"]
        ok.sort(key=lambda r: (-r["scores"]["overall"], r["symbol"], r["service"]))
        for i, r in enumerate(ok, 1):
            r["rank"] = i

        from ..core.utils import config_fingerprint

        report = {
            "generated": datetime.now().isoformat(timespec="seconds"),
            "config_hash": config_fingerprint(cfg),
            "regime": regime,
            "analysis_dimensions": dims,
            "results": ok + [r for r in results if r.get("status") == "error"],
            "portfolio_fit": self._portfolio_fit(ok, histories),
            "analytics": (
                build_analytics(repo.all())
                if bool(cfg.reco_analyzer.flags.tracking_performance)
                else None
            ),
            "errors": errors,
        }
        repo.store_analysis(report)
        return report

    def _active_dimensions(self) -> dict:
        """Which optional analysis dimensions are live vs dark, and why."""
        flags = self.cfg.reco_analyzer.flags
        caps = self.stack.capabilities
        needs = {
            "analysis_options_chain": "options_chain",
            "analysis_delivery_data": "delivery_data",
            "analysis_fii_dii": "fii_dii_flows",
            "analysis_market_breadth": "eod_prices",
            "analysis_quarterly_results": "fundamentals_detailed",
        }
        out = {}
        for flag, cap in needs.items():
            enabled = bool(flags.get(flag, False))
            available = cap in caps
            out[flag] = {
                "enabled": enabled and available,
                "reason": (
                    ""
                    if (enabled and available)
                    else (
                        "flag off" if not enabled else f"no provider supplies '{cap}'"
                    )
                ),
            }

        # Transcript/annual-report summarization: scaffolded, never live —
        # no provider declares 'concall_transcripts' and no LLM step exists.
        earnings_on = bool(self.cfg.experimental.get("earnings_analysis", False))
        has_transcripts = "concall_transcripts" in caps
        out["earnings_transcript_summary"] = {
            "enabled": earnings_on and has_transcripts,
            "reason": (
                ""
                if (earnings_on and has_transcripts)
                else "dark — needs transcript provider + experimental.earnings_analysis"
            ),
        }
        return out

    # ------------------------------------------------------- per-recommendation

    def _analyze_one(
        self,
        rec: Recommendation,
        df: pd.DataFrame,
        industry: str,
        ctx,
        calibration,
        repo,
        dims: dict,
    ) -> dict:
        cfg = self.cfg
        ra = cfg.reco_analyzer
        feats = self.features.compute_symbol(rec.symbol, df, ctx, industry)
        snap = feats["snapshot"]
        current = snap["close"]

        # --- timeline since recommendation -------------------------------
        # Imported recs may carry an unknown date or no advisory entry;
        # degrade gracefully instead of fabricating advisory data.
        rec_date = (
            rec.date if rec.date and rec.date != "unknown" else str(df.index[-1].date())
        )
        since = df.loc[df.index >= pd.Timestamp(rec_date)]
        price_at_reco = float(since["close"].iloc[0]) if len(since) else current
        repo.set_price_at_reco(rec.id, price_at_reco)
        entry_eff = rec.entry if rec.entry and rec.entry > 0 else price_at_reco
        highest = float(since["high"].max()) if len(since) else current
        lowest = float(since["low"].min()) if len(since) else current
        # guard: future-dated recommendations must not produce negative ages
        age_days = max(int((df.index[-1] - pd.Timestamp(rec_date)).days), 0)
        gain_pct = (current / entry_eff - 1) * 100
        target_hit = rec.target is not None and highest >= rec.target
        max_dd_since = (lowest / max(price_at_reco, 1e-9) - 1) * 100
        mfe_pct = (highest / entry_eff - 1) * 100  # max favorable excursion
        mae_pct = (lowest / entry_eff - 1) * 100  # max adverse excursion

        # --- component scores (identical standards for every source) -----
        t_score, t_reasons = trend_score(df, snap, cfg)
        m_score, m_reasons = momentum_score(snap, cfg)
        v_score, v_reasons = volume_score(df, snap, cfg)
        rs_score, rs_reasons = relative_strength_score(
            snap, cfg, feats.get("sector_strength")
        )
        r_score, r_reasons = risk_quality_score(df, snap, cfg)

        qr = None
        if rec.manual_quarterly:
            # User-corrected figures take precedence over the provider's
            # data — source quarterly financials (yfinance) can diverge
            # from official filings, especially for banks/NBFCs.
            qr = rec.manual_quarterly
        elif dims["analysis_quarterly_results"]["enabled"]:
            qr = _quarterly_language(
                self.stack.primary.get_quarterly_financials(rec.symbol)
            )
        e_score = _earnings_trend_score(qr)

        fq = feats.get("fundamental_quality")
        if qr and qr.get("eps_yoy_pct") is not None:
            # Prefer the quarterly filing's own EPS trend (already fetched
            # above for the earnings component) over yfinance's separate
            # .info earningsGrowth field, which for several NSE names
            # reports a materially different number for the same period.
            fund = dict(self.stack.primary.get_fundamentals(rec.symbol))
            fund["eps_growth"] = qr["eps_yoy_pct"] / 100
            fq_score, fq_pos, fq_neg = fundamental_score(fund, industry, cfg)
            fq = {"score": fq_score, "positives": fq_pos, "concerns": fq_neg}
        f_score = fq["score"] if fq else 50.0
        sector_rs = feats.get("sector_strength")
        s_score = _clamp(60 + sector_rs * 5) if sector_rs is not None else 50.0
        liq_score = _clamp(snap["adtv_crore"] / 100 * 100)
        vol_score = _clamp(
            100 - snap["atr_pct"] * 15 - max(snap["volatility_ann"] - 25, 0) * 1.5
        )

        style = TYPE_STYLE[rec.rec_type]
        compat = float(_COMPAT[style][ctx.regime["trend_regime"]])
        if ctx.regime["vol_regime"] == "High Volatility" and style == "momentum":
            compat = _clamp(compat - 15)
        elif ctx.regime["vol_regime"] == "Low Volatility" and style == "momentum":
            compat = _clamp(compat + 5)

        w = {k: float(v) for k, v in ra.weights.as_dict().items()}
        components = {
            "technical": round(t_score, 1),
            "momentum": round(m_score, 1),
            "volume": round(v_score, 1),
            "relative_strength": round(rs_score, 1),
            "fundamentals": round(f_score, 1),
            "volatility": round(vol_score, 1),
            "risk": round(r_score, 1),
            "sector": round(s_score, 1),
            "market_compatibility": round(compat, 1),
            "earnings": round(e_score, 1),
        }
        overall = sum(components[k] * w[k] for k in components)
        contributions = {k: round(components[k] * w[k], 2) for k in components}

        # --- entry validation ------------------------------------------------
        atr_val = snap["atr"]
        zone_lo = entry_eff - float(ra.buy_zone_atr) * atr_val
        zone_hi = entry_eff + float(ra.buy_zone_atr) * atr_val
        in_zone = zone_lo <= current <= zone_hi
        dist_from_zone = (
            0.0
            if in_zone
            else (
                (current / zone_hi - 1) * 100
                if current > zone_hi
                else (current / zone_lo - 1) * 100
            )
        )
        eff_stop = rec.stop_loss if rec.stop_loss else current - 2 * atr_val
        eff_target = (
            rec.target
            if rec.target
            else current * (1 + min(1.5 * snap["atr_pct"] * 3, 10.0) / 100)
        )
        risk_pct = max((current - eff_stop) / current * 100, 0.01)
        upside_pct = (eff_target / current - 1) * 100
        rr = round(upside_pct / risk_pct, 2)
        resistance_dist = snap["dist_to_52w_high_pct"]
        target_progress = None
        if rec.target and rec.target > entry_eff:
            target_progress = _clamp(
                (current - entry_eff) / (rec.target - entry_eff) * 100, -100, 100
            )

        # --- health (ordered deterministic rules) ---------------------------
        vetoes = risk_vetoes(df, snap, cfg)
        horizon_days = _parse_horizon_days(rec.metadata.get("horizon"))
        max_age = (
            horizon_days
            if horizon_days is not None
            else int(ra.max_age_days.get(rec.rec_type, 365))
        )
        extended = gain_pct > float(ra.extension_pct)
        if target_hit:
            health = "Already achieved target"
            health_reason = (
                f"Price has already reached the ₹{rec.target:.2f} target "
                f"(hit {mfe_pct:+.1f}% from entry at its peak since the call)."
            )
        elif age_days > max_age:
            health = "Expired"
            basis = (
                f"the source's own stated timeframe for this call ({horizon_days} days)"
                if horizon_days is not None
                else f"the usual shelf life for a '{rec.rec_type}' call ({max_age} days)"
            )
            health_reason = (
                f"This call is {age_days} days old, past {basis} — "
                f"considered too stale to act on now."
            )
        elif extended or (
            vetoes and any("extended" in v or "parabolic" in v for v in vetoes)
        ):
            health = "Too extended"
            health_reason = (
                f"Up {gain_pct:+.1f}% since entry — it's risen further/faster than "
                f"is comfortable to chase at this price."
            )
        elif overall < 45 or (current < entry_eff * 0.97 and t_score < 40):
            health = "Deteriorated"
            health_reason = (
                f"Score has fallen to {overall:.0f}/100"
                + (
                    f" and price has slipped {gain_pct:.1f}% below entry with a weakening chart"
                    if current < entry_eff * 0.97 and t_score < 40
                    else ""
                )
                + " — this no longer looks like the opportunity it was."
            )
        elif overall >= 65 and in_zone:
            health = "Still attractive"
            health_reason = (
                f"Score is strong ({overall:.0f}/100) and price is still within "
                f"the original buy zone."
            )
        elif current >= entry_eff and overall >= 60:
            health = "Improved"
            health_reason = (
                f"Price is above entry and the score has strengthened to "
                f"{overall:.0f}/100 since the call was made."
            )
        else:
            health = "Neutral"
            health_reason = (
                f"Nothing decisive either way — score {overall:.0f}/100, "
                f"{gain_pct:+.1f}% from entry."
            )

        # --- verdict ---------------------------------------------------------
        verdict, verdict_reason = self._verdict(
            rec,
            overall,
            compat,
            health,
            health_reason,
            in_zone,
            current,
            zone_hi,
            vetoes,
        )

        # --- historical evidence ----------------------------------------------
        holder = {"score": {"total": overall}}
        attach_evidence(holder, calibration, cfg)
        evidence = holder["evidence"]

        confidence = round(
            (sum(1 for v in components.values() if v >= 60) / len(components)) * 50
            + overall / 100 * 50,
            1,
        )

        result = {
            "id": rec.id,
            "service": rec.service,
            "symbol": rec.symbol,
            "stock": rec.stock,
            "rec_type": rec.rec_type,
            "rec_date": rec.date,
            "notes": rec.notes,
            "status": "ok",
            "scores": {
                "overall": round(overall, 2),
                "grade": _grade_fn(overall),
                "confidence": confidence,
                "components": components,
                "weights": w,
                "factor_contributions": contributions,
            },
            "component_reasons": {
                "technical": t_reasons[:3],
                "momentum": m_reasons[:3],
                "volume": v_reasons[:2],
                "relative_strength": rs_reasons[:2],
                "risk": r_reasons[:2],
                "fundamentals": (
                    fq["positives"][:3]
                    if fq
                    else ["fundamentals unavailable — neutral 50"]
                ),
                "market_compatibility": [
                    f"{rec.rec_type} ({style}-style) in "
                    f"{ctx.regime['trend_regime']} / {ctx.regime['vol_regime']} "
                    f"-> {compat:.0f}/100"
                ],
                "earnings": (
                    [qr["summary"]]
                    if qr
                    else ["quarterly data unavailable — neutral 50"]
                ),
            },
            "entry_validation": {
                "current_price": round(current, 2),
                "suggested_entry": round(entry_eff, 2),
                "entry_source": (
                    rec.levels.get("entry", {}).get("used")
                    if rec.levels
                    else ("advisory" if rec.entry else "price_at_reco")
                ),
                "buy_zone": (round(zone_lo, 2), round(zone_hi, 2)),
                "in_buy_zone": in_zone,
                "distance_from_buy_zone_pct": round(dist_from_zone, 2),
                "distance_from_entry_pct": round(gain_pct, 2),
                "stop_loss": round(eff_stop, 2),
                "distance_from_stop_pct": round(risk_pct, 2),
                "target": round(eff_target, 2),
                "distance_to_resistance_pct": round(resistance_dist, 2),
                "reward_risk": rr,
                "expected_return_pct": round(min(upside_pct, 25.0), 2),
                "buy_today": bool(
                    in_zone
                    and overall >= float(ra.min_score_buy)
                    and compat >= 50
                    and not target_hit
                ),
            },
            "timeline": {
                "price_at_reco": round(price_at_reco, 2),
                "highest_since": round(highest, 2),
                "lowest_since": round(lowest, 2),
                "current_gain_pct": round(gain_pct, 2),
                "max_drawdown_since_pct": round(max_dd_since, 2),
                "age_days": age_days,
                "target_achieved": target_hit,
                "target_progress_pct": (
                    round(target_progress, 1) if target_progress is not None else None
                ),
                "mfe_pct": round(mfe_pct, 2),
                "mae_pct": round(mae_pct, 2),
            },
            "levels": rec.levels or None,
            "level_comparison": _level_comparison(rec.levels),
            "level_performance": _level_performance(rec, df, entry_eff),
            "import_status": rec.import_status or None,
            "health": health,
            "health_reason": health_reason,
            "verdict": verdict,
            "verdict_reason": verdict_reason,
            "risk_metrics": {
                "atr_pct": round(snap["atr_pct"], 2),
                "beta": (
                    round(snap["beta"], 2) if snap["beta"] == snap["beta"] else None
                ),
                "volatility_ann_pct": round(snap["volatility_ann"], 1),
                "adtv_crore": round(snap["adtv_crore"], 1),
                "liquidity_score": round(liq_score, 1),
                "risk_vetoes": vetoes,
            },
            "historical_evidence": evidence,
            "regime_at_analysis": ctx.regime["trend_regime"],
        }
        if qr:
            result["quarterly_results"] = qr
        lp = result["level_performance"] or {}
        repo.record_snapshot(
            rec.id,
            {
                "as_of": str(df.index[-1].date()),
                "overall": round(overall, 2),
                "health": health,
                "verdict": verdict,
                "current_price": round(current, 2),
                "gain_pct": round(gain_pct, 2),
                "regime": ctx.regime["trend_regime"],
                "advisory_return_pct": (lp.get("advisory") or {}).get("return_pct"),
                "system_return_pct": (lp.get("system") or {}).get("return_pct"),
            },
        )
        return result

    def _verdict(
        self,
        rec,
        overall,
        compat,
        health,
        health_reason,
        in_zone,
        current,
        zone_hi,
        vetoes,
    ) -> tuple[str, str]:
        ra = self.cfg.reco_analyzer
        if health == "Expired":
            return "Expired", health_reason
        if health == "Already achieved target":
            return (
                "Too Late",
                "The target's already been hit, so there's no fresh entry to make here.",
            )
        if health == "Too extended":
            if overall >= 60:
                return "Wait for Pullback", (
                    f"Good underlying score ({overall:.0f}/100) but the price has run up "
                    f"too far, too fast — wait for it to cool off before entering."
                )
            return "Too Late", (
                f"Price has run up too far and the score ({overall:.0f}/100) isn't "
                f"strong enough to chase it anyway."
            )
        if vetoes or overall < 45 or health == "Deteriorated":
            if vetoes and overall >= 45 and health != "Deteriorated":
                # Score/health are otherwise fine — the vetoes alone are what's
                # blocking this. Show what it'd be without them so it's clear
                # what has to clear, not just a dead-end label.
                would_be, _ = self._verdict(
                    rec,
                    overall,
                    compat,
                    health,
                    health_reason,
                    in_zone,
                    current,
                    zone_hi,
                    [],
                )
                reason = (
                    f"Risk flags raised: {'; '.join(vetoes)}. Underlying score of "
                    f'{overall:.0f}/100 would otherwise qualify for "{would_be}" — '
                    f"it's these flags holding it back; re-running Analyze after "
                    f"they clear will reflect the change."
                )
            else:
                reason = (
                    f"Risk flags raised: {'; '.join(vetoes)}."
                    if vetoes
                    else f"Score is too low ({overall:.0f}/100) to recommend."
                )
            return "Avoid", reason
        if overall >= float(ra.min_score_strong_buy) and in_zone and compat >= 60:
            return "Strong Buy", (
                f"High score ({overall:.0f}/100), price is in the buy zone, and it "
                f"fits the current market regime well ({compat:.0f}/100 fit)."
            )
        if overall >= float(ra.min_score_buy) and (in_zone or current < zone_hi):
            return "Buy", (
                f"Solid score ({overall:.0f}/100) and the price is at or below a "
                f"reasonable entry level."
            )
        if overall >= 60 and rec.rec_type in ("accumulate", "long term"):
            return "Accumulate", (
                f"Decent score ({overall:.0f}/100) for a {rec.rec_type} call — suited "
                f"to buying in gradually rather than all at once."
            )
        if overall >= 60 and not in_zone and current > zone_hi:
            return "Wait for Pullback", (
                f"Decent score ({overall:.0f}/100) but price has moved above a "
                f"sensible entry zone — wait for a dip."
            )
        return "Watchlist", (
            f"Score ({overall:.0f}/100) isn't strong enough yet to act, but "
            f"keep an eye on it."
        )

    # ------------------------------------------------------------- portfolio ---

    def _portfolio_fit(
        self, results: list[dict], histories: dict[str, pd.DataFrame]
    ) -> dict:
        """Delegates portfolio construction to the shared RiskEngine —
        one portfolio constructor for the whole platform (review §17)."""
        cfg = self.cfg
        actionable = [
            r for r in results if r["verdict"] in ("Strong Buy", "Buy", "Accumulate")
        ]
        universe = load_constituents(bool(cfg.universe.refresh_constituents))
        imap = dict(zip(universe["symbol"], universe["industry"]))

        candidates = [
            {
                "symbol": r["symbol"],
                "industry": imap.get(r["symbol"], "Unknown"),
                "strategy": "recommendation",
                "score": {"total": r["scores"]["overall"]},
                "trade_plan": {
                    "current_price": r["entry_validation"]["current_price"],
                    "stop_loss": r["entry_validation"]["stop_loss"],
                    "reward_risk": r["entry_validation"]["reward_risk"],
                },
                "_service": r["service"],
                "_verdict": r["verdict"],
            }
            for r in actionable
        ]

        from ..core.risk import RiskEngine

        pf = RiskEngine(cfg).build_portfolio(candidates, histories)

        limit = int(cfg.reco_analyzer.shortlist_size)
        shortlist = [
            {
                "symbol": p["symbol"],
                "service": p["_service"],
                "verdict": p["_verdict"],
                "score": p["score"]["total"],
            }
            for p in pf["positions"][:limit]
        ]

        sectors: dict[str, list[str]] = {}
        for r in actionable:
            sectors.setdefault(imap.get(r["symbol"], "Unknown"), []).append(r["symbol"])
        betas = [
            r["risk_metrics"]["beta"]
            for r in actionable
            if r["risk_metrics"]["beta"] is not None
        ]

        return {
            "actionable": len(actionable),
            "shortlist": shortlist,
            "skipped": [
                {"symbol": x["symbol"], "reason": x["reason"]} for x in pf["excluded"]
            ],
            "duplicate_sector_exposure": {
                k: v for k, v in sectors.items() if len(v) > 1
            },
            "correlation_flags": pf["correlation_flags"],
            "beta": {
                "average": round(sum(betas) / len(betas), 2) if betas else None,
                "high_beta_names": [
                    r["symbol"]
                    for r in actionable
                    if (r["risk_metrics"]["beta"] or 0) > 1.1
                ],
            },
        }


_HORIZON_UNIT_DAYS = {"day": 1, "week": 7, "month": 30, "year": 365}


def _parse_horizon_days(text: str | None) -> int | None:
    """Extract a shelf-life day count from a free-form horizon string like
    '3 to 6 Months' or '9-12 Months' — takes the upper bound of any range
    given, since that's the source's own outer estimate for the call to play
    out. Returns None when unparseable (no number/unit found), so the caller
    falls back to the generic per-rec_type shelf life."""
    if not text:
        return None
    nums = [int(n) for n in re.findall(r"\d+", str(text))]
    unit_match = re.search(r"day|week|month|year", str(text), re.IGNORECASE)
    if not nums or not unit_match:
        return None
    return max(nums) * _HORIZON_UNIT_DAYS[unit_match.group(0).lower()]


def _quarterly_language(qf: dict | None) -> dict | None:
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


def _earnings_trend_score(qr: dict | None) -> float:
    """0-100 from YoY quarterly revenue/profit trend. Neutral 50 when the
    flag is off, the provider lacks the capability, or data is thin —
    same fallback pattern as the fundamentals/sector components."""
    if not qr:
        return 50.0
    pcts = [
        p
        for p in (qr.get("revenue_yoy_pct"), qr.get("profit_yoy_pct"))
        if p is not None
    ]
    if not pcts:
        return 50.0
    return _clamp(
        50 + (sum(pcts) / len(pcts)) * 2
    )  # +/-25% yoy -> +/-50 pts from neutral


def _level_comparison(levels: dict | None) -> list[dict] | None:
    """Advisory vs system side-by-side, when both exist. Display only —
    advisory values are never modified."""
    if not levels:
        return None
    out = []
    for field, lv in levels.items():
        adv, sys_s = lv.get("advisory"), lv.get("system")
        if adv is not None and sys_s is not None:
            out.append(
                {
                    "field": field,
                    "advisory": adv,
                    "system": sys_s["value"],
                    "difference_pct": lv.get("difference_pct"),
                    "explanation": f"system: {sys_s['reason']} "
                    f"[{sys_s['method']}, "
                    f"confidence {sys_s['confidence']:.0f}]",
                }
            )
    return out or None


def _level_performance(rec, df, entry_eff: float) -> dict | None:
    """What-if comparison: advisory levels vs system-suggested levels,
    evaluated with the SAME outcome walker used for pick history."""
    levels = rec.levels
    if not levels:
        return None
    sys_ok = all(
        (levels.get(f, {}).get("system") or {}).get("value")
        for f in ("entry", "target", "stop_loss")
    )
    if not sys_ok:
        return None
    from ..history import _evaluate_outcome

    rec_date = (
        rec.date if rec.date and rec.date != "unknown" else str(df.index[-1].date())
    )

    def run(entry, target, stop):
        pick = {
            "entry_price": entry,
            "stop_loss": stop,
            "target_1": target,
            "target_2": target,
            "picked_on": rec_date,
            "exit_window": [None, None],
        }
        r = _evaluate_outcome(pick, df)
        return {
            "status": r["status"],
            "return_pct": r["outcome"].get("return_pct"),
            "note": r["outcome"].get("note", ""),
        }

    sysl = {f: levels[f]["system"]["value"] for f in ("entry", "target", "stop_loss")}
    out = {"system": run(sysl["entry"], sysl["target"], sysl["stop_loss"])}
    adv = {
        f: levels.get(f, {}).get("advisory") for f in ("entry", "target", "stop_loss")
    }
    if adv["entry"] is not None and (adv["target"] or adv["stop_loss"]):
        out["advisory"] = run(
            adv["entry"],
            adv["target"] or sysl["target"],
            adv["stop_loss"] or sysl["stop_loss"],
        )
    return out


# ---------------------------------------------------------------- analytics ---


def build_analytics(recos: list[Recommendation]) -> dict:
    """Service performance statistics from stored timelines.

    Reporting only — these numbers never feed back into scoring.
    """
    per_service: dict[str, list[dict]] = {}
    for rec in recos:
        if not rec.history:
            continue
        latest = rec.history[-1]
        per_service.setdefault(rec.service, []).append(
            {
                "gain": latest.get("gain_pct", 0.0),
                "rec": rec,
                "regime": latest.get("regime", "?"),
            }
        )

    def stats(items: list[dict]) -> dict:
        gains = [i["gain"] for i in items]
        wins = [g for g in gains if g > 0]
        return {
            "recommendations": len(items),
            "avg_return_pct": round(sum(gains) / len(gains), 2) if gains else 0,
            "win_rate_pct": round(len(wins) / len(gains) * 100, 1) if gains else 0,
            "best_pct": round(max(gains), 2) if gains else 0,
            "worst_pct": round(min(gains), 2) if gains else 0,
        }

    services = {svc: stats(items) for svc, items in sorted(per_service.items())}
    by_regime: dict[str, list[dict]] = {}
    by_type: dict[str, list[dict]] = {}
    for items in per_service.values():
        for i in items:
            by_regime.setdefault(i["regime"], []).append(i)
            by_type.setdefault(i["rec"].rec_type, []).append(i)

    # Advisory-followed vs system-levels-followed comparison per service.
    adv_vs_sys = {}
    for svc, items in sorted(per_service.items()):
        pairs = [
            (
                i["rec"].history[-1].get("advisory_return_pct"),
                i["rec"].history[-1].get("system_return_pct"),
            )
            for i in items
            if i["rec"].history
        ]
        pairs = [(a, s) for a, s in pairs if a is not None and s is not None]
        if pairs:
            adv_vs_sys[svc] = {
                "n": len(pairs),
                "advisory_avg_return_pct": round(
                    sum(a for a, _ in pairs) / len(pairs), 2
                ),
                "system_avg_return_pct": round(
                    sum(s for _, s in pairs) / len(pairs), 2
                ),
            }

    ranked = sorted(services.items(), key=lambda kv: -kv[1]["avg_return_pct"])
    return {
        "note": "reporting only — never used in stock scoring",
        "advisory_vs_system": adv_vs_sys or None,
        "services": services,
        "best_service": ranked[0][0] if ranked else None,
        "worst_service": ranked[-1][0] if ranked else None,
        "by_regime": {k: stats(v) for k, v in sorted(by_regime.items())},
        "by_type": {k: stats(v) for k, v in sorted(by_type.items())},
    }
