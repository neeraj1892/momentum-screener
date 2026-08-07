"""Command-line interface.

python -m screener scan                 # full Nifty 500 scan, top 2 picks
python -m screener scan --symbols TCS INFY WIPRO
python -m screener analyze RELIANCE     # deep dive on one symbol
python -m screener backtest --years 5   # historical simulation
"""

from __future__ import annotations

import argparse
import json
import logging
import sys

from .config import load_config
from .data.universe import load_constituents
from .data.yfinance_provider import YFinanceProvider
from .pipeline import analyze_symbol, run_scan


def _universe_asof(cfg, years: float):
    """Point-in-time universe for a backdated study (plan 11 Phase 5 step
    36c): the constituent list dated at the START of the study window, if
    `data/universe_history/` holds one (see `load_constituents_asof`) —
    otherwise the CURRENT constituent list for the whole window, same as
    before, with the existing survivorship warning surfaced so the
    no-PIT-data case is never silently different."""
    import datetime

    from .data.universe import load_constituents_asof

    as_of = (
        datetime.date.today() - datetime.timedelta(days=int(years * 365))
    ).isoformat()
    uni, survivorship_biased = load_constituents_asof(
        as_of, bool(cfg.universe.refresh_constituents)
    )
    if survivorship_biased:
        print(
            f"Note: no point-in-time constituent list for {as_of} in "
            "data/universe_history/; using the CURRENT constituent list for "
            "the whole backdated window (survivorship bias — see "
            "survivorship_sensitivity in the report)."
        )
    return uni


def _provider(cfg, refresh: bool = False):
    # refresh=True sets TTL to 0 so every cached file is considered stale
    # and re-downloaded (fresh files still overwrite the cache for next run).
    ttl = 0.0 if refresh else float(cfg.data.cache_ttl_hours)
    return YFinanceProvider(
        cache_dir=cfg.data.cache_dir,
        cache_ttl_hours=ttl,
        benchmark=cfg.universe.benchmark,
        deep_lookback_days=int(cfg.data.get("deep_lookback_days", 4200)),
    )


def _print_churn(cfg) -> None:
    """Say what changed since the last scan and whether price can explain it —
    so "the picks moved again" is answerable on the spot rather than a mystery.
    Never fatal: a diagnostic must not fail a scan."""
    try:
        from .registry import JsonScanRegistry
        from .reporting.churn import diff_latest

        top_n = int(cfg.scoring.top_n) if cfg.get("scoring") else 5
        diff = diff_latest(JsonScanRegistry(), top_n)
        if not diff or diff.get("note") == "no prior scan to compare against":
            return
        print(f"  - vs previous scan: {diff['note']}")
        for entry in diff["entered"]:
            top = (entry.get("component_deltas") or [None])[0]
            why = (
                f" (biggest move: {top['component']} {top['delta']:+.1f})"
                if top
                else ""
            )
            print(f"      + {entry['symbol']} entered{why}")
        for entry in diff["exited"]:
            still = "" if entry["still_a_candidate"] else ", no longer a candidate"
            print(f"      - {entry['symbol']} left{still}")
        if diff["unexplained_by_price"]:
            print(
                "      ! same trading date as the previous scan, so this churn "
                "is not price movement — check the cohort size above"
            )
    except Exception:
        pass


def _print_pick(rank: int, c: dict) -> None:
    plan, exp, s = c["trade_plan"], c["explanation"], c["snapshot"]
    print(f"\n{'=' * 70}")
    print(f"#{rank}  {c['symbol']} — {c['name']}  [{c['industry']}]")
    print(f"{'=' * 70}")
    grade = c["score"].get("grade", "")
    print(f"Grade {grade}  (composite {c['score']['total']:.1f}/100)")
    comp = c["score"]["components"]
    print("Components      : " + "  ".join(f"{k}={v:.0f}" for k, v in comp.items()))
    print(f"\nTrade plan")
    print(
        f"  Data as of          : {plan['as_of']}  (entry assumed {plan['entry_date']})"
    )
    print(f"  Current price       : Rs {plan['current_price']}")
    print(f"  Buy zone            : Rs {plan['buy_zone'][0]} - {plan['buy_zone'][1]}")
    print(f"  Breakout confirm    : Rs {plan['breakout_confirmation']}")
    if plan.get("entry_type"):
        print(
            f"  Entry trigger       : Rs {plan.get('entry', plan['current_price'])}  "
            f"({plan['entry_type']})"
            + (
                ""
                if plan.get("already_triggered")
                else f"  — cancel if not triggered by {plan.get('trigger_valid_until')}"
            )
        )
    print(f"  Stop loss           : Rs {plan['stop_loss']}  (risk {plan['risk_pct']}%)")
    print(f"  Target 1 / Target 2 : Rs {plan['target_1']} / {plan['target_2']}")
    print(
        f"  Expected upside     : {plan['expected_upside_pct']}%   "
        f"R:R {plan['reward_risk']}   Hold {plan['holding_period_days']} days"
    )
    print(
        f"  Exit window         : {plan['exit_window'][0]} to {plan['exit_window'][1]}"
    )
    rm = c.get("risk_metrics")
    if rm:
        beta_s = rm["beta"] if rm["beta"] is not None else "n/a"
        print(
            f"\nVolatility profile : ATR {rm['atr_pct']}% of price   "
            f"beta {beta_s}   ann. vol {rm['volatility_ann_pct']}%   "
            f"ADTV Rs {rm['adtv_crore']} Cr"
        )
    ev = c.get("evidence")
    if ev and ev.get("calibrated"):
        ci = ev.get("p_t1_ci_pct")
        ci_s = f" [95% CI {ci[0]}-{ci[1]}%]" if ci else ""
        print(f"Historical evidence (n={ev['n']}, {ev['note']}):")
        print(
            f"  P(Target 1) {ev['p_t1_pct']}%{ci_s}   "
            f"P(Target 2) {ev['p_t2_pct']}%   P(stop) {ev['p_stop_pct']}%"
        )
        print(
            f"  E[win] +{ev['avg_win_pct']:.1f}%   "
            f"E[loss] {ev['avg_loss_pct']:.1f}%   "
            f"EV {ev['ev_pct']:+.1f}% per trade"
        )
    elif ev:
        print(f"Historical evidence : {ev['note']}")
    print("\nWhy selected:")
    for r in exp["why_selected"]:
        print(f"  - {r}")
    if exp["why_now"]:
        print("Why now:")
        for r in exp["why_now"]:
            print(f"  - {r}")
    if exp.get("why_outranked_others"):
        print(f"Edge over rest: {exp['why_outranked_others']}")
    print("Risks:")
    for r in exp["possible_risks"]:
        print(f"  - {r}")
    print(f"Invalidation: close below Rs {exp['invalidation_level']}")


def _auto_populate_earnings_calendar(cfg, path=None) -> None:
    """Best-effort NSE event-calendar auto-fetch (plan 11 step 33) before
    a scan reads earnings.csv — merges with, never replaces, any
    manually-maintained entries. A fetch failure (or the NSE provider
    being disabled) just leaves whatever calendar already exists; this
    must never fail the scan it's called from. `path` is injectable for
    tests; defaults to `earnings.DEFAULT_FILE` (the project-root file)."""
    if not bool(cfg.get("earnings", {}).get("auto_populate", True)):
        return
    try:
        from .data.providers import build_provider_stack
        from .earnings import DEFAULT_FILE, auto_populate_earnings_csv

        stack = build_provider_stack(cfg)
        provider = stack.provider_for("earnings_calendar")
        if provider is not None:
            auto_populate_earnings_csv(provider, path=path or DEFAULT_FILE)
    except Exception:
        logging.getLogger(__name__).warning(
            "earnings-calendar auto-populate failed", exc_info=True
        )


def _narrative_calibration_is_current(cfg) -> bool:
    """True when a narrative_backtest artifact exists, its config_hash matches
    the live config, AND it is not older than
    `narrative_backtest.max_staleness_days`. The age check matters on a machine
    that isn't always on: a scan after a 10-day gap should refit on age, not
    only when config changes. The single source of the 'is it stale?' decision,
    shared by `--if-stale` and the scan-time auto-trigger so they never disagree."""
    import time

    from .core.utils import config_fingerprint
    from .narrative.backtest import load_narrative_backtest, narrative_backtest_path

    art = load_narrative_backtest(cfg)
    if art is None or art.get("config_hash") != config_fingerprint(cfg):
        return False
    nb = getattr(cfg, "narrative_backtest", None)
    max_age = (
        float(nb.get("max_staleness_days", 30))
        if nb is not None and hasattr(nb, "get")
        else 30.0
    )
    if max_age <= 0:
        return True  # 0/negative disables age-based refit (config-hash only)
    try:
        age_days = (
            time.time() - narrative_backtest_path(cfg).stat().st_mtime
        ) / 86400.0
    except OSError:
        return False  # artifact vanished between load and stat -> refit
    return age_days <= max_age


