"""Strategy-agnostic walk-forward validation harness (plan 11 step 23).

`calibration.py::simulate_positional` hardcodes the momentum strategy's own
gates and stop/target math. This module generalizes that: at each sampled
date it builds the same minimal, point-in-time FeatureSet every strategy
consumes (fund={}, delivery_pct=None, sector_strength=None — point-in-time
fundamentals aren't fetchable from free sources, the same documented
limitation `simulate_positional` already has), calls `strategy.evaluate()`,
and walks the candidate's OWN stop/T1/T2 (from its own `trade_plan`) via
the shared `core/outcomes.py::walk_levels`, plus a time exit at the
strategy's own declared holding-period max.

The embargo/holdout/FDR machinery is reused from `narrative/backtest.py`
(`purge_and_split`, `fama_macbeth`, `bh_fdr`, `block_bootstrap_ci`) rather
than reinvented — those functions are already general-purpose (Phase 0
step 11 generalized `purge_and_split` for exactly this kind of reuse).

Deliberately implemented as a NEW module rather than an in-place rewrite of
`simulate_positional`: momentum's `calibration.json` numbers, and the
`attach_evidence` pipeline that live scans depend on, must not shift as a
side effect of validating an unrelated, still-disabled strategy.
"""
from __future__ import annotations

import logging
from collections import defaultdict
from datetime import datetime

import pandas as pd

from .config import Config
from .core.outcomes import walk_levels
from .filters.trend import ema_alignment
from .indicators.engine import compute_snapshot

log = logging.getLogger(__name__)


class _MinimalCtx:
    """The market-level context strategies' `evaluate(features, ctx)`
    expects, scoped to what a point-in-time historical replay can honestly
    supply (no live breadth/sector/regime for an arbitrary past date)."""

    def __init__(self, benchmark: pd.DataFrame):
        self.benchmark = benchmark
        self.breadth_pct = None
        self.sector_rs = {}
        self.regime = {}
        self.universe_rs_values = None


def _minimal_features(sym: str, window: pd.DataFrame, bench_window: pd.DataFrame, cfg: Config) -> dict:
    """The same FeatureSet shape `core/features.py::FeatureEngine.compute_symbol`
    builds, minus the fields that need a LIVE provider (fundamentals,
    delivery %, sector strength) — those are honestly absent here, not
    fabricated, matching `simulate_positional`'s existing `fund={}` stance."""
    snap = compute_snapshot(window, bench_window, cfg)
    aligned, align_fails = ema_alignment(snap)
    return {
        "symbol": sym,
        "industry": "",
        "sector": None,
        "industry_group": None,
        "price_history": window,
        "snapshot": snap,
        "ema_alignment": {"aligned": aligned, "failures": align_fails},
        "atr": {"value": snap["atr"], "pct": snap["atr_pct"]},
        "volatility": {"annualized_pct": snap["volatility_ann"]},
        "beta": snap["beta"],
        "liquidity": {"adtv_crore": snap["adtv_crore"]},
        "momentum_indicators": {
            "rsi": snap["rsi"],
            "adx": snap["adx"],
            "roc": snap["roc"],
            "macd_bullish": snap["macd_bullish"],
            "macd_hist": snap["macd_hist"],
            "rel_volume": snap["rel_volume"],
            "obv_rising": snap["obv_rising"],
        },
        "relative_strength": {
            f"rs_{p}d": snap.get(f"rs_{p}d") for p in list(cfg.momentum.rs_periods)
        },
        "sector_strength": None,
        "fundamentals_raw": {},
        "delivery_pct": None,
        "stage": None,
        "narrative": None,
    }


def _hold_max_from_plan(plan: dict, cfg: Config) -> int:
    """Parse the strategy's own declared "min-max" holding window
    (`scoring/plan.py::assemble_plan` always writes this) rather than
    assuming the momentum-specific global default."""
    try:
        return int(str(plan["holding_period_days"]).split("-")[-1])
    except Exception:
        return int(cfg.targets.holding_days_max)


