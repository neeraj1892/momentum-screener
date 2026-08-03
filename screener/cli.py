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


def _provider(cfg, refresh: bool = False):
    # refresh=True sets TTL to 0 so every cached file is considered stale
    # and re-downloaded (fresh files still overwrite the cache for next run).
    ttl = 0.0 if refresh else float(cfg.data.cache_ttl_hours)
    return YFinanceProvider(
        cache_dir=cfg.data.cache_dir,
        cache_ttl_hours=ttl,
        benchmark=cfg.universe.benchmark,
    )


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


def cmd_scan(args) -> int:
    cfg = load_config(args.config)
    provider = _provider(cfg, refresh=args.refresh)
    result = run_scan(provider, cfg, symbols=args.symbols, regime_override=args.regime)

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
    print(
        f"\nScanned universe; {len(result.candidates)} candidates passed all "
        f"gates, {len(result.rejected)} rejected, {len(result.errors)} data errors."
    )
    picks = result.top_picks(int(cfg.scoring.top_n))
    # persist for the web dashboard + permanent pick history
    try:
        from .web.state import StateStore

        StateStore(positions_file=str(cfg.ui.positions_file)).set_picks(
            [{k: v for k, v in c.items() if k != "snapshot"} for c in picks],
            regime=result.regime,
        )
        from .history import PickHistory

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
    result = run_scan(provider, cfg, symbols=args.symbols, regime_override=args.regime)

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
    result = run_scan(provider, cfg, symbols=args.symbols, regime_override=args.regime)

    for symbol, n in result.narrative_index.items():
        print(f"\n{'=' * 70}\n{symbol} — {n['rating']}\n{'=' * 70}")
        print(f"Current price: Rs {n['current_price']} (as of {n['as_of']})")
        # Decision block first (heuristic qualifier driven by action_calibrated).
        qualifier = (
            "" if n.get("action_calibrated") else "  (heuristic · not backtested)"
        )
        health = (n.get("stage_health") or {}).get("stage_health", "n/a")
        conf_pct = round((n.get("wave_confidence") or 0) * 100)
        print(
            f"ACTION: {n.get('action', 'Wait')}{qualifier}   "
            f"[Long-term {n.get('trend_long')} / Intermediate {n.get('trend_intermediate')} "
            f"/ Short-term {n.get('trend_short')}]"
        )
        print(f"{n['rating']} | Stage Health {health} | Confidence {conf_pct}%")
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

        df = provider.get_ohlcv(args.symbol.upper(), int(cfg.data.lookback_days))
        vetoes = risk_vetoes(df, res["snapshot"], cfg)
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

    uni = load_constituents(bool(cfg.universe.refresh_constituents))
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

    dt = sub.add_parser("daytrade", help="next-day bracket orders (2-5% targets)")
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

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
