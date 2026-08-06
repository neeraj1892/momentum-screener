"""Populate `shareholding.csv` from screener.in company pages.

This deliberately OVERRIDES the "manual CSV only; no NSE/BSE scraping" note
in `shareholding.py` — done at explicit user request. It writes the exact
schema `load_shareholding()` reads (`symbol,promoter_pct,pledged_pct,as_of`),
so it is a drop-in that needs no engine change.

Source: `https://www.screener.in/company/<SYMBOL>/` — a server-rendered page
(no login, no JS needed) whose "Shareholding Pattern" table carries promoter
%, FII %, DII % and public % per quarter. screener.in's ToS restricts
automated access; this fetcher is therefore polite by design: a browser
User-Agent, a disk cache (default 12h TTL), and a fixed delay between live
requests. Personal-use only.

Pledge caveat (honest, never guessed): screener shows the promoter-pledge %
only when you expand "Promoters +", which it loads via a separate AJAX call
NOT present in the static page. When the static page carries no pledge row,
`pledged_pct` is left BLANK (→ `None` in `load_shareholding`, so the pledge
veto simply does not fire) — it is never written as 0, which would silently
mark a possibly-pledged promoter as clean. Wiring the AJAX pledge schedule is
the documented next step.

    ponytail: static-page parse only; pledge-via-AJAX deferred, add when the
    veto must fire for names screener hides pledge behind the expand toggle.

Usage:
    uv run python -m screener.data.shareholding_scraper RELIANCE TCS INFY
    uv run python -m screener.data.shareholding_scraper --microcap        # whole Microcap 250
    uv run python -m screener.data.shareholding_scraper --out custom.csv HDFCBANK
"""

from __future__ import annotations

import argparse
import csv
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


def parse_shareholding(html: str) -> dict | None:
    """Extract the latest promoter %, pledge % (if the static page shows it),
    and the as-of quarter from a screener company page's Shareholding Pattern
    table. Pure — no I/O — so it is unit-testable offline.

    Returns {"promoter_pct", "pledged_pct", "as_of"} (any may be None), or
    None if no promoter row is found at all (page shape changed / wrong page).
    Table-shape agnostic: it finds the table whose first column contains a
    'Promoters' row rather than trusting screener's CSS class names."""
    soup = BeautifulSoup(html, "html.parser")
    for table in soup.find_all("table"):
        rows = table.find_all("tr")
        header_cells = rows[0].find_all(["th", "td"]) if rows else []
        headers = [h.get_text(strip=True) for h in header_cells]

        by_label: dict[str, list[str]] = {}
        for row in rows[1:]:
            cells = row.find_all(["td", "th"])
            if len(cells) < 2:
                continue
            by_label[_label(cells[0]).lower()] = [c.get_text(strip=True) for c in cells]

        promoter = next(
            (v for k, v in by_label.items() if k.startswith("promoter")), None
        )
        if promoter is None:
            continue  # not the shareholding table

        promoter_pct = _pct(promoter[-1]) if len(promoter) > 1 else None
        pledge_row = next((v for k, v in by_label.items() if "pledge" in k), None)
        pledged_pct = (
            _pct(pledge_row[-1]) if pledge_row and len(pledge_row) > 1 else None
        )
        as_of = _quarter_to_iso(headers[-1]) if headers else None
        return {
            "promoter_pct": promoter_pct,
            "pledged_pct": pledged_pct,
            "as_of": as_of,
        }
    return None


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
            fh, fieldnames=["symbol", "promoter_pct", "pledged_pct", "as_of"]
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
    with_pledge = sum(1 for r in rows if r["pledged_pct"] is not None)
    print(
        f"scraped {len(rows)}/{len(symbols)} ok "
        f"({with_pledge} with pledge %), {len(failures)} failed -> {args.out} "
        f"({total} rows total)"
    )
    for f in failures:
        print(f"  FAIL {f['symbol']}: {f['reason']}", file=sys.stderr)
    return 0 if rows else 1


if __name__ == "__main__":
    raise SystemExit(main())
