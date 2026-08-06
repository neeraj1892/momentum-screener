"""Open-position monitoring.

Re-evaluates positions you actually hold against fresh data and produces a
deterministic verdict per position:

    EXIT               — stop hit, trend structure broken (and it is NOT a
                          healthy pullback — see below), or holding period
                          expired
    BOOK               — target reached at holding-period expiry
    BOOK HALF          — target (T1) reached for the first time: book half,
                          trail the remainder (plan 11 step 20)
    MOVE STOP TO ENTRY — position is +1R or more: risk-free, move the stop
                          to breakeven (plan 11 step 20)
    REDUCE             — target window closing with weak momentum
    WARN               — position fine on price, but 'fishy' signals appeared
                          (distribution days, exhausted gaps, parabolic
                          extension, overbought RSI, volume drying up on a
                          stall)
    HOLD               — thesis intact (optionally "trail" a stop, when a
                          structural wobble is a Healthy Pullback rather
                          than a broken trend)

Positions live in a simple YAML file you maintain (see positions.example.yaml).

R-based trade management (plan 11 step 20): R-multiple, MAE/MFE and the
verdict ladder below replace the old "any EMA-stack misalignment forces
EXIT" rule, which used to contradict `narrative/correction.py` calling the
exact same bar a "Healthy Pullback". The single source of truth for that
distinction is now `_healthy_pullback`, which calls the narrative engine's
own classifier — the two paths can no longer disagree.
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd
import yaml

from .config import Config
from .data.provider import MarketDataProvider
from .filters.risk import risk_vetoes
from .indicators.engine import compute_snapshot, sma
from .stage import classify_stage


def load_positions(path: str | Path) -> list[dict]:
    with open(path) as fh:
        data = yaml.safe_load(fh) or {}
    out = []
    for p in data.get("positions", []):
        out.append({
            "symbol": str(p["symbol"]).upper(),
            "entry_price": float(p["entry_price"]),
            "entry_date": pd.Timestamp(p["entry_date"]),
            "stop_loss": float(p["stop_loss"]) if p.get("stop_loss") else None,
            "target": float(p["target"]) if p.get("target") else None,
            "initial_stop": float(p["initial_stop"]) if p.get("initial_stop") else None,
            "partials": list(p.get("partials") or []),
            "strategy": p.get("strategy"),
            # "trading" (default) keeps the R-based momentum ladder below
            # unchanged for every pre-existing positions.yaml entry; "core"
            # routes to the stage_trail engine instead (plan 11 step 25).
            "book": str(p.get("book") or "trading"),
        })
    return out


def _max_hold_days(cfg: Config, strategy: str | None) -> int:
    """Per-strategy hold window, replacing the single global
    `targets.holding_days_max` for monitor expiry (plan 11 step 20) — each
    strategy already declares its own horizon. Positions with no recorded
    strategy (manual entries, or picks made before this field existed) fall
    back to the previous global behaviour unchanged."""
    default = int(cfg.targets.holding_days_max)
    if not strategy:
        return default
    sconf = cfg.get("strategies")
    entry = sconf.get(strategy) if sconf else None
    if entry is not None and entry.get("max_hold_days") is not None:
        return int(entry.max_hold_days)
    if strategy == "value" and cfg.get("value"):
        return int(cfg.value.holding_days_max)
    return default


def _prior_pivot_low(df: pd.DataFrame, cfg: Config) -> float | None:
    """Most recent zigzag swing low — used both as a structural-break
    reference and as a trailing-stop candidate (plan 11 step 20)."""
    nc = cfg.narrative if cfg.get("narrative") else None
    pct = float(nc.zigzag_pct) if nc else 5.0
    try:
        from .narrative.zigzag import last_swing_low

        return last_swing_low(df, pct)
    except Exception:
        return None


def _structural_break(df: pd.DataFrame, snapshot: dict, cfg: Config) -> bool:
    """Narrow structural-break signal: close below the 50-EMA or below the
    prior swing low — replaces the old "any EMA-stack alignment loss"
    trigger, which was too broad (it fired on ordinary, healthy pullbacks)."""
    close, ema50 = snapshot["close"], snapshot["ema50"]
    if close < ema50:
        return True
    prior_low = _prior_pivot_low(df, cfg)
    return prior_low is not None and close < prior_low


def _healthy_pullback(df: pd.DataFrame, snapshot: dict, cfg: Config) -> bool:
    """True only when `narrative/correction.py` — the single source of
    truth for this label — calls the current leg a 'Healthy Pullback'.
    Mirrors the daily-leg computation `narrative/__init__.py` does for the
    scan pipeline, scoped down to just what `classify_correction` needs, so
    this can never again disagree with the narrative engine's read of the
    same bar."""
    nc = cfg.narrative if cfg.get("narrative") else None
    if nc is None or not bool(nc.enabled):
        return False
    try:
        from .narrative.correction import classify_correction
        from .narrative.history import summarize_history
        from .narrative.waves import label_legs
        from .narrative.zigzag import find_zigzag
        from .stage import classify_stage

        sma150 = sma(df["close"], 150)
        lookback = (
            int(cfg.stage_analysis.slope_lookback_days)
            if cfg.get("stage_analysis")
            else 25
        )
        prior = sma150.shift(lookback)
        slope_series = (sma150 - prior) / prior * 100

        pivots = find_zigzag(df, float(nc.zigzag_pct))
        legs = label_legs(pivots, slope_series)
        current_leg = legs[-1] if legs else None
        stage_result = classify_stage(df, snapshot, cfg)
        stage_num = stage_result["stage"] if stage_result else None
        history = summarize_history(legs)
        correction = classify_correction(current_leg, stage_num, snapshot, history, cfg)
    except Exception:
        return False
    return bool(correction and correction.get("classification") == "Healthy Pullback")


def _trail_stop(df: pd.DataFrame, snapshot: dict, cfg: Config) -> float:
    """20-EMA or the prior swing low, whichever is the tighter (higher)
    protective level — the "trail the remainder" rule once T1 is booked or
    the position has moved to +1R."""
    candidates = [snapshot["ema20"]]
    prior_low = _prior_pivot_low(df, cfg)
    if prior_low is not None:
        candidates.append(prior_low)
    return max(candidates)


def evaluate_position(pos: dict, provider: MarketDataProvider,
                      benchmark: pd.DataFrame, cfg: Config) -> dict:
    """Dispatches on `book` (plan 11 step 25): "trading" (default, every
    pre-existing positions.yaml entry) keeps the R-based momentum ladder
    below exactly as Phase 2 shipped it; "core" routes to the stage_trail
    engine (step 26) — a different rulebook, never the momentum ladder's
    EXIT rules or the global holding-period clock."""
    df = provider.get_ohlcv(pos["symbol"], int(cfg.data.lookback_days))
    snapshot = compute_snapshot(df, benchmark, cfg)
    if pos.get("book") == "core":
        return _evaluate_core_position(pos, df, snapshot, cfg)
    return _evaluate_trading_position(pos, df, snapshot, cfg)


def _evaluate_trading_position(pos: dict, df: pd.DataFrame, snapshot: dict,
                               cfg: Config) -> dict:
    close = snapshot["close"]
    as_of = df.index[-1]

    entry = pos["entry_price"]
    stop = pos["stop_loss"] if pos["stop_loss"] else \
        entry * (1 - float(cfg.backtest.stop_pct) / 100)
    target = pos["target"] if pos["target"] else \
        entry * (1 + float(cfg.backtest.target_pct) / 100)
    initial_stop = pos.get("initial_stop") or stop
    partials = pos.get("partials") or []

    since = df.loc[df.index > pos["entry_date"]]
    sessions_held = int(len(since))
    max_days = _max_hold_days(cfg, pos.get("strategy"))
    pnl_pct = (close / entry - 1) * 100

    risk_per_share = entry - initial_stop
    r_multiple = round((close - entry) / risk_per_share, 2) if risk_per_share > 0 else None
    mfe_pct = round((since["high"].max() / entry - 1) * 100, 2) if sessions_held else 0.0
    mae_pct = round((since["low"].min() / entry - 1) * 100, 2) if sessions_held else 0.0

    vetoes = risk_vetoes(df, snapshot, cfg)

    # Level crossings via the shared walker (same engine as pick history).
    from .core.outcomes import walk_levels
    walk = walk_levels(since, stop, target, target)

    reasons: list[str] = []
    verdict: str | None = None
    healthy_pullback = False

    if walk["status"] in ("stop", "stop_after_t1"):
        verdict = "EXIT"
        reasons.append(f"stop loss {stop:.2f} breached on "
                       f"{walk['exit_date']} (close now {close:.2f})")

    if verdict is None and _structural_break(df, snapshot, cfg):
        healthy_pullback = _healthy_pullback(df, snapshot, cfg)
        if not healthy_pullback:
            verdict = "EXIT"
            reasons.append(
                "trend structure broken: close below the 50-day EMA / "
                "prior swing low"
            )

    if verdict is None and sessions_held >= max_days:
        verdict = "EXIT" if pnl_pct < float(cfg.targets.min_upside_pct) else "BOOK"
        reasons.append(f"holding period expired ({sessions_held} sessions, "
                       f"max {max_days})")

    if verdict is None and (walk["status"] == "t2" or close >= target):
        hit_desc = f"target {target:.2f} reached" + (
            f" on {walk['exit_date']}" if walk["exit_date"] else ""
        )
        if not partials:
            verdict = "BOOK HALF"
            reasons.append(f"{hit_desc} — book half the position, trail the remainder")
        else:
            trail = _trail_stop(df, snapshot, cfg)
            verdict = "HOLD"
            reasons.append(
                f"{hit_desc}; half already booked — trail the remainder, "
                f"raise stop toward {trail:.2f} (20-EMA / prior swing low)"
            )

    if verdict is None and vetoes:
        verdict = "WARN"
        reasons.extend(vetoes)

    if verdict is None and r_multiple is not None and r_multiple >= 1.0:
        verdict = "MOVE STOP TO ENTRY"
        reasons.append(
            f"+{r_multiple:.1f}R — risk-free: move the stop up to breakeven "
            f"({entry:.2f})"
        )

    if verdict is None and sessions_held >= max_days - 5 and pnl_pct < 2 and not snapshot["macd_bullish"]:
        verdict = "REDUCE"
        reasons.append(f"only {pnl_pct:+.1f}% after {sessions_held} sessions "
                       "with momentum fading — exit window closing")

    if verdict is None:
        verdict = "HOLD"
        if healthy_pullback:
            trail = _trail_stop(df, snapshot, cfg)
            reasons.append(
                "shallow pullback against a rising 150-day MA — the "
                "narrative engine reads this as a Healthy Pullback, not a "
                f"broken trend; hold with a trailing stop near {trail:.2f} "
                "(20-EMA / prior swing low)"
            )
        else:
            reasons.append("thesis intact: trend, momentum and risk checks all pass")

    # Earnings warning for open positions (user-supplied calendar).
    if verdict in ("HOLD", "WARN", "REDUCE", "MOVE STOP TO ENTRY"):
        from .earnings import earnings_within, load_earnings
        calendar = load_earnings()
        if calendar:
            horizon_end = str((as_of + pd.tseries.offsets.BDay(10)).date())
            hit = earnings_within(calendar, pos["symbol"],
                                  str(as_of.date()), horizon_end)
            if hit:
                if verdict == "HOLD":
                    verdict = "WARN"
                reasons.append(f"earnings on {hit} within ~10 sessions — "
                               "gap risk; consider reducing before results")

    return {
        "symbol": pos["symbol"],
        "book": "trading",
        "as_of": str(as_of.date()),
        "verdict": verdict,
        "entry_price": round(entry, 2),
        "entry_date": str(pos["entry_date"].date()),
        "current_price": round(close, 2),
        "pnl_pct": round(pnl_pct, 2),
        "sessions_held": sessions_held,
        "sessions_remaining": max(max_days - sessions_held, 0),
        "stop_loss": round(stop, 2),
        "target": round(target, 2),
        "initial_stop": round(initial_stop, 2),
        "r_multiple": r_multiple,
        "mfe_pct": mfe_pct,
        "mae_pct": mae_pct,
        "reasons": reasons,
    }


def _distribution_evidence(df: pd.DataFrame, cfg: Config) -> tuple[bool, str | None]:
    """Down >=0.2% on above-average volume in the last 25 sessions — the
    same distribution-day definition `filters/risk.py::risk_vetoes` uses
    as a hard veto (risk.py:40-46), reused here as the core book's REDUCE
    trigger instead: a signal to trim, not a gate that blocks anything."""
    r = cfg.risk
    tail = df.tail(26)
    chg = tail["close"].pct_change()
    vol_avg = df["volume"].rolling(50).mean().tail(26)
    dist_days = int(((chg < -0.002) & (tail["volume"] > vol_avg)).sum())
    if dist_days > int(r.distribution_days_max):
        return True, f"{dist_days} distribution days in last 25 sessions"
    return False, None


def _weekly_close_below_150ma(df: pd.DataFrame, snapshot: dict) -> bool:
    """Classic Weinstein stage-trail sell signal: a completed WEEKLY close
    below the 150-day MA. Keyed to the weekly bar (`narrative/resample.py`
    already drops an unfinished trailing bin) specifically to avoid
    whipsawing on daily noise — distinct from a weekly *stage*
    classification, which needs 150 weekly bars of its own history and
    isn't reliably available at the live-scan lookback (plan 11 step 29)."""
    sma150 = snapshot.get("sma150")
    if sma150 is None or sma150 != sma150:
        return False
    from .narrative.resample import resample_ohlcv

    weekly = resample_ohlcv(df, "weekly")
    if weekly.empty:
        return False
    return float(weekly["close"].iloc[-1]) < sma150