def simulate_strategy(
    histories: dict[str, pd.DataFrame], benchmark: pd.DataFrame, cfg: Config, strategy
) -> list[dict]:
    """Strategy-agnostic replay: one record per simulated trade for
    `strategy`, walked against that candidate's own trade plan."""
    step = int(cfg.calibration.sample_every_days)
    records: list[dict] = []

    for sym in sorted(histories):
        df = histories[sym]
        n = len(df)
        for i in range(260, n - 2, step):
            window = df.iloc[: i + 1]
            bench_window = benchmark.loc[: window.index[-1]]
            entry_idx = i + 1
            if entry_idx >= n:
                continue
            try:
                features = _minimal_features(sym, window, bench_window, cfg)
                candidate = strategy.evaluate(features, _MinimalCtx(bench_window))
            except Exception:
                continue
            if not candidate or candidate.get("status") != "candidate":
                continue

            plan = candidate["trade_plan"]
            stop, t1, t2 = plan.get("stop_loss"), plan.get("target_1"), plan.get("target_2")
            if stop is None or t1 is None:
                continue
            horizon = _hold_max_from_plan(plan, cfg)

            entry = float(df.iloc[entry_idx]["open"])
            since = df.iloc[entry_idx : min(entry_idx + horizon, n)]
            if since.empty:
                continue
            walk = walk_levels(since, stop, t1, t2)
            if walk["status"] in ("stop", "stop_after_t1", "t2"):
                exit_ret = (walk["exit_price"] / entry - 1) * 100
                resolved_date = walk["exit_date"]
            else:
                exit_ret = (float(since.iloc[-1]["close"]) / entry - 1) * 100
                resolved_date = str(since.index[-1].date())

            from .calibration import score_band

            records.append(
                {
                    "symbol": sym,
                    "date": str(window.index[-1].date()),
                    "resolved_date": resolved_date,
                    "strategy": strategy.name,
                    "band": score_band(candidate["score"]["total"]),
                    "hit_t1": bool(walk["hit_t1"]),
                    "hit_t2": walk["status"] == "t2",
                    "stopped": walk["status"] in ("stop", "stop_after_t1"),
                    "ret_pct": round(exit_ret, 3),
                }
            )
    return records


def _daily_mean_series(records: list[dict]) -> list[float]:
    by_date: dict[str, list[float]] = defaultdict(list)
    for r in records:
        by_date[r["date"]].append(r["ret_pct"])
    return [sum(v) / len(v) for _, v in sorted(by_date.items())]


def validation_path(cfg: Config, strategy_name: str):
    from .paths import resolve

    pattern = "strategy_validation_{name}.json"
    av = cfg.strategies.auto_validate if cfg.get("strategies") else None
    if av is not None and av.get("validation_file_pattern"):
        pattern = str(av.validation_file_pattern)
    return resolve(pattern.format(name=strategy_name))