def _maybe_trigger_narrative_recal(cfg) -> None:
    """Auto-recalibrate the narrative engine when its artifact is missing or its
    config_hash is stale. Fire-and-forget: spawns a detached
    `narrative-backtest --if-stale` so the NEXT scan sees fresh, holdout-gated
    numbers; never blocks this scan. The staleness check here is cheap (a JSON
    read + hash compare, no network), so a current calibration spawns nothing.
    A `.running` marker stops overlapping refits."""
    nb = cfg.get("narrative_backtest") if hasattr(cfg, "get") else None
    if not nb:
        return
    try:
        from .narrative.backtest import narrative_backtest_path

        if _narrative_calibration_is_current(cfg):
            return  # calibration is current
        if narrative_backtest_path(cfg).with_suffix(".running").exists():
            return  # a refit is already in flight
        import subprocess

        subprocess.Popen(
            [sys.executable, "-m", "screener.cli", "narrative-backtest", "--if-stale"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        print(
            "  - narrative calibration is stale; recalibration started in the "
            "background (next scan will use it)"
        )
    except Exception:
        logging.getLogger(__name__).warning(
            "narrative recalibration auto-trigger failed", exc_info=True
        )


def _maybe_reconcile(cfg) -> None:
    """Forward-fill the two historical stores (bhavcopy OHLCV + dated universe
    lists) up to the last completed session. Gated on `data.auto_reconcile`
    (default true). Fire-and-forget: spawns a detached `reconcile` subprocess
    so it never delays picks and its failure can't fail a scan; reconcile_all
    self-guards with a lock marker so two scans never reconcile concurrently."""
    try:
        data = cfg.get("data") if hasattr(cfg, "get") else None
        if data is not None and not bool(data.get("auto_reconcile", True)):
            return
        from .data.reconcile import reconcile_in_progress

        if reconcile_in_progress(cfg):
            return  # a reconcile is already in flight
        import subprocess

        subprocess.Popen(
            [sys.executable, "-m", "screener.cli", "reconcile"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except Exception:
        logging.getLogger(__name__).warning(
            "auto-reconcile trigger failed", exc_info=True
        )


def _prune_price_cache(cfg) -> None:
    """Keep only `data.cache_keep_dates` recent session-dates of price cache —
    the date-keyed cache otherwise grows unbounded on a machine scanned
    intermittently. Never fatal: cache hygiene must not fail a scan."""
    try:
        from .data.yfinance_provider import prune_ohlcv_cache

        prune_ohlcv_cache(cfg.data.cache_dir, int(cfg.data.get("cache_keep_dates", 3)))
    except Exception:
        logging.getLogger(__name__).debug("price-cache prune skipped", exc_info=True)


def cmd_scan(args) -> int:
    cfg = load_config(args.config)
    provider = _provider(cfg, refresh=args.refresh)
    _prune_price_cache(cfg)
    _auto_populate_earnings_calendar(cfg)
    from .history import PickHistory

    result = run_scan(
        provider,
        cfg,
        symbols=args.symbols,
        regime_override=args.regime,
        closed_returns=PickHistory().closed_returns(),
    )

    reg = result.regime
    if reg:
        print(f"\nMarket regime: {reg['label'].upper()} -> {reg['mode'].upper()} mode")
        for note in reg.get("notes", []):
            print(f"  - {note}")
        if result.sector_rs:
            top3 = sorted(result.sector_rs.items(), key=lambda kv: (-kv[1], kv[0]))[:3]
            print(
                "  - leading sectors: " + ", ".join(f"{s} ({v:+.1f}%)" for s, v in top3)
            )
    stale = [e for e in result.errors if e.get("stage") == "stale_history"]
    print(
        f"\nScanned universe as of {result.as_of}; {len(result.candidates)} "
        f"candidates passed all gates, {len(result.rejected)} rejected, "
        f"{len(result.errors)} data errors"
        + (f" ({len(stale)} excluded as stale)" if stale else "")
        + "."
    )
    if result.rs_cohort_size:
        print(
            f"  - relative strength ranked against {result.rs_cohort_size} "
            "scanned symbols"
        )
    _print_churn(cfg)
    _maybe_trigger_narrative_recal(cfg)
    _maybe_reconcile(cfg)
    picks = result.top_picks(int(cfg.scoring.top_n))
    # persist for the web dashboard + permanent pick history
    try:
        from .web.state import StateStore

        StateStore(positions_file=str(cfg.ui.positions_file)).set_picks(
            [{k: v for k, v in c.items() if k != "snapshot"} for c in picks],
            regime=result.regime,
        )
        hist = PickHistory()
        hist.record(picks, source="scan", regime=result.regime)
        hist.update_outcomes(provider.get_ohlcv, int(cfg.data.lookback_days))
    except Exception:
        pass
    if not picks:
        print(
            "\nNo stock met every gate today — the screener holds cash rather "
            "than force a low-conviction pick."
        )
    for i, c in enumerate(picks, 1):
        _print_pick(i, c)

    if args.json:
        out = {
            "picks": [{k: v for k, v in c.items() if k != "snapshot"} for c in picks],
            "rejected_count": len(result.rejected),
            "errors": result.errors,
        }
        with open(args.json, "w") as fh:
            json.dump(out, fh, indent=2, default=str)
        print(f"\nJSON written to {args.json}")
    if args.show_rejections:
        print("\nRejections:")
        for r in result.rejected:
            print(f"  {r['symbol']:<12} [{r['stage']}] {'; '.join(r['reasons'])}")
    return 0


def cmd_stage(args) -> int:
    cfg = load_config(args.config)
    provider = _provider(cfg, refresh=args.refresh)
    from .history import PickHistory

    result = run_scan(
        provider,
        cfg,
        symbols=args.symbols,
        regime_override=args.regime,
        closed_returns=PickHistory().closed_returns(),
    )

    from .stage import STAGE_LABELS

    for stage_num in (
        2,
        1,
        3,
        4,
    ):  # advancing first (actionable), then watchlist, then caution
        picks = sorted(
            result.stage_buckets.get(stage_num, []),
            key=lambda e: e["sma150_slope_pct"],
            reverse=True,
        )
        print(
            f"\n{'=' * 70}\n{STAGE_LABELS[stage_num]}  ({len(picks)} symbols)\n{'=' * 70}"
        )
        pb = picks[0]["playbook"] if picks else None
        if pb:
            print(f"Entry    : {pb['entry']}")
            print(f"Exit     : {pb['exit']}")
            print(f"Timeline : {pb['timeline']}")
        for p in picks[: int(args.top)]:
            maturity = (
                f"  [{p['sub_stage']} — {p['maturity_label']}]"
                if p.get("sub_stage")
                else ""
            )
            print(f"\n  {p['symbol']:<12} {p['name']:<30} [{p['industry']}]{maturity}")
            print(f"    Current price Rs {p['current_price']} (as of {p['as_of']})")
            print(f"    150d MA Rs {p['sma150']}  slope {p['sma150_slope_pct']:+.2f}%")
            print("    " + "; ".join(p["reasons"]))
            if p.get("momentum_trade_plan"):
                plan = p["momentum_trade_plan"]
                print(
                    f"    Momentum trade plan: buy {plan['buy_zone']}, "
                    f"stop {plan['stop_loss']}, targets {plan['target_1']}/{plan['target_2']}"
                )
    return 0


def cmd_narrative(args) -> int:
    cfg = load_config(args.config)
    provider = _provider(cfg, refresh=args.refresh)
    from .history import PickHistory

    result = run_scan(
        provider,
        cfg,
        symbols=args.symbols,
        regime_override=args.regime,
        closed_returns=PickHistory().closed_returns(),
    )

    for symbol, n in result.narrative_index.items():
        print(f"\n{'=' * 70}\n{symbol} — {n['rating']}\n{'=' * 70}")
        print(f"Current price: Rs {n['current_price']} (as of {n['as_of']})")
        # Decision block first — honest 3-state calibration qualifier: an
        # artifact whose `action` gate FAILED is "tested — no edge", not the
        # misleading "not backtested" (which now means only "never tested").
        _cal = n.get("calibration") or {}
        _pc = _cal.get("per_component") or {}
        if not _pc:
            qualifier = "  (not backtested)"
        elif n.get("action_calibrated"):
            qualifier = "  (backtested ✓)"
        else:
            _sp = _cal.get("action_holdout_spread_pct")
            qualifier = (
                f"  (tested — no edge, holdout {_sp:+.1f}%)"
                if isinstance(_sp, (int, float))
                else "  (tested — no edge)"
            )
        health = (n.get("stage_health") or {}).get("stage_health", "n/a")
        pullback_quality = (n.get("stage_health") or {}).get("pullback_quality", "n/a")
        conf_pct = round((n.get("wave_confidence") or 0) * 100)
        _trend = lambda v: "insufficient history" if v == "Unknown" else v
        print(
            f"ACTION: {n.get('action', 'Wait')}{qualifier}   "
            f"[Long-term {_trend(n.get('trend_long'))} / Intermediate "
            f"{_trend(n.get('trend_intermediate'))} / Short-term "
            f"{_trend(n.get('trend_short'))}]"
        )
        print(
            f"{n['rating']} | Stage Health {health} | "
            f"Pullback Quality {pullback_quality} | Confidence {conf_pct}%"
        )
        ts = n.get("thesis_summary") or {}
        if ts:
            print(f"Thesis   : {ts.get('primary_thesis', '')}")
            why_stock = n.get("why_this_stock") or []
            if why_stock:
                print("Why this stock: " + "; ".join(why_stock))
            print(
                f"Portfolio role: {n.get('portfolio_role', '')}  |  "
                f"Biggest risk: {ts.get('biggest_risk') or 'n/a'}"
            )
        wr = n.get("wave_read") or {}
        primary = wr.get("primary") or {}
        alts = wr.get("alternates") or []
        alt_txt = (
            f" | Alt: {alts[0]['label']} ({alts[0]['confidence_pct']}%)" if alts else ""
        )
        print(
            f"Wave: {primary.get('label', '')} "
            f"(primary {primary.get('confidence_pct', 0)}%){alt_txt}"
        )
        if n.get("action_conditions"):
            print("Change if: " + "; ".join(n["action_conditions"]))
        print(n["narrative_text"])
        print(
            f"\nDominant timeframe: {n['dominant_timeframe']}  "
            f"(structural consistency: {n['structural_consistency']})"
        )
        print(f"Entry    : {n['entry']}")
        print(f"Exit     : {n['exit']}")
        print(f"Timeline : {n['timeline']}")
        print(
            f"Confluence {n['confluence_score']:.0f}  Evidence {n['evidence_score']:.0f}  "
            f"Narrative {n['narrative_score']:.0f}  Risk {n['risk_score']:.0f}"
        )
        print("Bullish evidence: " + ("; ".join(n["bullish_evidence"]) or "none"))
        print("Bearish evidence: " + ("; ".join(n["bearish_evidence"]) or "none"))
        reducers = (n.get("rating_rationale") or {}).get("confidence_reducers") or []
        if reducers:
            print("Confidence reducers: " + "; ".join(reducers))
        opp = n.get("opportunity") or {}
        if opp.get("opportunity_rating"):
            print(
                f"Current Opportunity: {opp['opportunity_rating']} "
                f"(score {opp.get('opportunity_score', 0):.0f}, "
                f"execution {opp.get('execution_quality', 0):.0f}) — "
                f"what would improve it: {opp.get('what_would_improve', '')}"
            )
        print("Scenarios:")
        for s in n["scenarios"]:
            print(
                f"  {s['name']} ({s['probability']:.0f}%): {s['expected_path']}  "
                f"[invalidation: {s['invalidation']}]"
            )
        print(f"Confirmation level: {n['confirmation_levels'].get('description', '')}")
        print(f"Invalidation level: {n['invalidation_levels'].get('description', '')}")
    if not result.narrative_index:
        print("No symbols had enough history for a narrative read.")
    return 0


def cmd_analyze(args) -> int:
    cfg = load_config(args.config)
    provider = _provider(cfg, refresh=args.refresh)
    uni = load_constituents(bool(cfg.universe.refresh_constituents))
    row = uni[uni["symbol"] == args.symbol.upper()]
    name, industry = (
        (row.iloc[0]["name"], row.iloc[0]["industry"])
        if len(row)
        else (args.symbol.upper(), "")
    )
    benchmark = provider.get_benchmark_ohlcv(int(cfg.data.lookback_days))
    res = analyze_symbol(
        args.symbol.upper(),
        name,
        industry,
        provider,
        benchmark,
        cfg,
        enforce_gates=False,
    )
    if res["status"] == "candidate":
        _print_pick(0, res)
        # also surface any gate failures informationally
        from .filters.risk import risk_vetoes
        from .indicators.engine import compute_snapshot
        from .shareholding import load_shareholding

        df = provider.get_ohlcv(args.symbol.upper(), int(cfg.data.lookback_days))
        shareholding_row = load_shareholding().get(args.symbol.upper())
        vetoes = risk_vetoes(
            df, res["snapshot"], cfg, shareholding_row=shareholding_row
        )
        if vetoes:
            print("\nNOTE — would be vetoed in a live scan:")
            for v in vetoes:
                print(f"  - {v}")
    else:
        print(f"{args.symbol}: {res['stage']} -> {'; '.join(res['reasons'])}")
    return 0


def cmd_history(args) -> int:
    cfg = load_config(args.config)
    from .history import PickHistory

    hist = PickHistory()
    if args.update:
        provider = _provider(cfg, refresh=args.refresh)
        changed = hist.update_outcomes(provider.get_ohlcv, int(cfg.data.lookback_days))
        print(f"Updated outcomes for {changed} pick(s).")
    s = hist.summary()
    print(
        f"\nPick history: {s['total']} total  {s['open']} open  "
        f"{s['closed']} closed  T1 hit {s['t1_hit_rate_pct']}%  "
        f"T2 hit {s['t2_hit_rate_pct']}%  stopped {s['stopped']}  "
        f"expired {s['expired']}  needs-update {s['needs_update']}  "
        f"avg closed return {s['avg_closed_return_pct']}%  "
        f"process score {s['process_score_pct']}%\n"
    )
    for p in hist.all():
        o = p["outcome"]
        ret = o.get("return_pct")
        print(
            f"{p['picked_on']}  {p['symbol']:<12} {p['strategy']:<14} "
            f"{p['status']:<16} "
            f"{('%+.1f%%' % ret) if ret is not None else '':<8} "
            f"{o.get('note', '')}"
        )
        if args.verbose:
            for r in p["reasons"]["why_selected"]:
                print(f"    why: {r}")
            for r in p["reasons"]["risks"][:2]:
                print(f"    risk: {r}")
    return 0


def cmd_reco(args) -> int:
    cfg = load_config(args.config)
    from .recoanalyzer.repository import RecommendationRepository

    repo = RecommendationRepository(cfg)

    if args.action in ("import", "preview"):
        if not args.file:
            print(
                "reco import/preview requires a file path, Google Sheets "
                "URL, or pasted content"
            )
            return 1
        from .recoanalyzer.importer import ImportPipeline

        provider = _provider(cfg, refresh=args.refresh)
        pipe = ImportPipeline(cfg, repo, provider=provider)
        source = pipe.source_for(args.file)
        result = (
            pipe.preview(source, args.service or "")
            if args.action == "preview"
            else pipe.import_all(source, args.service or "")
        )
        rep = result["report"]
        print(f"\nWorksheets: {', '.join(result['worksheets'])}")
        print(
            f"Rows read {rep['rows_read']}  valid {rep['rows_valid']}  "
            f"with-warnings {rep['rows_with_warnings']}  "
            f"partial {rep['rows_partial']}  "
            f"review {rep['rows_requiring_review']}  "
            f"duplicate {rep['rows_duplicate']}  "
            f"invalid {rep['rows_invalid']}"
        )
        print(
            f"Ticker resolution {rep['ticker_resolution_success_pct']}%  "
            f"avg confidence {rep['avg_match_confidence']}  "
            f"generated entry/target/stop: {rep['generated_entry_count']}/"
            f"{rep['generated_target_count']}/{rep['generated_stop_count']}"
        )
        for r in result["problems"]:
            print(
                f"  row {r['row']:<4} [{r['status']:<17}] "
                f"{r.get('company', ''):<28} {r['problem']}"
                + (f"  -> {r['suggested_fix']}" if r.get("suggested_fix") else "")
            )
        if args.action == "import":
            print(
                f"\nImported {result['commit']['imported']} recommendation(s); "
                f"skipped {len(result['commit']['skipped'])}. "
                "Run `reco analyze` to score them."
            )
        return 0

    if args.action == "map":
        if not (args.stock or args.symbol) or not args.symbol:
            print('reco map requires --stock "Company Name" --symbol NSESYMBOL')
            return 1
        from .recoanalyzer.importer.learning import MappingStore

        MappingStore().save_alias(
            args.stock or args.symbol, args.symbol, confirmed=True
        )
        print(f"Saved confirmed mapping: {args.stock} -> {args.symbol.upper()}")
        return 0

    if args.action == "mappings":
        from .recoanalyzer.importer.learning import MappingStore

        store = MappingStore()
        if args.reset:
            store.reset()
            print("All learned mappings cleared.")
            return 0
        data = store.all_mappings()
        for name, m in sorted(data["aliases"].items()):
            print(f"  {name:<40} -> {m['symbol']:<12} ({m['source']})")
        for svc, cols in sorted(data["column_maps"].items()):
            print(f"  columns[{svc}]: {cols}")
        if not data["aliases"] and not data["column_maps"]:
            print("  (no learned mappings yet)")
        return 0

    if args.action == "add":
        missing = [
            f
            for f, v in (
                ("--service", args.service),
                ("--symbol", args.symbol),
                ("--date", args.date),
                ("--entry", args.entry),
            )
            if not v
        ]
        if missing:
            print(f"reco add requires: {', '.join(missing)}")
            return 1
        from .recoanalyzer.models import Recommendation

        rec = repo.add(
            Recommendation(
                service=args.service,
                stock=args.stock or args.symbol,
                symbol=args.symbol,
                date=args.date,
                rec_type=args.type,
                entry=args.entry,
                target=args.target,
                stop_loss=args.stop,
                notes=args.notes or "",
            )
        )
        print(f"Added {rec.id}")
        return 0

    if args.action == "remove":
        if not args.id:
            print("reco remove requires --id (see `reco list`)")
            return 1
        print("removed" if repo.remove(args.id) else f"no recommendation {args.id}")
        return 0

    if args.action == "list":
        for r in repo.all():
            print(
                f"{r.id:<45} {r.rec_type:<10} entry {r.entry}  "
                f"target {r.target or '-'}  stop {r.stop_loss or '-'}"
            )
        return 0

    if args.action == "analyze":
        from .recoanalyzer.engine import RecommendationAnalyzer

        provider = _provider(cfg, refresh=args.refresh)
        analyzer = RecommendationAnalyzer(cfg, provider_override=provider)
        report = analyzer.analyze(repo)
        reg = report["regime"]
        print(f"\nMarket regime: {reg['label']}")
        print(
            f"{'#':<3} {'SERVICE':<14} {'STOCK':<12} {'SCORE':<7} {'CONF':<6} "
            f"{'HEALTH':<20} {'VERDICT':<16} {'AGE':<5} {'P&L%':<8} {'R:R'}"
        )
        for r in report["results"]:
            if r.get("status") == "error":
                print(f"    {r['service']:<14} {r['symbol']:<12} ERROR {r['error']}")
                continue
            print(
                f"{r['rank']:<3} {r['service'][:13]:<14} {r['symbol']:<12} "
                f"{r['scores']['overall']:<7} {r['scores']['confidence']:<6} "
                f"{r['health']:<20} {r['verdict']:<16} "
                f"{r['timeline']['age_days']:<5} "
                f"{r['timeline']['current_gain_pct']:<8} "
                f"{r['entry_validation']['reward_risk']}"
            )
        pf = report["portfolio_fit"]
        if pf["shortlist"]:
            print(
                "\nOptimal shortlist: "
                + ", ".join(f"{s['symbol']} ({s['verdict']})" for s in pf["shortlist"])
            )
        for f in pf["correlation_flags"]:
            print(f"  ⚠ {f['pair'][0]}/{f['pair'][1]} correlation {f['correlation']}")
        if args.json:
            with open(args.json, "w") as fh:
                json.dump(report, fh, indent=2, default=str)
            print(f"\nFull report written to {args.json}")
        return 0

    if args.action == "analytics":
        from .recoanalyzer.engine import build_analytics
        import pprint

        pprint.pprint(build_analytics(repo.all()))
        return 0
    return 1


def cmd_tqs(args) -> int:
    cfg = load_config(args.config)
    from .tqs.service import TQSService

    if args.action == "status":
        import pprint

        pprint.pprint(TQSService(cfg).status())
        return 0

    if args.action == "recalibrate":
        from .history import PickHistory
        from .tqs.artifacts import ArtifactStore, EvidenceLog
        from .tqs.quant.recalibrate import recalibrate
        from .tqs.registry import FeatureRegistry

        t = cfg.tqs
        report = recalibrate(
            EvidenceLog(),
            PickHistory().all(),
            ArtifactStore(),
            FeatureRegistry(),
            min_pooled=int(t.min_outcomes_pooled),
            min_per_strategy=int(t.min_outcomes_per_strategy),
            bin_min=int(t.bin_min),
            n0=int(t.shrinkage_n0),
            embargo_days=int(t.embargo_days),
        )
        print(f"Resolved rows: {report['resolved_rows']}")
        if report["activated"]:
            v = report["validation"]
            print(
                f"ACTIVATED  weights={report['weight_set']} "
                f"calibration={report['calibration_table']}"
            )
            print(
                f"  holdout IC {v['holdout_ic']}  "
                f"lift {v['lift']['lift']}  drift PSI {v['score_drift_psi']}"
            )
            print(
                "  Set `tqs.engine: calibrated` in config.user.yaml to "
                "serve calibrated scores."
            )
        else:
            print(f"NOT ACTIVATED — {report.get('reason')}")
        return 0

    if args.action == "rollback":
        from .tqs.artifacts import ArtifactStore

        store = ArtifactStore()
        for kind in ("weights", "calibration"):
            hist = store.pointer_history(kind)
            if len(hist) < 2:
                print(f"{kind}: nothing to roll back to")
                continue
            prev = hist[-2]
            store.activate(kind, prev)
            print(f"{kind}: rolled back to {prev}")
        return 0
    return 1


def cmd_platform(args) -> int:
    cfg = load_config(args.config)
    from .platform import QuantPlatform
    from .reporting.report import render_text

    platform = QuantPlatform(cfg)
    report = platform.run(symbols=args.symbols, regime_override=args.regime)
    print(render_text(report))
    if args.json:
        with open(args.json, "w") as fh:
            json.dump(report, fh, indent=2, default=str)
        print(f"\nJSON report written to {args.json}")
    return 0


def cmd_strategies(args) -> int:
    cfg = load_config(args.config)
    from .data.providers import build_provider_stack
    from .core.features import available_features
    from .strategies import build_strategies

    stack = build_provider_stack(cfg)
    avail = available_features(stack.capabilities)
    strategies = build_strategies(cfg)
    print(
        f"Providers active: {', '.join(sorted(stack.providers))}   "
        f"pending: {', '.join(stack.pending) or 'none'}"
    )
    print(f"Capabilities: {', '.join(sorted(stack.capabilities))}\n")
    for name, s in strategies.items():
        ok, missing = s.feature_status(avail)
        status = "READY" if ok else f"DISABLED (missing: {', '.join(missing)})"
        print(f"{s.label:<45} [{status}]")
        print(f"  horizon: {s.horizon}")
        print(
            f"  regimes: {', '.join(sorted(s.trend_regimes))}"
            + (
                f"   avoids: {', '.join(sorted(s.avoid_vol_regimes))}"
                if s.avoid_vol_regimes
                else ""
            )
        )
    return 0


def cmd_calibrate(args) -> int:
    cfg = load_config(args.config)
    provider = _provider(cfg, refresh=args.refresh)
    from .calibration import build_calibration, save_calibration
    from .daytrade.backtest import run_daytrade_backtest

    uni = _universe_asof(cfg, float(args.years))
    if args.symbols:
        uni = uni[uni["symbol"].isin([s.upper() for s in args.symbols])]
    lookback = int(args.years * 365) + 400

    print(f"Loading {len(uni)} histories ({args.years}y)...")
    histories = {}
    for row in uni.itertuples(index=False):
        try:
            histories[row.symbol] = provider.get_ohlcv(row.symbol, lookback)
        except Exception:
            continue
    benchmark = provider.get_benchmark_ohlcv(lookback)

    print(
        f"Simulating historical setups on {len(histories)} symbols "
        "(this can take several minutes)..."
    )
    dt_metrics = run_daytrade_backtest(histories, cfg)
    cal = build_calibration(histories, benchmark, cfg, daytrade_metrics=dt_metrics)
    save_calibration(cal, cfg)

    pos = cal["positional"]
    print(f"\nCalibration written to {cfg.calibration.file}")
    print(f"Positional setups simulated: {pos['overall'].get('n', 0)}")
    for band, st in pos["bands"].items():
        if st.get("n", 0):
            print(
                f"  score {band:<6} n={st['n']:<5} P(T1)={st['p_t1']*100:.0f}%  "
                f"P(T2)={st['p_t2']*100:.0f}%  EV={st['ev_pct']:+.2f}%"
            )
    if "daytrade" in cal:
        print("Day-trade setups:")
        for k, v in cal["daytrade"].items():
            print(
                f"  {k:<6} n={v['trades']:<5} win={v['win_rate_pct']}%  "
                f"expectancy={v['expectancy_pct']}%"
            )
    return 0


def cmd_validate_strategy(args) -> int:
    """Plan 11 step 23: strategy-agnostic walk-forward validation. Produces
    an evidence artifact (strategy_validation_<name>.json) with a pass/fail
    gate — a human still decides whether to flip `strategies.<name>.enabled`
    in config.yaml; this command only builds the evidence."""
    cfg = load_config(args.config)
    provider = _provider(cfg, refresh=args.refresh)
    # Importing these registers every strategy (STRATEGY_REGISTRY is
    # populated by import side-effect) regardless of what's been imported
    # so far in this process — otherwise even a valid name like "swing"
    # would read as unknown before anything has triggered the registration.
    from .strategies import (
        breakout,
        compounder,
        intraday,  # noqa: F401
        mean_reversion,
        momentum,
        swing,
        trend_following,
        value,
    )
    from .strategies.base import STRATEGY_REGISTRY
    from .validation import build_validation_artifact, save_validation, validation_path

    if args.name not in STRATEGY_REGISTRY:
        print(
            f"Unknown strategy '{args.name}'. Known: {', '.join(sorted(STRATEGY_REGISTRY))}"
        )
        return 1

    uni = _universe_asof(cfg, float(args.years))
    if args.symbols:
        uni = uni[uni["symbol"].isin([s.upper() for s in args.symbols])]
    lookback = int(args.years * 365) + 400

    print(f"Loading {len(uni)} histories ({args.years}y)...")
    histories = {}
    for row in uni.itertuples(index=False):
        try:
            histories[row.symbol] = provider.get_ohlcv(row.symbol, lookback)
        except Exception:
            continue
    benchmark = provider.get_benchmark_ohlcv(lookback)

    print(f"Replaying '{args.name}' point-in-time on {len(histories)} symbols...")
    artifact = build_validation_artifact(histories, benchmark, cfg, args.name)
    save_validation(artifact, cfg)

    h = artifact["holdout"]
    print(f"\nWritten to {validation_path(cfg, args.name)}")
    print(
        f"Holdout: {artifact['n_holdout_rows']} rows / {h['n_dates']} independent dates  "
        f"mean {h['mean_ret_pct']}%  t={h['t_stat']}  p={h['p_value']}  "
        f"bootstrap CI {h['bootstrap_ci_pct']}"
    )
    gate = artifact["gate"]
    print(f"GATE: {'PASSED' if gate['passed'] else 'NOT PASSED'} — {gate['reason']}")
    if gate["passed"]:
        print(
            "Evidence supports enabling this strategy — a human still must "
            f"flip `strategies.{args.name}.enabled: true` in config.yaml."
        )
    return 0


def cmd_compounders(args) -> int:
    """Plan 11 step 28: quality-durability screen for the long-term "core"
    book. Ranked list with a tranche PLAN (initial + pullback-add +
    breakout-add), no fixed price target — an honesty label distinguishes
    this from a backtested trade signal."""
    cfg = load_config(args.config)
    provider = _provider(cfg, refresh=args.refresh)
    from .strategies.compounder import screen_compounders

    print(
        "Screening for quality/durability (this fetches deep history per "
        "shortlisted candidate)..."
    )
    candidates = screen_compounders(
        provider, cfg, symbols=args.symbols, years=float(args.years)
    )
    # Full matches first, then by durability_score, so the names that clear
    # every gate surface above the flagged near-misses (which are kept and
    # shown, not dropped -- free fundamental data is too thin to hard-gate on).
    candidates.sort(key=lambda c: (bool(c.get("missed_gates")), -c["durability_score"]))
    full = sum(1 for c in candidates if not c.get("missed_gates"))

    bar = "=" * 70
    print(
        f"\n{bar}\nCompounders screen — {len(candidates)} ranked "
        f"({full} full match, {len(candidates) - full} flagged near-miss)\n"
        f"(heuristic screen, not backtested advice — see plan 11 step 28)\n{bar}"
    )
    for c in candidates:
        plan = c["trade_plan"]
        missed = c.get("missed_gates") or []
        tag = (
            "  [FULL MATCH]" if not missed else f"  [NEAR-MISS: {len(missed)} gate(s)]"
        )
        print(f"\n{c['symbol']} — {c.get('name', '')}  [{c['industry']}]{tag}")
        print(f"  Current price Rs {plan['current_price']} (as of {plan['as_of']})")
        print("  Tranche plan:")
        for t in plan["tranche_plan"]:
            level = f"Rs {t['level']}" if t["level"] is not None else "n/a"
            print(f"    - {t['label']:<24}: {level:<12} {t['note']}")
        print("  Why selected:")
        for r in c["explanation"]["why_selected"]:
            print(f"    - {r}")
        if missed:
            print("  Missed / caveats (did NOT clear these):")
            for m in missed:
                print(f"    ! {m}")
    if not candidates:
        print("No symbol reached the compounders shortlist today.")
    if args.json:
        with open(args.json, "w") as fh:
            json.dump(candidates, fh, indent=2, default=str)
        print(f"\nJSON written to {args.json}")
    return 0


def _print_microcap_table(
    label: str, results: list[dict], show_short: bool, show_long: bool
) -> None:
    """One section of `cmd_microcaps`'s output -- called once for the
    "micro" tier and once for the "small" tier (Microcap 250 members
    priced above the ceiling, relabeled by `classify_cap_tier`), never a
    single mixed table, so the two are never confused for one another."""
    print(f"\n--- {label} ({len(results)} shortlisted) ---")
    if not results:
        print("No symbol reached this shortlist today.")
        return
    header = f"{'Symbol':<12}{'Cap tier':<14}{'Stage':<7}"
    if show_short:
        header += f"{'Short':>7}"
    if show_long:
        header += f"{'Long':>7}"
    header += "  CALL            Headline"
    print(header)
    for r in results:
        cap_tier = r["cap_tier"].get("tier") or "n/a"
        stage = r["stage"]["stage"] if r["stage"] else "n/a"
        line = f"{r['symbol']:<12}{cap_tier:<14}{str(stage):<7}"
        if show_short:
            short = "n/a" if r["short_score"] is None else r["short_score"]
            line += f"{short!s:>7}"
        if show_long:
            long_ = "n/a" if r["long_score"] is None else r["long_score"]
            line += f"{long_!s:>7}"
        line += f"  {r['call']:<15} {r['call_headline']}"
        print(line)


def cmd_microcaps(args) -> int:
    """Plan 12 Phase 4: dual-horizon micro-cap screen -- its own cohort
    (the Nifty Microcap 250), NOT the main scan's Nifty Total Market
    universe (see plan 12 §0.1). `--horizon` only filters which score
    column(s) print below; the underlying result lists are never filtered.

    Two separate shortlists, printed as two separate sections: "micro"
    (market cap under `microcap.micro_cap_max_crore`) and "small" (a
    Microcap 250 member priced above that ceiling -- the index's own name
    overridden by the actual number, see `classify_cap_tier`). NSE's index
    routinely includes what most Indian taxonomies would call a small-cap;
    conflating the two into one list is exactly what this split avoids."""
    cfg = load_config(args.config)
    provider = _provider(cfg, refresh=args.refresh)
    from .microcap.engine import MICROCAP_DISCLAIMER, screen_microcaps

    print(
        "Screening micro-caps (dual-horizon lenses; separate cohort from "
        "the main scan's universe)..."
    )
    report = screen_microcaps(provider, cfg, symbols=args.symbols)

    show_short = args.horizon in ("short", "both")
    show_long = args.horizon in ("long", "both")

    bar = "=" * 70
    print(f"\n{bar}\nMicro-cap screen — as of {report['as_of']}\n{bar}")
    _print_microcap_table(
        "MICRO-CAPS (true micro by market cap)",
        report["micro"]["results"],
        show_short,
        show_long,
    )
    _print_microcap_table(
        "SMALL-CAPS (Microcap 250 members priced above the ceiling)",
        report["small"]["results"],
        show_short,
        show_long,
    )
    if report.get("excluded_other_tier_count"):
        print(
            f"\n{report['excluded_other_tier_count']} tradable symbol(s) excluded from "
            "both lists (cap tier unknown or above the small-cap ceiling)."
        )
    print(f"\n{MICROCAP_DISCLAIMER}")

    if args.json:
        with open(args.json, "w") as fh:
            json.dump(report, fh, indent=2, default=str)
        print(f"\nJSON written to {args.json}")
    return 0


def cmd_narrative_backtest(args) -> int:
    cfg = load_config(args.config)
    from .narrative.backtest import (
        build_dataset,
        edge_report,
        render_report,
        run_fit_and_gate,
        narrative_backtest_path,
    )

    # --if-stale (auto-trigger / cron): only pay for the run when the artifact is
    # missing or its config_hash no longer matches. A current artifact is an
    # instant no-op — no fetch, no replay. Reversible: same command without the flag.
    if getattr(args, "if_stale", False) and not args.report:
        if _narrative_calibration_is_current(cfg):
            print("Narrative calibration current (config_hash matches) — skipping.")
            return 0

    provider = _provider(cfg, refresh=args.refresh)

    years = (
        args.years if args.years is not None else float(cfg.narrative_backtest.years)
    )
    uni = _universe_asof(cfg, years)
    if args.symbols:
        uni = uni[uni["symbol"].isin([s.upper() for s in args.symbols])]
    lookback = int(years * 365) + 400

    print(f"Loading {len(uni)} histories ({years}y)...")
    from .data.bhavcopy_prices import get_ohlcv_or_bhavcopy

    histories = {}
    for row in uni.itertuples(index=False):
        try:
            # point-in-time universe includes since-delisted names; fall back to
            # the bhavcopy store (yfinance can't price them) instead of 404-flooding
            histories[row.symbol] = get_ohlcv_or_bhavcopy(
                provider, row.symbol, lookback
            )
        except Exception:
            continue
    benchmark = provider.get_benchmark_ohlcv(lookback)

    print(
        f"Replaying the narrative engine point-in-time on {len(histories)} symbols "
        "(this can take a while)..."
    )

    if args.report:
        rows = build_dataset(histories, benchmark, cfg)
        print(f"{len(rows)} resolved rows.")
        report = edge_report(rows, cfg)
        print()
        print(render_report(report))
        return 0

    # Fit/gate consume the non-overlapping gating dataset (sample_every_days),
    # never the dense exploratory one — see plan 11 Phase 0 step 4.
    # A `.running` marker lets the scan-time auto-trigger see a refit in flight
    # and not stampede a second one.
    # ponytail: marker-file guard, not a real lock — fine for a single-user local
    # screener; swap in paths.file_lock if this ever runs truly concurrently.
    running = narrative_backtest_path(cfg).with_suffix(".running")
    running.write_text("running", encoding="utf-8")
    try:
        rows = build_dataset(
            histories,
            benchmark,
            cfg,
            cadence_days=int(cfg.narrative_backtest.sample_every_days),
        )
        print(f"{len(rows)} resolved rows (gating cadence).")
        result = run_fit_and_gate(rows, cfg)
    finally:
        running.unlink(missing_ok=True)
    if result["written"]:
        flags = result["artifact"]["per_component_calibrated"]
        print(f"\nWritten to {cfg.narrative_backtest.file}")
        print(f"per_component_calibrated: {flags}")
    else:
        print(f"\n{result['note']}")
    return 0


def cmd_daytrade(args) -> int:
    cfg = load_config(args.config)
    if args.capital:
        cfg = load_config(
            args.config, overrides={"daytrade": {"capital": args.capital}}
        )
    provider = _provider(cfg, refresh=args.refresh)
    uni = load_constituents(bool(cfg.universe.refresh_constituents))
    if args.symbols:
        uni = uni[uni["symbol"].isin([s.upper() for s in args.symbols])]

    lookback = (
        int(cfg.data.lookback_days)
        if not args.backtest
        else int(args.years * 365) + 400
    )
    print(f"Loading {len(uni)} histories...")
    histories, meta = {}, {}
    for row in uni.itertuples(index=False):
        try:
            histories[row.symbol] = provider.get_ohlcv(row.symbol, lookback)
            meta[row.symbol] = (row.name, row.industry)
        except Exception:
            continue
    benchmark = provider.get_benchmark_ohlcv(lookback)

    if args.backtest:
        from .daytrade.backtest import run_daytrade_backtest

        print(f"Backtesting day-trade setups on {len(histories)} symbols...")
        metrics = run_daytrade_backtest(histories, cfg, start=args.start, end=args.end)
        print("\nDay-trade backtest")
        for k in [
            "trades",
            "win_rate_pct",
            "avg_gain_pct",
            "avg_loss_pct",
            "profit_factor",
            "expectancy_pct",
            "avg_holding_days",
        ]:
            print(f"  {k:<20}: {metrics[k]}")
        print("  by setup:")
        for k, v in metrics["by_setup"].items():
            print(
                f"    {k:<6} trades={v['trades']:<5} win={v['win_rate_pct']}%  "
                f"expectancy={v['expectancy_pct']}%"
            )
        if args.json:
            with open(args.json, "w") as fh:
                json.dump(metrics, fh, indent=2)
            print(f"\nFull results written to {args.json}")
        return 0

    from .daytrade.engine import scan_daytrades

    setups = scan_daytrades(histories, meta, benchmark, cfg)
    # persist for the dashboard + pick history
    try:
        from .web.state import StateStore

        StateStore(positions_file=str(cfg.ui.positions_file)).set_daytrades(setups)
        from .history import PickHistory

        PickHistory().record(setups, source="daytrade")
    except Exception:
        pass
    if not setups:
        print("\nNo qualifying day-trade setup today — no order is a valid position.")
        return 0
    cap = float(cfg.daytrade.capital)
    print(
        f"\nBracket orders for {setups[0]['trade_date']} "
        f"(capital Rs {cap:,.0f}, risk {float(cfg.daytrade.risk_per_trade_pct)}%/trade):"
    )
    for i, s in enumerate(setups, 1):
        print(f"\n{'=' * 70}\n#{i}  {s['symbol']} — {s['setup_name']}\n{'=' * 70}")
        print(f"  Signal              : {s['note']}  (quality {s['quality']})")
        print(f"  Entry ({s['entry_type']}) : Rs {s['entry']}")
        print(f"  Stop loss           : Rs {s['stop_loss']}  (-{s['risk_pct']}%)")
        print(
            f"  Target              : Rs {s['target']}  (+{s['target_pct']}%)   R:R {s['reward_risk']}"
        )
        print(
            f"  Size                : {s['qty']} shares = Rs {s['position_value']:,.0f}"
            f"  (risking Rs {s['capital_at_risk']:,.0f} = {s['capital_at_risk_pct']}% of capital)"
        )
        print(f"  If target hits      : +Rs {s['potential_profit']:,.0f}")
        print(f"  Rules               : {s['invalidation']}")
    if args.json:
        with open(args.json, "w") as fh:
            json.dump(setups, fh, indent=2)
        print(f"\nJSON written to {args.json}")
    return 0


def cmd_ui(args) -> int:
    cfg = load_config(args.config)
    from .web.app import serve

    serve(cfg)
    return 0


def cmd_monitor(args) -> int:
    cfg = load_config(args.config)
    provider = _provider(cfg, refresh=args.refresh)
    from .monitor import monitor_positions

    from pathlib import Path

    if not Path(args.positions).exists():
        print(
            f"No positions file at '{args.positions}'. Copy "
            "positions.example.yaml to positions.yaml and edit it."
        )
        return 1

    results = monitor_positions(args.positions, provider, cfg)
    if not results:
        print("Positions file is empty — nothing to monitor.")
        return 0
    for r in results:
        print(f"\n{'-' * 70}")
        if r["verdict"] == "ERROR":
            print(f"{r['symbol']:<12} ERROR   {'; '.join(r['reasons'])}")
            continue
        print(
            f"{r['symbol']:<12} {r['verdict']:<7} "
            f"P&L {r['pnl_pct']:+.2f}%   (data as of {r['as_of']})"
        )
        print(
            f"  entry Rs {r['entry_price']} on {r['entry_date']}  ->  "
            f"now Rs {r['current_price']}"
        )
        print(
            f"  stop Rs {r['stop_loss']}   target Rs {r['target']}   "
            f"held {r['sessions_held']} sessions, {r['sessions_remaining']} left"
        )
        for reason in r["reasons"]:
            print(f"  - {reason}")
    if args.json:
        with open(args.json, "w") as fh:
            json.dump(results, fh, indent=2)
        print(f"\nJSON written to {args.json}")
    return 0


def cmd_backtest(args) -> int:
    cfg = load_config(args.config)
    provider = _provider(cfg, refresh=args.refresh)
    from .backtest.engine import run_backtest

    uni = load_constituents(bool(cfg.universe.refresh_constituents))
    symbols = list(uni["symbol"]) if not args.symbols else args.symbols
    lookback = int(args.years * 365) + 400

    print(f"Loading {len(symbols)} histories ({args.years}y)...")
    histories = {}
    for sym in symbols:
        try:
            histories[sym] = provider.get_ohlcv(sym, lookback)
        except Exception:
            continue
    benchmark = provider.get_benchmark_ohlcv(lookback)
    print(f"Running backtest on {len(histories)} symbols...")
    metrics = run_backtest(histories, benchmark, cfg, start=args.start, end=args.end)

    print("\nBacktest results")
    for k in [
        "trades",
        "cagr_pct",
        "win_rate_pct",
        "avg_gain_pct",
        "avg_loss_pct",
        "max_drawdown_pct",
        "calmar",
        "ulcer_index",
        "sharpe",
        "sortino",
        "permutation_p_value",
        "significance_note",
        "profit_factor",
        "expectancy_pct",
        "expectancy_post_tax_pct",
        "total_return_post_tax_pct",
        "avg_holding_days",
    ]:
        print(f"  {k:<26}: {metrics[k]}")
    a = metrics.get("assumptions", {})
    if a:
        print(
            f"\n  Assumptions: exit_mode={a['exit_mode']} pyramid={a['pyramid']} "
            f"costs={a['cost_bps_round_trip']}bps STCG={a['stcg_tax_pct']}%"
        )
        print(f"  ⚠ {a['survivorship_warning']}")
    if args.json:
        with open(args.json, "w") as fh:
            json.dump(metrics, fh, indent=2)
        print(f"\nFull results (incl. trade log) written to {args.json}")
    return 0


def cmd_reconcile(args) -> int:
    cfg = load_config(args.config)
    from .data.reconcile import reconcile_all

    print(json.dumps(reconcile_all(cfg), indent=2, default=str))
    return 0


def _mf_provider(cfg, refresh: bool = False):
    from .data.amfi_provider import AMFIProvider

    ttl = 0.0 if refresh else float(cfg.data.cache_ttl_hours)
    return AMFIProvider(cache_dir=cfg.data.cache_dir, cache_ttl_hours=ttl)


def _print_funds_table(rows, screen, total) -> None:
    if not rows:
        print("  (no funds match these filters)")
        return
    label_key, score_key = f"{screen}_label", f"{screen}_score"
    print(
        f"\n{'#':>2}  {'Rating':<10} {'Scheme':<44} {'3m%':>6} {'1y%':>6} "
        f"{'3yCAGR':>7} {'5yCAGR':>7} {'MDD%':>6} {'Sortino':>7}"
    )
    for i, r in enumerate(rows, 1):
        print(
            f"{i:>2}  {str(r.get(label_key)):<10} {str(r['scheme_name'])[:44]:<44} "
            f"{_f(r.get('ret_3m_pct')):>6} {_f(r.get('ret_1y_pct')):>6} "
            f"{_f(r.get('cagr_3y_pct')):>7} {_f(r.get('cagr_5y_pct')):>7} "
            f"{_f(r.get('max_drawdown_pct')):>6} {_f(r.get('sortino')):>7}"
        )
    print(f"\n  {len(rows)} shown / {total} match")


def _f(v):
    return "-" if v is None else f"{v:g}"


def cmd_funds(args) -> int:
    """Mutual-fund screener mirroring the three web screens. `--screen sector`
    prints the sector leaderboard, then top funds within leading sectors."""
    cfg = load_config(args.config)
    from .mf import screen as mfs

    provider = _mf_provider(cfg, refresh=args.refresh)
    print(
        f"Evaluating Direct-Growth equity funds (screen={args.screen}, max {args.max_funds})..."
    )
    ev = mfs.evaluate_universe(
        provider, screen=args.screen, max_funds=args.max_funds, refresh=args.refresh
    )
    rows = ev["rows"]
    if ev["capped"]:
        print(
            f"  universe {ev['n_universe']} funds capped to {args.max_funds} "
            "(raise --max-funds to widen)"
        )
    print(f"  evaluated {ev['n_evaluated']} funds with NAV history")

    if args.screen == "sector":
        board = mfs.sector_leaderboard(rows, lookback=args.lookback)
        if args.outperforming_only:
            board = [b for b in board if b["rel_strength"] > 0]
        if args.accelerating_only:
            board = [b for b in board if b["accelerating"]]
        board = board[: args.top_sectors]
        print(f"\nSector leaderboard (lookback={args.lookback}):")
        print(
            f"  {'#':>2} {'Sector':<30} {'Mom%':>7} {'RelStr':>7} {'Accel':>6} {'#Funds':>6}"
        )
        for b in board:
            print(
                f"  {b['rank']:>2} {b['sector']:<30} {b['momentum']:>7g} "
                f"{b['rel_strength']:>7g} {str(b['accelerating']):>6} {b['n_funds']:>6}"
            )
        for b in board:
            in_sector = [r for r in rows if r.get("sector") == b["sector"]]
            in_sector.sort(key=lambda r: r.get("short_score") or 0, reverse=True)
            print(f"\n  Top funds in {b['sector']}:")
            _print_funds_table(in_sector[: args.top], "short", len(in_sector))
        return 0

    md = None if args.max_drawdown is None else -abs(args.max_drawdown)
    params = {
        "category": args.category,
        "fund_house": args.fund_house,
        "q": args.q,
        "min_track_record": args.min_age_years,
        "min_3m_return": args.min_3m_return,
        "min_6m_return": args.min_6m_return,
        "uptrend_only": args.uptrend_only,
        "max_volatility": args.max_volatility,
        "min_drawdown": md,
        "short_label": args.rating,
        "long_label": args.rating,
        "min_5y_cagr": args.min_5y_cagr,
        "min_3y_cagr": args.min_3y_cagr,
        "min_consistency": args.min_consistency,
        "min_sortino": args.min_sortino,
        "limit": args.top,
    }
    ranked, total = mfs.apply_filters(rows, args.screen, params)
    _print_funds_table(ranked, args.screen, total)
    if args.json:
        with open(args.json, "w") as fh:
            json.dump(ranked, fh, indent=2, default=str)
        print(f"\nJSON written to {args.json}")
    return 0


def cmd_funds_backtest(args) -> int:
    cfg = load_config(args.config)
    from .mf import backtest as mfb
    from .mf import screen as mfs

    provider = _mf_provider(cfg, refresh=args.refresh)
    uni = mfs.load_universe(provider, refresh=args.refresh, sectors_first=True)
    if args.max_funds:
        uni = uni.head(args.max_funds)
    print(f"Loading NAV histories for {len(uni)} Direct-Growth equity funds...")
    nav_by_code = mfs._fetch_navs(provider, uni["scheme_code"], refresh=args.refresh)
    sector_by_code = dict(zip(uni["scheme_code"], uni["sector"]))
    print(
        f"Point-in-time backtest on {len(nav_by_code)} funds (this replays as-of ratings)..."
    )
    art = mfb.run_backtest(nav_by_code, sector_by_code, n_boot=args.n_boot)
    path = mfb.save_backtest(art)
    print(
        f"\n{'rating':<8} {'mean_IC':>8} {'t_stat':>7} {'p_value':>8} {'n_dates':>7} "
        f"{'leakIC':>7} {'fdr_sig':>7}"
    )
    for name, r in art["ratings"].items():
        print(
            f"{name:<8} {_f(r['mean_ic']):>8} {_f(r['t_stat']):>7} {_f(r['p_value']):>8} "
            f"{r['n_dates']:>7} {_f(r['leakage_ic']):>7} {str(r['fdr_significant']):>7}"
        )
    print(f"\nWritten {path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    p = argparse.ArgumentParser(
        prog="screener", description="Deterministic momentum screener for Nifty 500"
    )
    p.add_argument("--config", default=None, help="path to config.yaml")
    p.add_argument(
        "--refresh",
        action="store_true",
        help="ignore cached data and re-download everything",
    )
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("scan", help="scan universe, print top picks")
    s.add_argument("--symbols", nargs="*", help="restrict to these symbols")
    s.add_argument("--json", help="write results to JSON file")
    s.add_argument("--show-rejections", action="store_true")
    s.add_argument("--regime", help="override the automatically detected market regime")
    s.set_defaults(func=cmd_scan)

    sg = sub.add_parser(
        "stage", help="stage analysis (Weinstein): picks grouped by chart stage 1-4"
    )
    sg.add_argument("--symbols", nargs="*", help="restrict to these symbols")
    sg.add_argument(
        "--regime", help="override the automatically detected market regime"
    )
    sg.add_argument("--top", type=int, default=10, help="max symbols printed per stage")
    sg.set_defaults(func=cmd_stage)

    ng = sub.add_parser(
        "narrative",
        help="market narrative engine: multi-timeframe technical story per symbol",
    )
    ng.add_argument("--symbols", nargs="*", help="restrict to these symbols")
    ng.add_argument(
        "--regime", help="override the automatically detected market regime"
    )
    ng.set_defaults(func=cmd_narrative)

    a = sub.add_parser("analyze", help="deep dive on one symbol (no gates)")
    a.add_argument("symbol")
    a.set_defaults(func=cmd_analyze)

    hi = sub.add_parser("history", help="past picks and their outcomes")
    hi.add_argument(
        "--update",
        action="store_true",
        help="re-evaluate outcomes against fresh prices",
    )
    hi.add_argument(
        "--verbose", action="store_true", help="show original reasoning per pick"
    )
    hi.set_defaults(func=cmd_history)

    rc = sub.add_parser("reco", help="Recommendation Analyzer (external tips)")
    rc.add_argument(
        "action",
        choices=[
            "import",
            "preview",
            "add",
            "remove",
            "list",
            "analyze",
            "analytics",
            "map",
            "mappings",
        ],
    )
    rc.add_argument(
        "file", nargs="?", help="file path or Google Sheets URL for import/preview"
    )
    rc.add_argument(
        "--reset",
        action="store_true",
        help="with 'mappings': clear all learned mappings",
    )
    rc.add_argument("--service", help="service name (metadata only)")
    rc.add_argument("--symbol")
    rc.add_argument("--stock")
    rc.add_argument("--date", help="YYYY-MM-DD")
    rc.add_argument("--type", default="buy", help="buy|accumulate|hold|swing|long term")
    rc.add_argument("--entry", type=float)
    rc.add_argument("--target", type=float, default=None)
    rc.add_argument("--stop", type=float, default=None)
    rc.add_argument("--notes")
    rc.add_argument("--id", help="recommendation id for 'remove'")
    rc.add_argument("--json", help="write analysis report to JSON")
    rc.set_defaults(func=cmd_reco)

    tq = sub.add_parser("tqs", help="Trade Quality Score administration")
    tq.add_argument("action", choices=["status", "recalibrate", "rollback"])
    tq.set_defaults(func=cmd_tqs)

    pl = sub.add_parser(
        "platform", help="run all strategies through the quant platform"
    )
    pl.add_argument("--symbols", nargs="*")
    pl.add_argument("--json", help="write full report to JSON")
    pl.add_argument(
        "--regime", help="override the automatically detected market regime"
    )
    pl.set_defaults(func=cmd_platform)

    st = sub.add_parser("strategies", help="list strategies and their availability")
    st.set_defaults(func=cmd_strategies)

    cal = sub.add_parser(
        "calibrate", help="build historical success-rate/EV statistics"
    )
    cal.add_argument("--years", type=float, default=5)
    cal.add_argument("--symbols", nargs="*")
    cal.set_defaults(func=cmd_calibrate)

    vs = sub.add_parser(
        "validate-strategy",
        help="strategy-agnostic walk-forward validation (plan 11 step 23); "
        "writes an evidence artifact, does not enable the strategy",
    )
    vs.add_argument("name", help="strategy name, e.g. swing")
    vs.add_argument("--years", type=float, default=5)
    vs.add_argument("--symbols", nargs="*")
    vs.set_defaults(func=cmd_validate_strategy)

    cp = sub.add_parser(
        "compounders",
        help="quality-durability screen for the long-term core book (plan 11 step 28)",
    )
    cp.add_argument("--years", type=float, default=5)
    cp.add_argument("--symbols", nargs="*")
    cp.add_argument("--json", help="write results to JSON file")
    cp.set_defaults(func=cmd_compounders)

    mcp = sub.add_parser(
        "microcaps",
        help="dual-horizon micro-cap screen -- separate cohort from the "
        "main scan universe (plan 12)",
    )
    mcp.add_argument("--symbols", nargs="*")
    mcp.add_argument("--json", help="write results to JSON file")
    mcp.add_argument(
        "--horizon",
        choices=["short", "long", "both"],
        default="both",
        help="which score column(s) to print -- never filters `results` itself",
    )
    mcp.set_defaults(func=cmd_microcaps)

    nb = sub.add_parser(
        "narrative-backtest",
        help="point-in-time replay backtest of the Stage + Wave narrative engine (plan 10)",
    )
    nb.add_argument(
        "--years",
        type=float,
        default=None,
        help="history depth in years (default: config narrative_backtest.years)",
    )
    nb.add_argument("--symbols", nargs="*")
    nb.add_argument(
        "--report",
        action="store_true",
        help="read-only edge report over all 9 families; writes nothing",
    )
    nb.add_argument(
        "--if-stale",
        action="store_true",
        help="run only if the artifact is missing or its config_hash is stale; else no-op (auto-trigger/cron)",
    )
    nb.set_defaults(func=cmd_narrative_backtest)

    dt = sub.add_parser("daytrade", help="next-day bracket orders (2-5%% targets)")
    dt.add_argument("--symbols", nargs="*")
    dt.add_argument("--capital", type=float, help="override trading capital")
    dt.add_argument("--json", help="write setups to JSON")
    dt.add_argument("--backtest", action="store_true")
    dt.add_argument("--years", type=float, default=3)
    dt.add_argument("--start", default=None)
    dt.add_argument("--end", default=None)
    dt.set_defaults(func=cmd_daytrade)

    u = sub.add_parser("ui", help="launch web dashboard with auto-monitoring")
    u.set_defaults(func=cmd_ui)

    m = sub.add_parser("monitor", help="re-evaluate your open positions")
    m.add_argument(
        "--positions",
        default="positions.yaml",
        help="YAML file of open positions (default positions.yaml)",
    )
    m.add_argument("--json", help="write results to JSON file")
    m.set_defaults(func=cmd_monitor)

    b = sub.add_parser("backtest", help="historical simulation")
    b.add_argument("--years", type=float, default=5)
    b.add_argument("--start", default=None)
    b.add_argument("--end", default=None)
    b.add_argument("--symbols", nargs="*")
    b.add_argument("--json", help="write metrics + trade log to JSON")
    b.set_defaults(func=cmd_backtest)

    rec = sub.add_parser(
        "reconcile", help="forward-fill the bhavcopy + universe history stores"
    )
    rec.set_defaults(func=cmd_reconcile)

    fn = sub.add_parser(
        "funds", help="mutual-fund screener (short/long/sector screens)"
    )
    fn.add_argument("--screen", choices=["short", "long", "sector"], default="long")
    fn.add_argument("--category", nargs="*", help="AMFI category filter")
    fn.add_argument("--fund-house", nargs="*", dest="fund_house")
    fn.add_argument(
        "--rating", nargs="*", help="rating-bucket filter (screen's rating)"
    )
    fn.add_argument("--q", default=None, help="search scheme name")
    fn.add_argument("--min-age-years", type=float, default=None, dest="min_age_years")
    fn.add_argument("--min-3m-return", type=float, default=None, dest="min_3m_return")
    fn.add_argument("--min-6m-return", type=float, default=None, dest="min_6m_return")
    fn.add_argument("--min-3y-cagr", type=float, default=None, dest="min_3y_cagr")
    fn.add_argument("--min-5y-cagr", type=float, default=None, dest="min_5y_cagr")
    fn.add_argument(
        "--min-consistency", type=float, default=None, dest="min_consistency"
    )
    fn.add_argument("--min-sortino", type=float, default=None, dest="min_sortino")
    fn.add_argument(
        "--max-drawdown",
        type=float,
        default=None,
        dest="max_drawdown",
        help="worst allowed drawdown, e.g. 40 for -40%%",
    )
    fn.add_argument("--max-volatility", type=float, default=None, dest="max_volatility")
    fn.add_argument("--uptrend-only", action="store_true", dest="uptrend_only")
    fn.add_argument(
        "--lookback",
        choices=["1m", "3m", "6m"],
        default="3m",
        help="sector-screen momentum lookback",
    )
    fn.add_argument("--top-sectors", type=int, default=5, dest="top_sectors")
    fn.add_argument(
        "--outperforming-only", action="store_true", dest="outperforming_only"
    )
    fn.add_argument(
        "--accelerating-only", action="store_true", dest="accelerating_only"
    )
    fn.add_argument("--top", type=int, default=20)
    fn.add_argument(
        "--max-funds",
        type=int,
        default=250,
        dest="max_funds",
        help="cap universe size for responsiveness",
    )
    fn.add_argument("--refresh", action="store_true")
    fn.add_argument("--json", help="write ranked list to JSON")
    fn.set_defaults(func=cmd_funds)

    fb = sub.add_parser(
        "funds-backtest", help="validate the 3 fund ratings vs forward NAV return"
    )
    fb.add_argument("--max-funds", type=int, default=250, dest="max_funds")
    fb.add_argument("--n-boot", type=int, default=500, dest="n_boot")
    fb.add_argument("--refresh", action="store_true")
    fb.set_defaults(func=cmd_funds_backtest)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