def _core_trail_stop(since: pd.DataFrame, snapshot: dict, cfg: Config) -> float | None:
    """Ratcheting trail = max(150-day MA, high-water mark - trail_atr_mult *
    ATR) — ported from `backtest/engine.py`'s `exit_mode: "trail"` ratchet
    (engine.py:113-133: `hw - trail_mult * entry_atr`), but WITHOUT that
    mode's `2 * max_holding_days` time cap (engine.py:137): the core book
    has no hold-time limit at all, by design (plan 11 step 26). High-water
    is the highest high since entry — the same window `mfe_pct` already
    uses in the trading-book ladder above, not a new computation.

    Returns None when the 150-day MA hasn't formed yet (< 150 bars of
    history) — `snapshot.get("sma150") or 0.0` used to not guard this at
    all (NaN is truthy), so `max(nan, x)` propagated NaN into
    `stage_trail_stop`, and a JSON-serialized NaN made `POST /api/refresh`
    return 500 for any core-book position on a stock listed under ~7
    months (plan 11 review remediation step 15) — the sibling
    `_weekly_close_below_150ma` already guards this correctly with
    `sma150 != sma150`."""
    tc = cfg.targets_core if cfg.get("targets_core") else None
    trail_mult = float(tc.trail_atr_mult) if tc else 2.5
    sma150 = snapshot.get("sma150")
    if sma150 is None or sma150 != sma150:
        return None
    high_water = float(since["high"].max()) if len(since) else float(snapshot["close"])
    atr_val = snapshot.get("atr") or 0.0
    return max(sma150, high_water - trail_mult * atr_val)