def build_validation_artifact(
    histories: dict[str, pd.DataFrame], benchmark: pd.DataFrame, cfg: Config, strategy_name: str
) -> dict:
    """Runs the harness for `strategy_name` and produces the pass/fail
    evidence artifact — the standard gate: does the HELD-OUT, embargo-purged
    sample beat a zero-edge incumbent (bootstrap CI lower bound > 0),
    FDR-disciplined across score bands."""
    from .core.utils import config_fingerprint
    from .narrative.backtest import bh_fdr, block_bootstrap_ci, fama_macbeth, purge_and_split
    # Importing these registers every strategy (STRATEGY_REGISTRY is
    # populated by import side-effect, same trick `build_strategies` uses)
    # regardless of which strategy the caller has already imported.
    from .strategies import (breakout, intraday, mean_reversion,  # noqa: F401
                             momentum, swing, trend_following, value)
    from .strategies.base import STRATEGY_REGISTRY

    if strategy_name not in STRATEGY_REGISTRY:
        raise ValueError(f"unknown strategy '{strategy_name}'")
    # Instantiated directly from the registry (NOT build_strategies(), which
    # skips config-disabled strategies) — the whole point is to validate a
    # strategy BEFORE a human decides to flip it on.
    strategy = STRATEGY_REGISTRY[strategy_name](cfg)

    nb = cfg.get("narrative_backtest")
    embargo_days = int(nb.embargo_days) if nb else 60
    holdout_frac = float(nb.holdout_frac) if nb else 0.3
    fdr_alpha = float(nb.fdr_alpha) if nb else 0.10
    bootstrap_blocks = int(nb.bootstrap_blocks) if nb else 200
    seed = int(nb.permutation_seed) if nb else 7
    min_holdout_dates = int(nb.min_independent_dates) if nb else 30
    min_holdout_rows = int(nb.min_resolved) if nb else 200

    records = simulate_strategy(histories, benchmark, cfg, strategy)
    train, holdout, split_info = purge_and_split(
        records,
        resolved_date_of=lambda r: r.get("resolved_date"),
        embargo_days=embargo_days,
        holdout_frac=holdout_frac,
    )

    holdout_series = _daily_mean_series(holdout)
    fm = fama_macbeth(holdout_series, lags=1)
    block_len = max(1, len(holdout_series) // 5)
    ci_lo, ci_hi = block_bootstrap_ci(holdout_series, block_len, bootstrap_blocks, seed)

    bands = ["80+", "70-79", "60-69", "<60"]
    band_pvalues = []
    for band in bands:
        band_recs = [r for r in holdout if r["band"] == band]
        band_fm = fama_macbeth(_daily_mean_series(band_recs), lags=1)
        band_pvalues.append(band_fm["p_value"])
    adjusted_p, rejected = bh_fdr(band_pvalues, fdr_alpha)

    n_holdout_dates = split_info["n_holdout_dates"]
    passed = bool(
        len(holdout) >= min_holdout_rows
        and n_holdout_dates >= min_holdout_dates
        and fm["mean"] is not None
        and fm["mean"] > 0
        and ci_lo is not None
        and ci_lo > 0
    )
    if len(holdout) < min_holdout_rows or n_holdout_dates < min_holdout_dates:
        reason = (
            f"insufficient holdout evidence: {len(holdout)} rows / "
            f"{n_holdout_dates} independent dates (need >= {min_holdout_rows} "
            f"rows and >= {min_holdout_dates} dates)"
        )
    elif not passed:
        reason = (
            f"holdout mean return {fm['mean']:.3f}% does not beat a zero-edge "
            f"incumbent with the bootstrap CI lower bound "
            f"({ci_lo if ci_lo is not None else 'n/a'}) above zero"
        )
    else:
        reason = "holdout beats a zero-edge incumbent with a positive bootstrap CI lower bound"

    return {
        "strategy": strategy_name,
        "generated": datetime.now().isoformat(timespec="seconds"),
        "config_hash": config_fingerprint(cfg),
        "n_symbols": len(histories),
        "n_train_rows": len(train),
        "n_holdout_rows": len(holdout),
        "split": split_info,
        "holdout": {
            "mean_ret_pct": fm["mean"],
            "t_stat": fm["t_stat"],
            "p_value": fm["p_value"],
            "n_dates": fm["n_dates"],
            "bootstrap_ci_pct": [ci_lo, ci_hi],
        },
        "band_fdr": {
            "bands": bands,
            "p_values": band_pvalues,
            "adjusted_p": adjusted_p,
            "rejected": rejected,
            "alpha": fdr_alpha,
        },
        "gate": {"passed": passed, "reason": reason},
    }


def save_validation(artifact: dict, cfg: Config) -> None:
    from .paths import atomic_write_json

    atomic_write_json(validation_path(cfg, artifact["strategy"]), artifact)


def should_auto_enable(artifact: dict, cfg: Config) -> tuple[bool, str]:
    """Four required conditions, ALL of them, before a strategy is ever
    auto-enabled (plan 11 review remediation step 31) -- replacing "a
    human asked" with "the evidence says so":

    (a) `artifact["gate"]["passed"] is True` -- "insufficient holdout
        evidence" is explicitly NOT a pass and must never enable anything;
    (b) the artifact's `config_hash` matches the CURRENT config (same
        staleness discipline as `narrative/backtest.py::
        resolve_calibration`) -- a stale artifact validated a different
        configuration;
    (c) the artifact is newer than `auto_validate.max_artifact_age_days`;
    (d) `auto_validate.auto_enable` is true -- producing evidence and
        acting on it are deliberately separate risk decisions.

    Returns `(should_enable, reason)` in both directions -- the reason
    names whichever condition actually failed (or, on success, that all
    four passed)."""
    from .core.utils import config_fingerprint

    gate = artifact.get("gate") or {}
    if not bool(gate.get("passed")):
        reason = gate.get("reason") or "insufficient holdout evidence"
        return False, f"holdout gate did not pass: {reason}"

    if artifact.get("config_hash") != config_fingerprint(cfg):
        return False, "artifact's config_hash is stale (config has changed since validation)"

    av = cfg.strategies.auto_validate if cfg.get("strategies") else None
    max_age_days = int(av.max_artifact_age_days) if av else 90
    generated = artifact.get("generated")
    if not generated:
        return False, "artifact has no generated timestamp"
    try:
        age_days = (datetime.now() - datetime.fromisoformat(generated)).days
    except ValueError:
        return False, "artifact's generated timestamp is unparseable"
    if age_days > max_age_days:
        return False, f"artifact is {age_days} days old (max {max_age_days})"

    if av is None or not bool(av.auto_enable):
        return False, "auto_enable is off (auto_validate.auto_enable: false)"

    return True, "holdout gate passed, config-hash matched, artifact fresh, auto_enable on"


def auto_enable_conditions(artifact: dict, cfg: Config) -> dict:
    """The same four conditions `should_auto_enable` gates on, evaluated
    independently rather than short-circuited -- step 34's audit trail
    needs to show which of the four held even when an earlier one already
    failed, not just the first failure reason."""
    from .core.utils import config_fingerprint

    gate = artifact.get("gate") or {}
    av = cfg.strategies.auto_validate if cfg.get("strategies") else None
    max_age_days = int(av.max_artifact_age_days) if av else 90
    age_days = None
    generated = artifact.get("generated")
    if generated:
        try:
            age_days = (datetime.now() - datetime.fromisoformat(generated)).days
        except ValueError:
            age_days = None
    return {
        "gate_passed": bool(gate.get("passed")),
        "config_hash_matched": artifact.get("config_hash") == config_fingerprint(cfg),
        "artifact_fresh": age_days is not None and age_days <= max_age_days,
        "auto_enable_on": bool(av.auto_enable) if av else False,
    }
