"""Calibration engine: empirical setup statistics and expected value.

`screener calibrate` replays the momentum screen over history: every
sampled session where a stock passed all gates becomes a simulated trade
using that day's actual trade plan (T1/T2/stop). Walking forward bar by
bar (stop checked before target inside a bar — pessimistic) yields
empirical probabilities:

    P(T1), P(T2), P(stop), average win, average loss

bucketed by composite score band, plus per-setup stats for the day-trade
module. Results are stored in calibration.json; scans then attach an
evidence block to every pick:

    Probability(T1): 82% | Probability(T2): 61%
    E[win] +5.2% | E[loss] -2.8% | EV +3.1%  (n=142 similar setups)

EV = P(win) * avg_win + (1 - P(win)) * avg_loss — positive EV means the
setup made money on average historically. No calibration file -> picks are
labelled "not calibrated" rather than showing invented numbers.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path

import pandas as pd

from .config import Config
from .filters.risk import risk_vetoes
from .filters.trend import ema_alignment
from .indicators.engine import compute_snapshot
from .scoring.recommender import build_trade_plan
from .scoring.scorer import composite_score

log = logging.getLogger(__name__)

BANDS = [(80, "80+"), (70, "70-79"), (60, "60-69"), (0, "<60")]


def score_band(total: float) -> str:
    for floor, name in BANDS:
        if total >= floor:
            return name
    return "<60"


# ---------------------------------------------------------------------------
# Simulation
# ---------------------------------------------------------------------------

def simulate_positional(histories: dict[str, pd.DataFrame],
                        benchmark: pd.DataFrame, cfg: Config) -> list[dict]:
    """Replay the momentum gates over history; one record per simulated trade."""
    step = int(cfg.calibration.sample_every_days)
    horizon = int(cfg.targets.holding_days_max)
    records: list[dict] = []

    for sym in sorted(histories):
        df = histories[sym]
        n = len(df)
        for i in range(260, n - horizon - 1, step):
            window = df.iloc[:i + 1]
            bench_window = benchmark.loc[:window.index[-1]]
            try:
                snap = compute_snapshot(window, bench_window, cfg)
                aligned, _ = ema_alignment(snap)
                if not aligned or risk_vetoes(window, snap, cfg):
                    continue
                plan = build_trade_plan(window, snap, cfg)
                if plan["reward_risk"] < float(cfg.risk.min_rr_ratio):
                    continue
                score = composite_score(window, snap, {}, "", cfg)
            except Exception:
                continue

            # Fill at next session's open (matches shipped plans; W2).
            entry = float(df.iloc[i + 1]["open"])
            t1, t2, stop = plan["target_1"], plan["target_2"], plan["stop_loss"]
            hit_t1 = hit_t2 = stopped = False
            exit_ret = None
            for j in range(i + 1, min(i + 1 + horizon, n)):
                bar = df.iloc[j]
                if not hit_t1 and float(bar["low"]) <= stop:
                    stopped = True
                    exit_ret = (min(stop, float(bar["open"])) / entry - 1) * 100
                    break
                if float(bar["high"]) >= t1:
                    hit_t1 = True
                if float(bar["high"]) >= t2:
                    hit_t2 = True
                    exit_ret = (max(t2, float(bar["open"])) / entry - 1) * 100
                    break
                if hit_t1 and float(bar["low"]) <= stop:
                    # stopped after banking T1 zone: exit at stop
                    exit_ret = (stop / entry - 1) * 100
                    stopped = True
                    break
            if exit_ret is None:
                j = min(i + horizon, n - 1)
                exit_ret = (float(df.iloc[j]["close"]) / entry - 1) * 100

            records.append({
                "symbol": sym,
                "date": str(window.index[-1].date()),
                "band": score_band(score["total"]),
                "hit_t1": hit_t1,
                "hit_t2": hit_t2,
                "stopped": stopped,
                "ret_pct": round(exit_ret, 3),
            })
    return records


# ---------------------------------------------------------------------------
# Aggregation
# ---------------------------------------------------------------------------

def aggregate(records: list[dict]) -> dict:
    def stats(recs: list[dict]) -> dict:
        n = len(recs)
        if n == 0:
            return {"n": 0}
        wins = [r["ret_pct"] for r in recs if r["ret_pct"] > 0]
        losses = [r["ret_pct"] for r in recs if r["ret_pct"] <= 0]
        p_win = len(wins) / n
        avg_win = sum(wins) / len(wins) if wins else 0.0
        avg_loss = sum(losses) / len(losses) if losses else 0.0
        return {
            "n": n,
            "p_t1": round(sum(r["hit_t1"] for r in recs) / n, 4),
            "p_t2": round(sum(r["hit_t2"] for r in recs) / n, 4),
            "p_stop": round(sum(r["stopped"] for r in recs) / n, 4),
            "p_win": round(p_win, 4),
            "avg_win_pct": round(avg_win, 3),
            "avg_loss_pct": round(avg_loss, 3),
            "ev_pct": round(p_win * avg_win + (1 - p_win) * avg_loss, 3),
        }

    out = {"overall": stats(records), "bands": {}}
    for _, band in BANDS:
        out["bands"][band] = stats([r for r in records if r["band"] == band])
    return out


def build_calibration(histories: dict[str, pd.DataFrame],
                      benchmark: pd.DataFrame, cfg: Config,
                      daytrade_metrics: dict | None = None) -> dict:
    from .core.utils import config_fingerprint
    records = simulate_positional(histories, benchmark, cfg)
    cal = {
        "generated": datetime.now().isoformat(timespec="seconds"),
        "config_hash": config_fingerprint(cfg),
        "entry_fill": "next session open after signal close",
        "symbols": len(histories),
        # simulate_positional always scores with fund={} (point-in-time
        # fundamentals aren't fetchable from free sources) — bands are on
        # the fundamentals-unavailable scale; attach_evidence refuses to
        # compare a live, fundamentals-available pick against them.
        "fundamentals_available": False,
        "positional": aggregate(records),
    }
    if daytrade_metrics and "by_setup" in daytrade_metrics:
        cal["daytrade"] = daytrade_metrics["by_setup"]
    return cal


# ---------------------------------------------------------------------------
# Persistence + evidence attachment
# ---------------------------------------------------------------------------

def calibration_path(cfg: Config) -> Path:
    from .paths import resolve
    return resolve(str(cfg.calibration.file))


def save_calibration(cal: dict, cfg: Config) -> None:
    calibration_path(cfg).write_text(json.dumps(cal, indent=2))


def load_calibration(cfg: Config) -> dict | None:
    p = calibration_path(cfg)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text())
    except Exception:
        return None


def attach_evidence(pick: dict, calibration: dict | None, cfg: Config) -> None:
    """Add pick['evidence'] with empirical probabilities and EV."""
    if not calibration or "positional" not in calibration:
        pick["evidence"] = {"calibrated": False,
                            "note": "run `screener calibrate` to attach "
                                    "historical success rates and EV"}
        return
    live_fund_available = pick["score"].get("fundamentals_available")
    cal_fund_available = calibration.get("fundamentals_available")
    if (
        live_fund_available is not None
        and cal_fund_available is not None
        and live_fund_available != cal_fund_available
    ):
        pick["evidence"] = {
            "calibrated": False,
            "note": (
                "calibration was built with a different component set "
                f"(fundamentals_available={cal_fund_available}) than this "
                f"pick's score (fundamentals_available={live_fund_available}) "
                "— scores aren't on the same scale, re-run `screener calibrate`"
            ),
        }
        return
    pos = calibration["positional"]
    band = score_band(pick["score"]["total"])
    st = pos["bands"].get(band, {"n": 0})
    used_band = band
    if st.get("n", 0) < int(cfg.calibration.min_sample):
        st = pos["overall"]
        used_band = "overall"
    if st.get("n", 0) == 0:
        pick["evidence"] = {"calibrated": False,
                            "note": "calibration exists but contains no "
                                    "comparable historical setups"}
        return
    from .core.utils import wilson_interval
    t1_lo, t1_hi = wilson_interval(st["p_t1"], st["n"])
    win_lo, win_hi = wilson_interval(st["p_win"], st["n"])
    pick["evidence"] = {
        "calibrated": True,
        "band": used_band,
        "n": st["n"],
        "n_note": "overlapping simulation windows — effective sample is smaller",
        "p_t1_ci_pct": [round(t1_lo * 100, 1), round(t1_hi * 100, 1)],
        "p_win_ci_pct": [round(win_lo * 100, 1), round(win_hi * 100, 1)],
        "p_t1_pct": round(st["p_t1"] * 100, 1),
        "p_t2_pct": round(st["p_t2"] * 100, 1),
        "p_stop_pct": round(st["p_stop"] * 100, 1),
        "p_win_pct": round(st["p_win"] * 100, 1),
        "avg_win_pct": st["avg_win_pct"],
        "avg_loss_pct": st["avg_loss_pct"],
        "ev_pct": st["ev_pct"],
        "note": f"from {st['n']} historical setups in score band {used_band}",
    }
