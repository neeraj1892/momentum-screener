"""Promoter shareholding / pledge awareness (plan 11 step 34, decision 5).

Promoter pledging is India's premier operator-stock red flag
(`INTELLIGENCE_STUDY.md` §2.7, roadmap item 9): pledging shares signals
financial stress that the rest of a company's fundamentals may not show
yet. There is no reliable free real-time source for this (quarterly
shareholding filings are scattered across NSE/BSE XBRL, heterogeneous to
parse) — same "dormant until provided" pattern as `earnings.py`. Manual
CSV ONLY (decision 5): NSE/BSE scraping is explicitly deferred, not
attempted here.

    shareholding.csv       # at the project root
    symbol,promoter_pct,pledged_pct,as_of
    RELIANCE,50.3,0.0,2026-06-30
    SOMECO,45.0,35.0,2026-06-30

No file -> the pledge veto never fires (never guessed).
"""

from __future__ import annotations

import csv
from pathlib import Path

from .paths import resolve

DEFAULT_FILE = "shareholding.csv"
DEFAULT_PLEDGE_VETO_THRESHOLD_PCT = 20.0


def _parse_float(raw) -> float | None:
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    return val if val == val else None  # filter NaN


def load_shareholding(path: str | Path = DEFAULT_FILE) -> dict[str, dict]:
    """{SYMBOL: {"promoter_pct":, "pledged_pct":, "as_of":, "inst_pct":,
    "inst_pct_prev":, "roce_trend":}} from the CSV, or {} if the file doesn't
    exist — dormant, not guessed. The last three columns are optional (added
    by the screener.in scraper for the micro-cap engine's institutional-trend
    and ROCE-trend inputs); a legacy 4-column file leaves them None."""
    p = resolve(path)
    if not p.exists():
        return {}
    out: dict[str, dict] = {}
    with open(p, newline="", encoding="utf-8-sig") as fh:
        for row in csv.DictReader(fh):
            sym = str(row.get("symbol", "")).strip().upper()
            if not sym:
                continue
            out[sym] = {
                "promoter_pct": _parse_float(row.get("promoter_pct")),
                "pledged_pct": _parse_float(row.get("pledged_pct")),
                "as_of": str(row.get("as_of", "")).strip()[:10] or None,
                "inst_pct": _parse_float(row.get("inst_pct")),
                "inst_pct_prev": _parse_float(row.get("inst_pct_prev")),
                "roce_trend": (str(row.get("roce_trend", "")).strip() or None),
            }
    return out


def pledge_veto(
    row: dict | None, threshold_pct: float = DEFAULT_PLEDGE_VETO_THRESHOLD_PCT
) -> str | None:
    """The P1 pledge veto already scoped in `INTELLIGENCE_STUDY.md`
    (§2.7, roadmap item 9): promoter pledging at/above `threshold_pct`% of
    promoter holding fires a veto reason string; below it, or when
    `shareholding.csv` doesn't cover this symbol at all, returns None
    (no veto) — the veto only fires when data actually exists, never a
    guess for symbols with no manual entry."""
    if not row or row.get("pledged_pct") is None:
        return None
    pledged = row["pledged_pct"]
    if pledged >= threshold_pct:
        return (
            f"promoter pledge {pledged:.0f}% of holding — P1 red flag "
            f"(veto threshold {threshold_pct:.0f}%)"
        )
    return None
