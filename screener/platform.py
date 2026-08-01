"""QuantPlatform — orchestrates the full modular pipeline.

    providers (feature flags) -> capabilities
        -> FeatureEngine (standardized features)
        -> MarketRegimeEngine (7-class)
        -> strategies (feature + regime gated)
        -> RiskEngine (sizing, correlation, exposure)
        -> report

Everything downstream of the provider stack consumes standardized
features; enabling a richer provider only widens the capability set.
Deterministic: same data + config -> identical report.
"""

from __future__ import annotations

import logging
from datetime import datetime

import pandas as pd

from .config import Config, load_config
from .core.features import FeatureEngine
from .core.risk import RiskEngine
from .data.providers import ProviderStack, build_provider_stack
from .data.universe import load_constituents, passes_tradability
from .strategies import build_strategies

log = logging.getLogger(__name__)


class QuantPlatform:
    def __init__(self, cfg: Config | None = None, provider_override=None):
        self.cfg = cfg or load_config()
        self.stack: ProviderStack = build_provider_stack(
            self.cfg, override_primary=provider_override
        )
        self.features = FeatureEngine(self.stack, self.cfg)
        self.strategies = build_strategies(self.cfg)
        self.risk = RiskEngine(self.cfg)

    # ------------------------------------------------------------------ run

    def run(
        self, symbols: list[str] | None = None, regime_override: str | None = None
    ) -> dict:
        cfg = self.cfg
        universe = load_constituents(bool(cfg.universe.refresh_constituents))
        if symbols:
            universe = universe[universe["symbol"].isin([s.upper() for s in symbols])]

        # 1. Data acquisition
        histories: dict[str, pd.DataFrame] = {}
        meta: dict[str, tuple[str, str]] = {}
        errors = []
        for row in universe.itertuples(index=False):
            try:
                df = self.stack.primary.get_ohlcv(
                    row.symbol, int(cfg.data.lookback_days)
                )
                from .core.dataquality import check_ohlcv

                dq = check_ohlcv(df)
                if dq:
                    errors.append(
                        {
                            "symbol": row.symbol,
                            "error": "; ".join(dq),
                            "stage": "data_quality",
                        }
                    )
                    continue
                ok, reason = passes_tradability(
                    df,
                    float(cfg.universe.min_price),
                    float(cfg.universe.min_adtv_crore),
                    int(cfg.universe.max_circuit_days),
                )
                if not ok:
                    errors.append(
                        {"symbol": row.symbol, "error": reason, "stage": "tradability"}
                    )
                    continue
                histories[row.symbol] = df
                meta[row.symbol] = (row.name, row.industry)
            except Exception as exc:
                errors.append(
                    {"symbol": row.symbol, "error": str(exc), "stage": "data"}
                )

        # 2. Market context (features + regime)
        ctx = self.features.build_context(histories, {s: meta[s][1] for s in histories})

        if regime_override:
            ctx.regime["label"] = (
                regime_override.title()
                if regime_override.lower() != "sideways"
                else regime_override.capitalize()
            )
            ctx.regime["trend_regime"] = ctx.regime["label"]
            ctx.regime["confidence"] = 1.0

        regime = ctx.regime

        # 3. Strategy gating
        strategy_report: dict[str, dict] = {}
        active: dict[str, object] = {}
        for name, strat in self.strategies.items():
            feat_ok, missing = strat.feature_status(self.features.available)
            if not feat_ok:
                strategy_report[name] = {
                    "label": strat.label,
                    "active": False,
                    "reason": "missing features: "
                    + ", ".join(missing)
                    + " (enable a provider that supplies them)",
                }
                continue
            reg_ok, reason = strat.regime_status(regime)
            if not reg_ok:
                strategy_report[name] = {
                    "label": strat.label,
                    "active": False,
                    "reason": reason,
                }
                continue
            active[name] = strat
            strategy_report[name] = {
                "label": strat.label,
                "active": True,
                "reason": "",
                "picks": [],
            }

        # 4. Evaluation
        per_strategy: dict[str, list[dict]] = {n: [] for n in active}
        for sym in sorted(histories):
            name_, industry = meta[sym]
            feats = self.features.compute_symbol(sym, histories[sym], ctx, industry)
            feats["name"] = name_
            for sname, strat in active.items():
                try:
                    cand = strat.evaluate(feats, ctx)
                except Exception as exc:
                    log.warning("%s failed on %s: %s", sname, sym, exc)
                    continue
                if cand and cand.get("status") == "candidate":
                    cand["name"] = name_
                    per_strategy[sname].append(cand)

        # 5. Rank within each strategy (deterministic tie-break)
        max_picks = int(cfg.strategies.max_picks_per_strategy)
        all_picks: list[dict] = []
        for sname, cands in per_strategy.items():
            cands.sort(key=lambda c: (-c["score"]["total"], c["symbol"]))
            strategy_report[sname]["picks"] = cands[:max_picks]
            all_picks.extend(cands[:max_picks])

        # 5a. Trade Quality Score (engine-agnostic; see TQS_DESIGN.md).
        tqs_cfg = cfg.get("tqs")
        if tqs_cfg and bool(tqs_cfg.enabled):
            try:
                from .tqs.service import TQSService

                svc = TQSService(cfg)
                by_strategy: dict[str, list[dict]] = {}
                for p in all_picks:
                    by_strategy.setdefault(p["strategy"], []).append(p)
                for p in all_picks:
                    pick_id = f"scan:{p['symbol']}:{p['trade_plan']['as_of']}"
                    p["tqs"] = svc.score_candidate(
                        p,
                        regime=regime,
                        cohort=by_strategy[p["strategy"]],
                        pick_id=pick_id,
                    ).to_dict()
            except Exception:
                log.exception("TQS scoring failed; picks ship without TQS")

        # 5b. Earnings-date awareness (user-supplied calendar).
        from .earnings import flag_pick, load_earnings

        calendar = load_earnings()
        for p in all_picks:
            flag_pick(p, calendar)

        # 6. Portfolio risk pass over the combined picks (with circuit breaker
        #    fed by realized pick-history outcomes)
        all_picks.sort(key=lambda c: (-c["score"]["total"], c["symbol"]))
        closed_returns: list[float] = []
        try:
            from .history import PickHistory

            closed_returns = PickHistory().closed_returns()
        except Exception:
            pass
        portfolio = self.risk.build_portfolio(
            all_picks, histories, closed_returns=closed_returns
        )

        # 7. Historical evidence attachment (momentum path calibration)
        from .calibration import attach_evidence, load_calibration

        calibration = load_calibration(cfg)
        for p in portfolio["positions"]:
            if p["strategy"] == "momentum":
                attach_evidence(p, calibration, cfg)

        from . import __version__
        from .core.utils import config_fingerprint

        return {
            "generated": datetime.now().isoformat(timespec="seconds"),
            "config_hash": config_fingerprint(cfg),
            "code_version": __version__,
            "providers": self.stack.describe(),
            "available_features": sorted(self.features.available),
            "regime": regime,
            "sector_rs": ctx.sector_rs,
            "strategies": strategy_report,
            "portfolio": portfolio,
            "errors": errors,
            "universe_size": len(universe),
            "scanned": len(histories),
        }
