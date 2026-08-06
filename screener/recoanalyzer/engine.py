"""Recommendation analysis engine.

Independent due diligence on externally-recommended stocks. The service
name never enters any calculation — identical quantitative standards for
every source. All components reuse the platform's deterministic engines
(features, regime, risk, calibration), so every number is reproducible
and traceable.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import datetime

import pandas as pd

from ..calibration import attach_evidence, load_calibration
from ..config import Config
from ..core.features import FeatureEngine
from ..data.providers import build_provider_stack
from ..data.universe import load_constituents
from ..filters.risk import risk_quality_score, risk_vetoes
from ..filters.trend import trend_score
from ..fundamentals.engine import (
    corrected_eps_growth,
    earnings_surprise_and_reaction,
    fundamental_score,
    quarterly_earnings_summary,
)
from ..fundamentals.valuation import (
    implied_exit_pe,
    peg_ratio,
    pe_percentile,
    pe_vs_sector_median,
)
from ..scoring.scorer import momentum_score, relative_strength_score, volume_score
from ..shareholding import (
    DEFAULT_PLEDGE_VETO_THRESHOLD_PCT,
    load_shareholding,
    pledge_veto,
)
from .decision import (
    build_changed,
    conviction_score,
    horizon_class,
    map_position_verdict,
    resolve_call,
    size_for_call,
    timing_score,
)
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

        # Valuation context (plan 11 step 31): PE percentile vs the stock's
        # OWN long-price history, needed for the implied-exit-multiple gate.
        # Reuses the long-fetch pattern Phase 3 added for compounders
        # (`data.long_lookback_days`) rather than a separate long-history
        # path — but fetched only for THIS BATCH's few symbols, never the
        # full universe, so it stays cheap regardless of batch size.
        long_days = int(cfg.data.get("long_lookback_days", 2500))
        long_histories: dict[str, pd.DataFrame] = {}
        for sym in symbols:
            try:
                long_histories[sym] = self.stack.primary.get_ohlcv(sym, long_days)
            except Exception:
                pass  # degrade gracefully — that symbol's PE percentile is just None

        # Peer PEs per sector, for the PE-vs-sector-median check — same
        # min_sector_peers gate as sector_peer_counts below, to avoid a
        # self-referential "median" with few peers.
        industry_pe_peers: dict[str, list[float]] = {}
        for sym in histories:
            try:
                pe_val = self.stack.primary.get_fundamentals(sym).get("pe")
            except Exception:
                pe_val = None
            if pe_val is not None:
                industry_pe_peers.setdefault(industry_map.get(sym, ""), []).append(pe_val)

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
        # Peer count per sector WITHIN this recommendation batch — the same
        # population compute_sector_rs() averaged over. With few peers (or
        # just the symbol itself), "sector strength" is circular: the
        # symbol's own return relative to the benchmark. Gate the standalone
        # sector component on a minimum peer count instead.
        sector_peer_counts = Counter(
            industry_map.get(s, "") for s in histories
        )
        min_sector_peers = int(cfg.reco_analyzer.get("min_sector_peers", 3))

        # Promoter pledge P1 veto (plan 11 step 34, decision 5): manual
        # quarterly CSV only, dormant until provided — same pattern as
        # earnings.csv. A single cheap file read for the whole batch.
        shareholding = load_shareholding()

        # Position awareness (specs/recommendation-analyzer-revamp.md): a
        # symbol the user ALREADY OWNS must never be handed a buy call — its
        # call comes from monitor.py's exit rulebook instead. One cheap file
        # read for the whole batch, same pattern as load_shareholding above.
        # A missing/unreadable positions.yaml is a no-op: nothing is known to
        # be held, so every call stays buy-side exactly as before this feature.
        positions: dict[str, dict] = {}
        try:
            from ..monitor import load_positions

            positions = {
                p["symbol"]: p for p in load_positions(str(cfg.ui.positions_file))
            }
        except Exception:
            pass  # degrade gracefully — no holdings known, so no HOLD/SELL calls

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
                sector_peer_counts,
                min_sector_peers,
                long_histories.get(rec.symbol),
                industry_pe_peers,
                shareholding.get(rec.symbol),
                positions.get(rec.symbol),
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
        sector_peer_counts: Counter,
        min_sector_peers: int,
        long_df: pd.DataFrame | None = None,
        industry_pe_peers: dict[str, list[float]] | None = None,
        shareholding_row: dict | None = None,
        position_row: dict | None = None,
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
        delivery = None
        if dims["analysis_delivery_data"]["enabled"]:
            # Plan 11 step 34: volume_score previously omitted delivery %
            # entirely here (unlike the main scan pipeline's momentum
            # strategy, which already passed it) — same capability-gated
            # fetch pattern as everywhere else this optional data is used.
            delivery_provider = self.stack.provider_for("delivery_data")
            delivery = (
                delivery_provider.get_delivery_data(rec.symbol)
                if delivery_provider
                else None
            )
        v_score, v_reasons = volume_score(
            df, snap, cfg,
            delivery["pct"] if delivery else None,
            delivery.get("trend") if delivery else None,
        )
        # Sector is scored ONCE, as its own standalone weighted component
        # below — it must not also blend into relative_strength_score (that
        # blend is for callers like the main scan pipeline that have no
        # separate "sector" component at all).
        rs_score, rs_reasons = relative_strength_score(snap, cfg)
        r_score, r_reasons = risk_quality_score(df, snap, cfg)

        qr = None
        qf_for_surprise = None
        if rec.manual_quarterly:
            # User-corrected figures take precedence over the provider's
            # data — source quarterly financials (yfinance) can diverge
            # from official filings, especially for banks/NBFCs.
            qr = rec.manual_quarterly
        elif dims["analysis_quarterly_results"]["enabled"]:
            qf_for_surprise = self.stack.primary.get_quarterly_financials(rec.symbol)
            qr = quarterly_earnings_summary(qf_for_surprise)
        e_score = _earnings_trend_score(qr)

        # Self-referential earnings surprise + price reaction (plan 11
        # step 33) — feeds the fundamental-deterioration health branch
        # below. "Self-referential": actual vs. this stock's OWN trailing
        # trend, not a street-consensus estimate (unavailable to this
        # platform) — always labelled as such.
        surprise = (
            earnings_surprise_and_reaction(qf_for_surprise, df)
            if qf_for_surprise
            else None
        )

        fq = feats.get("fundamental_quality")
        if qr and qr.get("eps_yoy_pct") is not None:
            # Prefer the quarterly filing's own EPS trend (already fetched
            # above for the earnings component) over yfinance's separate
            # .info earningsGrowth field, which for several NSE names
            # reports a materially different number for the same period.
            fund = corrected_eps_growth(
                self.stack.primary.get_fundamentals(rec.symbol), qr
            )
            fq_score, fq_pos, fq_neg = fundamental_score(fund, industry, cfg)
            fq = {"score": fq_score, "positives": fq_pos, "concerns": fq_neg}
        f_score = fq["score"] if fq else 50.0
        sector_rs = feats.get("sector_strength")
        sector_peers = sector_peer_counts.get(industry, 0)
        # The peer-count circularity gate exists because a constituent-
        # averaged sector RS derived FROM this import's own recommended
        # peers would be self-referential below a minimum peer count.
        # An index-sourced value (plan 11 review remediation step 20) came
        # from a genuine NSE sector index, never from these peers, so it
        # was never self-referential and the gate doesn't apply to it.
        sector_index_sourced = bool(feats.get("sector_strength_index_sourced"))
        sector_available = sector_rs is not None and (
            sector_index_sourced or sector_peers >= min_sector_peers
        )
        if sector_available:
            s_score = _clamp(60 + sector_rs * 5)
            sector_reason = (
                f"sector RS {sector_rs:+.1f}% vs Nifty, from the NSE sector index"
                if sector_index_sourced
                else f"sector RS {sector_rs:+.1f}% vs Nifty, from {sector_peers} "
                     f"recommended peers in {industry}"
            )
        else:
            s_score = 50.0
            sector_reason = (
                f"sector strength unavailable — only {sector_peers} recommended "
                f"peer(s) in {industry!r} (need >= {min_sector_peers} to avoid a "
                "self-referential score) — neutral 50"
            )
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

        # --- valuation gate (plan 11 step 31) ---------------------------------
        # "What PE does your target assume, and has this stock ever actually
        # traded there?" — the R:R math above never sanity-checked the
        # target against valuation at all; this closes that gap.
        fund_raw = feats.get("fundamentals_raw") or {}
        trailing_eps = fund_raw.get("eps")
        current_pe = fund_raw.get("pe")
        pe_pctl_info = pe_percentile(long_df, trailing_eps, current_pe)
        implied_pe = implied_exit_pe(eff_target, trailing_eps)
        peg = peg_ratio(current_pe, fund_raw.get("eps_growth"))
        peers = (industry_pe_peers or {}).get(industry, [])
        pe_sector = (
            pe_vs_sector_median(current_pe, peers)
            if len(peers) >= min_sector_peers
            else None
        )
        valuation_flag = None
        if pe_pctl_info is not None and implied_pe is not None:
            p90 = pe_pctl_info["p90"]
            if implied_pe > p90:
                valuation_flag = (
                    f"target implies a {implied_pe:.1f}x PE — above this stock's "
                    f"own ~90th-percentile historical multiple ({p90:.1f}x, proxy "
                    f"over {pe_pctl_info['n']} sessions at today's trailing EPS)"
                )
        valuation = {
            "current_pe": current_pe,
            "trailing_eps": trailing_eps,
            "pe_percentile_own_history": pe_pctl_info,
            "implied_exit_pe": implied_pe,
            "peg": peg,
            "pe_vs_sector": pe_sector,
            "valuation_flag": valuation_flag,
        }

        # --- conviction inputs (specs/recommendation-analyzer-revamp.md) ------
        # Multi-year durability, reusing the compounders screen's OWN gates
        # (ROE consistency, clean profit/revenue CAGR, flat-or-falling
        # leverage, OCF/PAT) rather than inventing a second quality model.
        # `annual_financials` is ALREADY in `feats` whenever the provider
        # declares that capability (core/features.py) — this adds no fetch.
        # Each call degrades independently and `conviction_basis` reports
        # which of the two happened, so a name with no multi-year record can
        # never read like a verified one.
        from ..strategies.compounder import (
            durability_score,
            ocf_pat_check,
            quality_durability_score,
        )

        financials = feats.get("annual_financials")
        quality = durability = ocf_pat_ratio = None
        try:
            quality = quality_durability_score(financials, cfg)
            if quality is not None:
                durability = durability_score(quality)
        except Exception:
            # degrade gracefully — no durability vote; basis says "single-period"
            quality = durability = None
        if financials:
            try:
                _, ocf_pat_ratio = ocf_pat_check(fund_raw, financials, cfg)
            except Exception:
                ocf_pat_ratio = None  # degrade gracefully — no cash-quality vote

        target_progress = None
        if rec.target and rec.target > entry_eff:
            target_progress = _clamp(
                (current - entry_eff) / (rec.target - entry_eff) * 100, -100, 100
            )

        # --- health (ordered deterministic rules) ---------------------------
        vetoes = risk_vetoes(df, snap, cfg)
        if valuation_flag:
            # The implied-exit-multiple check participates in the same
            # veto-driven "Avoid" verdict path as every other risk flag
            # (see `_verdict` below) — a target that assumes a PE this
            # stock has never actually traded at is a real reason to
            # distrust the call, not a cosmetic footnote.
            vetoes = list(vetoes) + [valuation_flag]
        pledge_threshold = float(
            cfg.get("shareholding", {}).get(
                "pledge_veto_threshold_pct", DEFAULT_PLEDGE_VETO_THRESHOLD_PCT
            )
        )
        pledge_flag = pledge_veto(shareholding_row, pledge_threshold)
        if pledge_flag:
            # The P1 pledge veto (plan 11 step 34, decision 5) — fires
            # only when shareholding.csv actually covers this symbol
            # (dormant otherwise, never guessed).
            vetoes = list(vetoes) + [pledge_flag]
        horizon_days = _parse_horizon_days(rec.metadata.get("horizon"))
        max_age = (
            horizon_days
            if horizon_days is not None
            else int(ra.max_age_days.get(rec.rec_type, 365))
        )
        extended = gain_pct > float(ra.extension_pct)
        # Fundamental-deterioration branch (plan 11 step 33): previously a
        # results MISS could not move a call's health status at all — the
        # health ladder was purely price/score-driven. A large miss vs.
        # the stock's OWN trailing trend, confirmed by a negative price
        # reaction (so it isn't just a noisy self-referential number),
        # earns the same "Deteriorated" label the score-based rule below
        # already uses.
        results_miss = bool(
            surprise is not None
            and surprise["surprise_pct"] <= -15
            and (surprise.get("reaction_5d_pct", surprise.get("reaction_1d_pct")) or 0) < 0
        )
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
        elif results_miss:
            health = "Deteriorated"
            reaction_pct = surprise.get("reaction_5d_pct", surprise.get("reaction_1d_pct"))
            health_reason = (
                f"Latest quarter missed its own 4-quarter trailing-trend "
                f"extrapolation by {surprise['surprise_pct']:+.1f}% (self-referential "
                f"baseline, not street consensus), and the stock reacted "
                f"{reaction_pct:+.1f}% over the sessions that followed — a real "
                f"fundamental deterioration, not just a technical wobble."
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

        # --- decision axes and the single call (specs/...-revamp.md) ----------
        # Two axes instead of one blended number: `conviction` answers "is this
        # worth OWNING at all", `timing` answers "should I act TODAY at this
        # price". The horizon decides which one leads, which is what stops a
        # multi-year holding being downgraded for the crime of having gone up
        # (decision._blocking_vetoes waives momentum-only flags when long).
        # `overall`/`health`/`verdict` above are untouched and still emitted —
        # this layer sits alongside them, it does not replace them.
        hclass = horizon_class(rec.rec_type, max_age, cfg)
        conviction, conviction_basis, conviction_reasons = conviction_score(
            quality,
            durability,
            f_score,
            e_score,
            valuation,
            ocf_pat_ratio,
            liq_score,
            cfg,
        )
        timing, timing_reasons = timing_score(
            t_score,
            m_score,
            v_score,
            rs_score,
            in_zone,
            dist_from_zone,
            compat,
            cfg,
        )
        # Hard vetoes: things no score may override. Both zero the conviction
        # axis rather than merely penalising it — an unsellable or pledged
        # position isn't a cheaper opportunity, it's not ownable.
        min_adtv = float(cfg.reco_analyzer.decision.get("min_adtv_crore", 1.0))
        conviction_veto = None
        if pledge_flag:
            conviction_veto = f"{pledge_flag}."
            conviction = 0.0
        elif snap["adtv_crore"] < min_adtv:
            conviction_veto = (
                f"it trades only ₹{snap['adtv_crore']:.1f} crore a day, below the "
                f"₹{min_adtv:.1f} crore floor needed to reliably get in and out."
            )
            conviction = 0.0
        # `valuation_flag` is deliberately NOT a blocking veto here: it is
        # already the single heaviest penalty on the conviction axis
        # (decision.valuation_discipline_score), so counting it again as a hard
        # AVOID would double-charge the same fact. `pledge_flag` is excluded
        # because rule 1 above already handles it as a veto.
        decision = resolve_call(
            conviction=conviction,
            timing=timing,
            hclass=hclass,
            cfg=cfg,
            conviction_veto=conviction_veto,
            position_call=self._position_call(position_row, ctx),
            health=health,
            expired=age_days > max_age,
            vetoes=[v for v in vetoes if v not in (valuation_flag, pledge_flag)],
            in_zone=in_zone,
            zone_hi=zone_hi,
            gain_pct=gain_pct,
        )
        size = size_for_call(decision["call"], hclass, current, eff_stop, cfg)
        changed = build_changed(
            rec.history, decision["call"], conviction, str(df.index[-1].date())
        )

        # --- historical evidence ----------------------------------------------
        holder = {"score": {"total": overall}}
        attach_evidence(holder, calibration, cfg)
        evidence = holder["evidence"]

        # confidence blends: how many components clear a "good" bar, the
        # overall score itself, AND how much of the fundamentals data we
        # actually got back (plan 11 step 30) — previously this was purely
        # a restatement of `overall`/component counts, so two calls with
        # identical scores but wildly different fundamentals coverage
        # (one fully data-backed, one running on neutral-50 guesses)
        # reported identical confidence. fundamental_coverage_pct is None
        # when the active provider doesn't supply fundamentals_detailed at
        # all (never attempted, as opposed to attempted-and-thin); treat
        # that as 0 coverage for this purpose — we still don't know.
        fund_derived = feats.get("fundamentals_derived")
        coverage_pct = (
            fund_derived.get("fundamental_coverage_pct") if fund_derived else 0.0
        ) or 0.0
        confidence = round(
            (sum(1 for v in components.values() if v >= 60) / len(components)) * 35
            + overall / 100 * 35
            + coverage_pct / 100 * 30,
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
                "fundamental_coverage_pct": round(coverage_pct, 1),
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
                "sector": [sector_reason],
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
            "valuation": valuation,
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
            # --- decision layer (specs/...-revamp.md) — additive; the five
            # fields above keep their exact prior meaning and consumers.
            "conviction": conviction,
            "conviction_basis": conviction_basis,
            "conviction_reasons": conviction_reasons,
            "timing": timing,
            "timing_reasons": timing_reasons,
            "horizon_class": hclass,
            "effective_horizon_days": max_age,
            "decision_score": decision["decision_score"],
            "call": decision["call"],
            # short + number-free, for the one-line action list; `call_reason`
            # carries the full numeric explanation for the detailed surfaces
            "call_headline": decision["call_headline"],
            "call_reason": decision["call_reason"],
            # These weights/thresholds were never validated on a holdout. The
            # UI must surface this — a retail reader acting on a one-word call
            # deserves to know it rests on judgment, not on measured edge.
            "call_calibrated": bool(
                cfg.reco_analyzer.decision.get("calibrated", False)
            ),
            "wait_for_price": decision["wait_for_price"],
            "waived_vetoes": decision["waived_vetoes"],
            "size": size,
            "position": (
                {
                    "held": True,
                    "entry_price": position_row.get("entry_price"),
                    "entry_date": str(position_row.get("entry_date"))[:10],
                    "book": position_row.get("book", "trading"),
                    "unrealized_pct": round(
                        (current / float(position_row["entry_price"]) - 1) * 100, 2
                    )
                    if position_row.get("entry_price")
                    else None,
                }
                if position_row
                else None
            ),
            "changed": changed,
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
        if surprise:
            result["earnings_surprise"] = surprise
        if shareholding_row:
            result["shareholding"] = dict(shareholding_row, pledge_veto=pledge_flag)
        lp = result["level_performance"] or {}
        repo.record_snapshot(
            rec.id,
            {
                "as_of": str(df.index[-1].date()),
                "overall": round(overall, 2),
                "health": health,
                "verdict": verdict,
                # `call`/`conviction` join the snapshot so the next run can diff
                # against them and report what changed (build_changed). Older
                # snapshots predate these keys and are skipped as "no prior".
                "call": decision["call"],
                "conviction": conviction,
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

    def _position_call(self, position_row, ctx) -> tuple[str, str] | None:
        """The call for a symbol the user ALREADY HOLDS, delegated to
        monitor.py — the platform's one exit rulebook. It dispatches "trading"
        (R-based momentum ladder) vs "core" (stage_trail) itself, per plan 11
        steps 25/26, so this is a relabelling of its verdict for a retail
        reader, never a second opinion on it.

        Returns None when the symbol isn't held, so the ordinary buy-side
        matrix runs unchanged. A failure to evaluate degrades to HOLD ("do
        nothing") — never to a buy call for something already owned.

        Note: `evaluate_position` re-fetches this symbol's OHLCV internally.
        That's a duplicate of the batch fetch, cached by `data.cache_ttl_hours`;
        threading a pre-fetched frame through monitor.py is a wider change and
        deliberately out of scope here."""
        if not position_row:
            return None
        try:
            from ..monitor import evaluate_position

            res = evaluate_position(
                position_row, self.stack.primary, ctx.benchmark, self.cfg
            )
        except Exception:
            return (
                "HOLD",
                "You already hold this, but the position could not be evaluated "
                "against fresh data — so there's nothing to act on until it can be.",
            )
        because = "; ".join(res.get("reasons", [])[:2])
        return (
            map_position_verdict(res.get("verdict", "")),
            f"You already hold this ({res.get('book', 'trading')} book, "
            f"{res.get('pnl_pct', 0):+.1f}% so far). Position rulebook says "
            f"{res.get('verdict')}" + (f": {because}." if because else "."),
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


_EARNINGS_TREND_WINSOR_PCT = 50.0  # cap a single quarter's growth reading before scoring


def _earnings_trend_score(qr: dict | None) -> float:
    """0-100 from YoY (or QoQ-fallback — see `quarterly_earnings_summary`)
    quarterly revenue/profit trend. Neutral 50 when the flag is off, the
    provider lacks the capability, or data is thin — same fallback
    pattern as the fundamentals/sector components.

    Two fixes over the naive `(revenue_pct + profit_pct) / 2` average
    (plan 11 step 33): (1) winsorize each reading at
    +/-`_EARNINGS_TREND_WINSOR_PCT`% before scoring — an unwinsorized
    reading can blow out to +100s of % purely from a low prior-year base,
    not a real trend; (2) weight PROFIT growth more heavily (70/30) than
    revenue growth rather than a flat average — a margin collapse (deeply
    negative profit growth) alongside base-effect-inflated revenue growth
    could previously average out to a falsely healthy positive score."""
    if not qr:
        return 50.0
    rev_pct = qr.get("revenue_yoy_pct")
    profit_pct = qr.get("profit_yoy_pct")
    if rev_pct is None and profit_pct is None:
        return 50.0
    cap = _EARNINGS_TREND_WINSOR_PCT
    rev_w = _clamp(rev_pct, -cap, cap) if rev_pct is not None else None
    profit_w = _clamp(profit_pct, -cap, cap) if profit_pct is not None else None
    if rev_w is not None and profit_w is not None:
        blended = 0.7 * profit_w + 0.3 * rev_w
    else:
        blended = profit_w if profit_w is not None else rev_w
    return _clamp(50 + blended * 2)  # +/-25% blended -> +/-50 pts from neutral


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
