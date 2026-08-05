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
import logging
import os
import tempfile
from pathlib import Path

from .paths import file_lock, resolve

log = logging.getLogger(__name__)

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


def auto_populate_earnings_csv(
    provider, path: str | Path = DEFAULT_FILE
) -> dict[str, list[str]]:
    """Auto-populate `earnings.csv` from the NSE event-calendar endpoint
    (plan 11 step 33), same accepted fragility class as
    `data/nse_provider.py`'s other scrapers — degrade gracefully, never
    raise. The existing manually-maintained file is the OVERRIDE, not
    replaced: every entry already in `path` is kept; auto-fetched entries
    only ADD symbols/dates the manual file doesn't already have. Returns
    the merged calendar (also written back to `path`, atomically +
    file-locked, same convention as `StateStore`)."""
    p = resolve(path)
    manual = load_earnings(path)
    merged: dict[str, list[str]] = {k: list(v) for k, v in manual.items()}

    fetched = None
    try:
        fetched = provider.get_earnings_calendar()
    except Exception:
        log.warning(
            "earnings-calendar auto-fetch failed; keeping manual data only",
            exc_info=True,
        )
    if fetched:
        for row in fetched:
            sym = str(row.get("symbol", "")).strip().upper()
            date = str(row.get("date", "")).strip()[:10]
            if not sym or not date:
                continue
            dates = merged.setdefault(sym, [])
            if date not in dates:
                dates.append(date)

    merged = {k: sorted(set(v)) for k, v in merged.items()}
    _write_earnings_csv(merged, p)
    return merged


def _write_earnings_csv(calendar: dict[str, list[str]], path: Path) -> None:
    """Atomic + file-locked write — same persistence convention as
    `StateStore`/`paths.atomic_write_json`, adapted for CSV."""
    rows = [
        (sym, date) for sym, dates in sorted(calendar.items()) for date in dates
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    with file_lock(path):
        fd, tmp = tempfile.mkstemp(
            dir=str(path.parent), prefix=path.name, suffix=".tmp"
        )
        try:
            with os.fdopen(fd, "w", newline="") as fh:
                writer = csv.writer(fh)
                writer.writerow(["symbol", "date"])
                writer.writerows(rows)
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise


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
