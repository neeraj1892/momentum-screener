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

import pandas as pd

from .config import Config
from .data.provider import MarketDataProvider
from .data.universe import load_constituents, passes_tradability
from .filters.risk import risk_vetoes
from .filters.trend import ema_alignment
from .indicators.engine import compute_snapshot
from .regime import assess_regime, compute_breadth, compute_sector_rs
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
    stage_buckets: dict[int, list[dict]] = field(default_factory=dict)
    narrative_index: dict[str, dict] = field(default_factory=dict)

    def top_picks(self, n: int = 2) -> list[dict]:
        return self.candidates[:n]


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
) -> ScanResult:
    universe = load_constituents(bool(cfg.universe.refresh_constituents))
    if symbols:
        universe = universe[universe["symbol"].isin([s.upper() for s in symbols])]

    benchmark = provider.get_benchmark_ohlcv(int(cfg.data.lookback_days))
    result = ScanResult()

    # Pass 1: load histories.
    histories: dict[str, pd.DataFrame] = {}
    meta: dict[str, tuple[str, str]] = {}
    from .core.dataquality import check_ohlcv

    for row in universe.itertuples(index=False):
        try:
            df = provider.get_ohlcv(row.symbol, int(cfg.data.lookback_days))
            dq = check_ohlcv(df)
            if dq:
                result.errors.append(
                    {
                        "symbol": row.symbol,
                        "error": "; ".join(dq),
                        "stage": "data_quality",
                    }
                )
                continue
            histories[row.symbol] = df
            meta[row.symbol] = (row.name, row.industry)
        except LookupError as exc:
            result.errors.append({"symbol": row.symbol, "error": str(exc)})
        except Exception as exc:
            log.warning("Failed to load %s: %s", row.symbol, exc)
            result.errors.append({"symbol": row.symbol, "error": repr(exc)})

    # Pass 2: Advanced market regime detection.
    breadth = (
        compute_breadth(histories)
        if len(histories) >= int(cfg.regime.get("breadth_min_universe", 100))
        else None
    )

    detected_regime = assess_regime(benchmark, cfg, breadth)

    if regime_override:
        effective_regime = dict(detected_regime)
        effective_regime["label"] = regime_override.lower()
        effective_regime["mode"] = (
            "momentum"
            if regime_override.lower() in ("strong bull", "bull")
            else "value"
        )
        effective_regime["notes"] = list(effective_regime.get("notes", [])) + [
            f"Regime overridden by user to: {regime_override}"
        ]
    else:
        effective_regime = detected_regime

    result.regime = effective_regime
    result.detected_regime = detected_regime
    result.regime_overridden = bool(regime_override)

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

    result.sector_rs = compute_sector_rs(
        histories,
        {s: meta[s][1] for s in histories},
        benchmark,
        int(cfg.sector.rs_period),
    )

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
    ctx = FeatureContext(
        benchmark=benchmark,
        breadth_pct=result.regime.get("breadth_pct"),
        sector_rs=result.sector_rs,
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
        # Both momentum and value strategies run every scan — regime mode
        # is a ranking hint, not a filter. Nothing to fuse or arbitrate here,
        # so orchestrator/fusion/decision-engine stay skipped (evidence-gated
        # behind the experimental flag above).
        from .scoring.services import RankingService

        all_strategies = build_strategies(cfg)
        modes = [m for m in ("momentum", "value") if all_strategies.get(m) is not None]

        # Compute standardized features for every symbol first (needed both
        # for strategy evaluation below and, here, to build the reference
        # distribution for IBD-style RS percentile ranking).
        features_by_symbol: dict[str, dict] = {}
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
                    result.narrative_index[sym] = asdict(narrative)
            except Exception as exc:
                log.warning("Failed to analyze %s: %s", sym, exc)
                result.errors.append({"symbol": sym, "error": repr(exc)})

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

        candidates_by_mode: dict[str, list[dict]] = {m: [] for m in modes}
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

    # Earnings-date awareness (user-supplied calendar; dormant without it).
    from .earnings import flag_pick, load_earnings

    calendar = load_earnings()
    for c in result.candidates:
        flag_pick(c, calendar)

    # Deterministic ranking with stable tie-break. Outside the orchestrated
    # path, the regime-favored mode ranks first among equals (mode is a
    # ranking hint now, not a filter — both strategies always run).
    result.candidates = RankingService.rank_candidates(
        result.candidates,
        favored_mode=(
            None if orchestration_enabled else result.regime.get("mode", "momentum")
        ),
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

    from .registry import JsonScanRegistry

    registry = JsonScanRegistry()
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

    ctx = FeatureContext(
        benchmark=benchmark, breadth_pct=None, sector_rs={}, regime=regime_dict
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
