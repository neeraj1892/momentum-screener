"""Event-driven backtesting engine.

Walks forward day by day over pre-loaded price histories, re-ranking on a
fixed cadence with the same deterministic scoring gates as the live scan
(technical components only — point-in-time fundamentals are not available
from free sources, so fundamental weight is redistributed pro-rata).

Exits: stop loss, target, or max holding period — whichever comes first,
evaluated on daily closes (gap-through handled at the traded price).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from ..config import Config
from ..filters.risk import risk_vetoes
from ..filters.trend import ema_alignment
from ..indicators.engine import compute_snapshot
from ..scoring.scorer import composite_score


@dataclass
class Trade:
    symbol: str
    entry_date: pd.Timestamp
    entry: float
    exit_date: pd.Timestamp | None = None
    exit: float | None = None
    reason: str = ""

    @property
    def ret_pct(self) -> float:
        blended = getattr(self, "blended_ret", None)
        if blended is not None:
            return blended
        return (self.exit / self.entry - 1) * 100 if self.exit else 0.0

    @property
    def holding_days(self) -> int:
        return (
            int((self.exit_date - self.entry_date).days)
            if self.exit_date is not None
            else 0
        )


def run_backtest(
    histories: dict[str, pd.DataFrame],
    benchmark: pd.DataFrame,
    cfg: Config,
    start: str | None = None,
    end: str | None = None,
) -> dict:
    """Backtest over dict of symbol -> full OHLCV history."""
    bt = cfg.backtest
    positions: dict[str, Trade] = {}
    closed: list[Trade] = []
    equity = [1.0]
    cost = float(bt.cost_bps) / 1e4

    # Regime gate: momentum entries only while benchmark is above its 200 EMA.
    from ..indicators.engine import ema as _ema

    regime_ok = (
        (benchmark["close"] > _ema(benchmark["close"], 200))
        if bool(getattr(cfg, "regime", None) and cfg.regime.enabled)
        else pd.Series(True, index=benchmark.index)
    )

    exit_mode = str(bt.get("exit_mode", "fixed") or "fixed")
    trail_mult = float(bt.get("trail_atr_mult", 2.5) or 2.5)
    pyramid = bool(bt.get("pyramid", False))
    atr_map = {}
    if exit_mode == "trail":
        from ..indicators.engine import atr as _atr_fn

        atr_map = {sym: _atr_fn(df, 14) for sym, df in histories.items()}

    all_dates = benchmark.index
    if start:
        all_dates = all_dates[all_dates >= pd.Timestamp(start)]
    if end:
        all_dates = all_dates[all_dates <= pd.Timestamp(end)]
    # Need warm-up history for indicators.
    all_dates = all_dates[260:] if len(all_dates) > 260 and not start else all_dates

    day_count = 0
    for today in all_dates:
        # Snapshot of positions actually held coming INTO today, before any
        # exit/entry mutation below — the one ledger the equity curve marks
        # against. This fixes two bugs: (1) a position exited today used to
        # be deleted before the mark-equity loop ran, so the exit day's P&L
        # (often the worst day, e.g. a stop-out) never entered the equity
        # series; (2) a position entered today (added below, for fill
        # tomorrow) used to be marked today too, a day before it existed.
        open_before = set(positions)
        exited_today: dict[str, float] = {}  # sym -> today's net realized return leg

        # ---- manage open positions -------------------------------------
        for sym in list(positions):
            df = histories[sym]
            if today not in df.index:
                continue
            trade = positions[sym]
            row = df.loc[today]
            days_held = (today - trade.entry_date).days
            exit_price, reason = None, ""

            if exit_mode == "trail":
                # Let winners run: highest close minus a fixed ATR multiple.
                hw = max(getattr(trade, "high_water", trade.entry), float(row["close"]))
                trade.high_water = hw
                entry_atr = getattr(trade, "entry_atr", 0.0)
                base_stop = trade.entry * (1 - float(bt.stop_pct) / 100)
                # Optional pyramid: add 0.5x at +1R, stop to breakeven.
                if (
                    pyramid
                    and not getattr(trade, "pyramided", False)
                    and float(row["close"])
                    >= trade.entry * (1 + float(bt.stop_pct) / 100)
                ):
                    trade.pyramided = True
                    trade.add_entry = float(row["close"]) * (1 + cost)
                    trade.floor_stop = trade.entry  # breakeven floor
                stop_level = max(
                    base_stop,
                    hw - trail_mult * entry_atr,
                    getattr(trade, "floor_stop", 0.0),
                )
                if row["low"] <= stop_level:
                    exit_price = min(stop_level, row["open"])
                    reason = "trail_stop"
                elif days_held >= 2 * int(bt.max_holding_days):
                    exit_price, reason = row["close"], "time"
            else:
                stop = trade.entry * (1 - float(bt.stop_pct) / 100)
                target = trade.entry * (1 + float(bt.target_pct) / 100)
                if row["low"] <= stop:
                    exit_price = min(stop, row["open"])  # gap-through fills worse
                    reason = "stop"
                elif row["high"] >= target:
                    exit_price = max(target, row["open"])
                    reason = "target"
                elif days_held >= int(bt.max_holding_days):
                    exit_price, reason = row["close"], "time"

            if exit_price is not None:
                net_exit = exit_price * (1 - cost)
                trade.exit_date, trade.exit, trade.reason = today, net_exit, reason
                if getattr(trade, "pyramided", False):
                    # blended return across 1.0x initial + 0.5x add-on
                    r1 = net_exit / trade.entry - 1
                    r2 = net_exit / trade.add_entry - 1
                    trade.blended_ret = round((r1 + 0.5 * r2) / 1.5 * 100, 4)
                closed.append(trade)
                # Book today's leg into the equity curve net of cost, against
                # yesterday's close (or the entry price if entered today).
                idx = df.index.get_loc(today)
                prev_close = float(df["close"].iloc[idx - 1]) if idx > 0 else trade.entry
                exited_today[sym] = net_exit / prev_close - 1
                del positions[sym]

        # ---- periodic re-scan for new entries ---------------------------
        if (
            day_count % int(bt.rebalance_every_days) == 0
            and len(positions) < int(bt.positions)
            and bool(regime_ok.get(today, True))
        ):
            bench_slice = benchmark.loc[:today]
            candidates = []
            for sym, df in histories.items():
                if sym in positions:
                    continue
                window = df.loc[:today]
                if len(window) < 260 or today not in df.index:
                    continue
                try:
                    snap = compute_snapshot(window, bench_slice, cfg)
                    aligned, _ = ema_alignment(snap)
                    if not aligned or risk_vetoes(window, snap, cfg):
                        continue
                    candidates.append((sym, window, snap))
                except Exception:
                    continue

            # IBD-style RS percentile ranking against this rebalance's own
            # candidate batch (mirrors pipeline.py's live-scan gating) —
            # falls back to the fixed clamp curve below the same threshold.
            min_universe = (
                int(cfg.scoring.get("min_universe_for_percentile_rank", 30))
                if cfg.get("scoring")
                else 30
            )
            universe_rs_values = None
            if len(candidates) >= min_universe:
                rs_periods = list(cfg.momentum.rs_periods)
                universe_rs_values = {p: [] for p in rs_periods}
                for _, _, snap in candidates:
                    for p in rs_periods:
                        rs = snap.get(f"rs_{p}d")
                        if rs is not None and rs == rs:
                            universe_rs_values[p].append(rs)

            scores = []
            for sym, window, snap in candidates:
                try:
                    score = composite_score(
                        window, snap, {}, "", cfg, universe_rs_values=universe_rs_values
                    )
                    scores.append((score["total"], sym))
                except Exception:
                    continue
            scores.sort(key=lambda x: (-x[0], x[1]))
            for _, sym in scores[: int(bt.positions) - len(positions)]:
                # HONESTY RULE (design review W2): signals form on today's
                # close; fills happen at the NEXT session's open, matching
                # the plans the system actually ships.
                df_sym = histories[sym]
                idx = df_sym.index.get_loc(today)
                if idx + 1 >= len(df_sym):
                    continue  # no next session to fill in
                entry_date = df_sym.index[idx + 1]
                entry = float(df_sym.iloc[idx + 1]["open"]) * (1 + cost)
                trade = Trade(sym, entry_date, entry)
                if exit_mode == "trail":
                    atr_s = atr_map[sym]
                    trade.entry_atr = (
                        float(atr_s.loc[:today].iloc[-1])
                        if len(atr_s.loc[:today])
                        else 0.0
                    )
                positions[sym] = trade

        # ---- mark equity -------------------------------------------------
        # Ledger = positions held coming into today (open_before): exited
        # ones book their net realized leg, still-open ones mark to market.
        # A position entered today (added above, fill tomorrow) is excluded
        # -- it wasn't held today and enters open_before tomorrow instead.
        daily_ret = 0.0
        n = max(len(open_before), 1)
        for sym in open_before:
            if sym in exited_today:
                daily_ret += exited_today[sym]
            elif sym in positions:
                df = histories[sym]
                if today in df.index:
                    idx = df.index.get_loc(today)
                    if idx > 0:
                        daily_ret += df["close"].iloc[idx] / df["close"].iloc[idx - 1] - 1
        equity.append(equity[-1] * (1 + daily_ret / n))
        day_count += 1

    metrics = compute_metrics(
        closed,
        pd.Series(equity[1:], index=all_dates[: len(equity) - 1]),
        stcg_tax_pct=float(bt.get("stcg_tax_pct", 0.0) or 0.0),
    )
    from ..core.utils import config_fingerprint

    metrics["assumptions"] = {
        "config_hash": config_fingerprint(cfg),
        "entry_fill": "next session open after signal close",
        "exit_mode": exit_mode,
        "pyramid": pyramid,
        "cost_bps_round_trip": float(bt.cost_bps),
        "stcg_tax_pct": float(bt.get("stcg_tax_pct", 0.0) or 0.0),
        "survivorship_warning": (
            "history simulated on the CURRENT constituent list — delisted and "
            "demoted stocks are absent, so results are likely flattered. Add "
            "dated lists under data/universe_history/ for point-in-time "
            "universes."
        ),
    }
    return metrics


def permutation_test(rets: np.ndarray, n_trials: int = 2000, seed: int = 42) -> dict:
    """Is the mean trade return distinguishable from random long/short luck?
    Null hypothesis: each trade's return could just as easily have been a
    win or a loss of the same magnitude — no real directional edge. Flips
    the sign of each trade's return at random many times and asks how often
    that produces a mean return at least as good as what we actually saw.
    """
    if len(rets) < 2:
        return {
            "p_value": None,
            "observed_mean_pct": None,
            "n_trials": n_trials,
            "note": "too few trades for a meaningful test",
        }
    observed_mean = float(rets.mean())
    rng = np.random.default_rng(seed)
    signs = rng.choice([-1, 1], size=(n_trials, len(rets)))
    perm_means = (signs * rets).mean(axis=1)
    p_value = float((perm_means >= observed_mean).mean())
    return {
        "p_value": round(p_value, 4),
        "observed_mean_pct": round(observed_mean, 4),
        "n_trials": n_trials,
    }


def bootstrap_ci(
    rets: np.ndarray, n_trials: int = 2000, seed: int = 42, ci: float = 0.95
) -> dict:
    """95% (or `ci`) confidence interval on the mean trade return, via
    resampling trades with replacement — how much would this estimate
    wobble with a different sample of trades from the same edge?
    """
    if len(rets) < 2:
        return {
            "low": None,
            "high": None,
            "n_trials": n_trials,
            "note": "too few trades for a meaningful test",
        }
    rng = np.random.default_rng(seed)
    boot_means = rng.choice(rets, size=(n_trials, len(rets)), replace=True).mean(axis=1)
    alpha = (1 - ci) / 2
    low, high = np.quantile(boot_means, [alpha, 1 - alpha])
    return {
        "low": round(float(low), 4),
        "high": round(float(high), 4),
        "n_trials": n_trials,
    }


def compute_metrics(
    trades: list[Trade], equity: pd.Series, stcg_tax_pct: float = 0.0
) -> dict:
    rets = np.array([t.ret_pct for t in trades])
    wins, losses = rets[rets > 0], rets[rets <= 0]
    daily = equity.pct_change().dropna()

    years = max(len(equity) / 252, 1e-9)
    cagr = (
        (equity.iloc[-1] / equity.iloc[0]) ** (1 / years) - 1
        if len(equity) > 1
        else 0.0
    )
    running_max = equity.cummax()
    dd_series = (
        (equity / running_max - 1) * 100 if len(equity) else pd.Series(dtype=float)
    )
    max_dd = float(dd_series.min()) if len(dd_series) else 0.0
    ulcer_index = float(np.sqrt((dd_series**2).mean())) if len(dd_series) else 0.0
    downside = daily[daily < 0]

    win_rate = len(wins) / len(rets) * 100 if len(rets) else 0.0
    avg_gain = float(wins.mean()) if len(wins) else 0.0
    avg_loss = float(losses.mean()) if len(losses) else 0.0
    gross_win = float(wins.sum()) if len(wins) else 0.0
    gross_loss = float(-losses.sum()) if len(losses) else 0.0

    monthly = (
        (equity.resample("ME").last().pct_change(fill_method=None).dropna() * 100)
        if len(equity) > 21
        else pd.Series(dtype=float)
    )

    # Friction honesty: STCG applies to net realized gains (losses offset).
    net_total = float(rets.sum()) if len(rets) else 0.0
    tax = max(net_total, 0.0) * stcg_tax_pct / 100
    post_tax_total = net_total - tax
    post_tax_expectancy = post_tax_total / len(rets) if len(rets) else 0.0

    perm = permutation_test(rets)
    boot = bootstrap_ci(rets)
    if perm["p_value"] is None:
        significance_note = (
            f"too few trades ({len(rets)}) for a meaningful significance check"
        )
    elif perm["p_value"] < 0.05:
        significance_note = f"unlikely to be random noise (p={perm['p_value']})"
    else:
        significance_note = (
            f"not statistically distinguishable from random (p={perm['p_value']})"
        )

    return {
        "expectancy_post_tax_pct": round(post_tax_expectancy, 2),
        "total_return_sum_pct": round(net_total, 2),
        "total_return_post_tax_pct": round(post_tax_total, 2),
        "trades": len(trades),
        "cagr_pct": round(cagr * 100, 2),
        "win_rate_pct": round(win_rate, 1),
        "avg_gain_pct": round(avg_gain, 2),
        "avg_loss_pct": round(avg_loss, 2),
        "max_drawdown_pct": round(max_dd, 2),
        "calmar": (round(cagr * 100 / abs(max_dd), 2) if max_dd else float("inf")),
        "ulcer_index": round(ulcer_index, 2),
        "sharpe": (
            round(float(daily.mean() / daily.std(ddof=1) * np.sqrt(252)), 2)
            if len(daily) > 1 and daily.std(ddof=1)
            else 0.0
        ),
        "sortino": (
            round(float(daily.mean() / downside.std(ddof=1) * np.sqrt(252)), 2)
            if len(downside) > 1 and downside.std(ddof=1)
            else 0.0
        ),
        "profit_factor": (
            round(gross_win / gross_loss, 2) if gross_loss else float("inf")
        ),
        "expectancy_pct": round(float(rets.mean()), 2) if len(rets) else 0.0,
        "avg_holding_days": (
            round(float(np.mean([t.holding_days for t in trades])), 1)
            if trades
            else 0.0
        ),
        "permutation_p_value": perm["p_value"],
        "permutation_significant": (
            None if perm["p_value"] is None else perm["p_value"] < 0.05
        ),
        "bootstrap_mean_return_low_pct": boot["low"],
        "bootstrap_mean_return_high_pct": boot["high"],
        "significance_note": significance_note,
        "monthly_returns_pct": {str(k.date()): round(v, 2) for k, v in monthly.items()},
        "trade_log": [
            {
                "symbol": t.symbol,
                "entry_date": str(t.entry_date.date()),
                "entry": round(t.entry, 2),
                "exit_date": str(t.exit_date.date()),
                "exit": round(t.exit, 2),
                "return_pct": round(t.ret_pct, 2),
                "reason": t.reason,
            }
            for t in trades
        ],
    }
