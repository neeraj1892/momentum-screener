"""Reporting layer: render a platform report as text (CLI) or keep as JSON.

Every score is traced to factor contributions (component x weight) so a
reader can reconstruct exactly why a candidate scored what it did.
"""
from __future__ import annotations


def render_text(report: dict) -> str:
    L: list[str] = []
    w = L.append

    reg = report["regime"]
    w("=" * 74)
    w(f"MARKET REGIME: {reg['label']}")
    w("=" * 74)
    for note in reg["notes"]:
        w(f"  - {note}")

    prov = report["providers"]
    w(f"\nData: primary={prov['primary']}  active={', '.join(prov['active'])}")
    w(f"Capabilities: {', '.join(prov['capabilities'])}")
    if prov["implementation_pending"]:
        w(f"Enabled but pending implementation: "
          f"{', '.join(prov['implementation_pending'])}")
    w(f"Universe: {report['universe_size']}  scanned: {report['scanned']}  "
      f"data/tradability exclusions: {len(report['errors'])}")

    w("\nSTRATEGIES")
    for name, s in report["strategies"].items():
        if s["active"]:
            n = len(s.get("picks", []))
            w(f"  [ACTIVE]   {s['label']:<42} {n} pick(s)")
        else:
            w(f"  [inactive] {s['label']:<42} {s['reason']}")

    for name, s in report["strategies"].items():
        for c in s.get("picks", []):
            w("")
            w("-" * 74)
            w(f"{c['symbol']} — {c.get('name', '')}   [{s['label']}]")
            w("-" * 74)
            w(f"  Score {c['score']['total']}/100 ({c['score'].get('grade', '')})"
              f"   horizon {c['horizon']}")
            contrib = c["score"]["factor_contributions"]
            weights = c["score"]["weights"]
            parts = [f"{k.replace('_', ' ')} {v:.1f}/{weights.get(k, 0) * 100:.0f}"
                     for k, v in contrib.items()]
            w("  Factor contributions: " + "  ".join(parts))
            rm = c["risk_metrics"]
            w(f"  Volatility: ATR {rm['atr_pct']}%  beta {rm['beta']}  "
              f"ann.vol {rm['volatility_ann_pct']}%  ADTV Rs {rm['adtv_crore']} Cr")
            p = c["trade_plan"]
            entry = p.get("entry", p.get("current_price"))
            w(f"  Plan: entry Rs {entry} ({p.get('entry_type', 'at market')})  "
              f"stop Rs {p['stop_loss']} (-{p['risk_pct']}%)  "
              f"T1 Rs {p['target_1']}  T2 Rs {p['target_2']}  "
              f"R:R {p['reward_risk']}")
            if "sizing" in c:
                sz = c["sizing"]
                w(f"  Size: {sz['qty']} shares = Rs {sz['position_value']:,.0f} "
                  f"(risking Rs {sz['capital_at_risk']:,.0f} = "
                  f"{sz['capital_at_risk_pct']}% of capital)")
            ev = c.get("evidence")
            if ev and ev.get("calibrated"):
                w(f"  Evidence ({ev['note']}): P(T1) {ev['p_t1_pct']}%  "
                  f"P(T2) {ev['p_t2_pct']}%  EV {ev['ev_pct']:+.2f}%")
            for r in c["explanation"]["why_selected"][:3]:
                w(f"  + {r}")
            for r in c["explanation"]["possible_risks"][:2]:
                w(f"  ! {r}")

    pf = report["portfolio"]
    w("")
    w("=" * 74)
    w("PORTFOLIO (after risk engine)")
    w("=" * 74)
    cb = pf.get("circuit_breaker", {})
    if cb.get("active"):
        w(f"  ⚠ CIRCUIT BREAKER ACTIVE — {cb['reason']}; risk per position "
          f"scaled to {cb['multiplier']:.0%}")
    t = pf["totals"]
    w(f"  Positions: {len(pf['positions'])}   deployed Rs "
      f"{t['deployed_value']:,.0f} ({t['deployed_pct']}%)   "
      f"total at risk Rs {t['capital_at_risk']:,.0f} "
      f"({t['capital_at_risk_pct']}%)")
    for p in pf["positions"]:
        sz = p["sizing"]
        w(f"  {p['symbol']:<12} {p['strategy']:<16} score "
          f"{p['score']['total']:<6} {sz['qty']} sh  "
          f"Rs {sz['position_value']:,.0f}")
    for x in pf["excluded"]:
        w(f"  excluded: {x['symbol']} — {x['reason']}")
    for f in pf["correlation_flags"]:
        w(f"  ⚠ correlation {f['pair'][0]}/{f['pair'][1]} = {f['correlation']}: "
          f"{f['note']}")
    return "\n".join(L)
