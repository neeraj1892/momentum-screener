"""End-to-end scan pipeline.

Pass 1: load histories for the whole universe (cached on disk).
Pass 2: market context — breadth, sector relative strength, regime.
Pass 3: mode-appropriate analysis:
        bull/caution -> momentum screen (trend gate, risk vetoes, scoring)
        bear         -> value screen (quality + cheapness + stabilization)
Ranking is deterministic; the same inputs always give the same two picks.
"""

from __future__ import annotations

import logging
from dataclasses import asdict, dataclass, field
from pathlib import Path

import pandas as pd

from .config import Config
from .data.provider import MarketDataProvider
from .data.universe import load_constituents, passes_tradability
from .filters.risk import risk_vetoes
from .filters.trend import ema_alignment
from .indicators.engine import compute_snapshot
from .narrative.validate import validate_narrative, validate_narrative_cohort
from .regime import (
    _TREND_TO_LEGACY,
    assess_regime,
    compute_breadth,
    compute_sector_rs_enriched,
)
from .scoring.recommender import build_explanation, build_trade_plan, confidence_score
from .scoring.scorer import composite_score
from .scoring.value import (
    build_value_explanation,
    build_value_trade_plan,
    value_score,
    value_vetoes,
)

from .core.market_regime_intelligence import MarketRegimeIntelligence
from .core.orchestrator import StrategyOrchestrator
from .core.learning import AdaptiveLearningEngine
from .core.fusion import RecommendationFusionEngine
from .core.decision_engine import DecisionEngine

log = logging.getLogger(__name__)


@dataclass
class ScanResult:
    candidates: list[dict] = field(default_factory=list)  # scored, ranked
    rejected: list[dict] = field(default_factory=list)  # with reasons
    errors: list[dict] = field(default_factory=list)
    regime: dict = field(default_factory=dict)
    detected_regime: dict | None = None
    regime_overridden: bool = False
    sector_rs: dict = field(default_factory=dict)
    sector_table: list = field(default_factory=list)
    stage_buckets: dict[int, list[dict]] = field(default_factory=dict)
    narrative_index: dict[str, dict] = field(default_factory=dict)
    trade_today: dict | None = None
    new_entries_allowed: bool = True
    # The single trading date this whole scan is pinned to (the benchmark's
    # last completed session). Every scored symbol's history ends here, so a
    # re-scan of the same as_of is reproducible.
    as_of: str = ""
    # Size of the RS percentile reference cohort actually used this run --
    # recorded because every symbol's relative_strength score is measured
    # against it, so a change here moves scores with no change in the stocks.
    rs_cohort_size: int = 0

    def top_picks(self, n: int = 2) -> list[dict]:
        return self.candidates[:n]


def _align_to_as_of(df: pd.DataFrame, as_of) -> tuple[pd.DataFrame, str | None]:
    """Force one symbol's history onto the scan's pinned as-of date.

    Returns `(df, None)` when usable, or `(df, reason)` when the history ends
    before `as_of` — a stale cache entry whose relative strength would be
    measured over a different window than its peers'. Bars after `as_of` (an
    in-progress session on a symbol fetched later than the benchmark) are
    dropped so every symbol is read at the same moment.
    """
    if df.empty:
        return df, "empty history"
    last = df.index[-1]
    if last > as_of:
        df = df.loc[:as_of]
        if df.empty:
            return df, f"no bars at or before the scan date {as_of.date()}"
        last = df.index[-1]
    if last < as_of:
        return df, (
            f"history ends {last.date()}, scan is pinned to {as_of.date()} — "
            "stale cache entry, excluded rather than scored on a different "
            "window than its peers"
        )
    return df, None


def _resolve_as_of(benchmark, histories, min_coverage: float = 0.85):
    """The single session the whole scan is pinned to.

    Normally the benchmark's last bar, but Yahoo posts index EOD before equity
    EOD, so the benchmark can lead most equities by a session; pinning to it
    then drops every laggard (a benign data-timing skew culling a third of the
    universe). Instead pick the LATEST session (<= the benchmark's last bar)
    that at least `min_coverage` of the loaded universe reaches, so a
    one-session skew aligns everyone down rather than culling the laggards. The
    step-back is capped at ONE trading session (the benchmark's prior bar): a
    larger gap is genuine staleness, not the EOD-timing skew, and those names
    still fall out via `_align_to_as_of`. Falls back to the benchmark's last bar
    when nothing clears the floor (or there are no histories)."""
    bench_last = benchmark.index[-1]
    if not histories:
        return bench_last
    # never step back more than one trading session
    floor = benchmark.index[-2] if len(benchmark) >= 2 else bench_last
    n = len(histories)
    for d in sorted({df.index[-1] for df in histories.values()}, reverse=True):
        if d > bench_last or d < floor:
            continue
        covered = sum(1 for df in histories.values() if df.index[-1] >= d)
        if covered >= min_coverage * n:
            return d
    return bench_last


