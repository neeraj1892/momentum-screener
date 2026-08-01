"""Earnings-date awareness.

A 20-30 session hold that straddles quarterly results carries coin-flip
gap risk the technical engine cannot see (unanimous panel finding). There
is no reliable free earnings API for NSE, so dates are user-supplied:

    earnings.csv       # at the project root
    symbol,date
    RELIANCE,2026-10-17
    TCS,2026-10-09

Every pick whose holding window contains a known earnings date is flagged;
the monitor warns when an open position has results within 10 sessions.
No file -> feature is dormant (never guessed).
"""
from __future__ import annotations

import csv
from pathlib import Path

from .paths import resolve

DEFAULT_FILE = "earnings.csv"


def load_earnings(path: str | Path = DEFAULT_FILE) -> dict[str, list[str]]:
    p = resolve(path)
    if not p.exists():
        return {}
    out: dict[str, list[str]] = {}
    with open(p, newline="") as fh:
        for row in csv.DictReader(fh):
            sym = str(row.get("symbol", "")).strip().upper()
            date = str(row.get("date", "")).strip()[:10]
            if sym and date:
                out.setdefault(sym, []).append(date)
    return {k: sorted(v) for k, v in out.items()}


def earnings_within(calendar: dict[str, list[str]], symbol: str,
                    start: str, end: str) -> str | None:
    """First known earnings date for `symbol` inside [start, end], or None."""
    for date in calendar.get(symbol.upper(), []):
        if start <= date <= end:
            return date
    return None


def flag_pick(pick: dict, calendar: dict[str, list[str]]) -> None:
    """Annotate a candidate whose exit window contains an earnings date."""
    if not calendar:
        return
    plan = pick.get("trade_plan", {})
    window = plan.get("exit_window") or (None, None)
    start = plan.get("entry_date")
    end = window[1] if window else None
    if not start or not end:
        return
    hit = earnings_within(calendar, pick["symbol"], start, end)
    if hit:
        plan["earnings_in_window"] = hit
        pick.setdefault("explanation", {}).setdefault(
            "possible_risks", []).insert(
            0, f"EARNINGS {hit} falls inside the holding window — "
               "results gap risk; consider skipping or exiting before")
