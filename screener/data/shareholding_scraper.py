"""Populate `shareholding.csv` from screener.in company pages.

This deliberately OVERRIDES the "manual CSV only; no NSE/BSE scraping" note
in `shareholding.py` — done at explicit user request. It writes a superset of
the schema `load_shareholding()` reads:

    symbol,promoter_pct,pledged_pct,as_of,inst_pct,inst_pct_prev,roce_trend

The first four keep the pledge veto working unchanged; the last three feed the
micro-cap engine's previously-hardcoded-None inputs — `inst_pct`/`inst_pct_prev`
(FII+DII, latest vs prior quarter) drive `institutional_holding_rising`, and
`roce_trend` fills the capital lens's missing multi-year ROCE direction. All
three extra columns are optional, so older 4-column files still load.

Source: `https://www.screener.in/company/<SYMBOL>/` — one server-rendered page
(no login, no JS) carrying the Shareholding Pattern table (promoter/FII/DII %
per quarter), the Ratios table (ROCE % history) and the analysis text.
screener.in's ToS restricts automated access; this fetcher is therefore polite
by design: a browser User-Agent, a disk cache (default 12h TTL), and a fixed
delay between live requests. Personal-use only.

Pledge is read from screener's analysis sentence ("Promoters have pledged X%
of their holding") — a % of promoter holding, exactly what `pledge_veto`
compares. See `parse_shareholding` for the honesty rule when that sentence is
absent (treated as no material pledge, never a false unknown).

Usage:
    uv run python -m screener.data.shareholding_scraper RELIANCE TCS INFY
    uv run python -m screener.data.shareholding_scraper --microcap        # whole Microcap 250
    uv run python -m screener.data.shareholding_scraper --out custom.csv HDFCBANK
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
import time
from datetime import date
from pathlib import Path

import requests
from bs4 import BeautifulSoup

from .universe import load_microcap_constituents

BASE_URL = "https://www.screener.in/company/{symbol}/"
# A real browser UA — screener returns 403 to the python-requests default.
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
    )
}
_CACHE_DIR = Path.home() / ".cache" / "momentum-screener" / "screener"
_CACHE_TTL_SECONDS = 12 * 3600
_RATE_LIMIT_SECONDS = 1.5  # polite gap between live (non-cached) fetches

# Quarter-end months screener labels columns with ("Jun 2026" -> 2026-06-30).
_QUARTER_END = {
    "Mar": (3, 31),
    "Jun": (6, 30),
    "Sep": (9, 30),
    "Dec": (12, 31),
}


def _fetch_html(symbol: str, *, ttl: int = _CACHE_TTL_SECONDS) -> str | None:
    """Cached GET of a screener company page. Returns None on any HTTP/network
    failure (caller records it, never fatal — same discipline as the provider
    fetch loops)."""
    _CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_file = _CACHE_DIR / f"{symbol.upper()}.html"
    if cache_file.exists() and (time.time() - cache_file.stat().st_mtime) < ttl:
        return cache_file.read_text(encoding="utf-8")
    time.sleep(_RATE_LIMIT_SECONDS)
    try:
        resp = requests.get(
            BASE_URL.format(symbol=symbol.upper()), headers=_HEADERS, timeout=15
        )
    except requests.RequestException:
        return None
    if resp.status_code != 200:
        return None
    cache_file.write_text(resp.text, encoding="utf-8")
    return resp.text


def _label(cell) -> str:
    """First-column row label, stripped of screener's trailing '+' expander."""
    return cell.get_text(" ", strip=True).rstrip("+").strip()


def _pct(raw: str) -> float | None:
    raw = raw.replace("%", "").replace(",", "").strip()
    try:
        val = float(raw)
    except ValueError:
        return None
    return val if val == val else None


def _quarter_to_iso(label: str) -> str | None:
    """'Jun 2026' -> '2026-06-30'. Returns None if it isn't a quarter label."""
    parts = label.split()
    if len(parts) != 2 or parts[0] not in _QUARTER_END:
        return None
    month, day = _QUARTER_END[parts[0]]
    try:
        return date(int(parts[1]), month, day).isoformat()
    except ValueError:
        return None


# screener states promoter pledge as an analysis sentence ("Promoters have
# pledged 73.0% of their holding"), NOT a table row — and always as a % of
# promoter holding, exactly what `pledge_veto` compares against its threshold.
_PLEDGE_RE = re.compile(r"pledged\s+([\d.]+)\s*%\s+of their holding", re.IGNORECASE)


def _table_rows(table) -> tuple[list[str], dict[str, list[str]]]:
    """(header cells, {lowercased first-column label -> [all cell texts]})."""
    rows = table.find_all("tr")
    headers = [
        h.get_text(strip=True) for h in (rows[0].find_all(["th", "td"]) if rows else [])
    ]
    by_label: dict[str, list[str]] = {}
    for row in rows[1:]:
        cells = row.find_all(["td", "th"])
        if len(cells) < 2:
            continue
        by_label[_label(cells[0]).lower()] = [c.get_text(strip=True) for c in cells]
    return headers, by_label


def _inst_sum(fii: list[str] | None, dii: list[str] | None, idx: int) -> float | None:
    """FII% + DII% at column `idx` (institutional holding). None if neither row
    reaches that column."""
    vals = [_pct(r[idx]) for r in (fii, dii) if r and len(r) > abs(idx)]
    vals = [v for v in vals if v is not None]
    return round(sum(vals), 2) if vals else None