def _evaluate_core_position(pos: dict, df: pd.DataFrame, snapshot: dict,
                            cfg: Config) -> dict:
    """stage_trail exit engine for the "core" (long-term conviction) book
    (plan 11 step 26): HOLD while Stage 2 and close above a rising 150-day
    MA; REDUCE on Stage 3 (or the "2D" extended/late sub-stage) combined
    with distribution evidence; EXIT only on a weekly close below the
    150-day MA or a Stage 4 classification — never the trading book's
    momentum ladder, and never a holding-period clock (no `max_days` here
    at all: that is the entire point of a long-term book)."""
    close = snapshot["close"]
    as_of = df.index[-1]
    entry = pos["entry_price"]
    since = df.loc[df.index > pos["entry_date"]]
    sessions_held = int(len(since))
    months_held = round(sessions_held / 21, 1)
    pnl_pct = (close / entry - 1) * 100

    stage_result = classify_stage(df, snapshot, cfg)
    stage_num = stage_result["stage"] if stage_result else None
    sub_stage = stage_result.get("sub_stage") if stage_result else None

    reasons: list[str] = []
    verdict: str | None = None

    if _weekly_close_below_150ma(df, snapshot):
        verdict = "EXIT"
        reasons.append(
            f"weekly close ({close:.2f}) below the 150-day MA "
            f"({snapshot.get('sma150'):.2f}) — stage_trail exit"
        )
    elif stage_num == 4:
        verdict = "EXIT"
        reasons.append("Stage 4 decline — stage_trail exit")

    if verdict is None:
        dist_flag, dist_reason = _distribution_evidence(df, cfg)
        late_stage = stage_num == 3 or sub_stage == "2D"
        if late_stage and dist_flag:
            verdict = "REDUCE"
            stage_desc = (
                "Stage 3 topping" if stage_num == 3 else "Stage 2D extended/late trend"
            )
            reasons.append(
                f"{stage_desc} with distribution evidence ({dist_reason}) — "
                "trim, don't exit yet"
            )

    if verdict is None:
        slope = snapshot.get("sma150_slope_pct")
        rising_150 = slope is not None and slope == slope and slope > 0
        sma150 = snapshot.get("sma150")
        above_rising_150 = (
            stage_num == 2 and rising_150 and sma150 is not None and close > sma150
        )
        if above_rising_150:
            verdict = "HOLD"
            trail = _core_trail_stop(since, snapshot, cfg)
            reasons.append(
                "Stage 2 advance, close above a rising 150-day MA — hold; "
                f"stage-trail near {trail:.2f} (150-MA / high-water minus "
                "ATR trail)"
            )

    if verdict is None:
        verdict = "HOLD"
        reasons.append(
            "no stage_trail exit/reduce condition met — hold (long-only "
            "core book, no holding-period clock)"
        )

    trail_stop = _core_trail_stop(since, snapshot, cfg)
    return {
        "symbol": pos["symbol"],
        "book": "core",
        "as_of": str(as_of.date()),
        "verdict": verdict,
        "entry_price": round(entry, 2),
        "entry_date": str(pos["entry_date"].date()),
        "current_price": round(close, 2),
        "pnl_pct": round(pnl_pct, 2),
        "sessions_held": sessions_held,
        "months_held": months_held,
        "stage": stage_num,
        "sub_stage": sub_stage,
        "stage_trail_stop": round(trail_stop, 2) if trail_stop is not None else None,
        "reasons": reasons,
    }


def monitor_positions(path: str | Path, provider: MarketDataProvider,
                      cfg: Config) -> list[dict]:
    positions = load_positions(path)
    benchmark = provider.get_benchmark_ohlcv(int(cfg.data.lookback_days))
    results = []
    for pos in positions:
        try:
            results.append(evaluate_position(pos, provider, benchmark, cfg))
        except Exception as exc:  # data errors must never kill the cycle
            results.append({"symbol": pos["symbol"], "verdict": "ERROR",
                            "reasons": [f"data fetch failed: {exc}"]})
    return results