def _load_prior_scans(registry_path) -> list[dict]:
    """Previously saved scans, newest first — read ONCE per scan and shared by
    the incumbency tie-break and the cohort-change warning. The registry is a
    single JSON document (measured at 24 MB), so re-reading it per consumer is
    not free. Never raises: both consumers are optional diagnostics."""
    try:
        from .registry import JsonScanRegistry

        return JsonScanRegistry(path=registry_path).all_scans()
    except Exception:
        log.debug("prior-scan lookup skipped", exc_info=True)
        return []


def _warn_on_cohort_change(result: ScanResult, prior_scans: list[dict]) -> None:
    """Log when the RS reference cohort for the SAME as_of differs from the
    previous scan's. Measured: dropping 3 of 40 symbols moved the composite
    score of all 37 survivors, so a silent cohort change is a silent
    re-scoring of every stock. Diagnostic only."""
    previous = [
        s
        for s in prior_scans  # newest first
        if s.get("as_of") == result.as_of and s.get("rs_cohort_size")
    ]
    if not previous:
        return
    before = int(previous[0]["rs_cohort_size"])
    if before != result.rs_cohort_size:
        log.warning(
            "RS cohort for as_of %s changed %d -> %d symbols; every symbol's "
            "relative_strength percentile is measured against this set, so "
            "scores will differ from the previous scan without any stock "
            "having changed",
            result.as_of,
            before,
            result.rs_cohort_size,
        )


def _previous_picks(prior_scans: list[dict], cfg: Config) -> frozenset:
    """Symbols shown by the most recent PRIOR scan, used only to hold ties.
    Compares against the immediately-previous scan (not a running incumbency
    chain), so a pick that genuinely falls behind by more than `tie_epsilon`
    still loses its place on the next scan."""
    if not prior_scans:
        return frozenset()
    top_n = int(cfg.scoring.top_n) if cfg.get("scoring") else 5
    return frozenset(
        c["symbol"] for c in (prior_scans[0].get("candidates") or [])[:top_n]
    )


def _risk_metrics(snapshot: dict) -> dict:
    b = snapshot.get("beta")
    return {
        "atr_pct": round(snapshot["atr_pct"], 2),
        "beta": round(b, 2) if b == b and b is not None else None,
        "volatility_ann_pct": round(snapshot["volatility_ann"], 1),
        "adtv_crore": round(snapshot["adtv_crore"], 1),
    }


# ---------------------------------------------------------------------------
# Scan
# ---------------------------------------------------------------------------


