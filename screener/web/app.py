"""FastAPI dashboard: positions, verdicts, picks, alerts, manual triggers.

Run with:  python -m screener ui

Background loop re-evaluates positions every `ui.monitor_interval_minutes`
and fires a desktop notification whenever a position's verdict changes to
WARN / REDUCE / EXIT / BOOK ("something fishy" detection). A daily scan can
also be scheduled (`ui.daily_scan_time`).
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel

from ..config import Config, load_config
from ..data.yfinance_provider import YFinanceProvider
from ..monitor import monitor_positions
from ..notify import notify
from ..registry import JsonScanRegistry, _regime_key
from .state import StateStore

log = logging.getLogger(__name__)
STATIC = Path(__file__).parent / "static"


class PositionIn(BaseModel):
    symbol: str
    entry_price: float
    entry_date: str
    qty: float | None = None
    stop_loss: float | None = None
    target: float | None = None
    initial_stop: float | None = None
    strategy: str | None = None
    book: str | None = None  # "core" | "trading" (default); plan 11 step 25


class ClosePositionIn(BaseModel):
    exit_price: float
    exit_date: str


class PartialIn(BaseModel):
    price: float
    date: str
    pct: float = 50.0


class WatchIn(BaseModel):
    symbol: str
    trigger: float
    trigger_type: str = "cross_above"
    stop: float | None = None
    target: float | None = None
    volume_multiple: float | None = None
    invalidate_by: str | None = None


class RecoIn(BaseModel):
    service: str
    symbol: str
    stock: str | None = None
    date: str
    rec_type: str = "buy"
    entry: float
    target: float | None = None
    stop_loss: float | None = None
    notes: str = ""


class RecoQuarterlyIn(BaseModel):
    revenue_yoy_pct: float | None = None
    profit_yoy_pct: float | None = None
    eps_yoy_pct: float | None = None
    note: str = ""


class RecoPreviewIn(BaseModel):
    url: str | None = None  # Google Sheets shareable link
    content: str | None = None  # pasted CSV/JSON
    format: str = "csv"
    service: str = ""


class RecoCommitIn(BaseModel):
    rows: list[dict]


class RegimeOut(BaseModel):
    label: str
    mode: str
    breadth_pct: float | None = None


class StateOut(BaseModel):
    monitor: list[dict]
    picks: list[dict]
    alerts: list[dict]
    regime: RegimeOut | None
    detected_regime: RegimeOut | None = None
    regime_overridden: bool = False
    daytrades: list[dict]
    stage_buckets: dict = {}
    narrative_index: dict = {}
    last_monitor: str | None
    last_scan: str | None
    last_scan_error: str | None = None
    scan_progress: dict | None = None
    scan_running: bool
    positions_raw: list[dict]
    closed_positions: list[dict] = []
    watchlist_results: list[dict] = []
    watchlist_raw: list[dict] = []
    trade_today: dict | None = None
    held_pullback_opportunities: list[dict] = []
    sector_table: list[dict] = []
    enabled_strategies: list[str] = []
    unvalidated_strategies: list[str] = []
    compounders: dict | None = None
    microcaps: dict | None = None


class RecoStateOut(BaseModel):
    recommendations: list[dict]
    last_analysis: dict | None
    # What the user actually holds, so /reco can show a share count next to a
    # held symbol's HOLD/SELL call. The analysis already routes held symbols
    # through monitor.py's rulebook; `load_positions` drops `qty`, so the raw
    # rows are the only place the count survives (specs/...-revamp.md).
    positions: list[dict] = []


class ScanStatusOut(BaseModel):
    status: str  # "scanning" | "scanned" | "not_available"
    regime_key: str
    last_scan_at: str | None = None
    pick_count: int | None = None
    reason: str | None = None


class ScanReuseOut(BaseModel):
    ok: bool
    reused_from: str | None = None
    reason: str | None = None


class ScanHistoryItem(BaseModel):
    id: str
    timestamp: str
    regime: dict | None = None
    pick_count: int
    # the trading date the scan was pinned to, and the RS reference cohort it
    # scored against -- together these tell a legitimate day-over-day change
    # from a same-day re-scoring
    as_of: str | None = None
    rs_cohort_size: int | None = None


class ScanChurn(BaseModel):
    as_of: str | None = None
    previous_as_of: str | None = None
    same_as_of: bool = False
    entered: list = []
    exited: list = []
    retained: list = []
    cohort_before: int | None = None
    cohort_after: int | None = None
    cohort_changed: bool = False
    unexplained_by_price: bool = False
    note: str = ""


def _label_to_regime(raw: str) -> dict:
    """Turn a raw dropdown label into the small dict shape `_regime_key`
    expects. Mirrors pipeline.py's regime_override label/mode derivation
    (regime.py's _TREND_TO_LEGACY) so a status/reuse lookup for a given
    label matches how a scan run with that override was actually stored."""
    from ..regime import _TREND_TO_LEGACY

    raw = (raw or "").strip()
    label = _TREND_TO_LEGACY.get(raw.title(), raw.lower())
    mode = "momentum" if label != "bear" else "value"
    return {"label": label, "mode": mode}


def _latest_auto_scan(registry: JsonScanRegistry) -> dict | None:
    """Most recent scan that was NOT a manual regime override. Missing
    `regime_overridden` (pre-Phase-3 records) counts as not-overridden."""
    for s in registry.all_scans():
        if not s.get("regime_overridden", False):
            return s
    return None


def create_app(cfg: Config | None = None, provider_factory=None) -> FastAPI:
    """provider_factory(ttl_hours) -> MarketDataProvider (injectable for tests)."""
    cfg = cfg or load_config()
    ui = cfg.get("ui") or cfg  # tolerate missing section in overrides

    if provider_factory is None:

        def provider_factory(ttl_hours: float):
            return YFinanceProvider(
                cache_dir=cfg.data.cache_dir,
                cache_ttl_hours=ttl_hours,
                benchmark=cfg.universe.benchmark,
                deep_lookback_days=int(cfg.data.get("deep_lookback_days", 4200)),
            )

    state = StateStore(
        state_dir=cfg.ui.get("state_dir"),
        positions_file=str(cfg.ui.positions_file),
        watchlist_file=(
            str(cfg.watchlist.file) if cfg.get("watchlist") else "watchlist.yaml"
        ),
    )
    pick_history_path = state.dir / "pick_history.json"
    # Same store `run_scan` writes to (default path resolves to the same
    # file); scoped to state.dir so tests that override ui.state_dir stay
    # isolated.
    registry = JsonScanRegistry(path=state.dir / "scan_registry.json")
    scan_lock = threading.Lock()
    scan_running = threading.Event()
    nb_lock = threading.Lock()
    nb_running = threading.Event()
    compounders_lock = threading.Lock()
    compounders_running = threading.Event()
    microcaps_lock = threading.Lock()
    microcaps_running = threading.Event()
    deep_data_lock = threading.Lock()
    deep_data_running = threading.Event()
    strat_bt_lock = threading.Lock()
    strat_bt_running = threading.Event()

    app = FastAPI(title="Momentum Screener")
    app.state.store = state
    app.state.cfg = cfg

    def run_watchlist_cycle(ttl_hours: float, do_notify: bool = True) -> list[dict]:
        """Evaluate watchlist.yaml on the same cadence as positions —
        TRIGGERED / APPROACHING / INVALIDATED / EXPIRED (plan 11 step 19).
        A crashed watch fetch must never kill the monitor cycle it rides on."""
        watches = state.read_watchlist_raw()
        if not watches:
            state.set_watchlist_results([])
            return []
        from ..watchlist import evaluate_watchlist

        provider = provider_factory(ttl_hours)
        results = evaluate_watchlist(watches, provider, cfg)
        alerts = state.set_watchlist_results(results)
        if do_notify and bool(cfg.ui.notifications):
            for a in alerts:
                notify(f"{a['symbol']}: {a['verdict']}", a["message"])
        return results

    def run_monitor_cycle(ttl_hours: float, do_notify: bool = True) -> list[dict]:
        try:
            run_watchlist_cycle(ttl_hours, do_notify=do_notify)
        except Exception:
            log.warning("watchlist cycle failed", exc_info=True)
        if not state.positions_file.exists() or not state.read_positions_raw():
            state.set_monitor_results([])
            return []
        provider = provider_factory(ttl_hours)
        results = monitor_positions(state.positions_file, provider, cfg)
        alerts = state.set_monitor_results(results)
        # keep pick-history outcomes fresh on the same cadence
        try:
            from ..history import PickHistory

            PickHistory(pick_history_path).update_outcomes(
                provider.get_ohlcv, int(cfg.data.lookback_days)
            )
        except Exception:
            log.warning("pick-history outcome update failed", exc_info=True)
        if do_notify and bool(cfg.ui.notifications):
            for a in alerts:
                notify(f"{a['symbol']}: {a['verdict']}", a["message"])
        return results

    def run_scan_background(regime_override: str | None = None) -> None:
        from ..cli import (
            _auto_populate_earnings_calendar,
            _maybe_reconcile,
            _maybe_trigger_narrative_recal,
            _prune_price_cache,
        )
        from ..history import PickHistory
        from ..pipeline import run_scan

        scan_running.set()
        state.set_scan_error(None)
        try:
            _prune_price_cache(cfg)
            # cli.py's cmd_scan already does this; run_scan_background never
            # did, so dashboard-only users never got the earnings-calendar
            # auto-populate and the 0.10-weight event-risk component stayed
            # dormant for them (plan 11 review remediation step 22d).
            # Already wrapped in its own try/except -- degrades to whatever
            # calendar exists, never fails the scan.
            _auto_populate_earnings_calendar(cfg)
            provider = provider_factory(float(cfg.data.cache_ttl_hours))
            result = run_scan(
                provider,
                cfg,
                regime_override=regime_override,
                progress_callback=state.set_scan_progress,
                registry_path=state.dir / "scan_registry.json",
                closed_returns=PickHistory(pick_history_path).closed_returns(),
            )
            picks = []
            for c in result.candidates:
                picks.append({k: v for k, v in c.items() if k != "snapshot"})
            state.set_picks(
                picks,
                regime=result.regime,
                detected_regime=result.detected_regime,
                overridden=result.regime_overridden,
                trade_today=result.trade_today,
                sector_table=result.sector_table,
            )
            state.set_stage_buckets(result.stage_buckets)
            state.set_narrative(result.narrative_index)
            from ..history import PickHistory

            PickHistory(pick_history_path).record(
                picks, source="scan", regime=result.regime
            )
            if bool(cfg.ui.notifications):
                syms = ", ".join(p["symbol"] for p in picks) or "no qualifying stocks"
                mode = (result.regime or {}).get("mode", "momentum")
                notify(f"Scan complete ({mode} mode)", f"Top picks: {syms}")
            # Narrative calibration self-heals: refit in the background when the
            # artifact is stale (config changed OR older than max_staleness_days)
            # so the NEXT scan shows fresh labels. Fire-and-forget; never delays picks.
            _maybe_trigger_narrative_recal(cfg)
            # Forward-fill the two frozen historical stores up to the last
            # completed session. Fire-and-forget (detached subprocess, lock-
            # guarded); never delays picks or fails the scan.
            _maybe_reconcile(cfg)
            # Picks are already persisted above -- the post-scan deep-data
            # stage (step 30: compounders, then per-strategy validation)
            # runs in its own thread/Event from here so it can never delay a
            # pick or share scan_running's lifecycle, and only fires when a
            # human has opted in via auto_validate.enabled (default off, so
            # an existing install's scan stays byte-identical to today's).
            sconf = cfg.get("strategies")
            av = sconf.get("auto_validate") if sconf else None
            if av is not None and bool(av.enabled):
                threading.Thread(target=run_deep_data_stage, daemon=True).start()
        except Exception as exc:
            log.exception("Background scan failed")
            state.set_scan_error(str(exc)[:300])
            if bool(cfg.ui.notifications):
                notify("Scan failed", str(exc)[:150])
        finally:
            scan_running.clear()

    def run_compounders_background(symbols: list[str] | None = None) -> None:
        """Quality-durability screen (plan 11 review remediation step 6),
        run out of band from the fast scan path since it needs
        annual_financials plus a long_lookback_days deep fetch per
        candidate. Ranked by durability_score descending for the panel --
        cli.py's own `screener compounders` output stays alphabetical."""
        from ..strategies.compounder import screen_compounders

        compounders_running.set()
        try:
            provider = provider_factory(float(cfg.data.cache_ttl_hours))
            candidates = screen_compounders(provider, cfg, symbols=symbols)
            candidates.sort(key=lambda c: c["durability_score"], reverse=True)
            top_n = (
                int(cfg.compounders.get("top_n", 10)) if cfg.get("compounders") else 10
            )
            state.set_compounders(candidates[:top_n])
        except Exception as exc:
            log.exception("Compounders screen failed")
            state.set_compounders(error=str(exc)[:300])
        finally:
            compounders_running.clear()

    def run_microcaps_background(symbols: list[str] | None = None) -> None:
        """Dual-horizon micro-cap screen (plan 12 Phase 4), out of band from
        the fast scan path for the same reason compounders is: its own
        cohort (Nifty Microcap 250, not the main scan's Nifty Total Market
        universe -- plan 12 §0.1) plus shortlist-only deep fetches."""
        from ..microcap.engine import screen_microcaps

        microcaps_running.set()
        try:
            provider = provider_factory(float(cfg.data.cache_ttl_hours))
            report = screen_microcaps(provider, cfg, symbols=symbols)
            state.set_microcaps(report)
        except Exception as exc:
            log.exception("Micro-cap screen failed")
            state.set_microcaps(error=str(exc)[:300])
        finally:
            microcaps_running.clear()

    def run_strategy_validation(name: str) -> None:
        """One strategy's holdout walk-forward (steps 23/31) plus the
        step-34 audit trail. `min_days_between_runs` is read off the
        EXISTING artifact's own `generated` timestamp -- no separate
        schedule state to keep in sync."""
        import json

        from ..data.universe import load_constituents
        from ..validation import (
            auto_enable_conditions,
            build_validation_artifact,
            save_validation,
            should_auto_enable,
            validation_path,
        )

        av = cfg.strategies.auto_validate
        path = validation_path(cfg, name)
        old_artifact = None
        if path.exists():
            try:
                old_artifact = json.loads(path.read_text())
            except Exception:
                old_artifact = None
            generated = old_artifact.get("generated") if old_artifact else None
            if generated:
                try:
                    age_days = (datetime.now() - datetime.fromisoformat(generated)).days
                except ValueError:
                    age_days = None
                if age_days is not None and age_days < int(av.min_days_between_runs):
                    log.info(
                        "auto_validate: skipping %s -- last run %s day(s) ago "
                        "(min_days_between_runs=%s)",
                        name,
                        age_days,
                        int(av.min_days_between_runs),
                    )
                    return

        years = float(av.years)
        lookback = int(years * 365) + 400
        provider = provider_factory(float(cfg.data.cache_ttl_hours))
        uni = load_constituents(bool(cfg.universe.refresh_constituents))
        histories = {}
        for row in uni.itertuples(index=False):
            try:
                histories[row.symbol] = provider.get_ohlcv(row.symbol, lookback)
            except Exception:
                continue
        benchmark = provider.get_benchmark_ohlcv(lookback)

        artifact = build_validation_artifact(histories, benchmark, cfg, name)
        save_validation(artifact, cfg)

        old_enabled = (
            should_auto_enable(old_artifact, cfg)[0] if old_artifact else False
        )
        new_enabled, reason = should_auto_enable(artifact, cfg)
        if old_enabled == new_enabled:
            action = "no_change"
        else:
            action = "enabled" if new_enabled else "disabled"

        state.record_auto_validate_action(
            strategy=name,
            action=action,
            gate=artifact["gate"],
            conditions=auto_enable_conditions(artifact, cfg),
            holdout=artifact["holdout"],
            reason=reason,
        )
        if action != "no_change":
            log.warning(
                "auto_validate: strategy=%s action=%s holdout_mean_pct=%s "
                "t_stat=%s bootstrap_ci_pct=%s reason=%s",
                name,
                action,
                artifact["holdout"]["mean_ret_pct"],
                artifact["holdout"]["t_stat"],
                artifact["holdout"]["bootstrap_ci_pct"],
                reason,
            )

    def run_deep_data_stage() -> None:
        """Post-scan deep-data stage (plan 11 review remediation step 30):
        the compounders screen (step 6), then per-strategy validation for
        every name in `auto_validate.strategies`, in sequence. Guarded by
        its own lock/Event -- independent of scan_running -- so it never
        blocks a scan and a slow deep pass can't be started twice. Each
        job's result is persisted independently so a failure in one
        doesn't lose the other."""
        with deep_data_lock:
            if deep_data_running.is_set():
                return
            deep_data_running.set()
        try:
            run_compounders_background()
            for name in list(cfg.strategies.auto_validate.strategies):
                try:
                    run_strategy_validation(str(name))
                except Exception:
                    log.exception("Strategy validation failed for %s", name)
        finally:
            deep_data_running.clear()

    def run_narrative_backtest_background(
        mode: str, years: float | None, symbols: list[str] | None
    ) -> None:
        """Plan 10 — a deliberate, human-triggered research run (never
        auto-refit on a scan), just started from the dashboard instead of a
        terminal. `mode='report'` is read-only; `mode='fit'` may write
        narrative_backtest.json only if a holdout gate actually passes."""
        from ..data.universe import load_constituents
        from ..narrative.backtest import (
            build_dataset,
            edge_report,
            render_report,
            run_fit_and_gate,
        )

        nb_running.set()
        try:
            yrs = years if years is not None else float(cfg.narrative_backtest.years)
            lookback = int(yrs * 365) + 400
            provider = provider_factory(float(cfg.data.cache_ttl_hours))
            uni = load_constituents(bool(cfg.universe.refresh_constituents))
            if symbols:
                uni = uni[uni["symbol"].isin(symbols)]
            histories = {}
            for row in uni.itertuples(index=False):
                try:
                    histories[row.symbol] = provider.get_ohlcv(row.symbol, lookback)
                except Exception:
                    continue
            benchmark = provider.get_benchmark_ohlcv(lookback)

            if mode == "report":
                rows = build_dataset(histories, benchmark, cfg)
                report = edge_report(rows, cfg)
                state.set_narrative_backtest(
                    mode=mode,
                    years=yrs,
                    n_symbols=len(histories),
                    n_rows=len(rows),
                    report=report,
                    report_text=render_report(report),
                    error=None,
                )
            else:
                # Fit/gate consume the non-overlapping gating dataset
                # (sample_every_days), never the dense exploratory one.
                rows = build_dataset(
                    histories,
                    benchmark,
                    cfg,
                    cadence_days=int(cfg.narrative_backtest.sample_every_days),
                )
                result = run_fit_and_gate(rows, cfg)
                state.set_narrative_backtest(
                    mode=mode,
                    years=yrs,
                    n_symbols=len(histories),
                    n_rows=len(rows),
                    result=result,
                    error=None,
                )
        except Exception as exc:
            log.exception("Narrative backtest failed")
            state.set_narrative_backtest(mode=mode, error=str(exc)[:300])
        finally:
            nb_running.clear()

    def run_strategy_backtest_background(years: float | None) -> None:
        """Strategy walk-forward backtest (backtest/engine.py::run_backtest),
        started from the dashboard. Heavy: replays the momentum strategy day by
        day over ~10y. Survivorship-flattered and technical-only (see engine)."""
        from ..backtest.engine import run_backtest
        from ..data.universe import load_constituents

        strat_bt_running.set()
        try:
            yrs = float(years) if years else 10.0
            lookback = int(yrs * 365) + 400
            provider = provider_factory(float(cfg.data.cache_ttl_hours))
            uni = load_constituents(bool(cfg.universe.refresh_constituents))
            histories = {}
            for row in uni.itertuples(index=False):
                try:
                    histories[row.symbol] = provider.get_ohlcv(row.symbol, lookback)
                except Exception:
                    continue
            benchmark = provider.get_benchmark_ohlcv(lookback)
            metrics = run_backtest(histories, benchmark, cfg)
            state.set_strategy_backtest(
                years=yrs, n_symbols=len(histories), metrics=metrics, error=None
            )
        except Exception as exc:
            log.exception("Strategy backtest failed")
            state.set_strategy_backtest(error=str(exc)[:300])
        finally:
            strat_bt_running.clear()

    # ------------------------------------------------------------------ API

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/plain.js")
    def plain_js():
        return FileResponse(STATIC / "plain.js", media_type="application/javascript")

    @app.get("/api/state", response_model=StateOut)
    def api_state():
        snap = state.snapshot()
        snap["scan_running"] = scan_running.is_set()
        snap["positions_raw"] = state.read_positions_raw()
        snap["watchlist_raw"] = state.read_watchlist_raw()
        snap["held_pullback_opportunities"] = state.held_pullback_opportunities()
        from ..strategies.base import build_strategies
        from .settings import UNVALIDATED

        snap["enabled_strategies"] = [
            s for s in build_strategies(cfg) if s != "compounder"
        ]
        snap["unvalidated_strategies"] = list(UNVALIDATED)
        return snap

    @app.post("/api/refresh")
    def api_refresh(fresh: bool = False):
        # fresh=True bypasses the cache entirely (ttl 0)
        ttl = 0.0 if fresh else float(cfg.ui.monitor_interval_minutes) / 60
        try:
            results = run_monitor_cycle(ttl, do_notify=True)
        except Exception as exc:
            log.exception("Monitor refresh failed")
            return {"ok": False, "error": str(exc)[:200]}
        return {"ok": True, "results": results}

    @app.post("/api/scan")
    def api_scan(regime: str | None = None):
        with scan_lock:
            if scan_running.is_set():
                return {"ok": False, "message": "scan already running"}
            scan_running.set()
        threading.Thread(
            target=run_scan_background, args=(regime,), daemon=True
        ).start()
        return {"ok": True, "message": "scan started"}

    @app.get("/api/scan/status", response_model=ScanStatusOut)
    def api_scan_status(regime: str = ""):
        regime = (regime or "").strip()
        key = _regime_key(_label_to_regime(regime)) if regime else "auto"
        if scan_running.is_set():
            return {
                "status": "scanning",
                "regime_key": key,
                "last_scan_at": None,
                "pick_count": None,
                "reason": None,
            }
        found = (
            registry.latest_for_regime(key) if regime else _latest_auto_scan(registry)
        )
        if found:
            return {
                "status": "scanned",
                "regime_key": key,
                "last_scan_at": found["timestamp"],
                "pick_count": len(found.get("candidates", [])),
                "reason": None,
            }
        return {
            "status": "not_available",
            "regime_key": key,
            "last_scan_at": None,
            "pick_count": None,
            "reason": (
                "no auto-detected scan recorded yet"
                if not regime
                else "no scan recorded for this regime yet"
            ),
        }

    @app.post("/api/narrative-backtest")
    def api_narrative_backtest(
        mode: str = "report", years: float | None = None, symbols: str = ""
    ):
        if mode not in ("report", "fit"):
            return {"ok": False, "message": "mode must be 'report' or 'fit'"}
        sym_list = [s.strip().upper() for s in symbols.split(",") if s.strip()] or None
        with nb_lock:
            if nb_running.is_set():
                return {
                    "ok": False,
                    "message": "a narrative backtest is already running",
                }
            nb_running.set()
        threading.Thread(
            target=run_narrative_backtest_background,
            args=(mode, years, sym_list),
            daemon=True,
        ).start()
        return {"ok": True, "message": f"narrative backtest ({mode}) started"}

    @app.get("/api/narrative-backtest/status")
    def api_narrative_backtest_status():
        return {
            "running": nb_running.is_set(),
            "last_result": state.snapshot().get("narrative_backtest"),
        }

    @app.post("/api/strategy-backtest")
    def api_strategy_backtest(years: float | None = None):
        with strat_bt_lock:
            if strat_bt_running.is_set():
                return {
                    "ok": False,
                    "message": "a strategy backtest is already running",
                }
            strat_bt_running.set()
        threading.Thread(
            target=run_strategy_backtest_background, args=(years,), daemon=True
        ).start()
        return {"ok": True, "message": "strategy backtest started"}

    @app.get("/api/strategy-backtest/status")
    def api_strategy_backtest_status():
        return {
            "running": strat_bt_running.is_set(),
            "last_result": state.snapshot().get("strategy_backtest"),
        }

    @app.post("/api/compounders")
    def api_compounders(symbols: str = ""):
        sym_list = [s.strip().upper() for s in symbols.split(",") if s.strip()] or None
        with compounders_lock:
            if compounders_running.is_set():
                return {
                    "ok": False,
                    "message": "a compounders screen is already running",
                }
            compounders_running.set()
        threading.Thread(
            target=run_compounders_background, args=(sym_list,), daemon=True
        ).start()
        return {"ok": True, "message": "compounders screen started"}

    @app.get("/api/compounders/status")
    def api_compounders_status():
        return {
            "running": compounders_running.is_set(),
            "last_result": state.snapshot().get("compounders"),
        }

    @app.post("/api/microcaps")
    def api_microcaps(symbols: str = ""):
        sym_list = [s.strip().upper() for s in symbols.split(",") if s.strip()] or None
        with microcaps_lock:
            if microcaps_running.is_set():
                return {"ok": False, "message": "a micro-cap screen is already running"}
            microcaps_running.set()
        threading.Thread(
            target=run_microcaps_background, args=(sym_list,), daemon=True
        ).start()
        return {"ok": True, "message": "micro-cap screen started"}

    @app.get("/api/microcaps/status")
    def api_microcaps_status():
        return {
            "running": microcaps_running.is_set(),
            "last_result": state.snapshot().get("microcaps"),
        }

    @app.post("/api/scan/reuse", response_model=ScanReuseOut)
    def api_scan_reuse(regime: str = ""):
        regime = (regime or "").strip()
        found = (
            registry.latest_for_regime(_regime_key(_label_to_regime(regime)))
            if regime
            else _latest_auto_scan(registry)
        )
        if not found:
            reason = (
                "no auto-detected scan recorded yet"
                if not regime
                else "no scan recorded for this regime yet"
            )
            return {"ok": False, "reason": reason}
        picks = [
            {k: v for k, v in c.items() if k != "snapshot"}
            for c in found.get("candidates", [])
        ]
        state.set_picks(
            picks,
            regime=found.get("regime"),
            detected_regime=found.get("detected_regime") or found.get("regime"),
            overridden=bool(found.get("regime_overridden", False)),
            trade_today=found.get("trade_today"),
            sector_table=found.get("sector_table"),
        )
        return {"ok": True, "reused_from": found["timestamp"]}

    @app.get("/api/scan/history", response_model=list[ScanHistoryItem])
    def api_scan_history():
        return [
            {
                "id": s["id"],
                "timestamp": s["timestamp"],
                "regime": s.get("regime"),
                "pick_count": len(s.get("candidates", [])),
                "as_of": s.get("as_of"),
                "rs_cohort_size": s.get("rs_cohort_size"),
            }
            for s in registry.all_scans()
        ]

    @app.get("/api/scan/churn", response_model=ScanChurn | None)
    def api_scan_churn():
        """Why the latest scan's picks differ from the previous one — and
        whether price movement can account for it at all."""
        from ..reporting.churn import diff_latest

        top_n = int(cfg.scoring.top_n) if cfg.get("scoring") else 5
        return diff_latest(registry, top_n)

    @app.post("/api/daytrade")
    def api_daytrade():
        """Find today's day-trade setups (uses cached data; run after close)."""
        from ..daytrade.engine import scan_daytrades
        from ..data.universe import load_constituents

        try:
            provider = provider_factory(float(cfg.data.cache_ttl_hours))
            uni = load_constituents(bool(cfg.universe.refresh_constituents))
            histories, meta = {}, {}
            for row in uni.itertuples(index=False):
                try:
                    histories[row.symbol] = provider.get_ohlcv(
                        row.symbol, int(cfg.data.lookback_days)
                    )
                    meta[row.symbol] = (row.name, row.industry)
                except Exception:
                    continue
            benchmark = provider.get_benchmark_ohlcv(int(cfg.data.lookback_days))
            setups = scan_daytrades(histories, meta, benchmark, cfg)
            state.set_daytrades(setups)
            from ..history import PickHistory

            PickHistory(pick_history_path).record(setups, source="daytrade")
            return {"ok": True, "setups": setups}
        except Exception as exc:
            log.exception("Daytrade scan failed")
            return {"ok": False, "error": str(exc)[:200]}

    @app.post("/api/positions")
    def api_add_position(pos: PositionIn):
        try:
            state.add_position(pos.model_dump())
        except ValueError as exc:
            raise HTTPException(409, str(exc))
        return {"ok": True}

    @app.delete("/api/positions/{symbol}")
    def api_remove_position(symbol: str):
        if not state.remove_position(symbol):
            raise HTTPException(404, f"no position {symbol.upper()}")
        return {"ok": True}

    @app.post("/api/positions/{symbol}/close")
    def api_close_position(symbol: str, body: ClosePositionIn):
        """ "I sold this" — moves the position to the closed_positions
        ledger with realized P&L. Distinct from DELETE (✕, "remove as a
        mistake" — no ledger entry)."""
        record = state.close_position(symbol, body.exit_price, body.exit_date)
        if record is None:
            raise HTTPException(404, f"no position {symbol.upper()}")
        return {"ok": True, "record": record}

    @app.post("/api/positions/{symbol}/partial")
    def api_record_partial(symbol: str, body: PartialIn):
        """ "Book half" acted on — appends to `partials` in positions.yaml
        so monitor.py's post-T1 trail-the-remainder branch fires on the
        next pass instead of repeating "BOOK HALF" forever (plan 11
        review remediation step 16)."""
        record = state.record_partial(symbol, body.price, body.date, body.pct)
        if record is None:
            raise HTTPException(404, f"no position {symbol.upper()}")
        return {"ok": True, "position": record}

    @app.get("/api/portfolio")
    def api_portfolio():
        """Cost basis / market value / unrealized P&L / XIRR / dividend
        income / allocation % per position and in aggregate (plan 11
        step 27)."""
        from ..core.portfolio import portfolio_summary

        positions = state.read_positions_raw()
        if not positions:
            return {
                "positions": [],
                "totals": {
                    "cost_basis": 0.0,
                    "market_value": 0.0,
                    "unrealized_pnl": 0.0,
                    "dividend_income": 0.0,
                },
            }
        provider = provider_factory(float(cfg.data.cache_ttl_hours))
        prices: dict = {}
        dividends: dict = {}
        for p in positions:
            sym = p["symbol"]
            try:
                df = provider.get_ohlcv(sym, int(cfg.data.lookback_days))
                prices[sym] = float(df["close"].iloc[-1])
            except Exception:
                continue
            try:
                dividends[sym] = provider.get_dividends(sym) or []
            except Exception:
                dividends[sym] = []
        return portfolio_summary(positions, prices, dividends, cfg)

    @app.post("/api/watchlist")
    def api_add_watch(watch: WatchIn):
        """ "Watch this" — from a pick or stage-analysis row (plan 11 step 19)."""
        record = state.add_watch(watch.model_dump())
        return {"ok": True, "watch": record}

    @app.delete("/api/watchlist/{watch_id}")
    def api_remove_watch(watch_id: str):
        if not state.remove_watch(watch_id):
            raise HTTPException(404, f"no watch {watch_id}")
        return {"ok": True}

    from ..paths import resolve as _resolve

    user_cfg_path = _resolve(str(cfg.ui.get("user_config_file") or "config.user.yaml"))

    @app.get("/api/tqs/status")
    def api_tqs_status():
        """Stable contract: engine/versions/evidence counts. The payload
        shape never changes when the scoring mathematics changes."""
        try:
            from ..tqs.service import TQSService

            return {"ok": True, **TQSService(cfg).status()}
        except Exception as exc:
            return {"ok": False, "error": str(exc)[:200]}

    @app.get("/api/settings")
    def api_settings():
        from .settings import current_settings

        return {
            "settings": current_settings(cfg),
            "note": "Saved changes apply to CLI runs immediately and to "
            "the dashboard after a restart.",
        }

    @app.post("/api/settings")
    def api_settings_save(body: dict):
        from .settings import save_settings, validate_settings

        values = body.get("values", {})
        errors = validate_settings(values)
        if errors:
            return {"ok": False, "errors": errors}
        save_settings(values, user_cfg_path)
        return {"ok": True, "restart_required": True, "path": str(user_cfg_path)}

    @app.get("/api/chart/{symbol}")
    def api_chart(symbol: str, days: int = 180):
        """Candles for the pick charts (served from the price cache)."""
        try:
            provider = provider_factory(float(cfg.data.cache_ttl_hours))
            df = provider.get_ohlcv(symbol.upper(), int(cfg.data.lookback_days)).tail(
                days
            )
            candles = [
                {
                    "time": str(ts.date()),
                    "open": round(float(r["open"]), 2),
                    "high": round(float(r["high"]), 2),
                    "low": round(float(r["low"]), 2),
                    "close": round(float(r["close"]), 2),
                }
                for ts, r in df.iterrows()
            ]
            return {"ok": True, "candles": candles}
        except Exception as exc:
            return {"ok": False, "error": str(exc)[:200]}

    @app.get("/api/picks/history")
    def picks_history():
        from ..history import PickHistory

        hist = PickHistory(pick_history_path)
        return {"summary": hist.summary(), "picks": hist.all()}

    @app.post("/api/picks/history/update")
    def picks_history_update():
        from ..history import PickHistory

        try:
            provider = provider_factory(float(cfg.data.cache_ttl_hours))
            changed = PickHistory(pick_history_path).update_outcomes(
                provider.get_ohlcv, int(cfg.data.lookback_days)
            )
            return {"ok": True, "changed": changed}
        except Exception as exc:
            return {"ok": False, "error": str(exc)[:200]}

    # ------------------------------------------------- Recommendation Analyzer

    from ..recoanalyzer.repository import RecommendationRepository

    reco_repo = RecommendationRepository(cfg)

    @app.get("/reco")
    def reco_page():
        return FileResponse(STATIC / "reco.html")

    @app.get("/api/reco/state", response_model=RecoStateOut)
    def reco_state():
        return {
            "recommendations": [r.to_dict() for r in reco_repo.all()],
            "last_analysis": reco_repo.last_analysis(),
            "positions": state.read_positions_raw(),
        }

    @app.post("/api/reco/add")
    def reco_add(r: RecoIn):
        from ..recoanalyzer.models import Recommendation

        try:
            rec = reco_repo.add(
                Recommendation(
                    service=r.service,
                    stock=r.stock or r.symbol,
                    symbol=r.symbol,
                    date=r.date,
                    rec_type=r.rec_type,
                    entry=r.entry,
                    target=r.target,
                    stop_loss=r.stop_loss,
                    notes=r.notes,
                )
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        return {"ok": True, "id": rec.id}

    @app.delete("/api/reco/{rec_id}")
    def reco_delete(rec_id: str):
        if not reco_repo.remove(rec_id):
            raise HTTPException(404, f"no recommendation {rec_id}")
        return {"ok": True}

    @app.post("/api/reco/{rec_id}/quarterly")
    def reco_set_quarterly(rec_id: str, body: RecoQuarterlyIn):
        if reco_repo.get(rec_id) is None:
            raise HTTPException(404, f"no recommendation {rec_id}")
        fields = (body.revenue_yoy_pct, body.profit_yoy_pct, body.eps_yoy_pct)
        if all(f is None for f in fields):
            reco_repo.set_manual_quarterly(rec_id, None)
            return {"ok": True, "cleared": True}
        parts = []
        if body.revenue_yoy_pct is not None:
            d = "up" if body.revenue_yoy_pct >= 0 else "down"
            parts.append(f"revenue {d} {abs(body.revenue_yoy_pct):.1f}% vs a year ago")
        if body.profit_yoy_pct is not None:
            d = "up" if body.profit_yoy_pct >= 0 else "down"
            parts.append(
                f"net profit {d} {abs(body.profit_yoy_pct):.1f}% vs a year ago"
            )
        summary = (
            "User-verified: "
            + (", ".join(parts) if parts else "figures provided")
            + "."
        )
        if body.note:
            summary += f" ({body.note})"
        data = {
            "summary": summary,
            "revenue_yoy_pct": body.revenue_yoy_pct,
            "profit_yoy_pct": body.profit_yoy_pct,
            "eps_yoy_pct": body.eps_yoy_pct,
            "note": body.note,
            "user_provided": True,
        }
        reco_repo.set_manual_quarterly(rec_id, data)
        return {"ok": True, "quarterly": data}

    def _pipeline():
        from ..recoanalyzer.importer import ImportPipeline

        provider = provider_factory(float(cfg.data.cache_ttl_hours))
        return ImportPipeline(cfg, reco_repo, provider=provider)

    @app.post("/api/reco/import/preview")
    def reco_import_preview(body: RecoPreviewIn):
        try:
            pipe = _pipeline()
            if body.url:
                source = pipe.source_for(body.url)
            elif body.content:
                source = pipe.source_for(body.content, fmt=body.format)
            else:
                raise HTTPException(400, "provide url or content")
            return {"ok": True, "preview": pipe.preview(source, body.service)}
        except HTTPException:
            raise
        except Exception as exc:
            log.exception("Import preview failed")
            return {"ok": False, "error": str(exc)[:300]}

    @app.post("/api/reco/import/commit")
    def reco_import_commit(body: RecoCommitIn):
        try:
            return {"ok": True, "result": _pipeline().commit(body.rows)}
        except Exception as exc:
            log.exception("Import commit failed")
            return {"ok": False, "error": str(exc)[:300]}

    @app.get("/api/reco/mappings")
    def reco_mappings():
        from ..recoanalyzer.importer.learning import MappingStore

        return MappingStore().all_mappings()

    @app.delete("/api/reco/mappings")
    def reco_mappings_reset():
        from ..recoanalyzer.importer.learning import MappingStore

        MappingStore().reset()
        return {"ok": True}

    @app.post("/api/reco/analyze")
    def reco_analyze():
        from ..recoanalyzer.engine import RecommendationAnalyzer

        try:
            provider = provider_factory(float(cfg.data.cache_ttl_hours))
            analyzer = RecommendationAnalyzer(cfg, provider_override=provider)
            report = analyzer.analyze(reco_repo)
            return {"ok": True, "report": report}
        except Exception as exc:
            log.exception("Reco analysis failed")
            return {"ok": False, "error": str(exc)[:300]}

    # -------------------------------------------------------- background loop

    def scheduler_loop(stop: threading.Event):
        interval = float(cfg.ui.monitor_interval_minutes) * 60
        last_scan_day = None
        while not stop.wait(interval):
            try:
                run_monitor_cycle(float(cfg.ui.monitor_interval_minutes) / 60)
            except Exception:
                log.exception("Scheduled monitor cycle failed")
            # optional daily scan
            scan_at = str(cfg.ui.daily_scan_time or "").strip()
            if scan_at:
                now = datetime.now()
                if (
                    now.strftime("%H:%M") >= scan_at
                    and last_scan_day != now.date()
                    and now.weekday() < 5
                    and not scan_running.is_set()
                ):
                    last_scan_day = now.date()
                    threading.Thread(target=run_scan_background, daemon=True).start()

    app.state.start_scheduler = lambda: _start_scheduler(app, scheduler_loop)
    app.state.run_monitor_cycle = run_monitor_cycle  # exposed for tests
    # ---- Mutual funds (three screens + one schema-driven filter engine) ----
    # See plans/mutual-funds-page.md. Evaluation fetches one NAV history per
    # fund, so the evaluated universe is cached in-process (disk-cached under
    # the same 12h TTL) and shared across all funds API calls.
    from ..data.amfi_provider import AMFIProvider
    from ..mf import backtest as _mfbt
    from ..mf import screen as _mfs

    _MF_MAX = int(cfg.data.get("mf_max_funds", 300))
    _funds_cache: dict = {}
    _funds_lock = threading.Lock()

    def _mf_prov(refresh: bool = False):
        ttl = 0.0 if refresh else float(cfg.data.cache_ttl_hours)
        return AMFIProvider(cache_dir=cfg.data.cache_dir, cache_ttl_hours=ttl)

    def _funds_eval(screen: str, refresh: bool = False) -> dict:
        # short/long share the full-equity evaluation; sector uses sectoral-only
        bucket = "sector" if screen == "sector" else "full"
        with _funds_lock:
            if refresh or bucket not in _funds_cache:
                _funds_cache[bucket] = _mfs.evaluate_universe(
                    _mf_prov(refresh),
                    screen=("sector" if bucket == "sector" else None),
                    max_funds=_MF_MAX,
                    refresh=refresh,
                )
            return _funds_cache[bucket]

    def _mf_params(qp) -> dict:
        def f(k):
            v = qp.get(k)
            return float(v) if v not in (None, "") else None

        def csv(k):
            v = qp.get(k)
            return [x for x in v.split(",") if x] if v else None

        return {
            "q": qp.get("q"),
            "sort": qp.get("sort"),
            "category": csv("category"),
            "fund_house": csv("fund_house"),
            "short_label": csv("rating"),
            "long_label": csv("rating"),
            "sector": qp.get("sector"),
            "min_track_record": f("min_track_record"),
            "min_3m_return": f("min_3m_return"),
            "min_6m_return": f("min_6m_return"),
            "min_3y_cagr": f("min_3y_cagr"),
            "min_5y_cagr": f("min_5y_cagr"),
            "min_consistency": f("min_consistency"),
            "min_sortino": f("min_sortino"),
            "min_sip_5y": f("min_sip_5y"),
            "min_sip_3y": f("min_sip_3y"),
            "min_drawdown": f("min_drawdown"),
            "max_volatility": f("max_volatility"),
            "uptrend_only": qp.get("uptrend_only") in ("1", "true", "True"),
            "limit": int(qp["limit"]) if qp.get("limit") else 100,
        }

    @app.get("/funds/short")
    def funds_short_page():
        return FileResponse(STATIC / "funds_short.html")

    @app.get("/funds/long")
    def funds_long_page():
        return FileResponse(STATIC / "funds_long.html")

    @app.get("/funds/sector")
    def funds_sector_page():
        return FileResponse(STATIC / "funds_sector.html")

    @app.get("/funds.js")
    def funds_js():
        return FileResponse(STATIC / "funds.js", media_type="application/javascript")

    @app.get("/funds.css")
    def funds_css():
        return FileResponse(STATIC / "funds.css", media_type="text/css")

    @app.get("/api/funds/schema")
    def api_funds_schema(screen: str = "long"):
        ev = _funds_eval(screen)
        return {
            "screen": screen,
            "filters": _mfs.filter_schema(screen, ev["rows"]),
            "sort_default": _mfs.SCREEN_SORT.get(screen),
            "sort_options": [
                {"label": lab, "field": fld, "desc": desc}
                for lab, fld, desc in _mfs.SORT_OPTIONS.get(screen, [])
            ],
            "n_universe": ev["n_universe"],
            "n_evaluated": ev["n_evaluated"],
            "capped": ev["capped"],
        }

    @app.get("/api/funds/sectors")
    def api_funds_sectors(lookback: str = "3m"):
        ev = _funds_eval("sector")
        return {
            "lookback": lookback,
            "sectors": _mfs.sector_leaderboard(ev["rows"], lookback),
        }

    @app.get("/api/funds/backtest")
    def api_funds_backtest():
        art = _mfbt.load_backtest()
        if art is None:
            raise HTTPException(
                404, "no mf_backtest.json — run `screener funds-backtest`"
            )
        return art

    @app.get("/api/funds")
    def api_funds(request: Request):
        qp = request.query_params
        screen = qp.get("screen", "long")
        ev = _funds_eval(screen)
        rows, total = _mfs.apply_filters(ev["rows"], screen, _mf_params(qp))
        return {
            "rows": rows,
            "total": total,
            "shown": len(rows),
            "capped": ev["capped"],
        }

    # NOTE: declared last so literal /api/funds/{schema,sectors,backtest} win.
    @app.get("/api/funds/{scheme_code}")
    def api_funds_detail(scheme_code: int):
        row = None
        for screen in ("long", "sector"):
            row = next(
                (
                    r
                    for r in _funds_eval(screen)["rows"]
                    if r["scheme_code"] == scheme_code
                ),
                None,
            )
            if row:
                break
        try:
            nav = _mf_prov().get_nav_history(scheme_code)
        except Exception as exc:
            raise HTTPException(404, f"no NAV for {scheme_code}: {exc}")
        weekly = nav.resample("W").last().dropna()
        series = [[str(d.date()), round(float(v), 4)] for d, v in weekly.items()]
        return {"scheme_code": scheme_code, "row": row, "nav": series}

    return app


def _start_scheduler(app: FastAPI, loop) -> threading.Event:
    stop = threading.Event()
    t = threading.Thread(target=loop, args=(stop,), daemon=True)
    t.start()
    app.state.scheduler_stop = stop
    return stop


def serve(cfg: Config | None = None) -> None:  # pragma: no cover
    import uvicorn

    cfg = cfg or load_config()
    app = create_app(cfg)
    app.state.start_scheduler()
    port = int(cfg.ui.port)
    # initial monitor pass so the dashboard isn't empty on first open
    threading.Thread(
        target=lambda: app.state.run_monitor_cycle(
            float(cfg.ui.monitor_interval_minutes) / 60, do_notify=False
        ),
        daemon=True,
    ).start()
    print(f"Dashboard: http://127.0.0.1:{port}  (Ctrl+C to stop)")
    try:
        import webbrowser

        webbrowser.open(f"http://127.0.0.1:{port}")
    except Exception:
        pass
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