def _trend(series: list[float | None]) -> str | None:
    """'rising' | 'falling' | 'flat' over the last <=4 points of an oldest->
    newest series, with a 1.0 deadband so noise reads flat. None if <2 points
    — matches derived.py's rising/falling/flat/None vocabulary."""
    vals = [v for v in series if v is not None]
    if len(vals) < 2:
        return None
    window = vals[-4:]
    delta = window[-1] - window[0]
    if delta > 1.0:
        return "rising"
    if delta < -1.0:
        return "falling"
    return "flat"


def parse_shareholding(html: str) -> dict | None:
    """Extract per-symbol screener data from a company page. Pure — no I/O —
    so it is unit-testable offline.

    Returns {promoter_pct, pledged_pct, as_of, inst_pct, inst_pct_prev,
    roce_trend} (any may be None), or None if no shareholding table is found
    (wrong page / markup changed). Table-shape agnostic: it locates tables by
    the labels in their first column, not by screener's CSS classes.

    Pledge honesty: screener surfaces ANY material pledge in its analysis text,
    so on a successfully-parsed page the sentence's ABSENCE is read as no
    material pledge (`pledged_pct = 0.0` -> Bakshi's "checked, clean", veto
    dormant) rather than unknown — the veto only fires >= 20% anyway, well
    above anything screener would omit."""
    soup = BeautifulSoup(html, "html.parser")
    share: tuple[list[str], dict[str, list[str]]] | None = None
    roce_series: list[float | None] | None = None
    for table in soup.find_all("table"):
        headers, by_label = _table_rows(table)
        if share is None and any(k.startswith("promoter") for k in by_label):
            share = (headers, by_label)  # first = quarterly (latest quarter last)
        if roce_series is None:
            roce_row = next(
                (v for k, v in by_label.items() if k.startswith("roce")), None
            )
            if roce_row:
                roce_series = [_pct(x) for x in roce_row[1:]]
    if share is None:
        return None

    headers, by_label = share
    promoter = next(v for k, v in by_label.items() if k.startswith("promoter"))
    fii = next((v for k, v in by_label.items() if k.startswith("fii")), None)
    dii = next((v for k, v in by_label.items() if k.startswith("dii")), None)
    m = _PLEDGE_RE.search(html)
    return {
        "promoter_pct": _pct(promoter[-1]) if len(promoter) > 1 else None,
        "pledged_pct": float(m.group(1)) if m else 0.0,
        "as_of": _quarter_to_iso(headers[-1]) if headers else None,
        "inst_pct": _inst_sum(fii, dii, -1),
        "inst_pct_prev": _inst_sum(fii, dii, -2),
        "roce_trend": _trend(roce_series) if roce_series else None,
    }


def scrape(symbols: list[str]) -> tuple[list[dict], list[dict]]:
    """(rows, failures). One dict per symbol in `rows` (schema matches
    shareholding.csv); `failures` collects {symbol, reason} — a bad fetch or
    unparseable page never drops the rest."""
    rows, failures = [], []
    for sym in symbols:
        sym = sym.upper()
        html = _fetch_html(sym)
        if html is None:
            failures.append(
                {"symbol": sym, "reason": "fetch failed (403/timeout/network)"}
            )
            continue
        parsed = parse_shareholding(html)
        if parsed is None or parsed["promoter_pct"] is None:
            failures.append(
                {"symbol": sym, "reason": "no shareholding table / promoter row"}
            )
            continue
        rows.append({"symbol": sym, **parsed})
    return rows, failures


def _merge_write(rows: list[dict], out_path: Path) -> int:
    """Upsert `rows` into out_path by symbol, preserving any existing entries
    not re-scraped this run. Returns the total row count written."""
    existing: dict[str, dict] = {}
    if out_path.exists():
        with open(out_path, newline="", encoding="utf-8-sig") as fh:
            for r in csv.DictReader(fh):
                sym = str(r.get("symbol", "")).strip().upper()
                if sym:
                    existing[sym] = r
    for r in rows:
        existing[r["symbol"]] = r
    with open(out_path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(
            fh,
            fieldnames=[
                "symbol",
                "promoter_pct",
                "pledged_pct",
                "as_of",
                "inst_pct",
                "inst_pct_prev",
                "roce_trend",
            ],
        )
        w.writeheader()
        for sym in sorted(existing):
            r = existing[sym]
            w.writerow(
                {k: ("" if r.get(k) is None else r.get(k, "")) for k in w.fieldnames}
            )
    return len(existing)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Populate shareholding.csv from screener.in"
    )
    ap.add_argument("symbols", nargs="*", help="NSE symbols, e.g. RELIANCE TCS")
    ap.add_argument(
        "--microcap", action="store_true", help="scrape the whole Nifty Microcap 250"
    )
    ap.add_argument(
        "--out",
        default="shareholding.csv",
        help="output CSV (default: shareholding.csv)",
    )
    args = ap.parse_args(argv)

    symbols = list(args.symbols)
    if args.microcap:
        symbols += list(load_microcap_constituents(refresh=False)["symbol"])
    if not symbols:
        ap.error("give at least one symbol or --microcap")

    rows, failures = scrape(sorted(set(s.upper() for s in symbols)))
    total = _merge_write(rows, Path(args.out))
    pledged = sum(1 for r in rows if (r["pledged_pct"] or 0) > 0)
    inst = sum(1 for r in rows if r["inst_pct"] is not None)
    roce = sum(1 for r in rows if r["roce_trend"] is not None)
    print(
        f"scraped {len(rows)}/{len(symbols)} ok "
        f"({pledged} pledged, {inst} with FII/DII, {roce} with ROCE trend), "
        f"{len(failures)} failed -> {args.out} ({total} rows total)"
    )
    for f in failures:
        print(f"  FAIL {f['symbol']}: {f['reason']}", file=sys.stderr)
    return 0 if rows else 1


if __name__ == "__main__":
    raise SystemExit(main())