def run_scan(
    provider: MarketDataProvider,
    cfg: Config,
    symbols: list[str] | None = None,
    regime_override: str | None = None,
    progress_callback=None,
    closed_returns: list[float] | None = None,
    registry_path: str | Path | None = None,
) -> ScanResult:
    """`progress_callback(scanned: int, total: int)`, if given, is invoked
    after each symbol's history is loaded — the web layer uses this to
    surface "scanning… N/total" instead of leaving the dashboard blank for
    the full run."""
    universe = load_constituents(bool(cfg.universe.refresh_constituents))
    if symbols:
        universe = universe[universe["symbol"].isin([s.upper() for s in symbols])]

    benchmark = provider.get_benchmark_ohlcv(int(cfg.data.lookback_days))
    result = ScanResult()

    # Pin the whole scan to ONE trading date. The price cache is per-symbol
    # with its own TTL, so without this a single scan could mix bars cached
    # last night with bars fetched minutes ago, over different-length windows
    # -- two scans of the "same" day then legitimately disagreed. That date is
    # resolved AFTER loading (see `_resolve_as_of`) to the session the universe
    # broadly shares, capped at the benchmark's last bar: Yahoo posts index EOD
    # before equity EOD, so pinning blindly to the benchmark culled every
    # equity lagging it by a session. Symbols still trailing the resolved date
    # are excluded with a named reason; anything past it is truncated back.
    # one read, shared by the cohort-change warning and the incumbency tie-break
    prior_scans = _load_prior_scans(registry_path)

    # Pass 1a: load raw histories (as_of alignment deferred to Pass 1b).
    raw_histories: dict[str, pd.DataFrame] = {}
    meta: dict[str, tuple[str, str]] = {}
    from .core.dataquality import check_ohlcv, repair_unadjusted_split

    total = len(universe)
    for i, row in enumerate(universe.itertuples(index=False), 1):
        try:
            df = provider.get_ohlcv(row.symbol, int(cfg.data.lookback_days))
            dq = check_ohlcv(df)
            # A >40% single-day move MAY be an unadjusted split rather than
            # a data error — attempt a repair before treating it as an
            # exclusion (plan 11 Phase 5 step 38c); only drop, with a
            # clearly distinguishable reason, if repair isn't confident.
            if dq and any("close-to-close move" in p for p in dq):
                df, repaired, reason = repair_unadjusted_split(df)
                if repaired:
                    dq = check_ohlcv(df)
                elif reason:
                    dq = [
                        p if "close-to-close move" not in p else f"{p} ({reason})"
                        for p in dq
                    ]
            if dq:
                result.errors.append(
                    {
                        "symbol": row.symbol,
                        "error": "; ".join(dq),
                        "stage": "data_quality",
                    }
                )
                continue
            raw_histories[row.symbol] = df
            meta[row.symbol] = (row.name, row.industry)
        except LookupError as exc:
            result.errors.append({"symbol": row.symbol, "error": str(exc)})
        except Exception as exc:
            log.warning("Failed to load %s: %s", row.symbol, exc)
            result.errors.append({"symbol": row.symbol, "error": repr(exc)})
        finally:
            if progress_callback is not None:
                progress_callback(i, total)

    # Resolve the scan date to the session the universe broadly shares, then
    # align every raw history to it (Pass 1b). A one-session index/equity data
    # skew now aligns everyone down instead of dropping the laggards.
    as_of = _resolve_as_of(
        benchmark, raw_histories, float(cfg.data.get("as_of_min_coverage", 0.85))
    )
    result.as_of = str(as_of.date())
    benchmark = benchmark.loc[:as_of]

    histories: dict[str, pd.DataFrame] = {}
    for sym, df in raw_histories.items():
        df, stale = _align_to_as_of(df, as_of)
        if stale is not None:
            result.errors.append(
                {"symbol": sym, "error": stale, "stage": "stale_history"}
            )
            meta.pop(sym, None)
            continue
        histories[sym] = df

    # Pass 2: Advanced market regime detection.
    breadth = (
        compute_breadth(histories)
        if len(histories) >= int(cfg.regime.get("breadth_min_universe", 100))
        else None
    )

    detected_regime = assess_regime(benchmark, cfg, breadth)

    if regime_override:
        # Mode must follow the same mapping auto-detection uses (regime.py's
        # _TREND_TO_LEGACY): Strong Bull/Bull -> momentum; Sideways/Correction
        # -> momentum (caution, not value); Bear -> value. Selecting the
        # auto-detected regime must be a no-op, so this must never diverge
        # from assess_regime. `label` keeps the user's exact selection
        # (not collapsed) so the UI can show what was actually chosen.
        legacy_label = _TREND_TO_LEGACY.get(
            regime_override.strip().title(), regime_override.lower()
        )
        effective_regime = dict(detected_regime)
        effective_regime["label"] = regime_override.lower()
        effective_regime["mode"] = (
            "value"
            if (legacy_label == "bear" and bool(cfg.regime.enabled))
            else "momentum"
        )
        effective_regime["notes"] = list(effective_regime.get("notes", [])) + [
            f"Regime overridden by user to: {regime_override}"
        ]
    else:
        effective_regime = detected_regime

    result.regime = effective_regime
    result.detected_regime = detected_regime
    result.regime_overridden = bool(regime_override)

    # "Trade today?" panel (plan 11 step 24) — composes engines that
    # already ran above (regime, breadth) plus the circuit breaker and
    # index-level distribution days/follow-through day. A failure here
    # must never abort the scan; it defaults to entries allowed.
    try:
        from .trade_today import build_trade_today

        result.trade_today = build_trade_today(
            benchmark, cfg, effective_regime, breadth, closed_returns
        )
        result.new_entries_allowed = bool(result.trade_today["new_entries_allowed"])
    except Exception:
        log.warning(
            "trade-today panel failed; defaulting to entries allowed", exc_info=True
        )
        result.trade_today = None
        result.new_entries_allowed = True

    # Build MarketRegime dataclass for the orchestrator (which still expects it)
    from .core.market_regime_intelligence import MarketRegime

    market_regime = MarketRegime(
        regime=effective_regime.get(
            "trend_regime", effective_regime.get("label", "Sideways")
        ),
        confidence=float(effective_regime.get("confidence", 0.7)),
        transition_probability=0.3,
        expected_persistence=20,
        notes=effective_regime.get("notes", []),
    )

    # Sector intelligence (plan 11 step 32): richer, index-based sector
    # numbers where the provider supports 'sector_indices', falling back to
    # the old constituent-derived compute_sector_rs otherwise.
    index_fetch_fn = (
        provider.get_index_ohlcv if "sector_indices" in provider.capabilities else None
    )
    result.sector_rs, _sector_rs_index_sourced = compute_sector_rs_enriched(
        histories,
        {s: meta[s][1] for s in histories},
        benchmark,
        int(cfg.sector.rs_period),
        index_fetch_fn,
    )

    # Sector rotation table (plan 11 step 32) for the dashboard — rank +
    # rank-change + quadrant per sector. Independent of the enrichment
    # above (that feeds scoring; this feeds display) so a fetch failure
    # here can never affect scan candidates, only the dashboard panel.
    result.sector_table = []
    if index_fetch_fn is not None:
        try:
            from .sector_intelligence import build_sector_table

            result.sector_table = build_sector_table(index_fetch_fn)
        except Exception:
            log.warning("sector rotation table build failed", exc_info=True)

    log.info(
        "Regime: %s, Confidence: %.2f",
        result.regime["label"],
        result.regime.get("confidence", 0.0),
    )

    from .data.providers import build_provider_stack
    from .core.features import FeatureEngine, FeatureContext
    from .strategies.base import build_strategies

    stack = build_provider_stack(cfg, override_primary=provider)
    engine = FeatureEngine(stack, cfg)
    from .shareholding import load_shareholding

    ctx = FeatureContext(
        benchmark=benchmark,
        breadth_pct=result.regime.get("breadth_pct"),
        sector_rs=result.sector_rs,
        shareholding=load_shareholding(),
        regime=result.regime,
    )

    orchestration_enabled = bool(
        cfg.get("experimental", {}).get("strategy_orchestration", False)
    )

    if orchestration_enabled:
        # Initialize Orchestrator
        learning_engine = AdaptiveLearningEngine(cfg)
        all_strategies = build_strategies(cfg)
        orchestrator = StrategyOrchestrator(cfg, all_strategies, learning_engine)

        # Get active strategies and their weights based on regime
        active_strategies = orchestrator.select_strategies(market_regime)

        # Pass 3: Evaluate multiple strategies concurrently
        all_candidates = []

        for sym, df in histories.items():
            name, industry = meta[sym]
            try:
                features = engine.compute_symbol(sym, df, ctx, industry=industry)
                features["name"] = name

                if not result.new_entries_allowed:
                    continue  # "Trade today?" says no new entries (plan 11 step 24)

                # Evaluate using all active strategies
                for strat_name, weight in active_strategies.items():
                    if strat_name not in all_strategies:
                        continue
                    strat = all_strategies[strat_name]
                    try:
                        res = strat.evaluate(features, ctx=ctx)
                        if res and res.get("status") == "candidate":
                            res["_strategy_weight"] = weight
                            all_candidates.append(res)
                        elif res:
                            result.rejected.append(res)
                    except Exception as strat_exc:
                        log.warning(
                            "Strategy %s failed for %s: %s", strat_name, sym, strat_exc
                        )

            except Exception as exc:
                log.warning("Failed to analyze %s: %s", sym, exc)
                result.errors.append({"symbol": sym, "error": repr(exc)})
                continue

        # Pass 4: Recommendation Fusion and Arbitration
        fusion_engine = RecommendationFusionEngine(cfg)
        fused_candidates = fusion_engine.fuse(all_candidates)

        # Use the fused candidates as the primary pool moving forward
        result.candidates = fused_candidates
    else:
        # Every enabled scored strategy runs every scan — regime mode is a
        # ranking hint, not a filter. Nothing to fuse or arbitrate here, so
        # orchestrator/fusion/decision-engine stay skipped (evidence-gated
        # behind the experimental flag above). `compounder` is the sole
        # exclusion: it's a pass/fail screen with no score that needs deep
        # annual-financials data, and runs in the post-scan stage instead
        # (plan 11 remediation step 6). Whether a strategy is enabled at all
        # remains a config/evidence decision (build_strategies already
        # applies strategies.<name>.enabled) -- this just stops the pipeline
        # from ignoring that config with a hardcoded momentum/value tuple.
        from .scoring.services import RankingService

        all_strategies = build_strategies(cfg)
        modes = [m for m in all_strategies if m != "compounder"]

        # Compute standardized features for every symbol first (needed both
        # for strategy evaluation below and, here, to build the reference
        # distribution for IBD-style RS percentile ranking).
        features_by_symbol: dict[str, dict] = {}
        narratives: list = []
        for sym, df in histories.items():
            name, industry = meta[sym]
            try:
                features = engine.compute_symbol(sym, df, ctx, industry=industry)
                features["name"] = name
                features_by_symbol[sym] = features
                stage = features.get("stage")
                if stage:
                    result.stage_buckets.setdefault(stage["stage"], []).append(
                        {
                            "symbol": sym,
                            "name": name,
                            "industry": industry,
                            **stage,
                        }
                    )
                narrative = features.get("narrative")
                if narrative:
                    narratives.append(narrative)
                    violations = validate_narrative(narrative)
                    if violations:
                        log.warning(
                            "Narrative consistency violations for %s: %s",
                            sym,
                            violations,
                        )
                    narrative_dict = asdict(narrative)
                    narrative_dict["consistency_warnings"] = violations
                    result.narrative_index[sym] = narrative_dict
            except Exception as exc:
                log.warning("Failed to analyze %s: %s", sym, exc)
                result.errors.append({"symbol": sym, "error": repr(exc)})

        # Cross-symbol check: a narrative field that never varies across the
        # cohort is not a score, however legal each individual value is. Only
        # this whole-scan view can catch that (plan: narrative resolution).
        cohort_violations = validate_narrative_cohort(narratives)
        if cohort_violations:
            log.warning(
                "Narrative cohort degeneracy across %d symbols: %s",
                len(narratives),
                cohort_violations,
            )

        # Percentile-rank RS against the scanned universe (self-calibrating
        # to whatever the market is doing this run) rather than the fixed
        # clamp curve — but only when the universe is large enough for a
        # percentile to be meaningful; smaller ad-hoc scans fall back to
        # the fixed curve automatically (ctx.universe_rs_values stays None).
        min_universe = (
            int(cfg.scoring.get("min_universe_for_percentile_rank", 30))
            if cfg.get("scoring")
            else 30
        )
        if len(features_by_symbol) >= min_universe:
            rs_periods = list(cfg.momentum.rs_periods)
            universe_rs_values: dict[int, list[float]] = {p: [] for p in rs_periods}
            for feats in features_by_symbol.values():
                snap = feats["snapshot"]
                for p in rs_periods:
                    rs = snap.get(f"rs_{p}d")
                    if rs is not None and rs == rs:
                        universe_rs_values[p].append(rs)
            ctx.universe_rs_values = universe_rs_values
            result.rs_cohort_size = len(features_by_symbol)
            _warn_on_cohort_change(result, prior_scans)

        candidates_by_mode: dict[str, list[dict]] = {m: [] for m in modes}
        if result.new_entries_allowed:
            for sym, features in features_by_symbol.items():
                for m in modes:
                    try:
                        res = all_strategies[m].evaluate(features, ctx=ctx)
                        if res and res.get("status") == "candidate":
                            candidates_by_mode[m].append(res)
                        elif res:
                            result.rejected.append(res)
                    except Exception as strat_exc:
                        log.warning("Strategy %s failed for %s: %s", m, sym, strat_exc)
        # else: "Trade today?" says no new entries (plan 11 step 24) — stage
        # buckets and narrative index above are still computed (they're
        # informational, not new-entry candidates); existing positions are
        # unaffected (monitor.py is a separate code path).

        top_n = int(cfg.scoring.top_n) if cfg.get("scoring") else 5
        combined: list[dict] = []
        for m in modes:
            # ponytail: per-mode top-N is a simple slice, revisit only if picks-per-mode needs independent configurability
            combined.extend(
                RankingService.rank_candidates(candidates_by_mode[m])[:top_n]
            )

        momentum_by_symbol = {
            c["symbol"]: c for c in candidates_by_mode.get("momentum", [])
        }
        for entry in result.stage_buckets.get(2, []):
            m = momentum_by_symbol.get(entry["symbol"])
            if m:
                entry["momentum_trade_plan"] = m["trade_plan"]

        result.candidates = combined

    from .scoring.services import ExplainabilityService, RankingService

    # Caution regime: haircut confidence
    if result.regime.get("label") == "caution":
        haircut = (
            float(cfg.regime.caution_confidence_haircut) if cfg.get("regime") else 0.85
        )
        ExplainabilityService.inject_caution_warnings(result.candidates, haircut)

    # Attach empirical evidence (P(T1), P(T2), EV) from calibration if present.
    from .calibration import attach_evidence, load_calibration

    calibration = load_calibration(cfg)
    for c in result.candidates:
        if c.get("mode") == "momentum":
            attach_evidence(c, calibration, cfg)
        else:
            c["evidence"] = {
                "calibrated": False,
                "note": "value-mode calibration not yet available",
            }

    # Trade Quality Score (engine-agnostic; UNCALIBRATED until evidence).
    tqs_cfg = cfg.get("tqs")
    if tqs_cfg and bool(tqs_cfg.enabled):
        try:
            from .tqs.service import TQSService

            svc = TQSService(cfg)
            for c in result.candidates:
                pick_id = f"scan:{c['symbol']}:{c['trade_plan']['as_of']}"
                c["tqs"] = svc.score_candidate(
                    c, regime=result.regime, cohort=result.candidates, pick_id=pick_id
                ).to_dict()
        except Exception:
            log.exception("TQS scoring failed; scan continues without TQS")

    # Earnings-date awareness (user-supplied calendar; auto-populated by
    # the CLI's `scan` command when the NSE provider is enabled — plan 11
    # step 33; `run_scan` itself only READS whatever calendar already
    # exists, so calling it never has the side effect of writing to
    # earnings.csv).
    from .earnings import flag_pick, load_earnings

    calendar = load_earnings()
    for c in result.candidates:
        flag_pick(c, calendar)

    # Deterministic ranking with stable tie-break. Outside the orchestrated
    # path, the regime-favored mode ranks first among equals (mode is a
    # ranking hint now, not a filter — both strategies always run).
    #
    # Candidates within `scoring.tie_epsilon` are treated as tied and the
    # previous scan's picks hold their place among them, so the displayed list
    # stops churning on score differences the model cannot resolve. This is
    # deliberately path-dependent and lives ONLY here: `backtest/` and
    # `calibration.py` call rank_candidates without these arguments, so their
    # rankings stay stateless (passing incumbents there would let a scan's own
    # history leak into its own validation).
    tie_epsilon = (
        float(cfg.scoring.get("tie_epsilon", 0.0)) if cfg.get("scoring") else 0.0
    )
    result.candidates = RankingService.rank_candidates(
        result.candidates,
        favored_mode=(
            None if orchestration_enabled else result.regime.get("mode", "momentum")
        ),
        tie_epsilon=tie_epsilon,
        incumbents=_previous_picks(prior_scans, cfg) if tie_epsilon else None,
    )

    # Pass 5: Final Decision Engine (orchestrated path only)
    if orchestration_enabled:
        decision_engine = DecisionEngine(cfg)
        portfolio_risk = {
            "max_per_sector": (
                cfg.risk_engine.max_per_sector if cfg.get("risk_engine") else 2
            )
        }
        final_picks = decision_engine.generate_final_recommendations(
            result.candidates, result.regime, portfolio_risk
        )
        result.candidates = final_picks

    top_n = int(cfg.scoring.top_n) if cfg.get("scoring") else 5
    ExplainabilityService.inject_runner_up_comparisons(result.candidates, top_n)

    # Position sizing (Phase 1 UX-clarity plan): every displayed pick gets
    # a concrete "how many shares, how much ₹ at risk" answer, not just the
    # QuantPlatform/CLI portfolio path.
    from .core.risk import _capital_for_book, size_position

    re_cfg = cfg.risk_engine
    # Scan candidates are always the "trading" book -- "core" is a
    # manually-assigned book on positions the user already holds, never
    # something a scan produces. Respects the documented core/trading
    # capital split (`_capital_for_book`); using `re_cfg.capital` directly
    # ignored it and sized dashboard picks off the FULL pool -- double the
    # shares of the `platform` path for the same pick, whenever the split
    # was configured (plan 11 review remediation step 19).
    capital = _capital_for_book(re_cfg, "trading")
    risk_pct = float(re_cfg.risk_per_position_pct)
    max_position_pct = float(re_cfg.max_position_pct)
    for c in result.candidates:
        plan = c["trade_plan"]
        # `current_price` is always set by assemble_plan -- the old
        # "current_price if present else entry" branch was backwards and
        # unreachable dead code. When entry is a buy-stop above today's
        # close (pre-breakout), sizing off current_price understated real
        # risk by 2.26x in a measured case (plan 11 review remediation
        # step 10) and let the position-value cap pass against the wrong
        # price. `entry` is what actually gets filled.
        entry = plan.get("entry", plan["current_price"])
        c["sizing"] = size_position(
            entry, plan["stop_loss"], capital, risk_pct, max_position_pct
        )

    from .registry import JsonScanRegistry

    registry = JsonScanRegistry(path=registry_path)
    registry.save_scan(result, cfg)
    return result


