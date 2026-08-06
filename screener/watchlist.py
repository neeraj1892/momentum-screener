"""Watchlist trigger evaluation (plan 11 step 19).

A watch entry is a symbol you're waiting on, not yet a position:
`{id, symbol, trigger, trigger_type, stop, target, volume_multiple,
invalidate_by}`, persisted via StateStore in watchlist.yaml — the same
human-editable, atomic-write pattern as positions.yaml (see
`web/state.py`'s `read_watchlist_raw` / `add_watch` / `remove_watch`).

Evaluating an entry against fresh data produces one of four statuses:

    TRIGGERED   — price crossed the trigger (and cleared the volume
                  confirmation, if one was set)
    APPROACHING — within `watchlist.approaching_pct` of the trigger, or
                  crossed on price but not yet on volume
    INVALIDATED — the stop was breached before the trigger fired
    EXPIRED     — `invalidate_by` passed without a trigger
    WATCHING    — none of the above yet (the default, ongoing state)
"""
from __future__ import annotations

import pandas as pd

from .config import Config
from .data.provider import MarketDataProvider


def evaluate_watch(entry: dict, provider: MarketDataProvider, cfg: Config) -> dict:
    symbol = str(entry["symbol"]).upper()
    trigger = float(entry["trigger"])
    trigger_type = entry.get("trigger_type") or "cross_above"
    stop = float(entry["stop"]) if entry.get("stop") else None
    target = float(entry["target"]) if entry.get("target") else None
    volume_multiple = (
        float(entry["volume_multiple"]) if entry.get("volume_multiple") else None
    )
    invalidate_by = entry.get("invalidate_by")

    wc = cfg.watchlist if cfg.get("watchlist") else None
    approaching_pct = float(wc.approaching_pct) if wc else 1.0

    df = provider.get_ohlcv(symbol, int(cfg.data.lookback_days))
    close = float(df["close"].iloc[-1])
    as_of = df.index[-1]
    dist_pct = (close - trigger) / trigger * 100  # signed distance to trigger

    if trigger_type == "cross_below":
        crossed = close <= trigger
        invalidated = stop is not None and close >= stop
    else:  # "cross_above" (default) — buy-stop / breakout trigger
        crossed = close >= trigger
        invalidated = stop is not None and close <= stop

    expired = bool(invalidate_by) and pd.Timestamp(as_of.date()) > pd.Timestamp(
        invalidate_by
    )

    # Precedence: expired -> invalidated -> crossed -> approaching (plan 11
    # review remediation step 24b). The old order checked `crossed` first,
    # so an EXPIRED entry that also happened to cross its trigger (or an
    # INVALIDATED one that crossed after the stop broke) still fired
    # TRIGGERED, including the desktop notification -- a stale watch
    # silently outliving its own cancel-by date or invalidation stop.
    status, reasons = "WATCHING", []
    if expired:
        status = "EXPIRED"
        reasons.append(f"not triggered by {invalidate_by}")
    elif invalidated:
        status = "INVALIDATED"
        reasons.append(f"stop {stop:.2f} breached before triggering (close {close:.2f})")
    elif crossed:
        vol_ok, rv = True, None
        if volume_multiple:
            from .indicators.engine import relative_volume

            rv = relative_volume(df)
            vol_ok = rv >= volume_multiple
        verb = "crossed above" if trigger_type != "cross_below" else "crossed below"
        if vol_ok:
            status = "TRIGGERED"
            reasons.append(f"{verb} trigger {trigger:.2f} (close {close:.2f})")
        else:
            status = "APPROACHING"
            reasons.append(
                f"{verb} trigger {trigger:.2f} but volume not confirming "
                f"({rv:.2f}x avg, need {volume_multiple:.1f}x)"
            )
    elif abs(dist_pct) <= approaching_pct:
        status = "APPROACHING"
        reasons.append(f"within {approaching_pct:.1f}% of trigger {trigger:.2f} (close {close:.2f})")
    else:
        reasons.append(f"{dist_pct:+.1f}% from trigger {trigger:.2f} (close {close:.2f})")

    return {
        "id": entry.get("id"),
        "symbol": symbol,
        "as_of": str(as_of.date()),
        "status": status,
        "trigger": round(trigger, 2),
        "trigger_type": trigger_type,
        "current_price": round(close, 2),
        "stop": round(stop, 2) if stop is not None else None,
        "target": round(target, 2) if target is not None else None,
        "volume_multiple": volume_multiple,
        "invalidate_by": invalidate_by,
        "reasons": reasons,
    }


def evaluate_watchlist(
    entries: list[dict], provider: MarketDataProvider, cfg: Config
) -> list[dict]:
    results = []
    for entry in entries:
        try:
            results.append(evaluate_watch(entry, provider, cfg))
        except Exception as exc:  # data errors must never kill the cycle
            results.append(
                {
                    "id": entry.get("id"),
                    "symbol": str(entry.get("symbol", "")).upper(),
                    "status": "ERROR",
                    "reasons": [f"data fetch failed: {exc}"],
                }
            )
    return results