def analyze_symbol(
    symbol: str,
    name: str,
    industry: str,
    provider: MarketDataProvider,
    benchmark: pd.DataFrame,
    cfg: Config,
    enforce_gates: bool = True,
) -> dict:
    """Deep dive analysis on a single symbol using the Orchestrator."""
    from .data.providers import build_provider_stack
    from .core.features import FeatureEngine, FeatureContext
    from .strategies.base import build_strategies

    stack = build_provider_stack(cfg, override_primary=provider)
    engine = FeatureEngine(stack, cfg)

    # We need a basic regime for context
    regime_engine = MarketRegimeIntelligence(cfg)
    market_regime = regime_engine.assess(benchmark)

    regime_dict = {
        "label": market_regime.regime,
        "trend_regime": market_regime.regime,
        "vol_regime": "Normal",
        "confidence": market_regime.confidence,
    }

    from .shareholding import load_shareholding

    ctx = FeatureContext(
        benchmark=benchmark,
        breadth_pct=None,
        sector_rs={},
        shareholding=load_shareholding(),
        regime=regime_dict,
    )

    learning_engine = AdaptiveLearningEngine(cfg)
    all_strategies = build_strategies(cfg)
    orchestrator = StrategyOrchestrator(cfg, all_strategies, learning_engine)
    active_strategies = orchestrator.select_strategies(market_regime)

    all_candidates = []
    rejected = []

    try:
        df = provider.get_ohlcv(symbol, int(cfg.data.lookback_days))
        features = engine.compute_symbol(symbol, df, ctx, industry=industry)
        features["name"] = name

        for strat_name, weight in active_strategies.items():
            if strat_name not in all_strategies:
                continue
            strat = all_strategies[strat_name]
            res = strat.evaluate(features, ctx=ctx)
            if res and res.get("status") == "candidate":
                res["_strategy_weight"] = weight
                all_candidates.append(res)
            elif res:
                rejected.append(res)

    except Exception as exc:
        log.warning("Failed to analyze %s: %s", symbol, exc)
        return {
            "symbol": symbol,
            "status": "error",
            "stage": "analysis",
            "reasons": [str(exc)],
        }

    if not all_candidates:
        if rejected:
            return rejected[0]  # Return the first rejection reason
        return {
            "symbol": symbol,
            "status": "rejected",
            "stage": "gates",
            "reasons": ["No active strategy recommended this symbol."],
        }

    # Fuse candidates
    fusion_engine = RecommendationFusionEngine(cfg)
    fused_candidates = fusion_engine.fuse(all_candidates)

    if not fused_candidates:
        return {
            "symbol": symbol,
            "status": "rejected",
            "stage": "fusion",
            "reasons": ["Conflict arbitration rejected this symbol."],
        }

    res = fused_candidates[0]
    res["status"] = "candidate"

    from .calibration import attach_evidence, load_calibration

    calibration = load_calibration(cfg)
    attach_evidence(res, calibration, cfg)

    return res
